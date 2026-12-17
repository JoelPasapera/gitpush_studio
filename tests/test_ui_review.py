# -*- coding: utf-8 -*-
"""La ventana «Revisión antes de publicar» sin pantalla: «Marcar todos» y
«Desmarcar todos» en cada grupo de hallazgos, la cuenta de marcados del
título y lo que la ventana responde después.

Lo que se protege: los botones de un grupo solo tocan las casillas de ese
grupo (decidir sobre los secretos no cambia los archivos grandes), lo que
la ventana devuelve es exactamente lo que queda marcado, y por defecto
siguen sin marcar solo los hallazgos dudosos.
"""

from typing import Dict, List

import tests.tkstub as tkstub

tkstub.install()

from tests.test_ui_headless import HeadlessCase                  # noqa: E402

from gitpush_studio.ui.dialogs import ReviewDialog               # noqa: E402
from gitpush_studio.ui.dialogs import review as review_mod       # noqa: E402
from gitpush_studio.ui.theme import FAINT                        # noqa: E402

GRANDES = ["video/enorme.mp4", "datos/grande.csv"]
SECRETOS = [".env", "config/claves.py", "tests/test_x.py"]


def hallazgo(ruta: str, tipo: str = "secret", confianza: str = "alta",
             motivo: str = "motivo de prueba") -> Dict[str, object]:
    """Un hallazgo con la forma que le da `core.scan`."""
    return {"path": ruta, "size": 10, "kind": tipo, "reason": motivo,
            "confidence": confianza, "line": 0}


def hallazgos_de_prueba() -> List[Dict[str, object]]:
    """Dos archivos grandes y tres secretos, uno de ellos dudoso."""
    return [
        hallazgo(GRANDES[0], tipo="huge", motivo="más de 100 MB"),
        hallazgo(GRANDES[1], tipo="big", motivo="más de 50 MB"),
        hallazgo(SECRETOS[0]),
        hallazgo(SECRETOS[1], confianza="media"),
        hallazgo(SECRETOS[2], confianza="baja"),
    ]


class ReviewBulkSelectionCase(HeadlessCase):

    def setUp(self):
        super().setUp()
        self.respuestas: List[object] = []

    # ---- utilidades ------------------------------------------------
    def open(self, mode: str = "publish", hallazgos=None) -> ReviewDialog:
        return ReviewDialog(self.app, hallazgos or hallazgos_de_prueba(),
                            mode=mode, on_done=self.respuestas.append)

    def click(self, boton) -> None:
        """Pulsa un botón: ejecuta la orden con la que se creó."""
        self.assertEqual(boton.cget("state"), "normal",
                         "el botón está apagado")
        boton.cget("command")()

    def title(self, grupo) -> str:
        return grupo.lbl_title.cget("text")

    def checkbox_of(self, dlg: ReviewDialog, ruta: str):
        """La casilla (el widget) del hallazgo `ruta`."""
        var = next(v for x, v in dlg._vars if x["path"] == ruta)
        pila = [dlg]
        while pila:
            widget = pila.pop()
            if type(widget).__name__ == "CTkCheckBox" and \
                    widget.cget("variable") is var:
                return widget
            pila.extend(getattr(widget, "_children", []))
        self.fail(f"no hay casilla para {ruta}")

    # ---- pruebas ---------------------------------------------------
    def test_by_default_only_the_dubious_finding_is_unmarked(self):
        dlg = self.open()
        self.assertEqual(dlg.selected(), GRANDES + SECRETOS[:2])
        secretos = dlg.groups["secret"]
        self.assertTrue(self.title(secretos).startswith("POSIBLES SECRETOS"))
        self.assertIn("marcados: 2 de 3", self.title(secretos))
        self.assertIn("marcados: 2 de 2", self.title(dlg.groups["big"]))
        # Con uno sin marcar, los dos botones sirven.
        self.assertEqual(secretos.btn_mark.cget("state"), "normal")
        self.assertEqual(secretos.btn_unmark.cget("state"), "normal")
        # Y en el de grandes, todo marcado: «Marcar todos» no haría nada.
        self.assertEqual(dlg.groups["big"].btn_mark.cget("state"),
                         "disabled")
        # Apagado se tiene que notar: texto tenue, no el gris de siempre.
        for boton in (secretos.btn_mark, secretos.btn_unmark):
            self.assertEqual(boton.cget("text_color_disabled"), FAINT)
        dlg.destroy()

    def test_mark_all_marks_every_secret_and_nothing_else(self):
        dlg = self.open()
        grandes = dlg.groups["big"]
        secretos = dlg.groups["secret"]
        self.click(grandes.btn_unmark)
        self.click(secretos.btn_mark)
        self.assertEqual(dlg.selected(), SECRETOS)
        self.assertIn("marcados: 3 de 3", self.title(secretos))
        self.assertIn("marcados: 0 de 2", self.title(grandes))
        self.assertEqual(secretos.btn_mark.cget("state"), "disabled")
        self.assertEqual(secretos.btn_unmark.cget("state"), "normal")
        dlg._finish("ignore")
        self.assertEqual(self.respuestas, [("ignore", SECRETOS)])

    def test_unmark_all_leaves_the_big_files_as_they_were(self):
        dlg = self.open()
        secretos = dlg.groups["secret"]
        self.click(secretos.btn_unmark)
        self.assertEqual(dlg.selected(), GRANDES)
        self.assertIn("marcados: 0 de 3", self.title(secretos))
        self.assertEqual(secretos.btn_unmark.cget("state"), "disabled")
        self.assertEqual(secretos.btn_mark.cget("state"), "normal")
        dlg._finish("ignore")
        self.assertEqual(self.respuestas, [("ignore", GRANDES)])

    def test_mark_all_then_unmark_all_goes_back_to_nothing_marked(self):
        dlg = self.open()
        secretos = dlg.groups["secret"]
        self.click(secretos.btn_mark)
        self.click(secretos.btn_unmark)
        self.assertEqual(dlg.selected(), GRANDES)
        dlg._finish("continue")
        self.assertEqual(self.respuestas, [("continue", GRANDES)])

    def test_one_checkbox_by_hand_updates_the_count_and_the_buttons(self):
        dlg = self.open()
        secretos = dlg.groups["secret"]
        self.click(secretos.btn_mark)
        # Desmarcar una a mano vuelve a encender «Marcar todos».
        casilla = self.checkbox_of(dlg, SECRETOS[0])
        casilla.cget("variable").set(False)
        casilla.cget("command")()
        self.assertIn("marcados: 2 de 3", self.title(secretos))
        self.assertEqual(secretos.btn_mark.cget("state"), "normal")
        self.assertEqual(dlg.selected(), GRANDES + SECRETOS[1:])
        dlg.destroy()

    def test_a_group_with_a_single_finding_has_no_bulk_buttons(self):
        dlg = self.open(hallazgos=[hallazgo(GRANDES[0], tipo="huge"),
                                   hallazgo(SECRETOS[0]),
                                   hallazgo(SECRETOS[1])])
        grandes = dlg.groups["big"]
        self.assertIsNone(grandes.btn_mark)
        self.assertIsNone(grandes.btn_unmark)
        self.assertIn("marcados: 1 de 1", self.title(grandes))
        self.assertIsNotNone(dlg.groups["secret"].btn_mark)
        self.assertEqual(review_mod.BULK_MIN_ITEMS, 2)
        dlg.destroy()

    def test_manual_review_has_the_same_buttons(self):
        """En «🛡 Analizar» (sin publicar) también están, y lo que se
        añade al cuadro de ignorar es lo que queda marcado."""
        dlg = self.open(mode="manual")
        self.click(dlg.groups["secret"].btn_mark)
        dlg._finish("ignore")
        self.assertEqual(self.respuestas, [("ignore", GRANDES + SECRETOS)])

    def test_the_notice_counts_the_dubious_ones_in_singular_or_plural(self):
        """«Una parece un ejemplo…» con uno solo; «2 de ellas parecen
        ejemplos…» con varios; y nada si no hay ninguno."""
        uno = self.open()
        self.assertIn("Una parece un ejemplo y viene sin marcar",
                      uno.lbl_notice.cget("text"))
        self.assertNotIn("de ellas", uno.lbl_notice.cget("text"))
        uno.destroy()
        dos = self.open(hallazgos=hallazgos_de_prueba()
                        + [hallazgo("tests/test_y.py", confianza="baja")])
        self.assertIn("2 de ellas parecen ejemplos y vienen sin marcar",
                      dos.lbl_notice.cget("text"))
        dos.destroy()
        ninguno = self.open(hallazgos=hallazgos_de_prueba()[:4])
        self.assertNotIn("ejemplo", ninguno.lbl_notice.cget("text"))
        ninguno.destroy()

    def test_the_notice_only_names_buttons_the_window_has(self):
        """Al publicar, «Continuar igualmente» existe y el aviso lo
        nombra; al solo analizar no existe, y el aviso dice que se deje
        sin marcar."""
        publicando = self.open()
        self.assertIn("pulsa «Continuar igualmente»",
                      publicando.lbl_notice.cget("text"))
        publicando.destroy()
        analizando = self.open(mode="manual")
        texto = analizando.lbl_notice.cget("text")
        self.assertIn("déjala sin marcar", texto)
        self.assertNotIn("Continuar igualmente", texto)
        analizando.destroy()
        varios = self.open(mode="manual", hallazgos=hallazgos_de_prueba()
                           + [hallazgo("tests/test_y.py", confianza="baja")])
        self.assertIn("déjalas sin marcar", varios.lbl_notice.cget("text"))
        varios.destroy()

    def test_closing_the_window_cancels_with_what_is_marked(self):
        dlg = self.open()
        self.click(dlg.groups["secret"].btn_unmark)
        self.assertEqual(dlg.close_result(), ("cancel", GRANDES))
        dlg.destroy()
