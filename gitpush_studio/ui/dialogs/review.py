# -*- coding: utf-8 -*-
"""Revisión de seguridad: muestra los hallazgos y deja excluirlos.

    mode="publish": pausa la publicación hasta decidir.
                    Responde ("ignore" | "continue" | "lfs" | "cancel",
                    rutas). «lfs» solo se ofrece si hay archivos de más
                    de 100 MB: los marcados van por Git LFS.
    mode="manual":  solo añade patrones al cuadro de ignorar.
                    Responde ("ignore" | "close", rutas).

Los hallazgos van en grupos («ARCHIVOS GRANDES», «POSIBLES SECRETOS»).
Cada grupo dice cuántos de los suyos están marcados y, si tiene más de
uno, lleva «Marcar todos» y «Desmarcar todos»: con veinte avisos no hace
falta ir casilla a casilla, y lo de un grupo no toca las casillas del otro.
"""

from typing import Dict, List, Optional, Tuple

import customtkinter as ctk

from ..base import DecisionDialog
from ..theme import (AMBER, BADGE_AMBER_BG, BADGE_AMBER_FG, BADGE_RED_BG,
                     BADGE_RED_FG, BORDER, FAINT, GREEN, GREEN_H, MUTED,
                     PANEL, TEXT)
from ..widgets import button, scrollable, separator, shorten

# Un hallazgo de `core.scan`: ruta, tamaño, tipo («huge», «big» o
# «secret»), motivo, confianza («alta», «media» o «baja») y línea.
Finding = Dict[str, object]
# Desde cuántos hallazgos lleva un grupo los botones para marcarlos o
# desmarcarlos todos de una vez (con uno solo ya está su propia casilla).
BULK_MIN_ITEMS = 2


class _FindingsGroup:
    """Un grupo de la lista: su cabecera (el título, cuántos hay marcados
    y, si son varios, «Marcar todos» y «Desmarcar todos») y una fila por
    hallazgo con su casilla.

    Guarda la casilla de cada hallazgo; los botones solo cambian las de
    este grupo y se apagan cuando no harían nada (todo marcado, o nada).
    """

    def __init__(self, dialog: "ReviewDialog", parent: ctk.CTkFrame,
                 title: str, items: List[Finding]) -> None:
        self.title = title
        self.fonts = dialog.fonts
        self.entries: List[Tuple[Finding, ctk.BooleanVar]] = []
        self.btn_mark: Optional[ctk.CTkButton] = None
        self.btn_unmark: Optional[ctk.CTkButton] = None
        f = self.fonts

        header = ctk.CTkFrame(parent, fg_color="transparent")
        header.pack(fill="x", padx=6, pady=(10, 4))
        header.grid_columnconfigure(0, weight=1)
        self.lbl_title = ctk.CTkLabel(header, text=title, font=f.small,
                                      text_color=MUTED)
        self.lbl_title.grid(row=0, column=0, sticky="w")
        if len(items) >= BULK_MIN_ITEMS:
            # Apagados, con el texto bien tenue: el gris normal de estos
            # botones casi no se distingue del de uno apagado.
            self.btn_mark = button(header, f, "Marcar todos",
                                   lambda: self.set_all(True), kind="ghost",
                                   width=110, height=24, font=f.small,
                                   text_color_disabled=FAINT)
            self.btn_mark.grid(row=0, column=1, padx=(0, 6))
            self.btn_unmark = button(header, f, "Desmarcar todos",
                                     lambda: self.set_all(False),
                                     kind="ghost", width=124, height=24,
                                     font=f.small,
                                     text_color_disabled=FAINT)
            self.btn_unmark.grid(row=0, column=2)

        box = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=10,
                           border_width=1, border_color=BORDER)
        box.pack(fill="x", padx=4)
        ultimo = len(items) - 1
        for posicion, finding in enumerate(items):
            arriba = 8 if posicion == 0 else 4
            abajo = 8 if posicion == ultimo else 4
            self._add_row(box, finding, (arriba, abajo))
        self.refresh()

    def _add_row(self, box: ctk.CTkFrame, finding: Finding,
                 pady: Tuple[int, int]) -> None:
        """La fila de un hallazgo: su casilla, su ruta y el motivo."""
        f = self.fonts
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=pady)
        row.grid_columnconfigure(1, weight=1)
        # Lo que solo «parece» un secreto no se marca solo: excluirlo
        # sacaría de GitHub un archivo que quizá sea código tuyo.
        dudoso = finding.get("confidence", "alta") == "baja"
        var = ctk.BooleanVar(value=not dudoso)
        self.entries.append((finding, var))
        ctk.CTkCheckBox(row, text="", variable=var, width=22,
                        checkbox_width=18, checkbox_height=18,
                        fg_color=GREEN, hover_color=GREEN_H,
                        border_color=BORDER, command=self.refresh
                        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row, text=shorten(str(finding["path"]), 58),
                     font=f.mono_s, text_color=TEXT, anchor="w"
                     ).grid(row=0, column=1, sticky="ew", padx=(4, 8))
        peligro = finding["kind"] in ("huge", "secret") and not dudoso
        ctk.CTkLabel(row, text=" " + str(finding["reason"]) + " ",
                     font=f.small, corner_radius=10,
                     fg_color=BADGE_RED_BG if peligro else BADGE_AMBER_BG,
                     text_color=BADGE_RED_FG if peligro else BADGE_AMBER_FG,
                     height=22).grid(row=0, column=2, sticky="e")

    def marked(self) -> int:
        """Cuántos hallazgos de este grupo están marcados."""
        return sum(1 for _, var in self.entries if var.get())

    def set_all(self, value: bool) -> None:
        """Marca (True) o desmarca (False) todas las casillas del grupo."""
        for _, var in self.entries:
            var.set(value)
        self.refresh()

    def refresh(self) -> None:
        """Pone al día la cuenta del título y qué botones sirven ahora:
        «Marcar todos» se apaga si ya está todo marcado, y «Desmarcar
        todos», si no hay nada marcado."""
        total = len(self.entries)
        marcados = self.marked()
        self.lbl_title.configure(
            text=f"{self.title}  ·  marcados: {marcados} de {total}")
        if self.btn_mark is not None:
            self.btn_mark.configure(
                state="disabled" if marcados == total else "normal")
        if self.btn_unmark is not None:
            self.btn_unmark.configure(
                state="disabled" if marcados == 0 else "normal")


class ReviewDialog(DecisionDialog):
    TITLE = "Revisión antes de publicar"
    SIZE = (640, 560)
    MIN_SIZE = (560, 460)

    def __init__(self, app, findings, mode, on_done, label=""):
        self.mode = mode
        self.findings = findings
        # Cada hallazgo con su casilla, en el orden de la lista.
        self._vars: List[Tuple[Finding, ctk.BooleanVar]] = []
        # Los grupos que se ven, por tipo: «big» y «secret».
        self.groups: Dict[str, _FindingsGroup] = {}
        super().__init__(app, on_done)
        f = self.fonts
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=22, pady=(18, 0))
        title = "🛡  Revisión antes de publicar" + (f"  ·  {label}" if label
                                                   else "")
        ctk.CTkLabel(head, text=title, font=f.title, text_color=TEXT
                     ).pack(anchor="w")
        dudosos = sum(1 for x in findings
                      if x.get("confidence", "alta") == "baja")
        aviso = (f"Encontré {len(findings)} cosa(s) que conviene revisar. "
                 "Marca las que quieras excluir.")
        # Qué hacer si lo dudoso es código tuyo: al publicar, seguir con
        # «Continuar igualmente»; al solo analizar (sin ese botón),
        # dejarlo sin marcar.
        publicando = mode == "publish"
        if dudosos == 1:
            aviso += ("  Una parece un ejemplo y viene sin marcar: si es "
                      "código tuyo, " + ("déjala y pulsa «Continuar "
                                         "igualmente»." if publicando
                                         else "déjala sin marcar."))
        elif dudosos:
            aviso += (f"  {dudosos} de ellas parecen ejemplos y vienen sin "
                      "marcar: si es código tuyo, " + (
                          "déjalas y pulsa «Continuar igualmente»."
                          if publicando else "déjalas sin marcar."))
        self.lbl_notice = ctk.CTkLabel(head, text=aviso, font=f.small,
                                       text_color=MUTED, justify="left",
                                       wraplength=580)
        self.lbl_notice.pack(anchor="w", pady=(2, 0))
        separator(self).grid(row=1, column=0, sticky="ew", padx=22,
                             pady=(12, 0))

        body = scrollable(self)
        body.grid(row=2, column=0, sticky="nsew", padx=16, pady=(8, 0))
        bigs = [x for x in findings if x["kind"] in ("huge", "big")]
        secrets = [x for x in findings if x["kind"] == "secret"]
        for clave, titulo, items in (("big", "ARCHIVOS GRANDES", bigs),
                                     ("secret", "POSIBLES SECRETOS",
                                      secrets)):
            if not items:
                continue
            grupo = _FindingsGroup(self, body, titulo, items)
            self.groups[clave] = grupo
            self._vars.extend(grupo.entries)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=3, column=0, sticky="ew", padx=22, pady=(10, 16))
        foot.grid_columnconfigure(0, weight=1)
        note = ("Ignorar no borra nada: los archivos siguen en tu PC, "
                "solo no se suben a GitHub.")
        if mode == "manual":
            note += " Se aplicará en la próxima publicación."
        ctk.CTkLabel(foot, text=note, font=f.small, text_color=MUTED,
                     justify="left", wraplength=580
                     ).grid(row=0, column=0, columnspan=3, sticky="w",
                            pady=(0, 10))
        publish = mode == "publish"
        huge = [x for x in findings if x["kind"] == "huge"]
        if publish and huge:
            ctk.CTkLabel(foot, text="📦 Los de más de 100 MB pueden subirse "
                                    "con Git LFS (se añade una línea por "
                                    "archivo al .gitattributes; GitHub da 1 "
                                    "GB gratis al mes).", font=f.small,
                         text_color=MUTED, justify="left", wraplength=580
                         ).grid(row=2, column=0, columnspan=3, sticky="w",
                                pady=(8, 0))
            button(foot, f, "📦 Subir con Git LFS",
                   lambda: self._finish("lfs"), kind="ghost", height=34
                   ).grid(row=3, column=0, columnspan=3, sticky="ew",
                          pady=(6, 0))
        button(foot, f, "Ignorar marcados y continuar" if publish
               else "Añadir marcados al cuadro de ignorar",
               lambda: self._finish("ignore"), kind="primary", height=40
               ).grid(row=1, column=0, sticky="ew", padx=(0, 8))
        if publish:
            button(foot, f, "Continuar igualmente",
                   lambda: self._finish("continue"), kind="ghost",
                   width=170, height=40, text_color=AMBER
                   ).grid(row=1, column=1, padx=(0, 8))
        button(foot, f, "Cancelar" if publish else "Cerrar", self.close,
               kind="ghost", width=110, height=40).grid(row=1, column=2)

    def selected(self):
        return [x["path"] for x, var in self._vars if var.get()]

    def close_result(self):
        return ("cancel" if self.mode == "publish" else "close",
                self.selected())

    def _finish(self, decision):
        self.finish((decision, self.selected()))
