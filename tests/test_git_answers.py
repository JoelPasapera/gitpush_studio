# -*- coding: utf-8 -*-
"""«No lo sé» no es «no»: lo que se hace cuando git no contesta.

Muchas decisiones salen de una pregunta a git: ¿existe esta rama?,
¿qué archivos casan con lo que mandaste excluir?, ¿qué cambiaría en
GitHub? Si git falla al contestar (el índice bloqueado por otro
programa, el disco lleno) hay dos formas de equivocarse, y una es mucho
peor que la otra: tomar el fallo por una respuesta («no existe», «no
hay ninguno», «no cambia nada») y seguir adelante.

Aquí se comprueba, pregunta por pregunta, que eso no pasa. Los barridos
de `test_git_faults` y `test_git_faults_publish` comprueban lo mismo
con las operaciones enteras; estas pruebas dicen además qué mensaje se
da y dejan cada pregunta defendida por separado.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import List
from unittest import mock

from tests.gitenv import (GIT_FATAL, HAVE_GIT, failing_git, git, init_bare,
                          init_repo)
from tests.test_backups import backup_branches, commit, rev, snapshot, write

from gitpush_studio.core import history
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.publish import PublishJob, publish


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class RepoCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Path(init_repo(self.tmp / "r"))
        write(self.repo, "a.txt", "A\n")
        self.head = commit(self.repo, "primera")
        self.g = Git()


class WhichCommitIsThis(RepoCase):
    """`Git.sha`: el identificador, "" si eso no existe, y un error si
    git no pudo contestar."""

    def test_what_exists_has_its_id(self):
        self.assertEqual(self.g.sha(self.repo), self.head)
        self.assertEqual(self.g.sha(self.repo, "refs/heads/main"), self.head)

    def test_what_does_not_exist_is_an_empty_answer(self):
        self.assertEqual(self.g.sha(self.repo, "refs/heads/no-existe"), "")
        self.assertEqual(self.g.sha(self.repo, "FETCH_HEAD^{commit}"), "")
        nuevo = Path(init_repo(self.tmp / "sin-commits"))
        self.assertEqual(self.g.sha(nuevo), "")
        self.assertEqual(self.g.sha(nuevo, "HEAD^{tree}"), "")

    def test_a_git_that_fails_is_an_error_not_an_empty_answer(self):
        with failing_git(["rev-parse", "--verify", "-q"], code=GIT_FATAL):
            with self.assertRaises(StepError) as error:
                self.g.sha(self.repo)
        self.assertEqual(str(error.exception),
                         "Falló: git rev-parse --verify -q HEAD")

    def test_a_folder_that_is_not_a_repository_is_an_error_too(self):
        suelta = self.tmp / "suelta"
        suelta.mkdir()
        with self.assertRaises(StepError):
            self.g.sha(suelta)

    def test_any_other_exit_code_is_a_failure(self):
        for codigo in (2, 127, 129, -9):
            with self.subTest(codigo=codigo):
                with failing_git(["rev-parse"], code=codigo):
                    with self.assertRaises(StepError):
                        self.g.sha(self.repo)


class WhatWouldBeUploaded(RepoCase):
    """Las preguntas con las que se decide qué NO se sube."""

    def test_asking_what_git_add_would_take_never_gives_half_an_answer(self):
        nombres = [f"n{i:03}.env" for i in range(150)]
        for nombre in nombres:
            write(self.repo, nombre, "x\n")
        self.assertEqual(sorted(self.g.addable_among(self.repo, nombres)),
                         nombres)
        # La pregunta va en dos tandas (100 y 50). Si falla la segunda,
        # no vale contestar con los 100 primeros.
        tandas: List[List[str]] = []
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if "--exclude-standard" in args:
                tandas.append(list(args))
                if len(tandas) == 2:
                    return subprocess.CompletedProcess(args, GIT_FATAL,
                                                       b"", b"")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            respuesta = self.g.addable_among(self.repo, nombres)
        self.assertEqual(len(tandas), 2)
        self.assertIsNone(respuesta)

    def test_no_paths_to_ask_about_is_simply_none_of_them(self):
        self.assertEqual(self.g.addable_among(self.repo, []), [])

    def test_what_matches_the_box_is_what_git_says(self):
        write(self.repo, "claves.env", "CLAVE=1\n")
        write(self.repo, "notas.txt", "N\n")
        git(self.repo, "add", "-f", "claves.env")
        write(self.repo, "otra.env", "CLAVE=2\n")
        self.assertEqual(self.g.tracked_matching(self.repo, ["*.env"]),
                         ["claves.env"])
        self.assertEqual(self.g.untracked_matching(self.repo, ["*.env"]),
                         ["otra.env"])

    def test_no_patterns_match_nothing_without_asking_git(self):
        preguntas: List[List[str]] = []
        with failing_git(["ls-files"], code=GIT_FATAL, seen=preguntas):
            for patrones in ([], None, ["", "   "]):
                with self.subTest(patrones=patrones):
                    self.assertEqual(
                        self.g.tracked_matching(self.repo, patrones), [])
                    self.assertEqual(
                        self.g.untracked_matching(self.repo, patrones), [])
        self.assertEqual(preguntas, [])

    def test_not_being_able_to_ask_is_told_apart_from_nothing_matches(self):
        write(self.repo, "otra.env", "CLAVE=2\n")
        # Git falla.
        with failing_git(["ls-files"], code=GIT_FATAL):
            self.assertIsNone(self.g.tracked_matching(self.repo, ["*.env"]))
            self.assertIsNone(self.g.untracked_matching(self.repo,
                                                        ["*.env"]))
        # No se puede ni escribir el archivo con los patrones.
        sin_sitio = OSError(28, "No queda espacio en el dispositivo")
        with mock.patch.object(tempfile, "mkstemp", side_effect=sin_sitio):
            self.assertIsNone(self.g.tracked_matching(self.repo, ["*.env"]))
            self.assertIsNone(self.g.untracked_matching(self.repo,
                                                        ["*.env"]))

    def test_a_patterns_file_that_cannot_be_removed_does_not_change_it(self):
        write(self.repo, "otra.env", "CLAVE=2\n")
        git(self.repo, "add", "-f", "a.txt")
        temporales: List[str] = []
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.path.basename(os.fspath(ruta)).startswith("gpignore-"):
                temporales.append(os.fspath(ruta))
                raise PermissionError(13, "en uso por otro programa")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            self.assertEqual(self.g.tracked_matching(self.repo, ["a.*"]),
                             ["a.txt"])
            self.assertEqual(self.g.untracked_matching(self.repo, ["*.env"]),
                             ["otra.env"])
        self.assertEqual(len(temporales), 2)
        for ruta in temporales:
            real(ruta)

    def test_the_preview_is_not_skipped_when_git_cannot_compute_it(self):
        write(self.repo, "nuevo.txt", "N\n")
        git(self.repo, "add", "-A")
        self.assertEqual(self.g.diff_vs_remote(self.repo, False),
                         (["a.txt", "nuevo.txt"], [], []))
        for existe, orden in ((True, ["diff", "--cached"]),
                              (False, ["ls-files", "--cached"])):
            with self.subTest(remoto=existe):
                with failing_git(orden, code=GIT_FATAL):
                    with self.assertRaises(StepError) as error:
                        self.g.diff_vs_remote(self.repo, existe)
                self.assertIn("No pude calcular qué cambiaría en GitHub",
                              str(error.exception))
                self.assertIn("No he subido nada", str(error.exception))


class IsItABackup(RepoCase):
    """Un respaldo se recupera SIN commit; una versión, con commit. Si un
    respaldo se tomara por versión, lo que guardaba sin publicar (un .env
    ignorado) quedaría en un commit y saldría en la siguiente
    publicación."""

    def setUp(self) -> None:
        super().setUp()
        write(self.repo, "borrador.env", "CLAVE=sin publicar\n")
        self.respaldo = self.g.backup(self.repo)
        (self.repo / "borrador.env").unlink()

    def test_only_a_branch_with_the_backup_name_is_one(self):
        self.assertTrue(history.is_backup_branch(self.g, self.repo,
                                                 self.respaldo))
        self.assertFalse(history.is_backup_branch(self.g, self.repo,
                                                  "respaldo-que-no-existe"))
        git(self.repo, "tag", "respaldo-etiqueta", self.head)
        self.assertFalse(history.is_backup_branch(self.g, self.repo,
                                                  "respaldo-etiqueta"))

    def test_other_names_are_not_even_asked_about(self):
        preguntas: List[List[str]] = []
        with failing_git(["rev-parse"], code=GIT_FATAL, seen=preguntas):
            for nombre in ("main", self.head, "", "otra-rama"):
                self.assertFalse(history.is_backup_branch(self.g, self.repo,
                                                          nombre))
        self.assertEqual(preguntas, [])

    def test_a_git_that_cannot_tell_stops_instead_of_guessing(self):
        antes = snapshot(self.repo)
        ramas = backup_branches(self.repo)
        registro: List[str] = []

        def apuntar(texto: str, tag: str = "dim") -> None:
            registro.append(texto)
        pregunta = ["rev-parse", "--verify", "-q",
                    "refs/heads/" + self.respaldo]
        with failing_git(pregunta, code=GIT_FATAL):
            r = history.restore(self.repo, self.respaldo, log=apuntar)
        self.assertEqual(r.status, "error")
        self.assertEqual(r.message, "Falló: git " + " ".join(pregunta))
        self.assertEqual(registro, ["✖ " + r.message])
        # Ni commit, ni archivos, ni otro respaldo.
        self.assertEqual(rev(self.repo), self.head)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(backup_branches(self.repo), ramas)
        # Sin registro donde escribir, el resultado es el mismo.
        with failing_git(pregunta, code=GIT_FATAL):
            r = history.restore(self.repo, self.respaldo)
        self.assertEqual(r.status, "error")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class WhatWasExcludedStaysOut(unittest.TestCase):
    """Publicar con algo excluido cuando git no consigue excluirlo: no se
    sube nada, y se dice por qué."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.github = init_bare(self.tmp, "github")
        self.carpeta = self.tmp / "proyecto"
        write(self.carpeta, "a.txt", "A\n")
        write(self.carpeta, "claves.env", "CLAVE=publicada por descuido\n")
        primera = publish(self.job())
        self.assertEqual(primera.status, "ok", primera.message)
        self.en_github = git(self.github, "rev-parse", "main").strip()
        write(self.carpeta, "claves.env", "CLAVE=la nueva\n")
        write(self.carpeta, ".gitignore", "!rebelde.env\n")
        write(self.carpeta, "rebelde.env", "OTRA=tampoco\n")

    def job(self, **cambios: object) -> PublishJob:
        datos = dict(folder=str(self.carpeta), url=self.github, user="T",
                     email="t@x.y", preview=False, check=False)
        datos.update(cambios)
        return PublishJob(**datos)

    def assert_nothing_uploaded(self, resultado: object, texto: str) -> None:
        self.assertEqual(resultado.status, "error", resultado.message)
        self.assertIn(texto, resultado.message)
        self.assertIn("no he subido nada", resultado.message)
        self.assertEqual(git(self.github, "rev-parse", "main").strip(),
                         self.en_github)

    def test_a_file_git_cannot_stop_tracking_stops_the_publication(self):
        with failing_git(["--literal-pathspecs", "rm", "-r", "--cached"],
                         code=GIT_FATAL):
            r = publish(self.job(ignore=["claves.env"]))
        self.assert_nothing_uploaded(r, "No pude dejar de rastrear "
                                        "«claves.env» (git falló)")

    def test_the_message_counts_the_rest_of_the_files(self):
        write(self.carpeta, "b.env", "B\n")
        write(self.carpeta, "c.env", "C\n")
        publicado = publish(self.job())
        self.assertEqual(publicado.status, "ok", publicado.message)
        self.en_github = git(self.github, "rev-parse", "main").strip()
        with failing_git(["--literal-pathspecs", "rm", "-r", "--cached"],
                         code=GIT_FATAL):
            r = publish(self.job(ignore=["*.env"]))
        self.assert_nothing_uploaded(r, "No pude dejar de rastrear «b.env» "
                                        "y 3 más (git falló)")

    def test_not_being_able_to_list_what_is_tracked_stops_it_too(self):
        # Qué casa con el cuadro se le pregunta a git; si no contesta, lo
        # compara la aplicación con la lista de lo rastreado. Si esa lista
        # tampoco se puede leer, no se da por vacía.
        with failing_git(["ls-files", "-z", "--cached"], code=GIT_FATAL):
            r = publish(self.job(ignore=["claves.env"]))
        self.assertEqual(r.status, "error", r.message)
        self.assertEqual(r.message, "Falló: git ls-files -z --cached")
        self.assertEqual(git(self.github, "rev-parse", "main").strip(),
                         self.en_github)

    def test_when_only_the_question_fails_the_app_compares_by_itself(self):
        with failing_git(["ls-files", "-z", "--cached", "--ignored"],
                         code=GIT_FATAL):
            r = publish(self.job(ignore=["*.env"]))
        self.assertEqual(r.status, "ok", r.message)
        subidos = git(self.github, "ls-tree", "-r", "--name-only",
                      "main").split()
        self.assertEqual(sorted(subidos), [".gitignore", "a.txt"])

    def test_not_knowing_what_the_box_leaves_out_stops_it_too(self):
        preguntas = (["ls-files", "-z", "--others", "--ignored"],
                     ["--literal-pathspecs", "ls-files", "-z", "--others"])
        for pregunta in preguntas:
            with self.subTest(pregunta=" ".join(pregunta)):
                with failing_git(pregunta, code=GIT_FATAL):
                    r = publish(self.job(ignore=["*.env"]))
                self.assert_nothing_uploaded(
                    r, "No pude comprobar qué deja fuera el cuadro de "
                       "ignorar (git falló)")

    def test_and_when_git_answers_none_of_it_is_uploaded(self):
        r = publish(self.job(ignore=["*.env"]))
        self.assertEqual(r.status, "ok", r.message)
        subidos = git(self.github, "ls-tree", "-r", "--name-only",
                      "main").split()
        self.assertEqual(sorted(subidos), [".gitignore", "a.txt"])


if __name__ == "__main__":
    unittest.main()
