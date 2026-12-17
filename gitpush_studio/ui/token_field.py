# -*- coding: utf-8 -*-
"""El campo del token en las ventanas: lo que escribes se guarda.

`TokenKeeper` se engancha a la entrada del token de una ventana y hace
tres cosas:

  · la rellena con el token guardado (o con lo que se le diga);
  · cuando escribes o pegas uno NUEVO, pregunta a GitHub en segundo plano
    y lo guarda en cuanto GitHub lo acepta, diciendo debajo del campo de
    qué cuenta es. Si GitHub lo rechaza, lo dice y no lo guarda: sigue el
    que tenías;
  · al cerrar la ventana —por donde sea: «Cerrar», la X, al terminar su
    trabajo o al cerrarse la aplicación (`BaseDialog.on_leave`)— guarda
    el token nuevo que aún no se hubiera podido comprobar, salvo que
    GitHub ya lo haya rechazado o no tenga forma de token.

Al abrir, también se comprueba el token guardado: si ya no vale
(caducado o revocado) se avisa en ese momento, y no al pulsar «Publicar».

Qué se guarda lo decide `core.ghtoken`; aquí solo está el cableado con
los widgets y con el hilo que pregunta a GitHub.
"""

import queue
import threading
import tkinter as tk
from typing import Callable, Dict, Optional, Set, Tuple

import customtkinter as ctk

from ..core import ghtoken
from ..core.ghtoken import ACCEPTED, REJECTED, UNKNOWN, TokenCheck
from .theme import AMBER, GREEN_T, MUTED, RED

# Cuánto se espera desde la última tecla antes de preguntar a GitHub: lo
# justo para no preguntar por cada letra si alguien lo escribe a mano.
WAIT_AFTER_TYPING_MS = 700
# Al abrir la ventana, el token guardado se comprueba un poco después,
# cuando ya se ha dibujado.
WAIT_AFTER_OPENING_MS = 300
# Cada cuánto se mira si GitHub ya contestó (solo mientras se espera).
POLL_MS = 80
# Las ediciones que pueden cambiar el token.
EDIT_EVENTS = ("<KeyRelease>", "<<Paste>>", "<FocusOut>")

# Lo que se dice debajo del campo.
CHECKING = "Comprobando el token con GitHub…"
NOT_A_TOKEN = ("Esto no parece un token de GitHub (empiezan por «ghp_» o "
               "«github_pat_»): no lo compruebo ni lo guardo.")
SAVED_ONE_REJECTED = ("✖ El token guardado ya no vale: GitHub lo rechaza "
                      "(caducado o revocado). Pega uno nuevo: se guardará en "
                      "cuanto GitHub lo acepte.")


class TokenKeeper:
    """Guarda el token nuevo que se escriba en `entry` (ver el módulo)."""

    def __init__(self, dialog: ctk.CTkToplevel, entry: ctk.CTkEntry,
                 note_parent: ctk.CTkFrame, note_after: object,
                 prefill: Optional[str] = None,
                 remember: Optional[Callable[[], bool]] = None,
                 note_pady: Tuple[int, int] = (4, 0)) -> None:
        """
        dialog       la ventana (un `BaseDialog`): su app, sus fuentes y
                     su aviso de cierre (`on_leave`).
        entry        la entrada del token, ya colocada.
        note_parent  dónde va el aviso (la tarjeta del token).
        note_after   el widget detrás del cual se coloca el aviso.
        prefill      con qué se rellena; None = el token guardado.
        remember     si devuelve False no se guarda nada (la casilla
                     «Recordar el token» de «Crear repositorio»).
        note_pady    márgenes del aviso (arriba, abajo): si el campo es
                     lo último de su tarjeta, el aviso necesita margen
                     abajo para no quedar pegado al borde.
        """
        self.dialog = dialog
        self.app = dialog.app
        self.entry = entry
        self._remember: Callable[[], bool] = remember or (lambda: True)
        # token → lo que contestó GitHub sobre él.
        self._answers: Dict[str, TokenCheck] = {}
        # Tokens por los que se está preguntando ahora mismo.
        self._asking: Set[str] = set()
        # (token, respuesta) que dejan los hilos para la interfaz.
        self._results: "queue.Queue[Tuple[str, TokenCheck]]" = queue.Queue()
        self._polling = False
        self._pending: Optional[str] = None      # el `after` aplazado
        # El texto del que habla el aviso que se ve (None: de ninguno, o
        # de uno que aún se está comprobando). Pulsar Tab o una flecha no
        # cambia el texto: no hace falta volver a decir lo mismo.
        self._settled_for: Optional[str] = None
        self._note_after = note_after
        self._note_pady = note_pady
        self._note_shown = False
        ancho = max(300, dialog.SIZE[0] - 110)
        self.note = ctk.CTkLabel(note_parent, text="",
                                 font=dialog.fonts.small, text_color=MUTED,
                                 justify="left", wraplength=ancho)

        inicial = self.app.saved_token() if prefill is None else prefill
        if inicial:
            entry.insert(0, inicial)
            self._pending = dialog.after(WAIT_AFTER_OPENING_MS,
                                         self._check_now)
        for evento in EDIT_EVENTS:
            entry.bind(evento, self._on_edit, add="+")
        dialog.on_leave(self.keep)

    @property
    def busy(self) -> bool:
        """¿Queda algo por comprobar: una espera tras la última tecla o
        una pregunta a GitHub sin contestar?"""
        return self._pending is not None or bool(self._asking)

    # ================================================================ #
    #  Al irse                                                          #
    # ================================================================ #
    def keep(self) -> None:
        """Guarda el token nuevo del campo, si hay que guardarlo.

        Se llama justo antes de que la ventana desaparezca. Lo que GitHub
        ya aceptó se guardó en su momento; aquí queda lo que no se llegó
        a comprobar (se cerró enseguida, o sin conexión): se guarda si
        tiene forma de token. Lo que GitHub rechazó, no.
        """
        self._cancel_pending()
        if not self._remember():
            return
        try:
            texto = self.entry.get().strip()
        except tk.TclError:
            return
        nuevo = ghtoken.to_remember(self.app.saved_token(), texto,
                                    self._answers.get(texto))
        if nuevo:
            self._store(nuevo)

    # ================================================================ #
    #  Mientras se escribe                                              #
    # ================================================================ #
    def _on_edit(self, _event: object = None) -> None:
        """Una tecla, un pegado o salir del campo: se comprobará el
        token cuando se deje de escribir."""
        self._cancel_pending()
        # Al cerrar, el campo pierde el foco con la ventana ya a medio
        # quitar: ahí no hay nada que comprobar (lo escrito ya lo guardó
        # `keep`).
        if not self._alive():
            return
        try:
            self._pending = self.dialog.after(WAIT_AFTER_TYPING_MS,
                                              self._check_now)
        except tk.TclError:
            self._pending = None

    def _cancel_pending(self) -> None:
        """Anula la comprobación aplazada, si había una: o la sustituye
        otra más reciente, o la ventana se va y ya no hace falta."""
        if self._pending is None:
            return
        try:
            self.dialog.after_cancel(self._pending)
        except tk.TclError:
            pass
        self._pending = None

    def _check_now(self) -> None:
        """Lo que hay en el campo, a GitHub (o la respuesta ya sabida)."""
        self._pending = None
        try:
            texto = self.entry.get().strip()
        except tk.TclError:
            return
        if not texto:
            self._settled_for = None
            self._hide_note()
            return
        if texto == self._settled_for:
            return
        if texto in self._answers:
            self._settle(texto)
            return
        es_el_guardado = texto == self.app.saved_token()
        if not ghtoken.looks_like_token(texto) and not es_el_guardado:
            self._settled_for = texto
            self._show_note(NOT_A_TOKEN, AMBER)
            return
        if texto in self._asking:
            return
        self._asking.add(texto)
        self._settled_for = None
        # Al abrir, comprobar el token guardado no merece un aviso: solo
        # se habla si hay algo que contar.
        if not es_el_guardado:
            self._show_note(CHECKING, MUTED)
        threading.Thread(target=self._ask, args=(texto,), daemon=True,
                         name="comprobar-token").start()
        self._start_polling()

    def _ask(self, token: str) -> None:
        """En un hilo: pregunta a GitHub y deja la respuesta en la cola."""
        try:
            respuesta = ghtoken.check(token)
        except Exception as error:                          # noqa: BLE001
            # `check` no lanza; pero si algún día lo hiciera, el campo no
            # se puede quedar «comprobando» para siempre.
            respuesta = TokenCheck(UNKNOWN, reason=str(error))
        self._results.put((token, respuesta))

    def _start_polling(self) -> None:
        """Empieza a mirar la cola de respuestas cada `POLL_MS`, salvo que
        ya se esté mirando (una sola ronda aunque haya varias preguntas)."""
        if self._polling:
            return
        self._polling = True
        self.dialog.after(POLL_MS, self._poll)

    def _poll(self) -> None:
        """En la interfaz: recoge lo que GitHub haya contestado."""
        if not self._alive():
            self._polling = False
            return
        while True:
            try:
                token, respuesta = self._results.get_nowait()
            except queue.Empty:
                break
            self._asking.discard(token)
            self._answers[token] = respuesta
            if token == self._current_text():
                self._settle(token)
        if self._asking:
            self.dialog.after(POLL_MS, self._poll)
        else:
            self._polling = False

    # ================================================================ #
    #  Lo que contestó GitHub                                           #
    # ================================================================ #
    def _settle(self, token: str) -> None:
        """Actúa según la respuesta de GitHub sobre `token`, que es lo
        que hay ahora en el campo: lo guarda si toca y lo dice."""
        respuesta = self._answers[token]
        self._settled_for = token
        guardado = self.app.saved_token()
        if token == guardado:
            self._describe_saved_one(respuesta)
            return
        if respuesta.verdict == REJECTED:
            sigue = "; sigue el que tenías." if guardado else "."
            self._show_note("✖ GitHub no acepta este token (inválido, "
                            "caducado o revocado). No lo guardo" + sigue,
                            RED)
            return
        if not self._remember():
            self._show_note(_accepted_text(respuesta)
                            + " No se guardará: desmarcaste «Recordar el "
                              "token en este equipo».", MUTED)
            return
        nuevo = ghtoken.to_remember(guardado, token, respuesta)
        if not nuevo:
            self._hide_note()
            return
        if not self._store(nuevo):
            self._show_note(_accepted_text(respuesta) + " Pero no pude "
                            "guardarlo en este equipo (el motivo está en la "
                            "consola): sirve solo para esta vez.", AMBER)
            return
        if respuesta.verdict == ACCEPTED:
            self._show_note(f"✔ Token guardado: es de la cuenta "
                            f"«{respuesta.login}». La próxima vez aparecerá "
                            "aquí.", GREEN_T)
        else:
            self._show_note(f"⚠ No pude comprobarlo con GitHub "
                            f"({_reason(respuesta)}), pero tiene forma de "
                            "token: lo guardo.", AMBER)

    def _describe_saved_one(self, respuesta: TokenCheck) -> None:
        """El campo tiene el token que ya está guardado."""
        if respuesta.verdict == REJECTED:
            self._show_note(SAVED_ONE_REJECTED, RED)
        elif respuesta.verdict == ACCEPTED:
            self._show_note(f"✔ Token guardado, de la cuenta "
                            f"«{respuesta.login}».", GREEN_T)
        else:
            self._hide_note()        # sin conexión: nada que contar

    def _store(self, token: str) -> bool:
        """Lo guarda en este equipo. True si quedó escrito."""
        return bool(self.app.store_token(token, True))

    # ================================================================ #
    #  Utilidades                                                       #
    # ================================================================ #
    def _alive(self) -> bool:
        """¿Sigue abierta la ventana? Una respuesta de GitHub o un evento
        pueden llegar cuando ya se ha cerrado."""
        try:
            return bool(self.dialog.winfo_exists())
        except tk.TclError:
            return False

    def _current_text(self) -> str:
        """Lo que hay escrito en el campo, sin espacios alrededor ("" si
        el campo ya no existe)."""
        try:
            return self.entry.get().strip()
        except tk.TclError:
            return ""

    def _show_note(self, text: str, color: str) -> None:
        """Pone el aviso de debajo del campo (y lo coloca, si no se veía)."""
        self.note.configure(text=text, text_color=color)
        if not self._note_shown:
            self.note.pack(anchor="w", padx=16, pady=self._note_pady,
                           after=self._note_after)
            self._note_shown = True

    def _hide_note(self) -> None:
        """Quita el aviso: sin él, la tarjeta no deja un hueco vacío."""
        self.note.configure(text="")
        if self._note_shown:
            self.note.pack_forget()
            self._note_shown = False


def _accepted_text(respuesta: TokenCheck) -> str:
    """El principio del aviso cuando no se guarda lo que GitHub contestó."""
    if respuesta.verdict == ACCEPTED:
        return f"✔ GitHub lo acepta: es de la cuenta «{respuesta.login}»."
    return f"⚠ No pude comprobarlo con GitHub ({_reason(respuesta)})."


def _reason(respuesta: TokenCheck) -> str:
    """Por qué no se pudo comprobar, sin el punto final (va entre
    paréntesis)."""
    motivo = (respuesta.reason or "sin respuesta").strip()
    return motivo[:-1] if motivo.endswith(".") else motivo
