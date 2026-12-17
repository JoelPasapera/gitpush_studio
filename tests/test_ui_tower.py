# -*- coding: utf-8 -*-
"""«🗼 Torre de control» sin pantalla, y `tower` en la terminal.

La ventana: una fila por proyecto con sus cinco celdas, el resumen de
arriba, la explicación de la celda elegida y su enlace, «Abrir» (que
carga el proyecto en el formulario), «Actualizar», «Detener» y la lista
vacía. La terminal: lo que imprime, el código con el que sale y
--offline (no consulta GitHub).
"""

import contextlib
import io
from pathlib import Path
from typing import List
from unittest import mock

import tests.tkstub as tkstub

tkstub.install()

from tests.gitenv import HAVE_GIT, commit_all, git, init_repo  # noqa: E402
from tests.test_ui_headless import HeadlessCase, write          # noqa: E402

from gitpush_studio import cli                                  # noqa: E402
from gitpush_studio.core import github, tower                   # noqa: E402
from gitpush_studio.core.tower import (CHECKS, LOCAL, REMOTE,   # noqa: E402
                                       SECRETS, CheckResult)
from gitpush_studio.ui import app as app_module                 # noqa: E402
from gitpush_studio.ui import help as help_module               # noqa: E402
from gitpush_studio.ui.dialogs import tower as tower_dialog     # noqa: E402


class NoGitHub:
    """Una API de GitHub que no debería llamarse (los remotos de estas
    pruebas son repositorios locales): apunta si alguien la llama."""

    def __init__(self):
        self.calls: List[str] = []

    def __call__(self, method, path, *args, **kwargs):
        self.calls.append(path)
        return 404, {}


class TowerWindowCase(HeadlessCase):

    def setUp(self):
        super().setUp()
        self.api = NoGitHub()
        parche = mock.patch.object(github, "api", self.api)
        parche.start()
        self.addCleanup(parche.stop)
        # «web»: un repositorio publicado con un cambio sin subir.
        self.web = Path(init_repo(Path(self.tmp) / "web"))
        write(self.web, "index.html", "<h1>hola</h1>\n")
        commit_all(self.web, "primero")
        git(self.web, "remote", "add", "origin", self.bare)
        git(self.web, "push", "-q", "origin", "main")
        write(self.web, "index.html", "<h1>adiós</h1>\n")
        # «suelta»: una carpeta de la lista de varias, sin publicar nunca.
        self.suelta = Path(self.tmp) / "suelta"
        write(self.suelta, "notas.txt", "n\n")
        self.app.config_data["profiles"] = {
            "web": {"folder": str(self.web), "url": self.bare,
                    "branch": "main", "user": "Ana", "email": "a@b.c"}}
        self.app.config_data["batch"] = {
            "owner": "", "branch": "main",
            "projects": [{"folder": str(self.suelta), "repo": "suelta"}]}

    def open(self):
        self.app.open_tower()
        dlg = self.app._dialogs["tower"]
        tkstub.Scheduler.pump(lambda: not dlg.running)
        return dlg

    def cell_text(self, dlg, folder, which) -> str:
        fila = dlg.rows[tower.TowerProject("", str(folder)).key]
        return fila.cells[which].cget("text")


@mock.patch.object(tower_dialog.webbrowser, "open")
class TowerWindowTests(TowerWindowCase):

    def test_one_row_per_project_with_every_cell_filled(self, abrir):
        dlg = self.open()
        self.assertEqual([p.name for p in dlg.projects], ["web", "suelta"])
        self.assertEqual(len(dlg.rows), 2)
        for proyecto in dlg.projects:
            self.assertEqual(set(dlg.results[proyecto.key]), set(CHECKS))
        self.assertEqual(self.cell_text(dlg, self.web, LOCAL), "⚠  1 archivo")
        self.assertEqual(self.cell_text(dlg, self.web, REMOTE), "✔  Al día")
        self.assertEqual(self.cell_text(dlg, self.suelta, LOCAL),
                         "⚠  Nunca publicada")
        self.assertEqual(self.api.calls, [])
        dlg.destroy()

    def test_the_summary_says_what_is_pending(self, abrir):
        dlg = self.open()
        resumen = dlg.lbl_summary.cget("text")
        self.assertTrue(resumen.startswith("2 proyectos · 2 con cambios sin "
                                           "subir"), resumen)
        self.assertIn("mirado a las", resumen)
        self.assertEqual(dlg.btn_refresh.cget("state"), "normal")
        self.assertEqual(dlg.btn_stop.cget("state"), "disabled")
        dlg.destroy()

    def test_choosing_a_cell_explains_it_and_offers_its_link(self, abrir):
        dlg = self.open()
        self.assertEqual(dlg.lbl_detail.cget("text"), tower_dialog.DETAIL_HINT)
        clave = dlg.projects[0].key
        dlg.select(clave, LOCAL)
        detalle = dlg.lbl_detail.cget("text")
        self.assertTrue(detalle.startswith("web · Sin subir: "), detalle)
        self.assertIn("1 modificado", detalle)
        self.assertEqual(dlg.btn_link.cget("state"), "disabled")   # sin url
        self.assertEqual(dlg.rows[clave].cells[LOCAL].cget("fg_color"),
                         tower_dialog.PANEL2)
        # Una celda con enlace lo ofrece, y el botón lo abre.
        dlg.results[clave][REMOTE] = CheckResult(
            tower.OK, "Al día", "igual", url="https://github.com/yo/web")
        dlg.select(clave, REMOTE)
        self.assertEqual(dlg.rows[clave].cells[LOCAL].cget("fg_color"),
                         "transparent")
        self.assertEqual(dlg.btn_link.cget("state"), "normal")
        dlg.open_link()
        abrir.assert_called_once_with("https://github.com/yo/web")
        dlg.destroy()

    def test_open_loads_the_profile_in_the_form(self, abrir):
        dlg = self.open()
        dlg.open_project(dlg.projects[0])
        self.assertEqual(self.app.selected_profile, "web")
        self.assertEqual(self.app.e_folder.get(), str(self.web))
        self.assertEqual(self.app.e_user.get(), "Ana")
        dlg.destroy()

    def test_open_a_folder_without_profile_keeps_the_rest_of_the_form(
            self, abrir):
        self.fill_form()
        dlg = self.open()
        dlg.open_project(dlg.projects[1])
        self.assertEqual(self.app.e_folder.get(), str(self.suelta))
        self.assertEqual(self.app.e_user.get(), "Test")     # el de antes
        self.assertIn("cargado en el formulario", self.console())
        dlg.destroy()

    def test_refresh_looks_again_and_picks_up_new_profiles(self, abrir):
        dlg = self.open()
        write(self.web, "index.html", "<h1>hola</h1>\n")    # ya sin cambios
        otra = Path(init_repo(Path(self.tmp) / "otra"))
        self.app.config_data["profiles"]["otra"] = {"folder": str(otra)}
        dlg.start()
        self.assertTrue(dlg.running)
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual([p.name for p in dlg.projects],
                         ["otra", "web", "suelta"])
        self.assertEqual(self.cell_text(dlg, self.web, LOCAL), "✔  Al día")
        dlg.destroy()

    def test_stop_leaves_what_is_missing_pending(self, abrir):
        bloqueo = __import__("threading").Event()

        class Lenta(tower.TowerRun):
            def check(self, project, which):
                bloqueo.wait(5)
                return CheckResult(tower.OK, "ok")

        with mock.patch.object(tower_dialog, "TowerRun", Lenta):
            self.app.open_tower()
            dlg = self.app._dialogs["tower"]
            self.assertTrue(dlg.running)
            dlg.stop()
            self.assertEqual(dlg.btn_stop.cget("state"), "disabled")
            bloqueo.set()
            tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertIn("detenido", dlg.lbl_summary.cget("text"))
        hechas = sum(len(suyo) for suyo in dlg.results.values())
        self.assertLess(hechas, 2 * len(CHECKS))
        dlg.destroy()

    def test_clicking_a_cell_selects_it(self, abrir):
        dlg = self.open()
        clave = dlg.projects[1].key
        dlg.rows[clave].cells[LOCAL].cget("command")()
        self.assertEqual(dlg.selected, (clave, LOCAL))
        self.assertTrue(dlg.lbl_detail.cget("text").startswith(
            "suelta · Sin subir: "))
        dlg.destroy()

    def test_a_cell_chosen_while_looking_fills_in_when_its_result_comes(
            self, abrir):
        dlg = self.open()
        clave = dlg.projects[0].key
        dlg.start()                       # misma lista: celdas a «…»
        self.assertEqual(self.cell_text(dlg, self.web, LOCAL), "…")
        dlg.start()                       # ya está mirando: no hace nada
        dlg.select(clave, SECRETS)
        self.assertEqual(dlg.lbl_detail.cget("text"),
                         "web · Secretos: aún se está mirando…")
        self.assertEqual(dlg.btn_link.cget("state"), "disabled")
        tkstub.Scheduler.pump(lambda: not dlg.running)
        self.assertEqual(dlg.lbl_detail.cget("text"),
                         "web · Secretos: La revisión de seguridad no "
                         "encuentra nada.")
        dlg.destroy()

    def test_open_a_batch_folder_with_its_repository(self, abrir):
        self.app.config_data["batch"]["owner"] = "yo"
        dlg = self.open()
        dlg.open_project(dlg.projects[1])
        self.assertEqual(self.app.e_url.get(),
                         "https://github.com/yo/suelta.git")
        self.assertEqual(self.app.e_branch.get(), "main")
        dlg.destroy()

    def test_closing_while_looking_stops(self, abrir):
        bloqueo = __import__("threading").Event()

        class Lenta(tower.TowerRun):
            def check(self, project, which):
                bloqueo.wait(5)
                return CheckResult(tower.OK, "ok")

        with mock.patch.object(tower_dialog, "TowerRun", Lenta):
            self.app.open_tower()
            dlg = self.app._dialogs["tower"]
            pasada = dlg.run
            dlg.close()
            self.assertTrue(pasada.stopped)
            self.assertFalse(dlg.winfo_exists())
            bloqueo.set()

    def test_what_does_not_apply_is_just_a_dash(self, abrir):
        dlg = self.open()
        self.assertEqual(self.cell_text(dlg, self.suelta, tower.PAGES), "—")
        self.assertEqual(self.cell_text(dlg, self.suelta, REMOTE),
                         "—  Sin repositorio")
        dlg.destroy()

    def test_the_home_folder_is_shown_as_a_tilde(self, abrir):
        casa = str(Path.home())
        self.assertEqual(tower_dialog.short_folder(
            str(Path(casa) / "Proyectos" / "web")),
            "~" + str(Path("/Proyectos/web")).replace("/", __import__(
                "os").sep))
        self.assertEqual(tower_dialog.short_folder(casa + "-otra/x"),
                         tower_dialog.shorten(casa + "-otra/x",
                                              tower_dialog.FOLDER_CHARS))

    def test_no_projects(self, abrir):
        self.app.config_data["profiles"] = {}
        self.app.config_data["batch"] = {}
        self.app.open_tower()
        dlg = self.app._dialogs["tower"]
        self.assertFalse(dlg.running)
        self.assertEqual(dlg.rows, {})
        self.assertEqual(dlg.lbl_summary.cget("text"), "0 proyectos")
        textos = " ".join(str(w.cget("text") or "")
                          for w in dlg.table._children)
        self.assertIn("Aún no hay proyectos", textos)
        dlg.destroy()

    def test_an_error_in_the_worker_is_shown(self, abrir):
        dlg = self.open()
        dlg.running = True
        dlg.handle(("err", "algo falló"))
        self.assertFalse(dlg.running)
        self.assertEqual(dlg.lbl_detail.cget("text"), "✖ algo falló")
        self.assertEqual(dlg.btn_refresh.cget("state"), "normal")
        dlg.destroy()

    def test_it_is_in_the_sidebar_and_in_the_help(self, abrir):
        self.assertIn(("🗼  Torre de control…", "open_tower"),
                      app_module.SIDEBAR_TOOLS)
        nombres = [boton for _, botones in help_module.GUIDE
                   for boton, _ in botones]
        self.assertIn("🗼  Torre de control", nombres)


# ------------------------------------------------------------------ #
#  La terminal                                                        #
# ------------------------------------------------------------------ #
class TowerCommandTests(TowerWindowCase):

    def tower_cli(self, *args, config=None):
        configuracion = config if config is not None else self.app.config_data
        salida = io.StringIO()
        with mock.patch.object(cli, "load_config",
                               lambda: (configuracion, None)), \
                contextlib.redirect_stdout(salida):
            codigo = cli.main(["tower", *args])
        return codigo, salida.getvalue()

    def test_prints_every_project_and_the_summary(self):
        codigo, salida = self.tower_cli("--offline")
        self.assertEqual(codigo, 1)                  # hay cosas pendientes
        self.assertIn(f"⚠ web   {self.web}", salida)
        self.assertIn("Sin subir  ⚠ 1 archivo", salida)
        self.assertIn("Secretos   ✔ Sin avisos", salida)
        self.assertNotIn("GitHub     ", salida)     # --offline: sin red
        self.assertIn("2 proyectos · 2 con cambios sin subir", salida)
        self.assertEqual(self.api.calls, [])

    def test_everything_up_to_date_exits_with_zero(self):
        write(self.web, "index.html", "<h1>hola</h1>\n")
        config = {"profiles": {"web": {"folder": str(self.web),
                                       "url": self.bare}}}
        codigo, salida = self.tower_cli(config=config)
        self.assertEqual(codigo, 0, salida)
        self.assertIn("GitHub     ✔ Al día", salida)
        self.assertIn("1 proyecto · todo al día", salida)

    def test_no_projects_exits_with_two(self):
        codigo, salida = self.tower_cli(config={})
        self.assertEqual(codigo, 2)
        self.assertIn("No hay proyectos", salida)

    def test_what_needs_attention_comes_with_what_to_do(self):
        codigo, salida = self.tower_cli("--offline")
        self.assertIn("Se suben con «🚀 Publicar en GitHub»", salida)

    def test_lines_for_a_check_that_never_finished(self):
        proyecto = tower.TowerProject("p", str(self.web))
        lineas = cli._tower_lines([proyecto], {}, (LOCAL, SECRETS))
        self.assertIn("    Sin subir  … sin terminar", lineas)
        self.assertEqual(lineas[0], f"— p   {self.web}")


if not HAVE_GIT:                                  # pragma: no cover
    del TowerWindowTests, TowerCommandTests
