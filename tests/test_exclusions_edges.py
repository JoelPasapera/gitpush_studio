# -*- coding: utf-8 -*-
"""Lo que no se publica, cuando algo va mal al leerlo o escribirlo.

La regla que se defiende: si no se puede saber qué estaba excluido, NO
se publica. Una lista privada ilegible es para git una lista vacía, y
subiría todo lo que dejaba fuera.

Además, los bordes de leer y escribir esas listas (el bloque privado de
git y el .gitignore) que ninguna prueba ejecutaba.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Callable, List
from unittest import mock

from tests.gitenv import (HAVE_GIT, failing_git, git, init_bare,
                          init_repo)
from tests.test_backups import snapshot, write

from gitpush_studio.core import ignore
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.exclude import (EMPTY, END, START, USER, Private,
                                         exclude_path, read_private,
                                         split_block, write_private)
from gitpush_studio.core.git import Git
from gitpush_studio.core.publish import Callbacks, PublishJob, publish

SECRET_NAME = "claves.env"


def remote_files(bare: str, branch: str = "main") -> List[str]:
    salida = subprocess.run(["git", "ls-tree", "-r", "--name-only", branch],
                            cwd=bare, capture_output=True, text=True, encoding="utf-8").stdout
    return sorted(linea for linea in salida.splitlines() if linea)


def unreadable(suffix: str, when: Callable[[], bool] = lambda: True
               ) -> "mock._patch":
    """Leer un archivo cuya ruta acaba en `suffix` da «permiso denegado»
    (mientras `when()` sea cierto). Lo demás se lee con normalidad."""
    real = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.as_posix().endswith(suffix) and when():
            raise PermissionError(13, "Permiso denegado")
        return real(self)
    return mock.patch.object(Path, "read_bytes", read_bytes)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class AListThatCannotBeRead(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bare = init_bare(self.tmp, "remote")
        self.repo = self.tmp / "proyecto"
        write(self.repo, "a.txt", "A\n")
        write(self.repo, SECRET_NAME, "CLAVE=no-publicar\n")
        r = publish(self.job(ignore=[SECRET_NAME]))
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["a.txt"])
        self.en_github = git(self.bare, "rev-parse", "main").strip()

    def job(self, **kw: object) -> PublishJob:
        base = dict(folder=str(self.repo), url=self.bare, user="T",
                    email="t@x.y", preview=False, check=False)
        base.update(kw)
        return PublishJob(**base)

    def assert_nothing_published(self, r: object, antes: dict) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertIn("No pude leer la lista privada de git", r.message)
        self.assertIn("Permiso denegado", r.message)
        self.assertEqual(git(self.bare, "rev-parse", "main").strip(),
                         self.en_github)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertNotIn(SECRET_NAME,
                         git(self.repo, "ls-files").splitlines())

    def test_publishing_stops_instead_of_uploading_what_was_excluded(self):
        write(self.repo, "a.txt", "A cambiado\n")
        antes = snapshot(self.repo)
        # Sin nada en el cuadro: antes se seguía adelante «sin patrones».
        with unreadable("info/exclude"):
            r = publish(self.job())
        self.assert_nothing_published(r, antes)
        # Con la lista legible de nuevo, todo sigue fuera.
        r = publish(self.job())
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(remote_files(self.bare), ["a.txt"])

    def test_it_also_stops_when_the_review_wants_to_hide_something(self):
        write(self.repo, "otro.env", "CLAVE=tampoco\n")
        antes = snapshot(self.repo)
        revisando: List[bool] = []

        def ask_review(findings: List[dict]) -> tuple:
            revisando.append(True)
            return "ignore", [f["path"] for f in findings]
        hallazgo = {"path": "otro.env", "size": 14, "kind": "secret",
                    "reason": "parece una clave", "confidence": "alta"}
        with mock.patch("gitpush_studio.core.publish.scan_entries",
                        return_value=([hallazgo], {})), \
                mock.patch("gitpush_studio.core.publish.stats_lines",
                           return_value=[]), \
                unreadable("info/exclude", when=lambda: bool(revisando)):
            r = publish(self.job(check=True),
                        Callbacks(ask_review=ask_review))
        self.assertEqual(revisando, [True])
        self.assert_nothing_published(r, antes)

    def test_showing_the_box_gets_an_empty_list_and_no_error(self):
        self.assertEqual(read_private(self.repo).user, (SECRET_NAME,))
        with unreadable("info/exclude"):
            self.assertEqual(read_private(self.repo), EMPTY)
            with self.assertRaises(StepError):
                read_private(self.repo, strict=True)
            with self.assertRaises(StepError):
                write_private(self.repo, Private(("x",), ()))
        # Y no se ha escrito nada encima.
        self.assertEqual(read_private(self.repo).user, (SECRET_NAME,))

    def test_a_list_that_is_not_there_is_just_empty(self):
        (self.repo / ".git" / "info" / "exclude").unlink()
        self.assertEqual(read_private(self.repo, strict=True), EMPTY)

    def test_the_message_says_why_in_the_system_s_own_words(self):
        with unreadable("info/exclude"):
            with self.assertRaises(StepError) as error:
                read_private(self.repo, strict=True)
        self.assertIn("(Permiso denegado)", str(error.exception))
        self.assertNotIn("Errno", str(error.exception))
        # Un error sin explicación del sistema: se dice lo que haya.
        with mock.patch.object(Path, "read_bytes",
                               side_effect=OSError("disco raro")):
            with self.assertRaises(StepError) as error:
                read_private(self.repo, strict=True)
        self.assertIn("(disco raro)", str(error.exception))

    def test_a_missing_folder_for_the_list_is_created(self):
        # Hay repositorios sin «.git/info» (clonados con plantillas
        # propias, o limpiados a mano): la lista se crea igualmente.
        shutil.rmtree(self.repo / ".git" / "info")
        self.assertTrue(write_private(self.repo, Private(("x.txt",), ())))
        self.assertEqual(read_private(self.repo, strict=True).user,
                         ("x.txt",))


class WhereTheListLives(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_folder_that_is_not_a_repository_has_none(self):
        self.assertIsNone(exclude_path(self.tmp))
        self.assertIsNone(exclude_path(self.tmp, Git()))
        self.assertEqual(read_private(self.tmp), EMPTY)
        self.assertEqual(read_private(self.tmp, strict=True), EMPTY)
        with self.assertRaises(StepError) as error:
            write_private(self.tmp, Private(("x",), ()))
        self.assertIn("no es un repositorio", str(error.exception))
        self.assertEqual(os.listdir(self.tmp), [])

    @unittest.skipUnless(HAVE_GIT, "git no disponible")
    def test_a_dot_git_file_git_does_not_understand_has_none(self):
        write(self.tmp, ".git", "esto no es de git\n")
        self.assertIsNone(exclude_path(self.tmp, Git()))
        # Sin a quién preguntar, tampoco se adivina.
        self.assertIsNone(exclude_path(self.tmp))
        with self.assertRaises(StepError):
            write_private(self.tmp, Private(("x",), ()), Git())
        self.assertEqual((self.tmp / ".git").read_bytes(),
                         b"esto no es de git\n")

    def test_a_folder_that_cannot_be_looked_at_has_none(self):
        (self.tmp / ".git").mkdir()
        with mock.patch.object(Path, "is_dir",
                               side_effect=PermissionError(13, "denegado")):
            self.assertIsNone(exclude_path(self.tmp))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class WhenGitSaysWhereTheListLives(unittest.TestCase):
    """Con «.git» como archivo (un submódulo, un árbol de trabajo
    aparte) la carpeta interna está en otro sitio y hay que preguntarle
    a git. Aquí git contesta lo que diga cada prueba (`failing_git` con
    código 0 es «git contesta esto»)."""

    PREGUNTA = ["rev-parse", "--git-path"]

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.carpeta = self.tmp / "proyecto"
        write(self.carpeta, ".git", "gitdir: en otro sitio\n")

    def test_a_relative_answer_is_relative_to_the_folder(self):
        with failing_git(self.PREGUNTA, code=0, stdout="gd/info/exclude\n"):
            self.assertEqual(exclude_path(self.carpeta, Git()),
                             self.carpeta / "gd" / "info" / "exclude")

    def test_an_absolute_answer_is_taken_as_it_is(self):
        lejos = self.tmp / "lejos" / "info" / "exclude"
        with failing_git(self.PREGUNTA, code=0, stdout=f"{lejos}\n"):
            self.assertEqual(exclude_path(self.carpeta, Git()), lejos)

    def test_a_git_that_fails_is_not_believed_whatever_it_prints(self):
        with failing_git(self.PREGUNTA, code=128,
                         stdout="gd/info/exclude\n"):
            self.assertIsNone(exclude_path(self.carpeta, Git()))

    def test_a_git_that_says_nothing_gives_no_place(self):
        with failing_git(self.PREGUNTA, code=0, stdout="\n"):
            self.assertIsNone(exclude_path(self.carpeta, Git()))

    def test_every_folder_missing_on_the_way_is_created(self):
        lejos = self.tmp / "otro" / "sitio" / "info" / "exclude"
        with failing_git(self.PREGUNTA, code=0, stdout=f"{lejos}\n"):
            self.assertTrue(write_private(self.carpeta,
                                          Private(("x.txt",), ()), Git()))
            self.assertEqual(read_private(self.carpeta, Git()).user,
                             ("x.txt",))
        self.assertTrue(lejos.is_file())
        # Y el archivo «.git» de la carpeta sigue siendo el que era.
        self.assertEqual((self.carpeta / ".git").read_bytes(),
                         b"gitdir: en otro sitio\n")


class TheBlockEdges(unittest.TestCase):

    def test_blank_lines_and_stray_comments_inside_are_not_patterns(self):
        texto = "\n".join([START, USER, "", "a.txt", "   ", "# una nota",
                           "b.txt", END, ""])
        antes, privado, despues = split_block(texto)
        self.assertEqual((antes, despues), ("", ""))
        self.assertEqual(privado, Private(("a.txt", "b.txt"), ()))

    def test_lines_before_any_heading_belong_to_the_box(self):
        texto = "\n".join([START, "suelto.txt", USER, "a.txt", END, ""])
        self.assertEqual(split_block(texto)[1].user, ("suelto.txt", "a.txt"))

    @unittest.skipUnless(HAVE_GIT, "git no disponible")
    def test_what_was_there_without_a_final_newline_keeps_its_line(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        repo = Path(init_repo(tmp / "r"))
        for nl in ("\n", "\r\n"):
            with self.subTest(nl=repr(nl)):
                ruta = repo / ".git" / "info" / "exclude"
                ruta.write_bytes(("# mío" + nl + "*.log").encode("utf-8"))
                self.assertTrue(write_private(repo, Private(("x.txt",), ())))
                escrito = ruta.read_bytes().decode("utf-8")
                self.assertEqual(escrito, nl.join(
                    ["# mío", "*.log", START, USER, "x.txt", END]) + nl)
                # Escribir lo mismo otra vez no cambia nada.
                self.assertFalse(write_private(repo, Private(("x.txt",), ())))


class TheGitignoreThatCannotBeRead(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write(self.tmp, ".gitignore", "*.log\nsecreto.txt\n")

    def test_adding_or_removing_lines_stops_and_leaves_it_alone(self):
        antes = (self.tmp / ".gitignore").read_bytes()
        with unreadable(".gitignore"):
            with self.assertRaises(StepError) as al_anadir:
                ignore.append_gitignore(self.tmp, ["nuevo.txt"])
            with self.assertRaises(StepError) as al_quitar:
                ignore.remove_from_gitignore(self.tmp, ["secreto.txt"])
        for error in (al_anadir, al_quitar):
            self.assertIn("No pude leer el .gitignore", str(error.exception))
        self.assertEqual((self.tmp / ".gitignore").read_bytes(), antes)

    def test_reading_its_rules_gives_none(self):
        self.assertEqual(ignore.read_gitignore(self.tmp),
                         ["*.log", "secreto.txt"])
        with mock.patch.object(Path, "read_text",
                               side_effect=PermissionError(13, "denegado")):
            self.assertEqual(ignore.read_gitignore(self.tmp), [])
        self.assertEqual(ignore.read_gitignore(self.tmp / "no-existe"), [])


class TurningAPathIntoAPattern(unittest.TestCase):

    def test_on_windows_the_backslash_is_a_separator(self):
        with mock.patch.object(os, "sep", "\\"):
            self.assertEqual(ignore.anchor_pattern("sub\\datos[1].csv"),
                             "/sub/datos\\[1\\].csv")
        with mock.patch.object(os, "sep", "/"), \
                mock.patch.object(os, "altsep", "\\"):
            self.assertEqual(ignore.anchor_pattern("sub\\x.txt"),
                             "/sub/x.txt")

    @unittest.skipUnless(os.sep == "/", "donde «\\» es un carácter más")
    def test_elsewhere_the_backslash_is_part_of_the_name(self):
        self.assertEqual(ignore.anchor_pattern("raro\\nombre.txt"),
                         "/raro\\\\nombre.txt")

    def test_nothing_gives_nothing(self):
        self.assertEqual(ignore.anchor_pattern(""), "")
        self.assertEqual(ignore.anchor_pattern("\r\n"), "")

    def test_a_trailing_space_survives(self):
        self.assertEqual(ignore.anchor_pattern("informe final "),
                         "/informe final\\ ")


if __name__ == "__main__":
    unittest.main()
