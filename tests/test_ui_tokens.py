# -*- coding: utf-8 -*-
"""El token que escribes en una ventana se guarda.

Hasta la 3.7.0, en «Publicar varias carpetas» (y en clonar, clonar varios,
publicar una versión y activar Pages) el token escrito servía solo para
esa vez: al volver a abrir la ventana aparecía el de antes, a menudo ya
caducado, y publicar fallaba con «el token no es válido». Aquí se
comprueba, en las seis ventanas que tienen ese campo, que:

  · un token nuevo que GitHub acepta se guarda en el momento, y al volver
    a abrir es el que aparece;
  · también se guarda si cierras la ventana enseguida, antes de que dé
    tiempo a comprobarlo (y sin conexión), si tiene forma de token;
  · lo que GitHub rechaza no se guarda: sigue el que tenías;
  · lo que no tiene forma de token (una contraseña pegada por error) ni
    se guarda ni se le manda a GitHub;
  · vaciar el campo no borra el token guardado;
  · el token guardado que ya no vale se avisa al abrir, no al publicar.

GitHub se sustituye por uno falso (`ghtoken.check`): ninguna de estas
pruebas sale a la red.
"""

import threading
import unittest
from typing import Callable, Dict, List
from unittest import mock

import tests.tkstub as tkstub

tkstub.install()

from tests.gitenv import HAVE_GIT                                # noqa: E402
from tests.test_ghtoken import fake_token                        # noqa: E402
from tests.test_ui_headless import HeadlessCase, _load           # noqa: E402

from gitpush_studio.core import config as cfg                    # noqa: E402
from gitpush_studio.core.batch import BatchPlan                  # noqa: E402
from gitpush_studio.core import ghtoken, github                  # noqa: E402
from gitpush_studio.core.ghtoken import (ACCEPTED, REJECTED,     # noqa: E402
                                         UNKNOWN, TokenCheck)
from gitpush_studio.ui import token_field                        # noqa: E402
from gitpush_studio.ui.base import DecisionDialog                # noqa: E402
from gitpush_studio.ui.dialogs import (BatchPublishDialog,       # noqa: E402
                                       BulkCloneDialog, CloneDialog,
                                       CreateRepoDialog, PagesDialog,
                                       ReleaseDialog)
from gitpush_studio.ui.theme import AMBER, GREEN_T, RED          # noqa: E402

CUENTA = "JoelPasapera"

# Cada ventana con campo de token, y cómo se abre.
WINDOWS: Dict[str, Callable[[object], object]] = {
    "publicar varias carpetas": BatchPublishDialog,
    "crear repositorio": CreateRepoDialog,
    "clonar": CloneDialog,
    "clonar varios": BulkCloneDialog,
    "publicar una versión": lambda app: ReleaseDialog(app, "ana", "proj"),
    "activar Pages": lambda app: PagesDialog(app, "ana", "proj"),
}


class FakeGitHub:
    """Lo que GitHub contestaría por cada token, y por cuáles preguntaron.

    Con `hold` puesto, las respuestas esperan a que se suelte: así se
    puede cerrar la ventana con la pregunta todavía en el aire.
    """

    def __init__(self) -> None:
        self.answers: Dict[str, TokenCheck] = {}
        self.asked: List[str] = []
        self.hold = threading.Event()
        self.hold.set()
        self._lock = threading.Lock()

    def check(self, token: str, api: object = None) -> TokenCheck:
        with self._lock:
            self.asked.append(token)
        self.hold.wait(10)
        return self.answers.get(token, TokenCheck(REJECTED))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class TokenCase(HeadlessCase):
    """Un token guardado de antes (ya caducado: GitHub lo rechaza) y uno
    nuevo que GitHub acepta, de la cuenta CUENTA."""

    def setUp(self) -> None:
        super().setUp()
        self.github = FakeGitHub()
        self.viejo = fake_token(1)
        self.nuevo = fake_token(2)
        self.github.answers[self.viejo] = TokenCheck(REJECTED)
        self.github.answers[self.nuevo] = TokenCheck(ACCEPTED, login=CUENTA)
        sin_red = AssertionError("estas pruebas no salen a la red")
        for parche in (mock.patch.object(ghtoken, "check", self.github.check),
                       mock.patch.object(github, "api", side_effect=sin_red)):
            parche.start()
            self.addCleanup(parche.stop)
        self.app.store_token(self.viejo, True)

    # ---- utilidades ------------------------------------------------
    def open(self, factory: Callable[[object], object] = BatchPublishDialog,
             settle: bool = True) -> object:
        dlg = factory(self.app)
        if settle:
            self.settle(dlg)
        return dlg

    def settle(self, dlg: object) -> None:
        """Hasta que el campo no tenga nada pendiente de comprobar."""
        tkstub.Scheduler.pump(lambda: not dlg.token.busy)

    def type_token(self, dlg: object, text: str,
                   evento: str = "<KeyRelease>") -> None:
        """Como escribirlo (o pegarlo) en el campo."""
        dlg.e_token.delete(0, "end")
        dlg.e_token.insert(0, text)
        dlg.e_token.event(evento)

    def note(self, dlg: object) -> str:
        return dlg.token.note.text

    def note_color(self, dlg: object) -> str:
        return dlg.token.note.cget("text_color")

    def saved_on_disk(self) -> str:
        data, _ = _load(self.cfg_path)
        return cfg.saved_token(data)

    def assert_saved(self, token: str) -> None:
        self.assertEqual(self.app.saved_token(), token)
        self.assertEqual(self.saved_on_disk(), token)


# ------------------------------------------------------------------ #
#  Lo que pidió el usuario                                            #
# ------------------------------------------------------------------ #
class ANewTokenIsKept(TokenCase):

    def test_in_every_window_a_new_token_is_saved_and_comes_back(self):
        for nombre, factory in WINDOWS.items():
            with self.subTest(ventana=nombre):
                self.app.store_token(self.viejo, True)
                dlg = self.open(factory)
                self.assertEqual(dlg.e_token.get(), self.viejo)
                self.type_token(dlg, self.nuevo)
                self.settle(dlg)
                self.assert_saved(self.nuevo)
                dlg.close()
                otra_vez = self.open(factory)
                self.assertEqual(otra_vez.e_token.get(), self.nuevo)
                otra_vez.close()

    def test_in_every_window_closing_right_after_pasting_still_keeps_it(self):
        """Sin dar tiempo a preguntar a GitHub: se guarda al cerrar."""
        for nombre, factory in WINDOWS.items():
            with self.subTest(ventana=nombre):
                self.app.store_token(self.viejo, True)
                dlg = self.open(factory, settle=False)
                self.type_token(dlg, self.nuevo, "<<Paste>>")
                dlg.close()
                self.assert_saved(self.nuevo)

    def test_the_case_reported_publishing_several_folders(self):
        """El token guardado había caducado: se avisa al abrir. Se pega
        uno nuevo, se cierra la ventana y, al volver a abrirla, aparece
        el nuevo y no el de antes."""
        dlg = self.open()
        self.assertEqual(dlg.e_token.get(), self.viejo)
        self.assertEqual(self.note(dlg), token_field.SAVED_ONE_REJECTED)
        self.assertEqual(self.note_color(dlg), RED)
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        self.assertEqual(self.note(dlg),
                         f"✔ Token guardado: es de la cuenta «{CUENTA}». La "
                         "próxima vez aparecerá aquí.")
        self.assertEqual(self.note_color(dlg), GREEN_T)
        dlg.close()
        otra_vez = self.open()
        self.assertEqual(otra_vez.e_token.get(), self.nuevo)
        self.assertEqual(self.note(otra_vez),
                         f"✔ Token guardado, de la cuenta «{CUENTA}».")
        # Y la publicación usará el nuevo: es el que lleva el campo.
        self.assertEqual(self.app.connection_token(), self.nuevo)

    def test_a_window_that_finishes_its_work_keeps_it_too(self):
        """Cuando la publicación arranca, «Publicar varias carpetas» se
        cierra sola (sin pasar por «Cerrar»): también ahí se guarda."""
        dlg = self.open(settle=False)
        self.type_token(dlg, self.nuevo)
        preparado = BatchPlan(owner=CUENTA, jobs=["un trabajo"])
        with mock.patch.object(type(self.app), "start_batch",
                               return_value=True) as arrancar:
            dlg._planned(preparado)
        arrancar.assert_called_once_with(preparado)
        self.assertFalse(dlg.winfo_exists())
        self.assert_saved(self.nuevo)

    def test_closing_the_whole_application_keeps_it_too(self):
        dlg = self.open(settle=False)
        self.app._dialogs["batch"] = dlg
        self.type_token(dlg, self.nuevo)
        self.app._on_close()
        self.assert_saved(self.nuevo)

    def test_with_the_option_to_use_it_off_a_typed_one_is_still_saved(self):
        """Con «Conectarme con mi token guardado» desmarcado el campo de
        «Publicar varias carpetas» empieza vacío; escribir uno lo guarda."""
        self.app.v_use_token.set(False)
        dlg = self.open()
        self.assertEqual(dlg.e_token.get(), "")
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        self.assert_saved(self.nuevo)


# ------------------------------------------------------------------ #
#  Lo que no se guarda                                                #
# ------------------------------------------------------------------ #
class WhatIsNotKept(TokenCase):

    def setUp(self) -> None:
        super().setUp()
        # Esta vez el guardado funciona; el nuevo es el que no.
        self.github.answers[self.viejo] = TokenCheck(ACCEPTED, login=CUENTA)
        self.malo = fake_token(3)

    def test_what_github_rejects_is_not_saved_and_the_old_one_stays(self):
        dlg = self.open()
        self.type_token(dlg, self.malo)
        self.settle(dlg)
        self.assertEqual(self.note(dlg),
                         "✖ GitHub no acepta este token (inválido, caducado "
                         "o revocado). No lo guardo; sigue el que tenías.")
        self.assertEqual(self.note_color(dlg), RED)
        dlg.close()
        self.assert_saved(self.viejo)
        self.assertEqual(self.open().e_token.get(), self.viejo)

    def test_without_one_saved_the_rejection_says_just_that(self):
        self.app.store_token("", False)
        dlg = self.open()
        self.type_token(dlg, self.malo)
        self.settle(dlg)
        self.assertEqual(self.note(dlg),
                         "✖ GitHub no acepta este token (inválido, caducado "
                         "o revocado). No lo guardo.")
        dlg.close()
        self.assert_saved("")

    def test_a_password_pasted_by_mistake_never_reaches_github(self):
        dlg = self.open()
        preguntados = list(self.github.asked)
        self.type_token(dlg, "MiClave-de-correo-2024!")
        self.settle(dlg)
        self.assertEqual(self.note(dlg), token_field.NOT_A_TOKEN)
        self.assertEqual(self.note_color(dlg), AMBER)
        dlg.close()
        self.assertEqual(self.github.asked, preguntados)
        self.assert_saved(self.viejo)

    def test_emptying_the_field_does_not_erase_the_saved_token(self):
        dlg = self.open()
        self.type_token(dlg, "")
        self.settle(dlg)
        self.assertEqual(self.note(dlg), "")
        dlg.close()
        self.assert_saved(self.viejo)

    def test_without_remember_ticked_creating_a_repository_keeps_nothing(self):
        dlg = self.open(CreateRepoDialog)
        dlg.v_remember.set(False)
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        self.assertIn("No se guardará: desmarcaste «Recordar el token en "
                      "este equipo».", self.note(dlg))
        self.assertIn(f"«{CUENTA}»", self.note(dlg))
        dlg.close()
        self.assert_saved(self.viejo)

    def test_creating_a_repository_remembers_by_default(self):
        """La casilla venía desmarcada si no había ningún token guardado:
        el primero que se escribía no se guardaba."""
        self.app.store_token("", False)
        dlg = self.open(CreateRepoDialog)
        self.assertTrue(dlg.v_remember.get())
        dlg.close()


# ------------------------------------------------------------------ #
#  Lo que se dice y cuándo se pregunta                                #
# ------------------------------------------------------------------ #
class WhatIsSaidAndAsked(TokenCase):

    def test_a_saved_token_that_works_shows_its_account(self):
        self.github.answers[self.viejo] = TokenCheck(ACCEPTED, login="ana")
        dlg = self.open()
        self.assertEqual(self.note(dlg), "✔ Token guardado, de la cuenta «ana».")

    def test_offline_at_opening_nothing_is_said(self):
        self.github.answers[self.viejo] = TokenCheck(UNKNOWN, reason="x")
        dlg = self.open()
        self.assertEqual(self.note(dlg), "")
        self.assertFalse(dlg.token._note_shown)

    def test_offline_a_new_token_is_saved_and_it_says_why_unchecked(self):
        sin_red = "No pude conectar con GitHub (URLError). Revisa tu conexión."
        self.github.answers[self.nuevo] = TokenCheck(UNKNOWN, reason=sin_red)
        dlg = self.open()
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        self.assertEqual(self.note(dlg),
                         "⚠ No pude comprobarlo con GitHub (No pude conectar "
                         "con GitHub (URLError). Revisa tu conexión), pero "
                         "tiene forma de token: lo guardo.")
        self.assertEqual(self.note_color(dlg), AMBER)
        self.assert_saved(self.nuevo)

    def test_while_asking_it_says_so(self):
        self.github.hold.clear()
        dlg = self.open(settle=False)
        self.type_token(dlg, self.nuevo)
        tkstub.Scheduler.pump(lambda: self.nuevo in self.github.asked)
        self.assertEqual(self.note(dlg), token_field.CHECKING)
        self.github.hold.set()
        self.settle(dlg)
        self.assertIn("Token guardado", self.note(dlg))

    def test_keys_that_do_not_change_it_do_not_ask_again(self):
        dlg = self.open()
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        dicho = self.note(dlg)
        veces = self.github.asked.count(self.nuevo)
        for evento in ("<KeyRelease>", "<FocusOut>"):       # Tab, una flecha
            dlg.e_token.event(evento)
            self.settle(dlg)
        self.assertEqual(self.github.asked.count(self.nuevo), veces)
        self.assertEqual(self.note(dlg), dicho)

    def test_going_back_to_a_token_already_answered_needs_no_question(self):
        malo = fake_token(3)
        dlg = self.open()
        self.type_token(dlg, malo)
        self.settle(dlg)
        self.type_token(dlg, self.nuevo)
        self.settle(dlg)
        self.type_token(dlg, malo)
        self.settle(dlg)
        self.assertEqual(self.github.asked.count(malo), 1)
        self.assertIn("No lo guardo", self.note(dlg))

    def test_an_answer_after_closing_changes_nothing(self):
        """Si GitHub contesta con la ventana ya cerrada, la respuesta se
        descarta sin errores; lo escrito se guardó al cerrar."""
        self.github.hold.clear()
        dlg = self.open(settle=False)
        self.type_token(dlg, self.nuevo)
        tkstub.Scheduler.pump(lambda: self.nuevo in self.github.asked)
        dlg.close()
        self.assert_saved(self.nuevo)
        self.github.hold.set()
        tkstub.Scheduler.pump(lambda: self.github.asked.count(self.nuevo) == 1
                              and dlg.token._results.qsize() == 1)
        tkstub.Scheduler.run_due()
        self.assert_saved(self.nuevo)

    def test_if_it_cannot_be_written_it_says_it_works_only_this_time(self):
        dlg = self.open()
        with mock.patch.object(cfg, "save_config",
                               side_effect=OSError(28, "disco lleno")):
            self.type_token(dlg, self.nuevo)
            self.settle(dlg)
        self.assertIn(f"«{CUENTA}»", self.note(dlg))
        self.assertIn("no pude guardarlo en este equipo", self.note(dlg))
        self.assertIn("sirve solo para esta vez", self.note(dlg))
        self.assertEqual(self.note_color(dlg), AMBER)
        self.assertEqual(self.saved_on_disk(), self.viejo)
        self.assertIn("No se pudo guardar la configuración", self.console())


# ------------------------------------------------------------------ #
#  Las piezas                                                         #
# ------------------------------------------------------------------ #
class ThePieces(TokenCase):

    def test_saving_says_whether_it_was_written(self):
        self.assertTrue(self.app.store_token(self.nuevo, True))
        with mock.patch.object(cfg, "save_config",
                               side_effect=OSError(13, "sin permiso")):
            self.assertFalse(self.app.store_token(self.viejo, True))
            self.assertFalse(self.app.save_config())
        self.assertTrue(self.app.save_config())

    def test_an_edit_arriving_after_closing_schedules_nothing(self):
        """Al cerrar, el campo pierde el foco con la ventana ya quitada:
        ese «salir del campo» no puede programar una comprobación."""
        dlg = self.open()
        dlg.close()
        pendientes = len(tkstub.Scheduler.pending)
        dlg.e_token.event("<FocusOut>")
        self.assertFalse(dlg.token.busy)
        self.assertEqual(len(tkstub.Scheduler.pending), pendientes)

    def test_leaving_runs_each_hook_once_even_if_one_fails(self):
        dlg = self.open(CloneDialog)
        hechos: List[str] = []

        def falla() -> None:
            raise RuntimeError("roto")
        dlg.on_leave(falla)
        dlg.on_leave(lambda: hechos.append("segundo"))
        dlg.run_leave_hooks()
        dlg.dismiss()
        dlg.close()
        self.assertEqual(hechos, ["segundo"])
        self.assertFalse(dlg.winfo_exists())

    def test_a_window_that_answers_also_runs_them_once(self):
        """Las ventanas de pregunta (vista previa, revisión) se van al
        contestar, no solo con la X: también ahí se hace lo apuntado, una
        sola vez, y después de entregar la respuesta."""
        orden: List[str] = []

        class Pregunta(DecisionDialog):
            TITLE = "Pregunta"

        dlg = Pregunta(self.app, on_done=lambda r: orden.append(f"dice {r}"))
        dlg.on_leave(lambda: orden.append("al irse"))
        dlg.finish("sí")
        dlg.close()
        dlg.finish("no")
        self.assertEqual(orden, ["dice sí", "al irse"])
        self.assertFalse(dlg.winfo_exists())


if __name__ == "__main__":
    unittest.main()
