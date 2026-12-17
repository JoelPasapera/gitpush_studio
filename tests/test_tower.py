# -*- coding: utf-8 -*-
"""La torre de control (`core.tower`): qué proyectos salen, qué dice cada
comprobación y, sobre todo, que SOLO MIRA.

Las comprobaciones de la carpeta y de GitHub se prueban con repositorios
de verdad (un repositorio «bare» hace de GitHub); las de la web y las de
GitHub Actions, con respuestas de la API escritas aquí. La prueba más
importante saca una foto completa de la carpeta, de su .git y del remoto
(contenido, fecha y permisos de cada archivo) antes y después de todas
las comprobaciones: tiene que ser idéntica.
"""

import hashlib
import http.server
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from tests.fakegithub import token_like
from tests.gitenv import HAVE_GIT, clone, commit_all, git, init_bare, init_repo

from gitpush_studio.core import tower
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.tower import (ACTIONS, CHECKS, ERROR, LOCAL, NONE,
                                       OK, PAGES, REMOTE, RUNNING, SECRETS,
                                       UNKNOWN, WARN, CheckResult,
                                       TowerProject, TowerRun)

AHORA = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)


def write(folder, rel: str, content: str = "x\n") -> Path:
    ruta = Path(folder) / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(content, encoding="utf-8")
    return ruta


def full_photo(*roots) -> Dict[str, Tuple[str, int, int]]:
    """{ruta: (sha256, fecha en ns, permisos)} de TODO lo que hay debajo de
    cada raíz, .git incluido, sin seguir enlaces."""
    foto: Dict[str, Tuple[str, int, int]] = {}
    for raiz in roots:
        raiz = os.fspath(raiz)
        for base, carpetas, archivos in os.walk(raiz):
            carpetas.sort()
            for nombre in sorted(archivos) + sorted(carpetas):
                ruta = os.path.join(base, nombre)
                estado = os.lstat(ruta)
                if os.path.isfile(ruta) and not os.path.islink(ruta):
                    with open(ruta, "rb") as manejador:
                        huella = hashlib.sha256(manejador.read()).hexdigest()
                else:
                    huella = "carpeta" if os.path.isdir(ruta) else "otro"
                foto[ruta] = (huella, estado.st_mtime_ns, estado.st_mode)
    return foto


class FakeApi:
    """La API de GitHub de mentira: contesta lo que se le diga por ruta y
    apunta cada petición (método y ruta)."""

    def __init__(self, respuestas: Dict[str, object]):
        self.respuestas = respuestas
        self.peticiones: List[Tuple[str, str]] = []

    def __call__(self, method, path, token="", payload=None, timeout=30,
                 retries=1):
        self.peticiones.append((method, path))
        for prefijo, respuesta in self.respuestas.items():
            if path.startswith(prefijo):
                if isinstance(respuesta, Exception):
                    raise respuesta
                return respuesta
        return 404, {"message": "Not Found"}


def run_ok(conclusion="success", status="completed", name="Pruebas",
           workflow=1, html="https://github.com/yo/app/actions/runs/1",
           updated="2026-11-27T18:00:00Z") -> dict:
    return {"workflow_id": workflow, "name": name, "status": status,
            "conclusion": conclusion, "html_url": html,
            "updated_at": updated}


class TempCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="torre-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------ #
#  Qué proyectos salen                                               #
# ------------------------------------------------------------------ #
class ProjectsFromConfigTests(TempCase):

    def test_profiles_by_name_then_batch_folders_once_each(self):
        web = str(self.tmp / "web")
        api = str(self.tmp / "api")
        suelta = str(self.tmp / "suelta")
        config = {
            "profiles": {
                "zeta": {"folder": api, "url": "https://github.com/yo/api.git",
                         "branch": "dev", "ignore": " notas/ \n\n*.log ",
                         "use_token": False},
                "Alfa": {"folder": web, "url": "", "branch": ""},
                "roto": "no soy un perfil",
                "sin carpeta": {"folder": "", "url": "x"},
            },
            "batch": {"owner": "yo", "branch": "main", "projects": [
                {"folder": web + os.sep, "repo": "otra"},   # la de «Alfa»
                {"folder": suelta, "repo": "suelta"},
                {"folder": "", "repo": "vacia"},
                "tampoco",
            ]},
        }
        proyectos = tower.projects_from_config(config)
        self.assertEqual([p.name for p in proyectos],
                         ["Alfa", "zeta", "suelta"])
        alfa, zeta, lote = proyectos
        self.assertEqual(alfa.profile, "Alfa")
        self.assertEqual(alfa.branch, "main")
        self.assertEqual(zeta.ignore, ("notas/", "*.log"))
        self.assertFalse(zeta.use_token)
        self.assertEqual(zeta.branch, "dev")
        self.assertEqual(zeta.owner_repo(), ("yo", "api"))
        self.assertEqual(lote.profile, "")
        self.assertEqual(lote.url, "https://github.com/yo/suelta.git")
        self.assertTrue(lote.use_token)
        self.assertEqual(alfa.owner_repo(), ("", ""))

    def test_a_batch_without_owner_has_no_url(self):
        config = {"batch": {"projects": [{"folder": str(self.tmp / "x"),
                                          "repo": "x"}]}}
        (proyecto,) = tower.projects_from_config(config)
        self.assertEqual(proyecto.url, "")
        self.assertEqual(proyecto.branch, "main")

    def test_nothing_saved_means_no_projects(self):
        self.assertEqual(tower.projects_from_config({}), [])
        self.assertEqual(tower.projects_from_config(
            {"profiles": "x", "batch": {"projects": "y"}}), [])


# ------------------------------------------------------------------ #
#  Sin subir                                                          #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "hace falta git")
class LocalCheckTests(TempCase):

    def setUp(self):
        super().setUp()
        self.proj = Path(init_repo(self.tmp / "proj"))
        write(self.proj, "a.txt", "a\n")
        write(self.proj, "b.txt", "b\n")
        commit_all(self.proj, "primero")
        self.git = Git()

    def check(self, **datos) -> CheckResult:
        return tower.check_local(TowerProject("p", str(self.proj), **datos),
                                 self.git)

    def test_a_clean_folder_is_up_to_date(self):
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text), (OK, "Al día"))
        self.assertFalse(resultado.has(tower.FLAG_CHANGES))

    def test_changes_are_counted_by_kind(self):
        write(self.proj, "a.txt", "otra\n")
        (self.proj / "b.txt").unlink()
        write(self.proj, "nuevo.txt")
        write(self.proj, "carpeta/otro.txt")
        resultado = self.check()
        self.assertEqual(resultado.level, WARN)
        self.assertEqual(resultado.text, "4 archivos")
        self.assertEqual(resultado.count, 4)
        self.assertIn("1 modificado · 2 nuevos · 1 borrado", resultado.detail)
        self.assertTrue(resultado.has(tower.FLAG_CHANGES))

    def test_a_renamed_file_counts_once(self):
        git(self.proj, "mv", "a.txt", "c.txt")
        resultado = self.check()
        self.assertEqual(resultado.text, "1 archivo")
        self.assertIn("1 modificado", resultado.detail)

    def test_one_change_is_said_in_singular(self):
        write(self.proj, "a.txt", "otra\n")
        resultado = self.check()
        self.assertEqual(resultado.text, "1 archivo")
        self.assertIn("1 modificado.", resultado.detail)

    def test_what_the_profile_ignores_does_not_count(self):
        write(self.proj, "notas/idea.md")
        write(self.proj, "debug.log")
        write(self.proj, "a.txt", "otra\n")          # rastreado: cuenta
        resultado = self.check(ignore=("notas/", "*.log"))
        self.assertEqual(resultado.text, "1 archivo")

    def test_a_nested_repository_is_not_a_change(self):
        anidado = init_repo(self.proj / "vendor")
        write(anidado, "lib.txt")
        commit_all(anidado, "lib")
        self.assertEqual(self.check().level, OK)

    def test_missing_folder(self):
        resultado = tower.check_local(
            TowerProject("p", str(self.tmp / "no-existe")), self.git)
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "No existe"))

    def test_a_folder_that_is_not_a_repository(self):
        suelta = self.tmp / "suelta"
        write(suelta, "x.txt")
        resultado = tower.check_local(TowerProject("s", str(suelta)),
                                      self.git)
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Nunca publicada"))
        self.assertTrue(resultado.has(tower.FLAG_CHANGES))

    def test_an_operation_half_done(self):
        (self.proj / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n",
                                                encoding="utf-8")
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "Operación a medias"))
        self.assertIn("merge", resultado.detail)

    def test_git_not_answering_is_not_up_to_date(self):
        """Si git no puede contestar, «no lo sé»: nunca «al día»."""
        class GitQueFalla(Git):
            def run(self, args, **kw):
                if "status" in args:
                    return subprocess.CompletedProcess(args, 128, "", "x")
                return super().run(args, **kw)

        resultado = tower.check_local(TowerProject("p", str(self.proj)),
                                      GitQueFalla())
        self.assertEqual(resultado.level, UNKNOWN)

    def test_status_is_asked_without_optional_locks(self):
        ordenes: List[List[str]] = []

        class GitQueApunta(Git):
            def run(self, args, **kw):
                ordenes.append(list(args))
                return super().run(args, **kw)

        tower.check_local(TowerProject("p", str(self.proj)), GitQueApunta())
        estado = [o for o in ordenes if "status" in o]
        self.assertEqual(len(estado), 1)
        self.assertEqual(estado[0][0], "--no-optional-locks")


# ------------------------------------------------------------------ #
#  GitHub: ¿quién va por delante?                                     #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "hace falta git")
class RemoteCheckTests(TempCase):

    def setUp(self):
        super().setUp()
        self.bare = init_bare(self.tmp, "remoto")
        self.proj = Path(init_repo(self.tmp / "proj"))
        write(self.proj, "a.txt", "a\n")
        commit_all(self.proj, "primero")
        git(self.proj, "remote", "add", "origin", self.bare)
        git(self.proj, "push", "-q", "origin", "main")
        self.git = Git()

    def check(self, url=None, branch="main") -> CheckResult:
        proyecto = TowerProject("p", str(self.proj),
                                url=self.bare if url is None else url,
                                branch=branch)
        return tower.check_remote(proyecto, self.git)

    def push_from_elsewhere(self, rel="otro.txt") -> None:
        otro = clone(self.bare, self.tmp / f"otro-{rel}")
        write(otro, rel)
        commit_all(otro, "desde otro equipo")
        git(otro, "push", "-q", "origin", "main")

    def test_same_commit_is_up_to_date(self):
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text), (OK, "Al día"))
        self.assertEqual(resultado.flags, ())

    def test_local_commits_not_pushed(self):
        write(self.proj, "b.txt")
        commit_all(self.proj, "segundo")
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "1 commit por subir"))
        self.assertTrue(resultado.has(tower.FLAG_LOCAL_AHEAD))
        self.assertFalse(resultado.has(tower.FLAG_GITHUB_AHEAD))

    def test_github_ahead_with_commits_the_folder_never_saw(self):
        self.push_from_elsewhere()
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Va por delante"))
        self.assertTrue(resultado.has(tower.FLAG_GITHUB_AHEAD))
        self.assertIn("Traer cambios", resultado.detail)

    def test_github_ahead_counted_when_the_commits_are_known(self):
        self.push_from_elsewhere("uno.txt")
        self.push_from_elsewhere("dos.txt")
        git(self.proj, "fetch", "-q", "origin")      # lo hace la prueba
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Va 2 por delante"))
        self.assertEqual(resultado.count, 2)
        self.assertIn("2 commits", resultado.detail)

    def test_both_sides_with_their_own_commits(self):
        self.push_from_elsewhere()
        git(self.proj, "fetch", "-q", "origin")
        write(self.proj, "mio.txt")
        commit_all(self.proj, "mío")
        resultado = self.check()
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Separados"))
        self.assertTrue(resultado.has(tower.FLAG_GITHUB_AHEAD))
        self.assertTrue(resultado.has(tower.FLAG_LOCAL_AHEAD))

    def test_a_branch_github_does_not_have_yet(self):
        resultado = self.check(branch="nueva")
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Rama sin publicar"))
        self.assertTrue(resultado.has(tower.FLAG_LOCAL_AHEAD))

    def test_a_repository_that_cannot_be_reached(self):
        resultado = self.check(url=str(self.tmp / "no-existe.git"))
        self.assertEqual(resultado.level, UNKNOWN)

    def test_without_url_or_repository_there_is_nothing_to_compare(self):
        self.assertEqual(self.check(url="").level, NONE)
        suelta = self.tmp / "suelta"
        write(suelta, "x.txt")
        resultado = tower.check_remote(
            TowerProject("s", str(suelta), url=self.bare), self.git)
        self.assertEqual(resultado.level, NONE)

    def test_a_folder_without_commits_and_github_with_them(self):
        vacia = Path(init_repo(self.tmp / "vacia"))
        resultado = tower.check_remote(
            TowerProject("v", str(vacia), url=self.bare), self.git)
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Va por delante"))

    def failing(self, subcommand, returncode=128, stderr="",
                raise_error=False) -> Git:
        """Un git que falla en `subcommand` (con ese código y esa salida
        de error, o lanzando StepError) y hace lo demás de verdad."""
        class GitQueFalla(Git):
            def run(self, args, **kw):
                if subcommand in args:
                    if raise_error:
                        raise StepError("El comando tardó demasiado")
                    return subprocess.CompletedProcess(args, returncode, "",
                                                       stderr)
                return super().run(args, **kw)
        return GitQueFalla()

    def check_with(self, git_obj) -> CheckResult:
        return tower.check_remote(
            TowerProject("p", str(self.proj), url=self.bare), git_obj)

    def test_ls_remote_that_times_out(self):
        resultado = self.check_with(self.failing("ls-remote",
                                                 raise_error=True))
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "Sin conexión"))

    def test_ls_remote_without_permission(self):
        resultado = self.check_with(self.failing(
            "ls-remote", stderr="fatal: Authentication failed for x"))
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "Sin acceso"))

    def test_ls_remote_without_connection(self):
        resultado = self.check_with(self.failing(
            "ls-remote", stderr="fatal: Could not resolve host: github.com"))
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "Sin conexión"))

    def test_head_that_cannot_be_read(self):
        resultado = self.check_with(self.failing("rev-parse"))
        self.assertEqual(resultado.level, UNKNOWN)

    def test_a_comparison_git_cannot_make(self):
        self.push_from_elsewhere()
        git(self.proj, "fetch", "-q", "origin")
        resultado = self.check_with(self.failing("rev-list"))
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "No se pudo mirar"))

    def test_the_token_goes_only_to_github_and_only_if_the_profile_wants(self):
        token = token_like()
        github = TowerProject("g", "x", url="https://github.com/yo/app.git")
        entorno = tower._no_prompt_env(github, token)
        self.assertEqual(entorno["GCM_INTERACTIVE"], "never")
        self.assertIn("GIT_CONFIG_COUNT", entorno)
        sin = TowerProject("g", "x", url="https://github.com/yo/app.git",
                           use_token=False)
        self.assertEqual(tower._no_prompt_env(sin, token),
                         {"GCM_INTERACTIVE": "never"})
        otro = TowerProject("o", "x", url="https://gitlab.com/yo/app.git")
        self.assertEqual(tower._no_prompt_env(otro, token),
                         {"GCM_INTERACTIVE": "never"})


# ------------------------------------------------------------------ #
#  La web                                                             #
# ------------------------------------------------------------------ #
class PublishedFolderCase(TempCase):
    """Una carpeta que ya es un repositorio (basta su .git: aquí no se
    llega a usar git) y que publica en github.com/yo/app."""

    def setUp(self):
        super().setUp()
        (self.tmp / ".git").mkdir()
        self.PROYECTO = TowerProject("app", str(self.tmp),
                                     url="https://github.com/yo/app.git",
                                     branch="main")


class PagesCheckTests(PublishedFolderCase):

    def check(self, respuestas, probe=None):
        api = FakeApi(respuestas)
        sondeos: List[str] = []

        def sonda(url, timeout):
            sondeos.append(url)
            if probe is None:
                return 200
            if isinstance(probe, Exception):
                raise probe
            return probe

        resultado = tower.check_pages(self.PROYECTO, "t", api, sonda)
        self.assertTrue(all(metodo == "GET" for metodo, _ in api.peticiones),
                        api.peticiones)
        return resultado, api, sondeos

    def test_a_site_that_answers(self):
        resultado, api, sondeos = self.check({
            "/repos/yo/app/pages": (200, {"html_url": "https://mi.dominio/",
                                          "status": "built"}),
            "/repos/yo/app": (200, {"has_pages": True})})
        self.assertEqual((resultado.level, resultado.text), (OK, "Responde"))
        self.assertEqual(resultado.url, "https://mi.dominio/")
        self.assertEqual(sondeos, ["https://mi.dominio/"])

    def test_no_site(self):
        resultado, _, sondeos = self.check({
            "/repos/yo/app": (200, {"has_pages": False})})
        self.assertEqual((resultado.level, resultado.text), (NONE, "Sin web"))
        self.assertEqual(sondeos, [])

    def test_a_site_that_does_not_answer(self):
        respuestas = {"/repos/yo/app/pages": (200, {"status": "built"}),
                      "/repos/yo/app": (200, {"has_pages": True})}
        resultado, _, sondeos = self.check(respuestas, probe=404)
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "No responde (404)"))
        self.assertEqual(sondeos, ["https://yo.github.io/app/"])
        resultado, _, _ = self.check(respuestas, probe=OSError("caída"))
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "No responde"))

    def test_a_site_github_could_not_build(self):
        resultado, _, sondeos = self.check({
            "/repos/yo/app/pages": (200, {"status": "errored"}),
            "/repos/yo/app": (200, {"has_pages": True})})
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "Falló al publicarse"))
        self.assertEqual(sondeos, [])

    def test_a_site_being_published(self):
        resultado, _, _ = self.check({
            "/repos/yo/app/pages": (200, {"status": "building"}),
            "/repos/yo/app": (200, {"has_pages": True})})
        self.assertEqual(resultado.level, RUNNING)

    def test_if_the_pages_api_fails_the_usual_address_is_probed(self):
        resultado, _, sondeos = self.check({
            "/repos/yo/app/pages": StepError("sin red"),
            "/repos/yo/app": (200, {"has_pages": True})})
        self.assertEqual(resultado.level, OK)
        self.assertEqual(sondeos, ["https://yo.github.io/app/"])

    def test_without_access_or_connection_it_says_so(self):
        resultado, _, _ = self.check({"/repos/yo/app": (404, {})})
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "Sin acceso"))
        resultado, _, _ = self.check({"/repos/yo/app": (500, {})})
        self.assertEqual(resultado.level, UNKNOWN)
        resultado, _, _ = self.check(
            {"/repos/yo/app": StepError("GitHub limitó las peticiones")})
        self.assertEqual(resultado.level, UNKNOWN)
        self.assertIn("limitó", resultado.detail)

    def test_not_a_github_repository(self):
        resultado = tower.check_pages(TowerProject("x", "x", url="/un/bare"),
                                      api=FakeApi({}))
        self.assertEqual(resultado.level, NONE)

    def test_a_folder_never_published_asks_github_nothing(self):
        api = FakeApi({})
        suelta = self.tmp / "suelta"
        suelta.mkdir()
        proyecto = TowerProject("s", str(suelta),
                                url="https://github.com/yo/suelta.git")
        for comprobacion in (tower.check_pages, tower.check_actions):
            resultado = comprobacion(proyecto, "", api)
            self.assertEqual((resultado.level, resultado.text), (NONE, "—"))
            self.assertIn("publicarla por primera vez", resultado.detail)
        self.assertEqual(api.peticiones, [])


class ProbeUrlTests(unittest.TestCase):
    """`probe_url` contra un servidor de verdad, en este equipo."""

    def setUp(self):
        class Respuestas(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                codigo = 200 if self.path == "/" else 404
                self.send_response(codigo)
                self.end_headers()
                self.wfile.write(b"hola")

            def log_message(self, *args):
                pass

        self.servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                        Respuestas)
        self.hilo = threading.Thread(target=self.servidor.serve_forever,
                                     daemon=True)
        self.hilo.start()
        self.base = f"http://127.0.0.1:{self.servidor.server_address[1]}"

    def tearDown(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    def test_answers_and_errors(self):
        self.assertEqual(tower.probe_url(self.base + "/", 5), 200)
        self.assertEqual(tower.probe_url(self.base + "/nada", 5), 404)

    def test_only_web_addresses_are_opened(self):
        for direccion in ("file:///etc/passwd", "ftp://x/", "javascript:x"):
            with self.assertRaises(ValueError):
                tower.probe_url(direccion, 5)


# ------------------------------------------------------------------ #
#  Las pruebas de GitHub Actions                                      #
# ------------------------------------------------------------------ #
class ActionsCheckTests(PublishedFolderCase):

    def check(self, runs=None, respuesta=None):
        cuerpo = respuesta if respuesta is not None else \
            (200, {"workflow_runs": runs or []})
        api = FakeApi({"/repos/yo/app/actions/runs": cuerpo})
        resultado = tower.check_actions(self.PROYECTO, "t", api, now=AHORA)
        return resultado, api

    def test_asks_for_the_branch_runs_with_get(self):
        _, api = self.check([run_ok()])
        ((metodo, ruta),) = api.peticiones
        self.assertEqual(metodo, "GET")
        self.assertIn("branch=main", ruta)
        self.assertIn("exclude_pull_requests=true", ruta)

    def test_the_latest_run_of_each_workflow_decides(self):
        resultado, _ = self.check([
            run_ok("failure", html="https://github.com/yo/app/actions/runs/9",
                   updated="2026-11-27T18:00:00Z"),
            run_ok("success", name="Exe", workflow=2),
            run_ok("success", updated="2026-11-26T18:00:00Z"),  # anterior
        ])
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "Falló «Pruebas»"))
        self.assertEqual(resultado.url,
                         "https://github.com/yo/app/actions/runs/9")
        self.assertIn("«Pruebas» hace 2 h", resultado.detail)

    def test_runs_that_are_not_runs_are_skipped(self):
        resultado, _ = self.check(["basura", None, run_ok("success")])
        self.assertEqual((resultado.level, resultado.text), (OK, "Pasan"))

    def test_an_old_failure_fixed_since_does_not_count(self):
        resultado, _ = self.check([run_ok("success"),
                                   run_ok("failure",
                                          updated="2026-11-20T18:00:00Z")])
        self.assertEqual((resultado.level, resultado.text), (OK, "Pasan"))

    def test_several_failures(self):
        resultado, _ = self.check([run_ok("failure"),
                                   run_ok("timed_out", name="B", workflow=2),
                                   run_ok("success", name="C", workflow=3)])
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "Fallan 2 de 3"))
        self.assertEqual(resultado.count, 2)

    def test_running_and_cancelled(self):
        resultado, _ = self.check([run_ok(None, status="in_progress")])
        self.assertEqual((resultado.level, resultado.text),
                         (RUNNING, "En marcha…"))
        resultado, _ = self.check([run_ok("cancelled")])
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "Cancelada"))

    def test_no_runs_means_no_tests(self):
        resultado, _ = self.check([])
        self.assertEqual((resultado.level, resultado.text),
                         (NONE, "Sin pruebas"))
        self.assertEqual(resultado.url, "https://github.com/yo/app/actions")

    def test_errors_are_unknown(self):
        resultado, _ = self.check(respuesta=(404, {}))
        self.assertEqual((resultado.level, resultado.text),
                         (UNKNOWN, "Sin acceso"))
        resultado, _ = self.check(respuesta=StepError("sin red"))
        self.assertEqual(resultado.level, UNKNOWN)
        resultado, _ = self.check(respuesta=(200, ["no", "un", "dict"]))
        self.assertEqual(resultado.level, UNKNOWN)

    def test_ago(self):
        self.assertEqual(tower.ago("2026-11-27T19:59:40Z", AHORA),
                         "hace un momento")
        self.assertEqual(tower.ago("2026-11-27T19:15:00Z", AHORA),
                         "hace 45 min")
        self.assertEqual(tower.ago("2026-11-27T15:00:00Z", AHORA),
                         "hace 5 h")
        self.assertEqual(tower.ago("2026-11-26T18:00:00Z", AHORA),
                         "hace 1 día")
        self.assertEqual(tower.ago("2026-11-20T18:00:00Z", AHORA),
                         "hace 7 días")
        self.assertEqual(tower.ago("ayer", AHORA), "")
        self.assertEqual(tower.ago(None, AHORA), "")


# ------------------------------------------------------------------ #
#  Secretos                                                           #
# ------------------------------------------------------------------ #
def finding(kind="secret", confidence="alta", path="x.py", reason="motivo"):
    return {"path": path, "kind": kind, "confidence": confidence,
            "reason": reason, "size": 1, "line": 1}


class SecretsCountingTests(TempCase):
    """Cómo se cuentan los hallazgos (con una revisión de mentira)."""

    def check(self, hallazgos):
        def revision(folder, extra_patterns=(), use_git=True, git=None):
            self.patrones = tuple(extra_patterns)
            return hallazgos, None

        proyecto = TowerProject("p", str(self.tmp), ignore=("notas/",))
        return tower.check_secrets(proyecto, Git(), revision)

    def test_secrets_and_huge_files_are_errors(self):
        resultado = self.check([finding(), finding(path="b.py"),
                                finding("huge", path="video.mp4")])
        self.assertEqual(resultado.level, ERROR)
        self.assertEqual(resultado.text, "2 posibles secretos · 1 archivo de "
                                         "más de 100 MB")
        self.assertEqual(resultado.count, 3)
        self.assertEqual(self.patrones, ("notas/",))

    def test_examples_do_not_count(self):
        resultado = self.check([finding(confidence="baja")])
        self.assertEqual((resultado.level, resultado.text),
                         (OK, "Sin avisos"))
        self.assertIn("1 aviso parece un ejemplo", resultado.detail)
        resultado = self.check([finding(confidence="baja"),
                                finding(confidence="baja", path="y.py")])
        self.assertIn("2 avisos parecen ejemplos y no cuentan",
                      resultado.detail)

    def test_big_files_are_a_warning(self):
        resultado = self.check([finding("big", path="datos.csv")])
        self.assertEqual((resultado.level, resultado.text),
                         (WARN, "1 archivo grande"))
        self.assertIn("datos.csv", resultado.detail)

    def test_only_the_first_ones_are_named(self):
        resultado = self.check([finding(path=f"f{n}.py") for n in range(8)])
        self.assertIn("f4.py", resultado.detail)
        self.assertNotIn("f5.py", resultado.detail)
        self.assertIn("y 3 más", resultado.detail)

    def test_nothing_found(self):
        resultado = self.check([])
        self.assertEqual((resultado.level, resultado.text),
                         (OK, "Sin avisos"))

    def test_a_scan_that_fails_is_unknown(self):
        def revision(*args, **kwargs):
            raise OSError("disco")

        resultado = tower.check_secrets(TowerProject("p", str(self.tmp)),
                                        Git(), revision)
        self.assertEqual(resultado.level, UNKNOWN)

    def test_missing_folder(self):
        resultado = tower.check_secrets(
            TowerProject("p", str(self.tmp / "nada")), Git())
        self.assertEqual(resultado.level, NONE)


@unittest.skipUnless(HAVE_GIT, "hace falta git")
class SecretsRealScanTests(TempCase):
    """Con la revisión de seguridad de verdad."""

    def test_a_token_in_a_file_is_found_unless_the_profile_ignores_it(self):
        proj = Path(init_repo(self.tmp / "proj"))
        write(proj, "config.js", f'const TOKEN = "{token_like()}";\n')
        write(proj, "index.html", "<h1>hola</h1>\n")
        resultado = tower.check_secrets(TowerProject("p", str(proj)), Git())
        self.assertEqual((resultado.level, resultado.text),
                         (ERROR, "1 posible secreto"))
        self.assertIn("config.js", resultado.detail)
        ignorado = tower.check_secrets(
            TowerProject("p", str(proj), ignore=("config.js",)), Git())
        self.assertEqual(ignorado.level, OK)


# ------------------------------------------------------------------ #
#  Todas a la vez                                                     #
# ------------------------------------------------------------------ #
class TowerRunTests(TempCase):

    def projects(self, n=2) -> List[TowerProject]:
        return [TowerProject(f"p{i}", str(self.tmp / f"p{i}"))
                for i in range(n)]

    def test_local_first_and_secrets_last(self):
        pasada = TowerRun(self.projects())
        orden = [c for _, c in pasada.tasks()]
        self.assertEqual(orden, [LOCAL, LOCAL, REMOTE, REMOTE, PAGES, PAGES,
                                 ACTIONS, ACTIONS, SECRETS, SECRETS])
        sin_red = TowerRun(self.projects(), checks=(SECRETS, LOCAL))
        self.assertEqual([c for _, c in sin_red.tasks()],
                         [LOCAL, LOCAL, SECRETS, SECRETS])

    def test_every_result_arrives_and_a_crash_is_unknown(self):
        def revision(*args, **kwargs):
            raise RuntimeError("¡pum!")

        recibidos: Dict[Tuple[str, str], CheckResult] = {}
        candado = threading.Lock()

        def anotar(clave, comprobacion, resultado):
            with candado:
                recibidos[(clave, comprobacion)] = resultado

        for proyecto in self.projects():
            Path(proyecto.folder).mkdir()
        pasada = TowerRun(self.projects(), api=FakeApi({}), scan=revision)
        pasada.run(anotar)
        self.assertEqual(len(recibidos), 2 * len(CHECKS))
        caida = recibidos[(self.projects()[0].key, SECRETS)]
        self.assertEqual(caida.level, UNKNOWN)
        self.assertIn("¡pum!", caida.detail)

    def test_stop_starts_nothing_new(self):
        empezadas = threading.Event()
        seguir = threading.Event()
        recibidos: List[str] = []

        class Lenta(TowerRun):
            def check(self, project, which):
                empezadas.set()
                seguir.wait(5)
                return CheckResult(OK, "ok")

        pasada = Lenta(self.projects(4), workers=1)
        hilo = threading.Thread(
            target=pasada.run,
            args=(lambda clave, c, r: recibidos.append(c),))
        hilo.start()
        self.assertTrue(empezadas.wait(5))
        pasada.stop()
        seguir.set()
        hilo.join(10)
        self.assertFalse(hilo.is_alive())
        self.assertTrue(pasada.stopped)
        self.assertEqual(len(recibidos), 1)     # solo la que ya estaba

    def test_no_more_than_two_scans_at_once(self):
        a_la_vez = [0]
        maximo = [0]
        candado = threading.Lock()

        def revision(*args, **kwargs):
            with candado:
                a_la_vez[0] += 1
                maximo[0] = max(maximo[0], a_la_vez[0])
            time.sleep(0.05)
            with candado:
                a_la_vez[0] -= 1
            return [], None

        proyectos = self.projects(6)
        for proyecto in proyectos:
            Path(proyecto.folder).mkdir()
        TowerRun(proyectos, checks=(SECRETS,), scan=revision,
                 workers=6).run(lambda *a: None)
        self.assertEqual(maximo[0], tower.SCANS_AT_ONCE)

    def test_nothing_to_do(self):
        TowerRun([]).run(lambda *a: self.fail("no hay nada que mirar"))

    def test_an_unknown_check_name_is_an_error(self):
        with self.assertRaises(ValueError):
            TowerRun(self.projects(1)).check(self.projects(1)[0], "otra")


# ------------------------------------------------------------------ #
#  El resumen                                                         #
# ------------------------------------------------------------------ #
class SummaryTests(unittest.TestCase):

    P = [TowerProject(f"p{i}", f"/p{i}") for i in range(4)]

    def test_counts_projects_not_cells(self):
        cambios = CheckResult(WARN, "3 archivos", flags=(tower.FLAG_CHANGES,))
        delante = CheckResult(WARN, "Va por delante",
                              flags=(tower.FLAG_GITHUB_AHEAD,))
        por_subir = CheckResult(WARN, "1 commit por subir",
                                flags=(tower.FLAG_LOCAL_AHEAD,))
        resultados = {
            self.P[0].key: {LOCAL: cambios, REMOTE: por_subir,
                            PAGES: CheckResult(ERROR, "No responde")},
            self.P[1].key: {LOCAL: CheckResult(OK, "Al día"),
                            REMOTE: por_subir,
                            ACTIONS: CheckResult(ERROR, "Falló"),
                            SECRETS: CheckResult(ERROR, "1 posible secreto")},
            self.P[2].key: {LOCAL: CheckResult(ERROR, "No existe"),
                            REMOTE: delante,
                            PAGES: CheckResult(UNKNOWN, "Sin acceso")},
        }
        resumen = tower.summarize(self.P, resultados)
        self.assertEqual(resumen, tower.TowerSummary(
            projects=4, pending=2, github_ahead=1, web_down=1,
            tests_failed=1, secrets=1, broken=1, unknown=1))
        self.assertEqual(
            tower.summary_text(resumen),
            "4 proyectos · 2 con cambios sin subir · 1 con GitHub por "
            "delante · 1 con la web caída · 1 con pruebas que fallan · 1 con "
            "posibles secretos · 1 con un problema en la carpeta · 1 con "
            "algo que no se pudo mirar")
        self.assertTrue(tower.needs_attention(resultados))

    def test_all_up_to_date(self):
        resultados = {self.P[0].key: {LOCAL: CheckResult(OK, "Al día"),
                                      PAGES: CheckResult(NONE, "Sin web")}}
        resumen = tower.summarize(self.P[:1], resultados)
        self.assertEqual(tower.summary_text(resumen),
                         "1 proyecto · todo al día")
        self.assertFalse(tower.needs_attention(resultados))
        self.assertEqual(tower.summary_text(tower.TowerSummary()),
                         "0 proyectos")

    def test_worst_level(self):
        self.assertEqual(tower.worst_level({}), NONE)
        self.assertEqual(tower.worst_level({
            LOCAL: CheckResult(OK, ""), REMOTE: CheckResult(WARN, ""),
            PAGES: CheckResult(UNKNOWN, "")}), WARN)
        self.assertEqual(tower.worst_level({
            LOCAL: CheckResult(ERROR, ""), REMOTE: CheckResult(WARN, "")}),
            ERROR)


# ------------------------------------------------------------------ #
#  Solo mira                                                          #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "hace falta git")
class ReadOnlyTests(TempCase):
    """Todas las comprobaciones, con git y la revisión de seguridad de
    verdad, y la foto de la carpeta (con su .git) y del remoto antes y
    después: nada cambia, ni un byte ni una fecha."""

    def setUp(self):
        super().setUp()
        self.bare = init_bare(self.tmp, "remoto")
        self.proj = Path(init_repo(self.tmp / "proj"))
        write(self.proj, "a.txt", "a\n")
        write(self.proj, "b.txt", "b\n")
        write(self.proj, ".gitignore", ".env\n")
        commit_all(self.proj, "primero")
        git(self.proj, "remote", "add", "origin", self.bare)
        git(self.proj, "push", "-q", "origin", "main")
        otro = clone(self.bare, self.tmp / "otro")
        write(otro, "de-otro.txt")
        commit_all(otro, "desde otro equipo")
        git(otro, "push", "-q", "origin", "main")
        write(self.proj, "nuevo.txt")
        write(self.proj, ".env", f"TOKEN={token_like()}\n")
        write(self.proj, "config.js", f'const T = "{token_like()}";\n')
        anidado = init_repo(self.proj / "vendor")
        write(anidado, "lib.txt")
        commit_all(anidado, "lib")
        # Un archivo rastreado con la fecha cambiada y el mismo contenido:
        # un «git status» normal reescribiría el índice al verlo.
        hace_un_rato = time.time() + 120
        os.utime(self.proj / "b.txt", (hace_un_rato, hace_un_rato))

    def project(self) -> TowerProject:
        return TowerProject("p", str(self.proj), url=self.bare,
                            ignore=("notas/",))

    def test_the_test_would_notice_a_plain_status(self):
        """La prueba de abajo sirve: un «status» sin «--no-optional-locks»
        sobre una copia SÍ cambia su .git."""
        copia = self.tmp / "copia"
        shutil.copytree(self.proj, copia, symlinks=True)
        antes = full_photo(copia / ".git")
        subprocess.run(["git", "status", "--porcelain"], cwd=str(copia),
                       capture_output=True, check=True)
        self.assertNotEqual(full_photo(copia / ".git"), antes)

    def test_all_checks_change_nothing(self):
        antes = full_photo(self.proj, self.bare)
        recibidos: Dict[str, CheckResult] = {}
        api = FakeApi({})
        pasada = TowerRun([self.project()], api=api,
                          probe=lambda url, t: 200)
        pasada.run(lambda clave, comprobacion, resultado:
                   recibidos.__setitem__(comprobacion, resultado))
        self.assertEqual(full_photo(self.proj, self.bare), antes)
        self.assertEqual(set(recibidos), set(CHECKS))
        # Y de paso, lo que se vio en esa carpeta: nuevo.txt y config.js
        # (el .env lo ignora el .gitignore, b.txt solo cambió de fecha y
        # «vendor» es un repositorio anidado).
        self.assertEqual(recibidos[LOCAL].text, "2 archivos")
        self.assertTrue(recibidos[REMOTE].has(tower.FLAG_GITHUB_AHEAD))
        self.assertEqual(recibidos[SECRETS].level, ERROR)
        self.assertEqual(api.peticiones, [])     # el remoto no es GitHub


if __name__ == "__main__":
    unittest.main()
