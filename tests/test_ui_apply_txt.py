# -*- coding: utf-8 -*-
"""La ventana «📥 Aplicar TXT» sin pantalla: pegar, revisar, ver las
diferencias y aplicar (o no) con la confirmación."""

from pathlib import Path
from unittest import mock

import tests.tkstub as tkstub

tkstub.install()

from tests.test_ui_filelist import click                         # noqa: E402
from tests.test_ui_headless import HeadlessCase                  # noqa: E402

from gitpush_studio.core import apply_txt as apply_module        # noqa: E402
from gitpush_studio.ui.diffview import DiffDialog                 # noqa: E402

CAMBIO = "MODULO: app.js\n```js\nconsole.log(2)\n```\n"


class ApplyTxtDialogTests(HeadlessCase):

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(apply_module, "BACKUP_ROOT",
                                  Path(self.tmp) / "respaldos")
        patch.start()
        self.addCleanup(patch.stop)
        self.fill_form()

    def open_dialog(self):
        self.app.open_apply_txt()
        return self.app._dialogs["apply_txt"]

    def console(self):
        return self.app.log_box.all_text()

    def review(self, dlg, text=CAMBIO):
        tkstub.Clipboard.text = text
        dlg._paste()
        dlg._review()
        tkstub.Scheduler.pump(lambda: not dlg.running)

    def test_paste_review_and_apply(self):
        dlg = self.open_dialog()
        self.assertEqual(dlg.e_proj.get(), str(self.proj))
        self.review(dlg)
        self.assertIn("Nada se ha escrito", dlg.lbl_status.text)
        self.assertEqual(dlg.selected_paths(), ["app.js"])
        self.assertEqual(dlg.btn_apply.cget("state"), "normal")
        self.assertIn("Aplicar 1 archivo", dlg.btn_apply.cget("text"))
        self.assertEqual((self.proj / "app.js").read_text(encoding="utf-8"), "console.log(1)\n")
        tkstub.Messagebox.ANSWER = True
        dlg._apply()
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual((self.proj / "app.js").read_text(encoding="utf-8"), "console.log(2)\n")
        self.assertIn("Aplicado", dlg.lbl_status.text)
        self.assertIn("TXT aplicado", self.console())
        backups = list((Path(self.tmp) / "respaldos").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "app.js").read_text(encoding="utf-8"),
                         "console.log(1)\n")
        # Lo revisado ya no vale: para aplicar más hay que revisar otra vez.
        self.assertEqual(dlg.btn_apply.cget("state"), "disabled")
        dlg.destroy()

    def test_saying_no_writes_nothing(self):
        dlg = self.open_dialog()
        self.review(dlg)
        tkstub.Messagebox.ANSWER = False
        dlg._apply()
        self.assertFalse(dlg.running)
        self.assertEqual((self.proj / "app.js").read_text(encoding="utf-8"), "console.log(1)\n")
        self.assertFalse((Path(self.tmp) / "respaldos").exists())
        dlg.destroy()

    def test_rejected_and_suspicious_files_are_not_checked(self):
        cuerpo = "\n".join(f"paso{i}();" for i in range(12))
        (self.proj / "main.js").write_text(cuerpo + "\n", encoding="utf-8")
        texto = (CAMBIO
                 + "MODULO: ../fuera.txt\n```\nx\n```\n"
                 + "MODULO: main.js\n```\n// ... resto del código igual ...\n"
                   "fin();\n```\n")
        dlg = self.open_dialog()
        self.review(dlg, texto)
        self.assertEqual(sorted(dlg.checks), ["app.js", "main.js"])
        self.assertEqual(dlg.selected_paths(), ["app.js"])
        # Las notas son etiquetas; los motivos de cada archivo, filas de la
        # lista (se lea lo que se ve ahora o haga falta desplazar).
        textos = " ".join([w.cget("text") or "" for w in self.widgets(dlg)]
                          + dlg.file_list.texts())
        self.assertIn("se saldría del proyecto", textos)
        self.assertIn("parece un resumen", textos)
        dlg.destroy()

    def widgets(self, root):
        seen, stack = [], [root]
        while stack:
            widget = stack.pop()
            seen.append(widget)
            stack.extend(getattr(widget, "_children", []))
        return seen

    def test_see_changes_opens_the_diff(self):
        dlg = self.open_dialog()
        self.review(dlg)
        change = dlg.plan.changes[0]
        dlg._show(change)
        diffs = [w for w in self.widgets(self.app)
                 if isinstance(w, DiffDialog)]
        self.assertEqual(len(diffs), 1)
        view = diffs[0]
        tkstub.Scheduler.pump(lambda: not view.running)
        text = view.view.all_text()
        self.assertIn("-console.log(1)", text)
        self.assertIn("+console.log(2)", text)
        self.assertIn("+1 −1", view.lbl_summary.cget("text"))
        view.destroy()
        dlg.destroy()

    def test_a_txt_file_can_be_used_instead_of_pasting(self):
        archivo = Path(self.tmp) / "respuesta.txt"
        archivo.write_text(CAMBIO, encoding="utf-8")
        tkstub.Filedialog.OPEN_FILE = str(archivo)
        dlg = self.open_dialog()
        dlg._open_file()
        self.assertIn("respuesta.txt", dlg.lbl_source.cget("text"))
        dlg._review()
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual(dlg.selected_paths(), ["app.js"])
        tkstub.Filedialog.OPEN_FILE = ""
        dlg.destroy()

    def test_a_huge_paste_is_used_whole_but_not_shown(self):
        relleno = "MODULO: grande.txt\n```\n" + ("x" * 100 + "\n") * 30000 \
            + "```\n"
        dlg = self.open_dialog()
        tkstub.Clipboard.text = relleno + CAMBIO
        dlg._paste()
        self.assertEqual(dlg.txt.get("1.0", "end"), "")
        self.assertIn("se usa entero", dlg.lbl_source.cget("text"))
        dlg._review()
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual(sorted(dlg.checks), ["app.js", "grande.txt"])
        dlg.destroy()

    def show_list(self, dlg) -> None:
        """Lo que hace Tk al poner la ventana en pantalla: le dice a la
        lista su ancho (hasta entonces no dibuja nada)."""
        dlg.file_list.canvas.event("<Configure>", width=760)

    def test_clicking_the_box_unchecks_it_and_the_button_says_so(self):
        dlg = self.open_dialog()
        self.review(dlg, CAMBIO + "MODULO: otro.js\n```\nx\n```\n")
        self.show_list(dlg)
        self.assertIn("Aplicar 2 archivos", dlg.btn_apply.cget("text"))
        click(dlg.file_list, "otro.js", "box")
        self.assertEqual(dlg.selected_paths(), ["app.js"])
        self.assertIn("Aplicar 1 archivo", dlg.btn_apply.cget("text"))
        click(dlg.file_list, "app.js", "box")
        self.assertEqual(dlg.btn_apply.cget("state"), "disabled")
        dlg.destroy()

    def test_see_changes_from_the_button_of_the_row(self):
        dlg = self.open_dialog()
        self.review(dlg)
        self.show_list(dlg)
        click(dlg.file_list, "app.js", "action")
        diffs = [w for w in self.widgets(self.app)
                 if isinstance(w, DiffDialog)]
        self.assertEqual(len(diffs), 1)
        tkstub.Scheduler.pump(lambda: not diffs[0].running)
        self.assertIn("+console.log(2)", diffs[0].view.all_text())
        diffs[0].destroy()
        dlg.destroy()

    def test_each_row_says_what_it_is(self):
        dlg = self.open_dialog()
        self.review(dlg, CAMBIO + "MODULO: ../fuera.txt\n```\nx\n```\n")
        filas = {fila.key: fila for fila in dlg.file_list.rows()}
        self.assertEqual(filas["app.js"].badge.text, "modifica")
        self.assertEqual(filas["app.js"].text, "app.js   +1 −1")
        self.assertEqual(filas["app.js"].check_label, "aplicar")
        self.assertEqual(filas["app.js"].action_label, "Ver cambios")
        rechazada = next(f for clave, f in filas.items() if clave != "app.js")
        self.assertEqual(rechazada.badge.text, "no se aplica")
        self.assertEqual(rechazada.check_label, "")
        self.assertIn("se saldría del proyecto", rechazada.note)
        dlg.destroy()

    def test_hundreds_of_files_are_all_listed_and_can_be_marked(self):
        """Antes, de 300 en adelante «no se aplican desde aquí»."""
        texto = "".join(f"MODULO: src/f{n:03d}.js\n```\nx = {n}\n```\n"
                        for n in range(350))
        dlg = self.open_dialog()
        self.review(dlg, texto)
        self.show_list(dlg)
        self.assertEqual(len(dlg.checks), 350)
        self.assertEqual(len(dlg.selected_paths()), 350)
        self.assertLess(len(dlg.file_list.drawn()), 40)
        dlg.checks["src/f349.js"].set(False)
        dlg._sync_apply_button()
        self.assertIn("Aplicar 349 archivos", dlg.btn_apply.cget("text"))
        dlg.destroy()

    def test_the_list_takes_what_is_left_of_the_results(self):
        dlg = self.open_dialog()
        dlg.results.winfo_height = lambda: 400
        dlg.notes_box.winfo_height = lambda: 30
        dlg._fit_list_height()
        self.assertEqual(dlg.file_list._max_height, 400 - 30 - 4)
        dlg.destroy()

    def test_each_review_fits_the_list_to_the_results(self):
        dlg = self.open_dialog()
        dlg.results.winfo_height = lambda: 400
        dlg.notes_box.winfo_height = lambda: 30
        self.review(dlg)
        tkstub.Scheduler.run_due()
        self.assertEqual(dlg.file_list._max_height, 400 - 30 - 4)
        dlg.destroy()

    def test_notes_are_shown_and_cleared_on_the_next_review(self):
        dlg = self.open_dialog()
        self.review(dlg, CAMBIO + "Espero que te sirva.\n")
        notas = [w.cget("text") for w in dlg.notes_box.winfo_children()]
        self.assertEqual(len(notas), 1)
        self.assertIn("Ignoré texto", notas[0])
        self.review(dlg)
        self.assertEqual(dlg.notes_box.winfo_children(), [])
        dlg.destroy()

    def test_empty_notes_take_no_room(self):
        """Un marco vacío de customtkinter pide 200 píxeles de alto: sin
        notas, se quedaba con el sitio de la lista (que salía en blanco)."""
        dlg = self.open_dialog()
        self.assertEqual(dlg.notes_box.cget("height"), 1)
        dlg.destroy()

    def test_a_window_that_cannot_be_measured_is_left_as_it_is(self):
        dlg = self.open_dialog()
        antes = dlg.file_list._max_height

        def destruida() -> int:
            raise tkstub.sys.modules["tkinter"].TclError("destruida")
        dlg.results.winfo_height = destruida
        dlg._fit_list_height()
        self.assertEqual(dlg.file_list._max_height, antes)
        dlg.destroy()

    def test_applying_clears_the_list(self):
        dlg = self.open_dialog()
        self.review(dlg)
        tkstub.Messagebox.ANSWER = True
        dlg._apply()
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual(dlg.file_list.rows(), [])
        self.assertEqual(dlg.checks, {})
        dlg.destroy()

    def test_nothing_pasted_says_so(self):
        dlg = self.open_dialog()
        dlg._review()
        self.assertFalse(dlg.running)
        self.assertIn("Pega primero", dlg.lbl_status.text)
        dlg.destroy()
