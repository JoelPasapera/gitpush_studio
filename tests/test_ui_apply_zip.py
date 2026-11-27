# -*- coding: utf-8 -*-
"""La ventana «📦 Aplicar zip» sin pantalla: soltar el zip en la ventana
principal, la carpeta que propone, la revisión, aplicar (o no) con la
confirmación, recordar la carpeta y «🚀 Publicar ahora»."""

from pathlib import Path
from typing import List
from unittest import mock

import tests.tkstub as tkstub

tkstub.install()

from tests.test_ui_headless import HeadlessCase, _load          # noqa: E402
from tests.test_zipsource import build_zip, item                # noqa: E402

from gitpush_studio.core import apply_zip as apply_module       # noqa: E402
from gitpush_studio.ui.dialogs import apply_zip as dialog_mod   # noqa: E402
from gitpush_studio.ui.diffview import DiffDialog               # noqa: E402

README = (b"# Proj 2.0\n\n## Qu\xc3\xa9 cambia en 2.0\n\n"
          b"Todo es mejor. Mucho mejor.\n")


def ancestors(widget):
    while widget is not None:
        yield widget
        widget = getattr(widget, "master", None)


class ApplyZipWindowCase(HeadlessCase):

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(apply_module, "BACKUP_ROOT",
                                  Path(self.tmp) / "respaldos")
        patch.start()
        self.addCleanup(patch.stop)
        self.fill_form()
        (self.proj / "viejo.js").write_text("x\n", encoding="utf-8")
        self.zip_path = build_zip(Path(self.tmp) / "proj_2.0.zip", [
            item("proj/index.html", b"<h1>hola</h1>\n"),
            item("proj/app.js", b"console.log(2)\n"),
            item("proj/nuevo.css", b"body {}\n"),
            item("proj/README.md", README)])

    # ---- utilidades ------------------------------------------------
    def drop(self, zip_path=None):
        self.app.on_paths_dropped([str(zip_path or self.zip_path)])
        dlg = self.app._dialogs["apply_zip"]
        tkstub.Scheduler.pump(lambda: not dlg.running)
        return dlg

    def widgets(self, root) -> List[object]:
        vistos, pila = [], [root]
        while pila:
            widget = pila.pop()
            vistos.append(widget)
            pila.extend(getattr(widget, "_children", []))
        return vistos

    def shown_text(self, dlg) -> str:
        return " ".join(str(w.cget("text") or "")
                        for w in self.widgets(dlg.results))

    def wait(self, dlg) -> None:
        tkstub.Scheduler.pump(lambda: not dlg.running)

    def apply(self, dlg, answer: bool = True) -> None:
        tkstub.Messagebox.ANSWER = answer
        dlg._apply()
        self.wait(dlg)

    def text(self, rel: str) -> str:
        return (self.proj / rel).read_text(encoding="utf-8")


class DroppingAZip(ApplyZipWindowCase):

    def test_dropping_a_zip_opens_the_window_and_reviews_it(self):
        dlg = self.drop()
        self.assertEqual(dlg.e_zip.get(), str(self.zip_path))
        self.assertEqual(dlg.e_folder.get(), str(self.proj))
        self.assertIn("la del formulario", dlg.lbl_folder.cget("text"))
        self.assertIn("50 %", dlg.lbl_folder.cget("text"))
        self.assertIsNotNone(dlg.plan)
        self.assertEqual(sorted(dlg.selected_paths()),
                         ["README.md", "app.js", "nuevo.css"])
        self.assertEqual(sorted(dlg.delete_checks), ["viejo.js"])
        self.assertEqual(dlg.marked_for_deletion(), [])
        estado = dlg.lbl_status.cget("text")
        self.assertIn("Nada se ha escrito", estado)
        self.assertIn("«Versión 2.0: Todo es mejor.»", estado)
        self.assertIn("Aplicar 3", dlg.btn_apply.cget("text"))
        self.assertEqual(dlg.btn_publish.cget("state"), "disabled")
        textos = self.shown_text(dlg)
        self.assertIn("Ya no vienen en el zip", textos)
        self.assertIn("viejo.js", textos)
        dlg.destroy()

    def test_the_summary_counts_each_status_in_singular_or_plural(self):
        """Con lo que trae el zip de la prueba: «1 cambia» (app.js),
        «2 nuevos» (nuevo.css y README.md), «1 no viene» (viejo.js) e
        «1 igual» (index.html). Nunca «1 nuevos» ni «1 iguales»."""
        dlg = self.drop()
        estado = dlg.lbl_status.cget("text")
        self.assertIn("Revisado: 1 cambia · 2 nuevos · 1 no viene · "
                      "1 igual. Nada se ha escrito todavía.", estado)
        dlg.destroy()

    def test_every_status_has_its_singular_and_its_plural(self):
        """Todos los estados, primero con unas cuentas y luego con las
        contrarias (1 frente a varios), en el orden del resumen."""
        dlg = self.drop()
        dlg.message = ""

        class PlanDePrueba:
            """Lo único que el resumen le pide a un plan: sus cuentas."""

            def __init__(self, cuentas):
                self.cuentas = cuentas

            def counts(self):
                return dict(self.cuentas)

        estados = (apply_module.STATUS_CHANGED, apply_module.STATUS_NEW,
                   apply_module.STATUS_MISSING, apply_module.STATUS_IGNORED,
                   apply_module.STATUS_REJECTED, apply_module.STATUS_SAME)
        varios_primero = dict(zip(estados, (2, 1, 3, 1, 2, 1)))
        self.assertEqual(
            dlg._summary(PlanDePrueba(varios_primero)),
            "Revisado: 2 cambian · 1 nuevo · 3 no vienen · 1 no se toca · "
            "2 no se aplican · 1 igual. Nada se ha escrito todavía.")
        uno_primero = dict(zip(estados, (1, 2, 1, 2, 1, 5)))
        self.assertEqual(
            dlg._summary(PlanDePrueba(uno_primero)),
            "Revisado: 1 cambia · 2 nuevos · 1 no viene · 2 no se tocan · "
            "1 no se aplica · 5 iguales. Nada se ha escrito todavía.")
        ninguno = dict(zip(estados, (0, 0, 0, 0, 0, 0)))
        self.assertEqual(dlg._summary(PlanDePrueba(ninguno)),
                         "Revisado: nada que hacer. Nada se ha escrito "
                         "todavía.")
        dlg.destroy()

    def test_dropping_a_zip_again_reuses_the_open_window(self):
        primera = self.drop()
        segunda = self.drop()
        self.assertIs(primera, segunda)
        primera.destroy()

    def test_the_folder_used_last_time_is_proposed_first(self):
        otra = Path(self.tmp) / "otra" / "proj"
        otra.mkdir(parents=True)
        (otra / "index.html").write_text("<h1>hola</h1>\n", encoding="utf-8")
        (otra / "app.js").write_text("console.log(1)\n", encoding="utf-8")
        self.app.config_data[dialog_mod.REMEMBERED_KEY] = {"proj": str(otra)}
        dlg = self.drop()
        self.assertEqual(dlg.e_folder.get(), str(otra))
        self.assertIn("la última vez", dlg.lbl_folder.cget("text"))
        dlg.destroy()

    def test_a_profile_folder_is_proposed_when_the_form_has_another(self):
        self.app.profiles["web"] = {"folder": str(self.proj),
                                    "ignore": "nuevo.css\n"}
        self.app.e_folder.delete(0, "end")
        dlg = self.drop()
        self.assertEqual(dlg.e_folder.get(), str(self.proj))
        self.assertIn("perfil «web»", dlg.lbl_folder.cget("text"))
        # Y se usa el cuadro de ignorar de ese perfil.
        self.assertEqual(dlg.plan.find("nuevo.css").status, "ignorado")
        dlg.destroy()

    def test_without_a_match_it_asks_for_the_folder(self):
        self.app.e_folder.delete(0, "end")
        dlg = self.drop()
        self.assertIsNone(dlg.plan)
        self.assertEqual(dlg.e_folder.get(), "")
        self.assertIn("Elige la carpeta", dlg.lbl_status.cget("text"))
        self.assertIn("Examinar", dlg.lbl_folder.cget("text"))
        tkstub.Filedialog.FOLDER = str(self.proj)
        try:
            dlg._choose_folder()
            self.wait(dlg)
        finally:
            tkstub.Filedialog.FOLDER = ""
        self.assertIsNotNone(dlg.plan)
        self.assertIn("a mano", dlg.lbl_folder.cget("text"))
        dlg.destroy()

    def test_a_file_that_is_not_a_zip_says_so(self):
        falso = Path(self.tmp) / "falso.zip"
        falso.write_bytes(b"no soy un zip")
        dlg = self.drop(falso)
        self.assertIn("no es un zip", dlg.lbl_status.cget("text"))
        self.assertFalse(dlg.running)
        self.assertEqual(dlg.btn_review.cget("state"), "normal")
        dlg.destroy()

    def test_review_needs_a_zip_and_an_existing_folder(self):
        self.app.open_apply_zip()
        dlg = self.app._dialogs["apply_zip"]
        dlg._review()
        self.assertIn("Elige primero el zip", dlg.lbl_status.cget("text"))
        dlg.e_zip.insert(0, str(self.zip_path))
        dlg.e_folder.insert(0, str(Path(self.tmp) / "no-existe"))
        dlg._review()
        self.assertIn("carpeta de proyecto que exista",
                      dlg.lbl_status.cget("text"))
        self.assertFalse(dlg.running)
        dlg.destroy()

    def test_choosing_the_zip_by_hand(self):
        self.app.open_apply_zip()
        dlg = self.app._dialogs["apply_zip"]
        tkstub.Filedialog.OPEN_FILE = str(self.zip_path)
        try:
            dlg._choose_zip()
            self.wait(dlg)
        finally:
            tkstub.Filedialog.OPEN_FILE = ""
        self.assertIsNotNone(dlg.plan)
        dlg.destroy()

    def test_a_zip_dropped_while_busy_waits(self):
        dlg = self.drop()
        dlg.running = True
        otro = build_zip(Path(self.tmp) / "otro.zip", [item("x/a.txt")])
        dlg.use_zip(str(otro))
        self.assertEqual(dlg.e_zip.get(), str(self.zip_path))
        self.assertIn("Espera", dlg.lbl_status.cget("text"))
        dlg.running = False
        dlg.destroy()

    def test_see_changes_opens_the_diff(self):
        dlg = self.drop()
        dlg._show(dlg.plan.find("app.js"))
        vistas = [w for w in self.widgets(self.app)
                  if isinstance(w, DiffDialog)]
        self.assertEqual(len(vistas), 1)
        vista = vistas[0]
        tkstub.Scheduler.pump(lambda: not vista.running)
        texto = vista.view.all_text()
        self.assertIn("-console.log(1)", texto)
        self.assertIn("+console.log(2)", texto)
        vista.destroy()
        dlg.destroy()


class ApplyingFromTheWindow(ApplyZipWindowCase):

    def test_apply_writes_remembers_and_offers_to_publish(self):
        dlg = self.drop()
        self.apply(dlg)
        self.assertEqual(self.text("app.js"), "console.log(2)\n")
        self.assertEqual(self.text("nuevo.css"), "body {}\n")
        self.assertTrue((self.proj / "viejo.js").exists())
        estado = dlg.lbl_status.cget("text")
        self.assertIn("Aplicado", estado)
        self.assertIn("1 modificados, 2 nuevos, 0 borrados", estado)
        self.assertIn("respaldos", estado)
        self.assertIn("Publicar ahora", estado)
        self.assertEqual(dlg.btn_publish.cget("state"), "normal")
        self.assertEqual(dlg.btn_apply.cget("state"), "disabled")
        self.assertIsNone(dlg.plan)
        self.assertIn("aplicado en", self.console())
        guardado, _ = _load(self.cfg_path)
        self.assertEqual(guardado[dialog_mod.REMEMBERED_KEY],
                         {"proj": str(self.proj)})
        dlg.destroy()

    def test_marked_files_are_deleted_and_the_question_says_so(self):
        dlg = self.drop()
        dlg.delete_checks["viejo.js"].set(True)
        dlg._sync_buttons()
        self.assertIn("y borrar 1", dlg.btn_apply.cget("text"))
        self.apply(dlg)
        pregunta = tkstub.Messagebox.calls[-1][1][1]
        self.assertIn("BORRARÁN 1", pregunta)
        self.assertEqual(tkstub.Messagebox.last_options.get("default"),
                         "no")
        self.assertFalse((self.proj / "viejo.js").exists())
        self.assertIn("1 borrados", dlg.lbl_status.cget("text"))
        dlg.destroy()

    def test_saying_no_writes_nothing(self):
        dlg = self.drop()
        self.apply(dlg, answer=False)
        self.assertEqual(self.text("app.js"), "console.log(1)\n")
        self.assertFalse((self.proj / "nuevo.css").exists())
        self.assertFalse((Path(self.tmp) / "respaldos").exists())
        self.assertIsNotNone(dlg.plan)
        dlg.destroy()

    def test_unchecking_everything_leaves_nothing_to_apply(self):
        dlg = self.drop()
        for var in dlg.apply_checks.values():
            var.set(False)
        dlg._sync_buttons()
        self.assertEqual(dlg.btn_apply.cget("state"), "disabled")
        llamadas = len(tkstub.Messagebox.calls)
        dlg._apply()
        self.assertEqual(len(tkstub.Messagebox.calls), llamadas)
        dlg.destroy()

    def test_a_folder_with_nothing_in_common_is_warned_twice(self):
        ajena = Path(self.tmp) / "ajena"
        ajena.mkdir()
        (ajena / "otra.txt").write_text("x\n", encoding="utf-8")
        dlg = self.drop()
        dlg.e_folder.delete(0, "end")
        dlg.e_folder.insert(0, str(ajena))
        dlg._review()
        self.wait(dlg)
        self.assertIn("¿seguro", self.shown_text(dlg))
        self.apply(dlg, answer=False)
        self.assertIn("Ningún archivo del zip",
                      tkstub.Messagebox.calls[-1][1][1])
        dlg.destroy()

    def test_failures_and_kept_files_are_explained(self):
        dlg = self.drop()
        dlg.delete_checks["viejo.js"].set(True)
        falla = OSError(13, "Permiso denegado")
        with mock.patch.object(apply_module, "write_bytes",
                               side_effect=falla):
            self.apply(dlg)
        estado = dlg.lbl_status.cget("text")
        self.assertIn("No se pudieron escribir", estado)
        self.assertIn("no he borrado nada", estado)
        self.assertIn("Vuelve a revisar", estado)
        self.assertTrue((self.proj / "viejo.js").exists())
        self.assertIn("✖ app.js", self.console())
        dlg.destroy()

    def test_unpublished_work_is_warned_in_the_question(self):
        dlg = self.drop()
        dlg.plan.find("app.js").warnings.append(apply_module.UNPUBLISHED)
        self.apply(dlg, answer=False)
        self.assertIn("nunca se publicaron",
                      tkstub.Messagebox.calls[-1][1][1])
        dlg.destroy()


class MoreFromTheWindow(ApplyZipWindowCase):

    def test_with_many_files_only_the_first_rows_are_painted(self):
        with mock.patch.object(dialog_mod, "MAX_ROWS", 2):
            dlg = self.drop()
        self.assertIn("… y 2 más", self.shown_text(dlg))
        dlg.destroy()

    def test_a_busy_window_neither_reviews_nor_applies(self):
        dlg = self.drop()
        dlg.running = True
        plan = dlg.plan
        dlg._review()
        self.assertIs(dlg.plan, plan)
        llamadas = len(tkstub.Messagebox.calls)
        dlg._apply()
        self.assertEqual(len(tkstub.Messagebox.calls), llamadas)
        dlg.running = False
        dlg.plan = None
        dlg._apply()
        self.assertEqual(len(tkstub.Messagebox.calls), llamadas)
        dlg.destroy()

    def test_in_a_repository_the_copy_is_a_branch(self):
        from tests.gitenv import HAVE_GIT, commit_all, init_repo
        if not HAVE_GIT:
            self.skipTest("git no disponible")
        init_repo(self.proj)
        commit_all(self.proj, "inicial")
        dlg = self.drop()
        self.apply(dlg)
        self.assertIn("en la rama «respaldo-", dlg.lbl_status.cget("text"))
        self.assertIn("Versiones", dlg.lbl_status.cget("text"))
        dlg.destroy()

    def test_kept_files_are_explained(self):
        dlg = self.drop()
        dlg.delete_checks["viejo.js"].set(True)
        real_write_all = apply_module._write_all

        def write_and_edit(*args, **kwargs):
            real_write_all(*args, **kwargs)
            (self.proj / "viejo.js").write_text("x = 2  # cambiado\n",
                                                encoding="utf-8")
        with mock.patch.object(apply_module, "_write_all", write_and_edit):
            self.apply(dlg)
        self.assertIn("No borré «viejo.js»", dlg.lbl_status.cget("text"))
        self.assertIn("viejo.js: no se borró", self.console())
        self.assertTrue((self.proj / "viejo.js").exists())
        dlg.destroy()

    def test_a_zip_without_version_has_no_message(self):
        sin_version = build_zip(Path(self.tmp) / "proj.zip", [
            item("proj/app.js", b"console.log(3)\n")])
        dlg = self.drop(sin_version)
        self.assertNotIn("Al publicar", dlg.lbl_status.cget("text"))
        self.apply(dlg)
        self.assertIn("Para subirlo: «🚀 Publicar ahora».",
                      dlg.lbl_status.cget("text"))
        dlg.destroy()

    def test_broken_profiles_are_skipped(self):
        self.app.profiles["roto"] = "no es un perfil"
        self.app.profiles["sin carpeta"] = {"url": "x"}
        dlg = self.drop()
        self.assertEqual(dlg.e_folder.get(), str(self.proj))
        dlg.destroy()

    def test_a_hand_edited_ignore_box_does_not_break_the_review(self):
        self.app.e_folder.delete(0, "end")
        self.app.profiles["raro"] = {"folder": str(self.proj), "ignore": 5}
        dlg = self.drop()
        self.assertIsNotNone(dlg.plan)
        self.assertEqual(dlg.plan.find("nuevo.css").status, "nuevo")
        self.app.profiles["lista"] = {"folder": str(self.proj),
                                      "ignore": ["nuevo.css"]}
        del self.app.profiles["raro"]
        self.assertEqual(dlg._ignore_for(str(self.proj)), ["nuevo.css"])
        dlg.destroy()

    def test_a_broken_remembered_list_is_ignored_and_replaced(self):
        self.app.config_data[dialog_mod.REMEMBERED_KEY] = "no es un dict"
        dlg = self.drop()
        self.apply(dlg)
        self.assertEqual(self.app.config_data[dialog_mod.REMEMBERED_KEY],
                         {"proj": str(self.proj)})
        dlg.destroy()


class PublishingAfterwards(ApplyZipWindowCase):

    def test_publish_now_uses_the_form_and_the_version_message(self):
        dlg = self.drop()
        self.apply(dlg)
        with mock.patch.object(self.app, "start_publish") as publicar:
            dlg._publish_now()
        publicar.assert_called_once_with()
        self.assertFalse(dlg.winfo_exists())
        self.assertEqual(self.app.e_folder.get(), str(self.proj))
        self.assertEqual(self.app.e_msg.get(), "Versión 2.0: Todo es mejor.")

    def test_publish_now_loads_the_profile_of_that_folder(self):
        self.app.profiles["web"] = {"folder": str(self.proj),
                                    "url": self.bare, "message": "viejo"}
        self.app.e_folder.delete(0, "end")
        self.app.e_url.delete(0, "end")
        with mock.patch.object(self.app, "start_publish") as publicar:
            self.app.publish_applied_zip(str(self.proj), "Versión 2.0")
        publicar.assert_called_once_with()
        self.assertEqual(self.app.selected_profile, "web")
        self.assertEqual(self.app.e_url.get(), self.bare)
        self.assertEqual(self.app.e_msg.get(), "Versión 2.0")

    def test_publish_now_with_a_folder_without_profile(self):
        otra = Path(self.tmp) / "suelta"
        otra.mkdir()
        with mock.patch.object(self.app, "start_publish") as publicar:
            self.app.publish_applied_zip(str(otra), "")
        publicar.assert_called_once_with()
        self.assertEqual(self.app.e_folder.get(), str(otra))

    def test_an_automatic_message_is_mentioned(self):
        self.app.v_auto_msg.set(True)
        with mock.patch.object(self.app, "start_publish"):
            self.app.publish_applied_zip(str(self.proj), "Versión 2.0")
        self.assertIn("Describir los cambios automáticamente",
                      self.console())

    def test_nothing_to_publish_before_applying(self):
        dlg = self.drop()
        with mock.patch.object(self.app, "start_publish") as publicar:
            dlg._publish_now()
        publicar.assert_not_called()
        self.assertTrue(dlg.winfo_exists())
        dlg.destroy()

    def test_the_profile_of_a_folder(self):
        self.app.profiles["b"] = {"folder": str(self.proj)}
        self.app.profiles["a"] = {"folder": str(self.proj) + "/"}
        self.app.profiles["roto"] = "no es un perfil"
        self.assertEqual(self.app.profile_for_folder(str(self.proj)), "a")
        self.assertEqual(self.app.profile_for_folder(""), "")
        self.assertEqual(self.app.profile_for_folder(self.tmp), "")


class Layout(ApplyZipWindowCase):

    def test_buttons_and_status_never_scroll_away(self):
        self.app.open_apply_zip()
        dlg = self.app._dialogs["apply_zip"]
        for widget in (dlg.btn_apply, dlg.btn_publish, dlg.lbl_status):
            linaje = list(ancestors(widget))
            self.assertIn(dlg.footer, linaje)
            self.assertNotIn(dlg.body, linaje)
        self.assertIn(dlg.body, list(ancestors(dlg.e_zip)))
        self.assertIn(dlg.body, list(ancestors(dlg.results)))
        dlg.destroy()

    def test_the_tool_is_in_the_sidebar_and_the_help(self):
        from gitpush_studio.ui import app as app_module
        self.assertIn(("📦  Aplicar zip…", "open_apply_zip"),
                      app_module.SIDEBAR_TOOLS)
        self.app.show_help()
        texto = " ".join(self.console().split())
        self.assertIn("📦 Aplicar zip", texto)
        self.assertIn("suelta un zip", texto)


if __name__ == "__main__":
    import unittest
    unittest.main()
