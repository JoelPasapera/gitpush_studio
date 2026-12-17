# -*- coding: utf-8 -*-
"""La interfaz cuando GitHub usa otro formato que la carpeta (SHA-1 /
SHA-256; ver `test_publish_objectformat`).

  · publicar pregunta con una ventana que explica qué cambia y qué no, y
    da la salida que no convierte nada;
  · «Convertir y publicar» convierte y publica; cerrar la ventana o «No
    publicar» no cambia nada (ni la carpeta ni GitHub);
  · detener la publicación mientras pregunta equivale a «no».
"""

import unittest
from pathlib import Path

import tests.tkstub as tkstub

tkstub.install()

from tests.gitenv import (HAVE_GIT, commit_all, git, init_bare,    # noqa: E402
                          init_repo)
from tests.test_convertformat import gitdir_snapshot              # noqa: E402
from tests.test_ui_headless import (HeadlessCase, remote_files,   # noqa: E402
                                    write)

from gitpush_studio.core.objectformat import SHA1, SHA256         # noqa: E402
from gitpush_studio.ui.dialogs import FormatDialog                # noqa: E402


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class FormatQuestionUITests(HeadlessCase):
    """El proyecto ya es un repositorio SHA-1 con un commit; el «GitHub»
    de las pruebas es SHA-256 y tiene solo una licencia."""

    def setUp(self):
        super().setUp()
        init_repo(self.proj, object_format=SHA1)
        commit_all(self.proj, "intento anterior")
        self.github = init_bare(self.tmp, "sha256", object_format=SHA256)
        semilla = init_repo(Path(self.tmp) / "semilla", object_format=SHA256)
        write(semilla, "LICENSE", "MIT\n")
        commit_all(semilla, "Initial commit")
        git(semilla, "push", "-q", self.github, "main")
        self.licencia = git(self.github, "rev-parse", "main").strip()

    def question(self):
        self.fill_form(url=self.github)
        self.app.start_publish()
        tkstub.Scheduler.pump(lambda: isinstance(self.app.controller._dialog,
                                                 FormatDialog))
        return self.app.controller._dialog

    def folder_format(self):
        return git(self.proj, "rev-parse", "--show-object-format").strip()

    def test_the_question_explains_both_formats(self):
        dialogo = self.question()
        self.assertEqual((dialogo.mismatch.local, dialogo.mismatch.remote),
                         (SHA1, SHA256))
        self.assertIn("SHA-256", dialogo.btn_convert.cget("text"))
        dialogo.close()
        self.run_until_idle()

    def test_convert_and_publish(self):
        self.question().finish(True)
        self.run_until_idle()
        self.assertEqual(self.folder_format(), SHA256)
        self.assertIn("index.html", remote_files(self.github))
        self.assertIn(self.licencia, git(self.github, "rev-list", "main"))
        self.assertIn("Convertido", self.console())

    def test_closing_the_question_changes_nothing(self):
        antes = gitdir_snapshot(self.proj)
        self.question().close()
        self.run_until_idle()
        self.assertEqual(self.folder_format(), SHA1)
        self.assertEqual(gitdir_snapshot(self.proj), antes)
        self.assertEqual(git(self.github, "rev-parse", "main").strip(),
                         self.licencia)
        self.assertIn("No se publicó nada", self.console())

    def test_stopping_while_it_asks_is_a_no(self):
        self.question()
        self.app.controller.cancel()
        self.run_until_idle()
        self.assertEqual(self.folder_format(), SHA1)
        self.assertEqual(git(self.github, "rev-parse", "main").strip(),
                         self.licencia)


if __name__ == "__main__":
    unittest.main()
