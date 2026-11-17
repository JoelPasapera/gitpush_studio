# -*- coding: utf-8 -*-
"""Publicar, cuando algo se tuerce a mitad de camino.

`test_safety` y `test_git_and_publish` recorren el camino normal. Aquí
están las bifurcaciones que ninguna prueba ejecutaba, y en todas se
exige lo mismo: si la publicación no puede terminar, en GitHub no cambia
nada y en tu carpeta no se pierde ni se mueve nada.

  · un trabajo sin sentido (modo desconocido, rama que parece una opción);
  · git que no sabe quién eres, o un «hook» que rechaza el commit;
  · la rama: renombrarla falla, o ya existía otra con ese nombre;
  · empujar a la fuerza solo en modo espejo, nunca en agregar/editar;
  · lo que tienes excluido y GitHub también tiene: se aparta mientras se
    combina y vuelve a su sitio; si no se puede apartar, no se publica;
    si no puede volver (lo de GitHub puso ahí una carpeta o un ENLACE),
    se queda intacto donde se apartó y nunca se escribe a través del
    enlace;
  · varias carpetas a la vez: ninguna, o detenidas antes de empezar.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

from tests.gitenv import (HAVE_GIT, OWN_GLOBAL_CONFIG, as_git_writes, clone,
                          failing_git, git, init_bare, init_repo,
                          links_in_git)
from tests.test_backups import (backup_branches, commit, rev, show, snapshot,
                                write)

from gitpush_studio.core import publish as publicar
from gitpush_studio.core.exclude import read_private
from gitpush_studio.core.git import Git
from gitpush_studio.core.publish import (Callbacks, PublishJob, publish,
                                         publish_many)


def remote_files(bare: str, branch: str = "main") -> List[str]:
    salida = subprocess.run(["git", "ls-tree", "-r", "--name-only", branch],
                            cwd=bare, capture_output=True, text=True, encoding="utf-8").stdout
    return sorted(linea for linea in salida.splitlines() if linea)


def remote_head(bare: str, branch: str = "main") -> str:
    """El commit de la rama en GitHub ("" si la rama no existe)."""
    return subprocess.run(["git", "rev-parse", "-q", "--verify",
                           f"refs/heads/{branch}"], cwd=bare,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bare = init_bare(self.tmp, "remote")
        self.repo = self.tmp / "proyecto"
        write(self.repo, "a.txt", "A\n")
        write(self.repo, "dir/b.txt", "B\n")
        self.registro: List[str] = []

    def job(self, **kw: object) -> PublishJob:
        base = dict(folder=str(self.repo), url=self.bare, user="T",
                    email="t@x.y", preview=False, check=False)
        base.update(kw)
        return PublishJob(**base)

    def callbacks(self, **kw: object) -> Callbacks:
        return Callbacks(
            log=lambda texto, tag="out": self.registro.append(texto), **kw)

    def publish(self, **kw: object) -> publicar.PublishResult:
        return publish(self.job(**kw), self.callbacks())

    def log(self) -> str:
        return "\n".join(self.registro)

    def failing_git(self, fragment: List[str], code: int = 1,
                    stderr: str = "") -> "mock._patch":
        """Las órdenes de git que empiezan por `fragment` fallan; las
        demás son git de verdad."""
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if list(args[:len(fragment)]) == fragment:
                return subprocess.CompletedProcess(args, code, "", stderr)
            return real(gself, args, *a, **kw)
        return mock.patch.object(Git, "run", run)

    def own_global_config(self, text: str) -> "mock._patch":
        """Git usa como configuración global un archivo con ese texto."""
        ruta = self.tmp / "global.gitconfig"
        ruta.write_text(text, encoding="utf-8")
        self.global_config = ruta
        return mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(ruta)})


# ------------------------------------------------------------------ #
#  Antes de empezar                                                   #
# ------------------------------------------------------------------ #
class AJobThatMakesNoSense(PublishCase):

    def test_it_is_refused_before_touching_anything(self):
        antes = snapshot(self.repo)
        casos = [({"mode": "borrar-todo"}, "Modo desconocido."),
                 ({"branch": "-x"}, "rama"),
                 ({"branch": "a..b"}, "rama"),
                 ({"url": "no-es-una-url"}, "La URL debe empezar"),
                 ({"url": ""}, "Indica la URL"),
                 ({"user": "T", "email": ""}, "nombre Y correo"),
                 ({"folder": str(self.tmp / "no-existe")}, "carpeta")]
        for cambios, esperado in casos:
            with self.subTest(cambios=cambios):
                r = self.publish(**cambios)
                self.assertEqual(r.status, "error")
                self.assertIn(esperado, r.message)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertFalse((self.repo / ".git").exists())
        self.assertEqual(remote_head(self.bare), "")


class WhatHappensIfNothingIsSaid(unittest.TestCase):
    """Los valores por defecto son los prudentes. Quien construye una
    publicación sin decir algo (la línea de órdenes, un perfil antiguo
    al que le falta un campo) no puede encontrarse con la revisión
    apagada o con un push forzado."""

    def test_a_job_is_cautious_by_default(self):
        trabajo = PublishJob(folder="/una/carpeta", url="https://x/y.git")
        self.assertEqual(
            (trabajo.check, trabajo.preview, trabajo.force, trabajo.auto,
             trabajo.mode, trabajo.branch),
            (True, True, False, False, "mirror", "main"))
        self.assertEqual(
            (trabajo.local_identity, trabajo.stamp, trabajo.auto_message,
             trabajo.consolidate, trabajo.ignore, trabajo.release,
             trabajo.license, trabajo.token),
            (True, False, False, False, [], [], "", ""))

    def test_a_saved_state_with_missing_fields_is_cautious_too(self):
        trabajo = PublishJob.from_state({"folder": "/una/carpeta",
                                         "url": " https://x/y.git "})
        self.assertEqual(trabajo.url, "https://x/y.git")
        self.assertEqual(
            (trabajo.check, trabajo.preview, trabajo.force, trabajo.auto,
             trabajo.mode, trabajo.branch, trabajo.local_identity),
            (True, True, False, False, "mirror", "main", True))
        self.assertEqual(
            (trabajo.stamp, trabajo.auto_message, trabajo.consolidate,
             trabajo.ignore, trabajo.name),
            (False, False, False, [], ""))
        # Y lo que se guardó se respeta, también cuando es «no».
        guardado = PublishJob.from_state(
            {"folder": "/c", "url": "u", "check": False, "preview": False,
             "force": True, "local_identity": False, "stamp": True,
             "auto_message": True, "consolidate": True, "mode": "addedit",
             "ignore": "a.txt\n*.log", "branch": " dev "},
            auto=True, name="perfil")
        self.assertEqual(
            (guardado.check, guardado.preview, guardado.force,
             guardado.local_identity, guardado.stamp, guardado.auto_message,
             guardado.consolidate, guardado.mode, guardado.ignore,
             guardado.branch, guardado.auto, guardado.name),
            (False, False, True, False, True, True, True, "addedit",
             ["a.txt", "*.log"], "dev", True, "perfil"))
        # Un modo que no existe no se inventa: el de siempre.
        self.assertEqual(PublishJob.from_state({"mode": "raro"}).mode,
                         "mirror")

    def test_without_an_interface_nobody_is_asked_and_nothing_is_forced(self):
        sin_interfaz = Callbacks()
        self.assertEqual(sin_interfaz.ask_review([{"path": "x"}]),
                         ("continue", []))
        self.assertIs(sin_interfaz.ask_preview([], [], [], "mirror"), True)
        # Cambiar de repositorio lo decide siempre una persona.
        self.assertEqual(sin_interfaz.ask_remote(object()),
                         publicar.remotes.CANCEL)

    def test_the_preview_answer_in_any_of_its_shapes(self):
        elegir = publicar.PreviewChoice.from_answer
        si = elegir(True)
        self.assertEqual((si.go, si.keep_deleted, si.restore_to_folder,
                          si.skip_added, si.ignore_skipped, si.skip_modified,
                          si.empty),
                         (True, [], True, [], True, [], True))
        self.assertFalse(elegir(False).go)
        self.assertFalse(elegir(()).go)
        # La forma antigua: (seguir, mantener, copiar a la carpeta).
        antigua = elegir((True, ["b.txt"], False))
        self.assertEqual((antigua.go, antigua.keep_deleted,
                          antigua.restore_to_folder, antigua.empty),
                         (True, ["b.txt"], False, False))
        corta = elegir((True,))
        self.assertEqual((corta.go, corta.keep_deleted,
                          corta.restore_to_folder), (True, [], True))
        sin_lista = elegir((True, None))
        self.assertEqual(sin_lista.keep_deleted, [])
        ya_hecha = publicar.PreviewChoice(skip_added=["n.txt"])
        self.assertIs(elegir(ya_hecha), ya_hecha)
        self.assertFalse(ya_hecha.empty)

    def test_the_commit_message_is_never_empty(self):
        self.assertEqual(PublishJob(folder="c", url="u",
                                    message="   ").commit_message(),
                         publicar.DEFAULT_MESSAGE)
        self.assertEqual(PublishJob(folder="c", url="u",
                                    message=" Mi mensaje ").commit_message(),
                         "Mi mensaje")


# ------------------------------------------------------------------ #
#  Quién eres                                                         #
# ------------------------------------------------------------------ #
@unittest.skipUnless(OWN_GLOBAL_CONFIG, "hace falta git 2.32 o posterior")
class WhoYouAre(PublishCase):

    NOBODY = "[user]\n\tuseConfigOnly = true\n"

    def test_the_identity_for_every_project_goes_to_the_global_config(self):
        with self.own_global_config(""):
            r = self.publish(user="Ana", email="ana@x.y",
                             local_identity=False)
        self.assertEqual(r.status, "ok", r.message)
        escrito = self.global_config.read_text(encoding="utf-8")
        self.assertIn("name = Ana", escrito)
        self.assertIn("email = ana@x.y", escrito)
        self.assertEqual(git(self.repo, "config", "--local", "--get",
                             "user.name", check=False), "")
        autor = git(self.bare, "log", "-1", "--format=%an <%ae>", "main")
        self.assertEqual(autor.strip(), "Ana <ana@x.y>")

    def test_the_identity_for_this_project_stays_in_the_project(self):
        with self.own_global_config(""):
            r = self.publish(user="Ana", email="ana@x.y")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.global_config.read_text(encoding="utf-8"), "")
        self.assertEqual(git(self.repo, "config", "--local", "--get",
                             "user.name").strip(), "Ana")

    def test_without_name_and_email_what_git_already_knows_is_used(self):
        ya = "[user]\n\tname = Ya Configurada\n\temail = ya@x.y\n"
        with self.own_global_config(ya):
            r = self.publish(user="", email="")
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("se usa la identidad ya configurada", self.log())
        self.assertEqual(self.global_config.read_text(encoding="utf-8"), ya)
        autor = git(self.bare, "log", "-1", "--format=%an", "main")
        self.assertEqual(autor.strip(), "Ya Configurada")

    def test_git_not_knowing_who_you_are_is_explained(self):
        antes = snapshot(self.repo)
        with self.own_global_config(self.NOBODY):
            r = self.publish(user="", email="")
        self.assertEqual(r.status, "error")
        self.assertIn("Git no sabe quién eres", r.message)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(remote_head(self.bare), "")

    def diverged_clone(self) -> Path:
        """Otro equipo con un commit que GitHub no tiene, y GitHub con uno
        que él no tiene: publicar exige un commit de combinación."""
        self.assertEqual(self.publish().status, "ok")
        pc2 = Path(clone(self.bare, self.tmp / "pc2", configure=False))
        write(self.repo, "a.txt", "A nueva en GitHub\n")
        self.assertEqual(self.publish().status, "ok")
        write(pc2, "mio.txt", "mío\n")
        git(pc2, "add", "-A")
        git(pc2, "commit", "-q", "-m", "mío")
        return pc2

    def test_it_is_explained_too_if_git_says_it_while_combining(self):
        # Git comprueba la identidad al crear el commit, así que en la
        # práctica falla antes; aquí se simula que lo dice al combinar.
        pc2 = self.diverged_clone()
        en_github, mio = remote_head(self.bare), rev(pc2)
        antes = snapshot(pc2)
        with self.failing_git(["merge", "--allow-unrelated-histories"], 128,
                              "*** Please tell me who you are.\n"):
            r = publish(self.job(folder=str(pc2), mode="addedit"),
                        self.callbacks())
        self.assertEqual(r.status, "error")
        self.assertIn("Git no sabe quién eres", r.message)
        self.assertEqual(remote_head(self.bare), en_github)
        self.assertEqual(rev(pc2), mio)
        self.assertEqual(snapshot(pc2), antes)

    def test_a_combination_git_cannot_do_is_explained_and_undone(self):
        pc2 = self.diverged_clone()
        en_github, mio = remote_head(self.bare), rev(pc2)
        antes = snapshot(pc2)
        with self.failing_git(["merge", "--allow-unrelated-histories"], 1,
                              "fatal: algo que no esperaba nadie\n"):
            r = publish(self.job(folder=str(pc2), mode="addedit"),
                        self.callbacks())
        self.assertEqual(r.status, "error")
        self.assertIn("No pude combinar tu carpeta con lo que hay en GitHub",
                      r.message)
        self.assertEqual(remote_head(self.bare), en_github)
        self.assertEqual(rev(pc2), mio)
        self.assertEqual(snapshot(pc2), antes)
        self.assertEqual(git(pc2, "status", "--porcelain"), "")

    def test_it_is_also_explained_when_only_combining_needs_it(self):
        # GitHub tiene commits que tú no tienes y tú uno que GitHub no:
        # hace falta un commit de combinación, y git no sabe a nombre de
        # quién. No hay nada nuevo que guardar, así que es ahí donde falla.
        self.assertEqual(self.publish().status, "ok")
        pc2 = Path(clone(self.bare, self.tmp / "pc2", configure=False))
        write(self.repo, "a.txt", "A nueva en GitHub\n")
        self.assertEqual(self.publish().status, "ok")
        write(pc2, "mio.txt", "mío\n")
        git(pc2, "add", "-A")
        git(pc2, "commit", "-q", "-m", "mío")
        en_github, mio = remote_head(self.bare), rev(pc2)
        antes = snapshot(pc2)
        with self.own_global_config(self.NOBODY):
            r = publish(self.job(folder=str(pc2), user="", email="",
                                 mode="addedit"), self.callbacks())
        self.assertEqual(r.status, "error")
        self.assertIn("Git no sabe quién eres", r.message)
        self.assertEqual(remote_head(self.bare), en_github)
        self.assertEqual(rev(pc2), mio)
        self.assertEqual(snapshot(pc2), antes)
        self.assertEqual(git(pc2, "status", "--porcelain"), "")


# ------------------------------------------------------------------ #
#  El commit                                                          #
# ------------------------------------------------------------------ #
class WhenTheCommitFails(PublishCase):

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.publish().status, "ok")
        self.en_github = remote_head(self.bare)
        write(self.repo, "a.txt", "A cambiada\n")
        self.antes = snapshot(self.repo)

    def assert_nothing_published(self, r: publicar.PublishResult) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertEqual(remote_head(self.bare), self.en_github)
        self.assertEqual(snapshot(self.repo), self.antes)

    @unittest.skipUnless(os.name == "posix", "un hook ejecutable de POSIX")
    def test_a_hook_that_rejects_it_stops_the_publication(self):
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'no paso' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        r = self.publish()
        self.assert_nothing_published(r)
        self.assertEqual(r.message, "Falló el commit. Revisa la consola.")
        self.assertIn("no paso", self.log())

    def test_something_unexpected_is_reported_and_nothing_is_published(self):
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["commit"]:
                raise RuntimeError("se rompió algo")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            r = self.publish()
        self.assert_nothing_published(r)
        self.assertEqual(r.message, "Error inesperado: se rompió algo")
        self.assertIn("✖ Error inesperado: se rompió algo", self.registro)


# ------------------------------------------------------------------ #
#  La rama                                                            #
# ------------------------------------------------------------------ #
class TheBranch(PublishCase):

    def setUp(self) -> None:
        super().setUp()
        init_repo(self.repo, branch="trabajo")
        self.primero = commit(self.repo, "en trabajo")

    def other_main(self) -> str:
        """Otra rama local «main» con un commit que solo está en ella."""
        git(self.repo, "checkout", "-q", "-b", "main")
        write(self.repo, "solo-en-main.txt", "M\n")
        sha = commit(self.repo, "solo en main")
        git(self.repo, "checkout", "-q", "trabajo")
        return sha

    def test_the_folder_decides_and_the_branch_is_only_a_name(self):
        antes = snapshot(self.repo)
        r = self.publish(branch="main")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(Git().current_branch(self.repo), "main")
        self.assertEqual(snapshot(self.repo), antes)
        self.assertIn("La rama local «trabajo» ahora se llama «main».",
                      self.log())
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_when_it_cannot_be_renamed_it_is_created_instead(self):
        antes = snapshot(self.repo)
        with self.failing_git(["branch", "-M"]):
            r = self.publish(branch="main")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(Git().current_branch(self.repo), "main")
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_another_branch_with_that_name_is_kept_under_another_name(self):
        en_main = self.other_main()
        sello = "main-apartada-2026-11-14-1030"
        git(self.repo, "branch", sello, self.primero)
        git(self.repo, "branch", sello + "-2", self.primero)

        class Reloj(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 11, 14, 10, 30, 0)
        antes = snapshot(self.repo)
        with mock.patch.object(publicar, "datetime", Reloj):
            r = self.publish(branch="main")
        self.assertEqual(r.status, "ok", r.message)
        # Sus commits siguen ahí, con el primer nombre que estaba libre.
        self.assertEqual(rev(self.repo, sello + "-3"), en_main)
        self.assertEqual(rev(self.repo, sello), self.primero)
        self.assertEqual(rev(self.repo, sello + "-2"), self.primero)
        self.assertIn(f"«{sello}-3»", self.log())
        self.assertEqual(snapshot(self.repo), antes)
        # Y lo publicado es la carpeta, no aquella rama.
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_if_it_cannot_be_kept_nothing_is_published(self):
        en_main = self.other_main()
        antes = snapshot(self.repo)
        with self.failing_git(["branch", "-m"]):
            r = self.publish(branch="main")
        self.assertEqual(r.status, "error")
        self.assertIn("Ya existe una rama local «main»", r.message)
        self.assertEqual(rev(self.repo, "main"), en_main)
        self.assertEqual(Git().current_branch(self.repo), "trabajo")
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(remote_head(self.bare), "")

    def test_a_branch_that_cannot_be_set_aside_stops_with_its_reason(self):
        en_main = self.other_main()
        antes = snapshot(self.repo)
        with failing_git(["branch", "-m", "main"], code=128):
            r = self.publish(branch="main")
        self.assertEqual(r.status, "error")
        self.assertEqual(
            r.message,
            "Ya existe una rama local «main» con su propio historial y no "
            "he podido apartarla, así que no sigo: publicar la borraría. "
            "Renómbrala o bórrala tú y vuelve a intentarlo.")
        self.assertEqual(rev(self.repo, "main"), en_main)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(remote_head(self.bare), "")

    def test_not_knowing_whether_it_exists_is_not_taken_for_a_no(self):
        # Si git falla al preguntar si ya hay una rama «main», no se da
        # por hecho que no: `branch -M` se la llevaría por delante, con
        # sus commits.
        en_main = self.other_main()
        antes = snapshot(self.repo)
        for pregunta in (["rev-parse", "--verify", "-q", "refs/heads/main"],
                         ["branch", "--format=%(refname:short)"]):
            with self.subTest(falla=" ".join(pregunta)):
                with self.failing_git(pregunta, code=128):
                    r = self.publish(branch="main")
                # Con la primera no se sigue. Con la segunda (los nombres
                # ya usados, para elegir uno libre) se sigue, y la rama
                # queda apartada igualmente.
                guardadas = [rama for rama in Git().local_branches(self.repo)
                             if rev(self.repo, rama) == en_main]
                self.assertTrue(guardadas, "los commits de «main» se "
                                           "quedaron sin rama")
                self.assertEqual(snapshot(self.repo), antes)
                if pregunta[0] == "rev-parse":
                    self.assertEqual(r.status, "error")
                    self.assertEqual(r.message,
                                     "Falló: git " + " ".join(pregunta))
                    self.assertEqual(guardadas, ["main"])
                    self.assertEqual(remote_head(self.bare), "")


# ------------------------------------------------------------------ #
#  Empujar a la fuerza                                                #
# ------------------------------------------------------------------ #
class ForcePush(PublishCase):

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.publish().status, "ok")
        self.de_antes = remote_head(self.bare)
        self.otro = self.tmp / "otro-proyecto"
        write(self.otro, "nuevo.txt", "N\n")

    def is_in_history(self, sha: str) -> bool:
        return subprocess.run(["git", "merge-base", "--is-ancestor", sha,
                               "main"], cwd=self.bare).returncode == 0

    def test_in_mirror_mode_it_replaces_the_history_and_says_so(self):
        self.registro.clear()
        r = self.publish(folder=str(self.otro), force=True, mode="mirror")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["nuevo.txt"])
        self.assertFalse(self.is_in_history(self.de_antes))
        self.assertIn("Push forzado activado", self.log())
        # Lo que hay en GitHub se va a reemplazar: ni se pregunta por ello.
        consultas = [linea for linea in self.registro
                     if linea.startswith("$ git fetch")]
        self.assertEqual(consultas, [])
        # Ni se dice que sea la primera vez: la rama ya existía allí.
        self.assertNotIn(TheFirstPublication.PRIMERA, self.registro)

    def test_in_add_mode_it_is_ignored_and_nothing_on_github_is_lost(self):
        r = self.publish(folder=str(self.otro), force=True, mode="addedit")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare),
                         ["a.txt", "dir/b.txt", "nuevo.txt"])
        self.assertTrue(self.is_in_history(self.de_antes))
        self.assertNotIn("Push forzado activado", self.log())

    def test_without_force_mirror_keeps_the_history(self):
        r = self.publish(folder=str(self.otro), mode="mirror")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["nuevo.txt"])
        self.assertTrue(self.is_in_history(self.de_antes))


# ------------------------------------------------------------------ #
#  Lo que no se publica                                               #
# ------------------------------------------------------------------ #
class WhatStaysOut(PublishCase):

    def test_when_git_cannot_say_what_matches_the_own_matcher_decides(self):
        write(self.repo, "secreto.txt", "S\n")
        self.assertEqual(self.publish().status, "ok")
        self.assertIn("secreto.txt", remote_files(self.bare))
        with mock.patch.object(Git, "tracked_matching", return_value=None):
            r = self.publish(ignore=["secreto.txt"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])
        self.assertEqual((self.repo / "secreto.txt").read_bytes(), b"S\n")

    def test_a_list_with_nothing_to_match_changes_nothing(self):
        self.assertEqual(self.publish().status, "ok")
        sobraba = AssertionError("sin nada que casar no había que preguntar")
        with mock.patch.object(Git, "tracked_matching", return_value=None), \
                mock.patch.object(Git, "tracked_files", side_effect=sobraba):
            r = self.publish(ignore=["!a.txt"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_what_stops_being_uploaded_is_said_with_a_few_examples(self):
        for nombre in ("uno.env", "dos.env", "tres.env", "otro.log"):
            write(self.repo, nombre, "x\n")
        self.assertEqual(self.publish().status, "ok")
        r = self.publish(ignore=["*.log"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("  1 archivo(s) que ya se subían dejan de subirse "
                      "(otro.log): si estaban en GitHub", self.log())
        self.registro.clear()
        write(self.repo, "cuatro.env", "x\n")
        self.assertEqual(self.publish(ignore=["*.log"]).status, "ok")
        r = self.publish(ignore=["*.log", "*.env"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("  4 archivo(s) que ya se subían dejan de subirse "
                      "(cuatro.env, dos.env, tres.env…): si estaban en "
                      "GitHub", self.log())
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_a_short_list_is_shown_whole_and_a_long_one_is_cut(self):
        self.assertEqual(publicar._muestra([]), "")
        self.assertEqual(publicar._muestra(["a", "b"]), "a, b")
        seis = ["a", "b", "c", "d", "e", "f"]
        self.assertEqual(publicar._muestra(seis), "a, b, c, d, e, f")
        self.assertEqual(publicar._muestra(seis + ["g", "h"]),
                         "a, b, c, d, e, f y 2 más")
        self.assertEqual(publicar._muestra(iter(seis), 2), "a, b y 4 más")

    def test_a_pattern_whose_file_cannot_be_looked_at_is_not_a_crash(self):
        write(self.repo, "datos[1].csv", "D\n")
        real = Path.exists

        def exists(ruta: Path, *a: object, **kw: object) -> bool:
            if ruta.name == "datos[1].csv":
                raise OSError(36, "Nombre demasiado largo")
            return real(ruta, *a, **kw)
        with mock.patch.object(Path, "exists", exists):
            r = self.publish(ignore=["datos[1].csv"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertNotIn("tiene comodines", self.log())

    def test_a_pattern_that_looks_like_an_existing_file_is_pointed_out(self):
        write(self.repo, "datos[1].csv", "D\n")
        r = self.publish(ignore=["datos[1].csv"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("«datos[1].csv» tiene comodines", self.log())
        self.assertIn("«/datos\\[1\\].csv»", self.log())
        # Y, tal como avisa, ese patrón no lo excluye.
        self.assertIn("datos[1].csv", remote_files(self.bare))

    def test_big_files_that_lfs_cannot_take_stop_the_publication(self):
        write(self.repo, "grande.bin", b"\x00" * 32)
        hallazgo = {"path": "grande.bin", "size": 200 * 1024 * 1024,
                    "kind": "huge", "reason": "más de 100 MB",
                    "confidence": "alta"}
        antes = snapshot(self.repo)
        with mock.patch.object(publicar, "scan_entries",
                               return_value=([hallazgo], {})), \
                mock.patch.object(publicar, "stats_lines", return_value=[]), \
                mock.patch.object(publicar.lfs, "track", return_value=(
                    [], [("grande.bin", "ya está en un commit anterior")])):
            r = publish(self.job(check=True), self.callbacks(
                ask_review=lambda findings: ("lfs", ["grande.bin"])))
        self.assertEqual(r.status, "error")
        self.assertIn("No puedo subir con Git LFS", r.message)
        self.assertIn("  ⚠ «grande.bin»: ya está en un commit anterior.",
                      self.registro)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(remote_head(self.bare), "")

    def test_the_txt_summary_mentions_binaries_and_unreadable_files(self):
        casos = [({"files": 3, "bytes": 2048, "binaries": 2, "errors": 1},
                  "TXT con 3 archivos (2 binarios, solo mencionados), "
                  "⚠ 1 no se pudieron leer:"),
                 ({"files": 3, "bytes": 2048, "errors": 4},
                  "TXT con 3 archivos, ⚠ 4 no se pudieron leer:"),
                 ({"files": 3, "bytes": 2048, "binaries": 1},
                  "TXT con 3 archivos (1 binarios, solo mencionados):"),
                 ({"files": 3, "bytes": 2048}, "TXT con 3 archivos:")]
        for estadisticas, esperado in casos:
            with self.subTest(estadisticas=estadisticas):
                self.registro.clear()
                with mock.patch.object(publicar, "consolidate_project",
                                       return_value=estadisticas):
                    r = self.publish(consolidate=True)
                self.assertEqual(r.status, "ok", r.message)
                self.assertIn(esperado, self.log())
                self.assertEqual(r.txt_stats, estadisticas)


class WhatIsSaidAboutWhatStaysOut(PublishCase):
    """Lo que el registro cuenta en el paso de exclusiones es lo que se
    lee para saber qué se publica y qué no. Tiene que ser verdad: decir
    «vuelve a publicarse» de lo que no vuelve, o callarlo de lo que sí,
    es dejar a alguien publicar sin saberlo."""

    QUEDAN = "  Quedan fuera de GitHub sin aparecer en el .gitignore: "
    VUELVEN = ("  Vuelve a publicarse lo que dejaban fuera (las quitaste "
               "del cuadro): ")
    QUITADO = ("  Quitado del .gitignore (ahora se excluye en privado, y en "
               "GitHub dejará de verse): ")
    SIGUEN = ("  ℹ Siguen fuera aunque no estén en el cuadro de esta "
              "publicación: ")
    SIN_CAMBIOS = "  Sin cambios: "
    NADA = "  Nada que dejar fuera."
    AVISOS = (QUEDAN, VUELVEN, QUITADO, SIGUEN, SIN_CAMBIOS, NADA)

    def setUp(self) -> None:
        super().setUp()
        write(self.repo, "x.log", "L\n")
        write(self.repo, "secreto.env", "S\n")

    def said(self, **trabajo: object) -> List[str]:
        """Publica y devuelve lo que el paso de exclusiones dijo sobre
        la lista (sus avisos, enteros y en orden)."""
        self.registro.clear()
        r = self.publish(**trabajo)
        self.assertEqual(r.status, "ok", r.message)
        return [linea for linea in self.registro
                if linea.startswith(self.AVISOS)]

    def test_with_nothing_to_leave_out_it_says_so(self) -> None:
        self.assertEqual(self.said(), [self.NADA])

    def test_what_starts_to_stay_out_is_named_once(self) -> None:
        cuadro = ["*.log", "secreto.env"]
        self.assertEqual(self.said(ignore=cuadro),
                         [self.QUEDAN + "*.log, secreto.env."])
        # «secreto.env» existe y es un nombre tal cual: no hay nada que
        # avisar sobre comodines.
        self.assertNotIn("tiene comodines", self.log())
        self.assertEqual(self.said(ignore=cuadro), [
            self.SIN_CAMBIOS + "2 patrón(es) en la lista privada."])
        # Y la segunda vez ya no queda nada que dejar de subir.
        self.assertNotIn("dejan de subirse", self.log())

    def test_what_is_published_again_is_announced(self) -> None:
        self.said(ignore=["*.log", "secreto.env"])
        self.assertEqual(
            self.said(ignore=["*.log"], release=["secreto.env"]),
            [self.VUELVEN + "secreto.env."])
        self.assertIn("secreto.env", remote_files(self.bare))
        self.assertNotIn("x.log", remote_files(self.bare))

    def test_what_stays_out_without_being_in_the_box_is_reminded(
            self) -> None:
        self.said(ignore=["*.log"])
        self.assertEqual(self.said(ignore=[]), [
            self.SIGUEN + "*.log. Para volver a publicarlas, quítalas del "
            "cuadro de ese proyecto y publícalo desde el formulario."])
        self.assertNotIn("x.log", remote_files(self.bare))

    def test_what_moves_from_the_gitignore_to_the_private_list_is_told(
            self) -> None:
        write(self.repo, ".gitignore", "*.tmp\n*.log\n")
        self.said(ignore=["*.log"])
        self.assertEqual(self.said(ignore=["*.log", "*.tmp"]), [
            self.QUEDAN + "*.tmp.",
            self.QUITADO + "*.tmp."])


# ------------------------------------------------------------------ #
#  La revisión de seguridad                                           #
# ------------------------------------------------------------------ #
def finding(ruta: str, clase: str = "secret",
            confianza: str = "alta") -> Dict[str, object]:
    """Un hallazgo de la revisión, como los que da `scan_entries`."""
    return {"path": ruta, "size": 16, "kind": clase,
            "reason": "parece una clave", "confidence": confianza}


class TheSecurityReview(PublishCase):
    """Lo que se hace con lo que encuentra la revisión lo decides tú. Y
    solo se hace eso: ni se pregunta cuando no hay nadie, ni se esconde
    lo que no mandaste esconder, ni se sigue si entretanto pulsaste
    «Detener»."""

    def setUp(self) -> None:
        super().setUp()
        write(self.repo, "secreto.env", "CLAVE=1234\n")

    def reviewed(self, hallazgos: List[Dict[str, object]],
                 ask_review: object = None,
                 cancel: Optional[threading.Event] = None,
                 **trabajo: object) -> publicar.PublishResult:
        """Publica con la revisión encontrando justo esos hallazgos."""
        respuestas = {} if ask_review is None else {"ask_review": ask_review}
        with mock.patch.object(publicar, "scan_entries",
                               return_value=(hallazgos, {})), \
                mock.patch.object(publicar, "stats_lines", return_value=[]):
            return publish(self.job(check=True, **trabajo),
                           self.callbacks(**respuestas), cancel)

    def private_box(self) -> List[str]:
        return list(read_private(str(self.repo)).user)

    def test_in_automatic_mode_nobody_is_asked(self) -> None:
        """Sin nadie delante no se abre ninguna ventana: lo que solo
        «parece» un secreto no detiene la vigilancia, y se sigue."""
        def nadie_contesta(hallazgos: List[dict]) -> tuple:
            raise AssertionError("en automático no se pregunta")
        r = self.reviewed([finding("secreto.env", confianza="baja")],
                          ask_review=nadie_contesta, auto=True)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("  ⚠ 1 aviso(s) poco probables; continúo.",
                      self.registro)
        self.assertIn("secreto.env", remote_files(self.bare))

    def test_stopping_while_the_question_is_open_hides_nothing(self) -> None:
        detener = threading.Event()

        def marcar_y_detener(hallazgos: List[dict]) -> tuple:
            detener.set()
            return "ignore", ["secreto.env"]
        r = self.reviewed([finding("secreto.env")],
                          ask_review=marcar_y_detener, cancel=detener)
        self.assertEqual(r.status, "cancelled", r.message)
        self.assertEqual(self.private_box(), [])
        self.assertEqual(remote_head(self.bare), "")

    def test_continuing_hides_nothing_even_with_something_ticked(self) -> None:
        r = self.reviewed(
            [finding("secreto.env")],
            ask_review=lambda hallazgos: ("continue", ["secreto.env"]))
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.private_box(), [])
        self.assertIn("secreto.env", remote_files(self.bare))
        self.assertIn("  Continuamos sin excluir nada.", self.registro)

    def test_ignoring_what_was_ticked_keeps_it_out_from_now_on(self) -> None:
        r = self.reviewed(
            [finding("secreto.env"), finding("a.txt")],
            ask_review=lambda hallazgos: ("ignore", ["secreto.env"]))
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.private_box(), ["/secreto.env"])
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])
        self.assertIn("  Se excluirán 1 elemento(s), sin escribirlos en el "
                      ".gitignore.", self.registro)

    def test_with_lfs_the_rest_of_what_was_ticked_is_left_out(self) -> None:
        """«Subir con Git LFS» manda por LFS lo que pesa más de 100 MB.
        Lo demás que estuviera marcado (un secreto) se queda fuera, igual
        que con «Ignorar»: no se publica por haber elegido LFS."""
        write(self.repo, "grande.bin", b"\x00" * 32)
        pedidos: List[List[str]] = []

        def por_lfs(carpeta: str, rutas: List[str], *a: object,
                    **kw: object) -> tuple:
            pedidos.append(list(rutas))
            return list(rutas), []
        with mock.patch.object(publicar.lfs, "track", por_lfs):
            r = self.reviewed(
                [finding("grande.bin", clase="huge"), finding("secreto.env")],
                ask_review=lambda hallazgos: ("lfs", ["grande.bin",
                                                      "secreto.env"]))
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(pedidos, [["grande.bin"]])
        self.assertEqual(self.private_box(), ["/secreto.env"])
        self.assertEqual(remote_files(self.bare),
                         ["a.txt", "dir/b.txt", "grande.bin"])


class PreparingTheRepository(PublishCase):

    def test_it_is_tuned_once_it_exists(self) -> None:
        """Con miles de archivos `git status` tarda. Al preparar el
        repositorio se le pide a git que no lo recorra todo cada vez
        (ver `gitspeed`); tiene que ser después de crearlo."""
        afinados: List[tuple] = []

        def tune(carpeta: str, git: Git, log: object) -> List[str]:
            afinados.append((carpeta, (Path(carpeta) / ".git").is_dir()))
            return []
        with mock.patch.object(publicar.gitspeed, "tune", tune):
            r = self.publish()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(afinados, [(str(self.repo), True)])


    def test_without_a_license_it_is_said_once_and_nothing_is_written(
            self) -> None:
        r = self.publish()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(
            self.registro.count("  Sin licencia: no se añade ninguna."), 1)
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])


class TheFirstPublication(PublishCase):
    """La primera vez no hay nada en GitHub con lo que combinar: se dice
    eso, y no se intenta combinar con lo que hubiera quedado de una
    descarga anterior."""

    PRIMERA = "  Primera publicación de esta rama: nada que combinar."

    def publish_first(self, modo: str) -> None:
        r = self.publish(mode=modo)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn(self.PRIMERA, self.registro)
        combinado = [linea for linea in self.registro
                     if "conservando el historial anterior" in linea
                     or "Lo que solo estaba en GitHub se conserva" in linea]
        self.assertEqual(combinado, [])
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])

    def test_as_a_mirror(self) -> None:
        self.publish_first("mirror")

    def test_adding_and_editing(self) -> None:
        self.publish_first("addedit")


class WhenCombiningWithGitHubFails(PublishCase):
    """Publicar sobre algo que GitHub ya tiene pasa por un `git merge`.
    Si falla, se deshace lo que hubiera quedado a medias y se explica
    qué hacer; no se sube nada."""

    NO_PUDE = ("No pude combinar tu carpeta con lo que hay en GitHub.\n"
               "  Prueba con «⬇ Clonar repositorio…» para traerlo primero, "
               "copia ahí tus archivos y vuelve a publicar.")
    QUIEN_ERES = ("Git no sabe quién eres. Completa nombre y correo en "
                  "«Identidad Git».")

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.publish().status, "ok")
        self.en_github = remote_head(self.bare)
        self.otro = self.tmp / "otro-proyecto"
        write(self.otro, "nuevo.txt", "N\n")

    def publish_with_the_merge_failing(self, **salida: str) -> List[str]:
        """Publica la otra carpeta con el `merge` fallando. Devuelve las
        órdenes de git lanzadas desde el merge, en orden."""
        ordenes: List[str] = []

        def el_merge(args: List[str], opciones: dict) -> bool:
            ordenes.append(" ".join(args[:2]))
            return args[:2] == ["merge", "--allow-unrelated-histories"]
        with failing_git(el_merge, code=1, **salida):
            self.resultado = self.publish(folder=str(self.otro))
        desde = ordenes.index("merge --allow-unrelated-histories")
        return ordenes[desde:]

    def test_it_is_undone_explained_and_nothing_is_uploaded(self) -> None:
        ordenes = self.publish_with_the_merge_failing()
        self.assertEqual(self.resultado.status, "error")
        self.assertEqual(self.resultado.message, self.NO_PUDE)
        self.assertEqual(ordenes, ["merge --allow-unrelated-histories",
                                   "merge --abort"])
        self.assertEqual(remote_head(self.bare), self.en_github)

    def test_git_not_knowing_who_you_are_is_what_it_says(self) -> None:
        aviso = "*** Please tell me who you are.\n"
        for por_donde in ("stderr", "stdout"):
            with self.subTest(sale_por=por_donde):
                self.publish_with_the_merge_failing(**{por_donde: aviso})
                self.assertEqual(self.resultado.status, "error")
                self.assertEqual(self.resultado.message, self.QUIEN_ERES)
                self.assertEqual(remote_head(self.bare), self.en_github)


class StoppedBeforeStarting(PublishCase):

    def test_nothing_at_all_is_done(self) -> None:
        detener = threading.Event()
        detener.set()
        r = publish(self.job(), self.callbacks(), detener)
        self.assertEqual((r.status, r.message),
                         ("cancelled",
                          "Publicación detenida. No se ha subido nada."))
        self.assertFalse((self.repo / ".git").exists())
        self.assertEqual(remote_head(self.bare), "")


class WhatYouLeaveOutInThePreview(PublishCase):

    def test_in_automatic_mode_the_preview_is_not_shown(self) -> None:
        def nadie_mira(*cambios: object) -> bool:
            raise AssertionError("en automático no hay vista previa")
        self.assertEqual(self.publish().status, "ok")
        write(self.repo, "nuevo.txt", "N\n")
        r = publish(self.job(preview=True, auto=True),
                    self.callbacks(ask_preview=nadie_mira))
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("  Publicación automática: se omite la vista previa.",
                      self.registro)
        self.assertIn("nuevo.txt", remote_files(self.bare))

    def test_stopping_with_the_preview_open_leaves_nothing_out(self) -> None:
        self.assertEqual(self.publish().status, "ok")
        en_github = remote_head(self.bare)
        write(self.repo, "borrador.txt", "a medias\n")
        detener = threading.Event()

        def marcar_y_detener(*cambios: object) -> publicar.PreviewChoice:
            detener.set()
            return publicar.PreviewChoice(skip_added=["borrador.txt"])
        r = publish(self.job(preview=True),
                    self.callbacks(ask_preview=marcar_y_detener), detener)
        self.assertEqual(r.status, "cancelled", r.message)
        self.assertEqual(list(read_private(str(self.repo)).user), [])
        self.assertEqual(remote_head(self.bare), en_github)
        self.assertIn("borrador.txt",
                      git(self.repo, "ls-files", "--cached").splitlines())

    def test_what_will_not_be_asked_again_is_listed(self) -> None:
        self.assertEqual(self.publish().status, "ok")
        write(self.repo, "borrador.txt", "a medias\n")
        write(self.repo, "nuevo.txt", "N\n")
        r = publish(self.job(preview=True), self.callbacks(
            ask_preview=lambda nuevos, cambiados, borrados, modo:
            publicar.PreviewChoice(skip_added=["borrador.txt"])))
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("  No se volverá a preguntar por ellos (quedan fuera "
                      "sin escribirse en el .gitignore): /borrador.txt.",
                      self.registro)
        self.assertEqual(list(read_private(str(self.repo)).user),
                         ["/borrador.txt"])
        self.assertEqual(remote_files(self.bare),
                         ["a.txt", "dir/b.txt", "nuevo.txt"])


# ------------------------------------------------------------------ #
#  Lo excluido que GitHub también tiene                               #
# ------------------------------------------------------------------ #
class WhatYouKeepOutAndGitHubAlsoHas(PublishCase):
    """En modo agregar/editar se trae lo que solo está en GitHub. Si ahí
    hay un archivo en una ruta donde tú tienes uno excluido, git pisaría
    el tuyo sin avisar: se aparta antes y vuelve después."""

    def setUp(self) -> None:
        super().setUp()
        # GitHub tiene «.env» y «local.cfg» (los publicó otro equipo).
        self.otro = self.tmp / "otro-equipo"
        write(self.otro, ".env", "CLAVE=de-github\n")
        write(self.otro, "local.cfg", "de github\n")
        self.assertEqual(self.publish(folder=str(self.otro)).status, "ok")
        self.en_github = remote_head(self.bare)
        # Tú tienes los tuyos, excluidos.
        write(self.repo, ".env", "CLAVE=mía\n")
        write(self.repo, "local.cfg", "mío\n")
        self.excluidos = [".env", "local.cfg"]

    def set_aside_folders(self) -> List[Path]:
        return sorted((self.repo / ".git").glob("gitpush-apartados-*"))

    def test_yours_come_back_untouched_and_github_keeps_its_own(self):
        antes = snapshot(self.repo)
        r = self.publish(mode="addedit", ignore=self.excluidos)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(subprocess.run(
            ["git", "show", "main:.env"], cwd=self.bare,
            capture_output=True).stdout, b"CLAVE=de-github\n")
        self.assertEqual(self.set_aside_folders(), [])
        copias = backup_branches(self.repo)
        self.assertEqual(len(copias), 1)
        self.assertIn(
            "  🛡 2 archivo(s) tuyos que no se publican también existen en "
            "GitHub (.env, local.cfg): GitHub conserva los suyos y los tuyos "
            f"no se tocan. Copia exacta en «{copias[0]}».", self.registro)

    def test_with_nothing_of_yours_exposed_no_copy_is_made(self):
        """Apartar (y la copia de antes) es para lo tuyo que GitHub
        también tiene. Si no hay nada así, no se hace ni lo uno ni lo
        otro: una rama de respaldo en cada publicación sería ruido."""
        for nombre in self.excluidos:
            (self.repo / nombre).unlink()
        r = self.publish(mode="addedit", ignore=self.excluidos)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(backup_branches(self.repo), [])
        self.assertEqual(self.set_aside_folders(), [])
        self.assertEqual([linea for linea in self.registro if "🛡" in linea],
                         [])

    @unittest.skipUnless(OWN_GLOBAL_CONFIG, "hace falta git 2.32 o posterior")
    def test_without_an_identity_in_the_form_the_copy_uses_git_s(self):
        ya = "[user]\n\tname = Ya Configurada\n\temail = ya@x.y\n"
        with self.own_global_config(ya):
            r = self.publish(mode="addedit", ignore=self.excluidos,
                             user="", email="")
        self.assertEqual(r.status, "ok", r.message)
        copias = backup_branches(self.repo)
        self.assertEqual(len(copias), 1)
        self.assertEqual(git(self.repo, "log", "-1", "--format=%an <%ae>",
                             copias[0]).strip(), "Ya Configurada <ya@x.y>")

    def test_a_set_aside_folder_that_cannot_be_removed_is_no_failure(self):
        """Con todo devuelto a su sitio, la carpeta donde se apartó ya no
        tiene nada. Si no se deja borrar, la publicación no falla."""
        real = shutil.rmtree

        def rmtree(ruta: str, ignore_errors: bool = False,
                   **mas: object) -> None:
            if "gitpush-apartados-" in os.fspath(ruta) and not ignore_errors:
                raise PermissionError(13, "en uso por otro programa")
            real(ruta, ignore_errors=ignore_errors, **mas)
        antes = snapshot(self.repo)
        with mock.patch.object(shutil, "rmtree", rmtree):
            r = self.publish(mode="addedit", ignore=self.excluidos)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(self.repo), antes)

    def test_if_one_cannot_be_set_aside_nothing_is_published(self):
        antes = snapshot(self.repo)
        real = os.rename

        def rename(origen: str, destino: str) -> None:
            if os.path.basename(os.fspath(origen)) == "local.cfg":
                raise PermissionError(13, "Acceso denegado")
            real(origen, destino)
        with mock.patch.object(os, "rename", rename):
            r = self.publish(mode="addedit", ignore=self.excluidos)
        self.assertEqual(r.status, "error")
        self.assertEqual(
            r.message,
            "No pude apartar «local.cfg» para protegerlo durante la "
            "combinación (Acceso denegado). No he subido nada; ciérralo si "
            "está abierto en otro programa y vuelve a intentarlo.")
        self.assertEqual(remote_head(self.bare), self.en_github)
        # El que ya se había apartado ha vuelto, y hay copia de los dos.
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(self.set_aside_folders(), [])
        ramas = backup_branches(self.repo)
        self.assertEqual(len(ramas), 1)
        self.assertEqual(show(self.repo, ramas[0], ".env"), b"CLAVE=m\xc3\xada\n")
        self.assertEqual(show(self.repo, ramas[0], "local.cfg"), "mío\n".encode())

    def test_a_folder_from_github_in_its_place_leaves_yours_set_aside(self):
        # GitHub tiene «datos/tabla.csv»; tú, un ARCHIVO «datos» excluido.
        write(self.otro, "datos/tabla.csv", "1;2\n")
        self.assertEqual(self.publish(folder=str(self.otro)).status, "ok")
        write(self.repo, "datos", "mi archivo se llama datos\n")
        r = self.publish(mode="addedit", ignore=self.excluidos + ["/datos"])
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("No pude devolver 1 archivo(s) a su sitio", self.log())
        self.assertEqual((self.repo / "datos" / "tabla.csv").read_bytes(),
                         as_git_writes("1;2\n"))
        # El tuyo está intacto donde se apartó, y en la rama de respaldo.
        apartados = self.set_aside_folders()
        self.assertEqual(len(apartados), 1)
        self.assertEqual((apartados[0] / "datos").read_bytes(),
                         b"mi archivo se llama datos\n")
        self.assertIn(str(apartados[0]), self.log())
        ramas = backup_branches(self.repo)
        self.assertEqual(len(ramas), 1)
        self.assertEqual(show(self.repo, ramas[0], "datos"),
                         b"mi archivo se llama datos\n")
        self.assertIn(f"«{ramas[0]}»", self.log())
        # Los que sí podían volver, han vuelto.
        self.assertEqual((self.repo / ".env").read_bytes(), "CLAVE=mía\n".encode())

    @unittest.skipUnless(links_in_git(), "git no saca enlaces en este equipo")
    def test_a_link_from_github_right_where_yours_was_gives_way_to_yours(
            self):
        """En GitHub «ajustes» es un ENLACE a una carpeta; tú tienes un
        ARCHIVO «ajustes» excluido. Al devolverlo se sustituye el enlace
        mismo (no se escribe a través de él): el tuyo vuelve a su sitio y
        donde apuntaba el enlace no cambia nada."""
        fuera = self.tmp / "donde-apunta-el-enlace"
        fuera.mkdir()
        os.symlink(str(fuera), str(self.otro / "ajustes"))
        git(self.otro, "add", "ajustes")
        self.assertEqual(self.publish(folder=str(self.otro)).status, "ok")
        write(self.repo, "ajustes", "mis ajustes\n")
        r = self.publish(mode="addedit", ignore=self.excluidos + ["/ajustes"])
        self.assertEqual(r.status, "ok", r.message)
        mio = self.repo / "ajustes"
        self.assertFalse(mio.is_symlink())
        self.assertEqual(mio.read_bytes(), b"mis ajustes\n")
        self.assertEqual(os.listdir(fuera), [])
        self.assertNotIn("No pude devolver", self.log())
        self.assertEqual(self.set_aside_folders(), [])

    @unittest.skipUnless(links_in_git(), "git no saca enlaces en este equipo")
    def test_a_link_from_github_in_its_place_is_never_written_through(self):
        # En GitHub «privado» es un ENLACE a una carpeta de fuera; tú
        # tienes una carpeta «privado» con un archivo excluido dentro.
        # Devolverlo «a su sitio» lo dejaría donde apunte el enlace, que
        # lo elige el repositorio y no tú.
        fuera = self.tmp / "donde-apunta-el-enlace"
        fuera.mkdir()
        os.symlink(str(fuera), str(self.otro / "privado"))
        git(self.otro, "add", "privado")
        self.assertEqual(self.publish(folder=str(self.otro)).status, "ok")
        write(self.repo, "privado/claves.txt", "MIS CLAVES\n")
        r = self.publish(mode="addedit",
                         ignore=self.excluidos + ["/privado/"])
        self.assertEqual(os.listdir(fuera), [])
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("No pude devolver 1 archivo(s) a su sitio", self.log())
        apartados = self.set_aside_folders()
        self.assertEqual(len(apartados), 1)
        self.assertEqual((apartados[0] / "privado" / "claves.txt")
                         .read_bytes(), b"MIS CLAVES\n")
        ramas = backup_branches(self.repo)
        self.assertEqual(show(self.repo, ramas[0], "privado/claves.txt"),
                         b"MIS CLAVES\n")
        # Y, por supuesto, tus claves no han llegado a GitHub.
        self.assertNotIn("privado/claves.txt", remote_files(self.bare))


# ------------------------------------------------------------------ #
#  Varias carpetas                                                    #
# ------------------------------------------------------------------ #
class SeveralFoldersAtOnce(PublishCase):

    def test_no_folders_means_no_results(self):
        self.assertEqual(publish_many([]), [])

    def test_stopped_before_starting_touches_none_of_them(self):
        otra = self.tmp / "otra"
        write(otra, "x.txt", "X\n")
        otro_remoto = init_bare(self.tmp, "remote2")
        trabajos = [self.job(), self.job(folder=str(otra), url=otro_remoto),
                    self.job(folder=str(otra))]
        detener = threading.Event()
        detener.set()
        resultados = publish_many(trabajos, cancel=detener)
        self.assertEqual([r.status for r in resultados], ["cancelled"] * 3)
        self.assertEqual({r.message for r in resultados},
                         {"Publicación detenida."})
        self.assertEqual([r.job for r in resultados], trabajos)
        for carpeta in (self.repo, otra):
            self.assertFalse((carpeta / ".git").exists())
        self.assertEqual(remote_head(self.bare), "")
        self.assertEqual(remote_head(otro_remoto), "")

    def test_each_result_comes_back_in_the_order_it_was_asked(self):
        otra = self.tmp / "otra"
        write(otra, "x.txt", "X\n")
        otro_remoto = init_bare(self.tmp, "remote2")
        trabajos = [self.job(folder=str(otra), url=otro_remoto), self.job()]
        vistos: Dict[str, int] = {}

        def callbacks_for(job: PublishJob) -> Callbacks:
            vistos[job.folder] = vistos.get(job.folder, 0) + 1
            return Callbacks()
        resultados = publish_many(trabajos, callbacks_for=callbacks_for)
        self.assertEqual([r.status for r in resultados], ["ok", "ok"])
        self.assertEqual([r.job for r in resultados], trabajos)
        self.assertEqual(vistos, {str(otra): 1, str(self.repo): 1})
        self.assertEqual(remote_files(otro_remoto), ["x.txt"])
        self.assertEqual(remote_files(self.bare), ["a.txt", "dir/b.txt"])


if __name__ == "__main__":
    unittest.main()
