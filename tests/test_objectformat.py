# -*- coding: utf-8 -*-
"""SHA-1 o SHA-256: averiguar el formato de la carpeta y el de GitHub, y
reconocer los errores de formatos distintos (ver `core.objectformat`).

El fallo de la 3.9.6 empezó aquí: `git fetch` dijo «mismatched
algorithms: client sha1; server sha256» y la app lo tomó por «la rama aún
no existe». Estas pruebas fijan que ese texto, y los demás que git usa
para lo mismo, se reconocen; que el formato de GitHub se averigua también
con el repositorio vacío (cuando no hay identificadores que medir); y que
solo cuenta lo que el SERVIDOR anuncia, no lo que el cliente repite.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.fakegithub import token_like
from tests.gitenv import HAVE_GIT, commit_all, git, init_bare, init_repo

from gitpush_studio.core import objectformat
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.objectformat import (SHA1, SHA256, FormatMismatch,
                                              capability_format, describe,
                                              format_of_oid, hash_problem,
                                              listed_format, local_format,
                                              mismatch_explanation,
                                              mismatch_in, probe_remote,
                                              split_trace)

OID_SHA1 = "1c469e1b950819380dbb8a7c5c505c1dee16e69a"
OID_SHA256 = ("11df7c8050a1a75edbadfe0591eeffb7959255a11b7dce62300bbe7b211deedb")

# Lo que escribió git para el usuario (Git para Windows 2.53, 16/12/2026).
USER_FETCH = ("$ git fetch origin refs/heads/main\n"
              "fatal: mismatched algorithms: client sha1; server sha256")
# Un `git push` al mismo repositorio vacío (por el transporte local).
PUSH_TO_EMPTY = ("fatal: mismatched algorithms: client sha1; server sha256\n"
                 "warning: push negotiation failed; proceeding anyway with "
                 "push\nfatal: the receiving end does not support this "
                 "repository's hash algorithm")


def trace_line(identity, direction, payload):
    """Una línea de GIT_TRACE_PACKET como las escribe git."""
    return (f"21:09:39.123456 pkt-line.c:85          packet:  {identity:>12}"
            f"{direction} {payload}")


class OidAndNamesTests(unittest.TestCase):

    def test_the_length_of_an_identifier_says_its_format(self):
        self.assertEqual(format_of_oid(OID_SHA1), SHA1)
        self.assertEqual(format_of_oid(OID_SHA256), SHA256)
        self.assertEqual(format_of_oid(OID_SHA1.upper()), SHA1)
        self.assertEqual(format_of_oid("  " + OID_SHA256 + "\n"), SHA256)

    def test_anything_else_is_no_format(self):
        for texto in ("", "abc", OID_SHA1[:-1], OID_SHA1 + "0",
                      "z" * 40, "g" * 64, None):
            with self.subTest(texto=texto):
                self.assertEqual(format_of_oid(texto), "")

    def test_formats_are_shown_with_their_usual_names(self):
        self.assertEqual(describe(SHA1), "SHA-1")
        self.assertEqual(describe(SHA256), "SHA-256")
        self.assertEqual(describe("otro"), "otro")


class TraceTests(unittest.TestCase):

    def test_only_trace_lines_are_split_off(self):
        traza = trace_line("git", "<", "object-format=sha256")
        stderr = "\n".join([traza, "fatal: the remote end hung up"])
        dentro, fuera = split_trace(stderr)
        self.assertEqual(dentro, traza)
        self.assertEqual(fuera, "fatal: the remote end hung up")

    def test_the_server_announcement_is_read(self):
        traza = "\n".join([
            trace_line("git", "<", "version 2"),
            trace_line("git", "<", "agent=git/github-a1b2c3"),
            trace_line("git", "<", "ls-refs=unborn"),
            trace_line("git", "<", "object-format=sha256"),
            trace_line("git", "<", "0000"),
        ])
        self.assertEqual(capability_format(traza), SHA256)

    def test_what_the_client_sends_does_not_count(self):
        """El cliente repite «object-format=…» con el SUYO al pedir: si
        contara, una carpeta SHA-1 creería que GitHub también lo es."""
        traza = "\n".join([
            trace_line("git", ">", "object-format=sha1"),
            trace_line("ls-remote", ">", "object-format=sha1"),
            trace_line("git", "<", "object-format=sha256"),
        ])
        self.assertEqual(capability_format(traza), SHA256)
        solo_enviado = trace_line("git", ">", "object-format=sha256")
        self.assertEqual(capability_format(solo_enviado), "")

    def test_the_announcement_inside_a_v0_ref_line(self):
        """Protocolo antiguo: las capacidades van tras un NUL (que la traza
        escribe como «\\0») en la primera línea de referencias."""
        linea = trace_line("git", "<", OID_SHA256 + " HEAD\\0multi_ack "
                           "object-format=sha256 agent=git/2.53")
        self.assertEqual(capability_format(linea), SHA256)

    def test_listed_identifiers(self):
        self.assertEqual(listed_format(f"{OID_SHA256}\tHEAD\n"), SHA256)
        self.assertEqual(listed_format(f"{OID_SHA1}\trefs/heads/main\n"),
                         SHA1)
        self.assertEqual(listed_format(""), "")
        self.assertEqual(listed_format("basura\n\n"), "")


class MismatchTextTests(unittest.TestCase):

    def test_the_users_fetch_error_is_recognized(self):
        o = USER_FETCH.lower()
        self.assertEqual(mismatch_in(o), (SHA1, SHA256))
        self.assertTrue(hash_problem(o))

    def test_every_wording_git_uses_for_it(self):
        for texto in (PUSH_TO_EMPTY,
                      "fatal: the receiving end does not support this "
                      "repository's hash algorithm",
                      "fatal: the server does not support algorithm 'sha256'",
                      "fatal: mismatched object format: client sha256"):
            with self.subTest(texto=texto):
                self.assertTrue(hash_problem(texto.lower()))

    def test_ordinary_failures_are_not_a_format_problem(self):
        for texto in ("fatal: couldn't find remote ref refs/heads/main",
                      "remote: repository not found.",
                      "fatal: authentication failed for 'https://…'",
                      " ! [rejected]        main -> main (fetch first)",
                      ""):
            with self.subTest(texto=texto):
                self.assertFalse(hash_problem(texto))
                self.assertIsNone(mismatch_in(texto))

    def test_the_explanation_names_both_formats_when_known(self):
        frase = mismatch_explanation(SHA1, SHA256)
        self.assertIn("GitHub usa SHA-256", frase)
        self.assertIn("carpeta SHA-1", frase)
        generica = mismatch_explanation()
        self.assertIn("SHA-1 y SHA-256", generica)
        # Con datos que no son un par de formatos distintos, la genérica.
        self.assertEqual(mismatch_explanation(SHA1, SHA1), generica)
        self.assertEqual(mismatch_explanation("md5", SHA256), generica)

    def test_what_was_found_cannot_change_on_the_way(self):
        import dataclasses
        sondeo = objectformat.RemoteFormat(SHA256, True, "")
        pregunta = FormatMismatch(folder="/tmp/p", url="u", local=SHA1,
                                  remote=SHA256)
        for objeto, campo in ((sondeo, "format"), (pregunta, "remote")):
            with self.subTest(tipo=type(objeto).__name__):
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(objeto, campo, SHA1)

    def test_the_question_never_shows_credentials(self):
        token = token_like()
        pregunta = FormatMismatch(folder="/tmp/p",
                                  url=f"https://yo:{token}@github.com/a/b.git",
                                  local=SHA1, remote=SHA256)
        self.assertNotIn(token, pregunta.web)
        self.assertIn("github.com/a/b", pregunta.web)
        self.assertEqual(pregunta.explanation(),
                         mismatch_explanation(SHA1, SHA256))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class LocalFormatTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git = Git()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sha1_and_sha256_folders(self):
        viejo = init_repo(self.tmp / "a", object_format=SHA1)
        self.assertEqual(local_format(self.git, viejo), SHA1)
        nuevo = init_repo(self.tmp / "b", object_format=SHA256)
        self.assertEqual(local_format(self.git, nuevo), SHA256)

    def test_a_folder_git_cannot_read_is_an_error_not_sha1(self):
        """«No lo sé» tomado por SHA-1 podría llevar a convertir lo que no
        hace falta."""
        suelta = self.tmp / "sin-repo"
        suelta.mkdir()
        with self.assertRaises(StepError) as cm:
            local_format(self.git, str(suelta))
        self.assertIn("No pude leer el repositorio de la carpeta",
                      str(cm.exception))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ProbeTests(unittest.TestCase):
    """Repositorios «bare» locales hacen de GitHub (el protocolo es el
    mismo; por https lo que cambia es solo el transporte)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git = Git()
        self.folder = str(self.tmp)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def with_commit(self, bare, fmt):
        semilla = init_repo(self.tmp / f"semilla-{fmt}", object_format=fmt)
        (Path(semilla) / "LICENSE").write_text("MIT\n", encoding="utf-8")
        commit_all(semilla, "Initial commit")
        git(semilla, "push", "-q", bare, "main")

    def test_an_empty_sha256_repository(self):
        """El caso que no se puede medir: sin commits no hay
        identificadores, y solo queda lo que el servidor anuncia."""
        bare = init_bare(self.tmp, "vacio256", object_format=SHA256)
        sondeo = probe_remote(self.git, bare, self.folder)
        self.assertTrue(sondeo.reached)
        self.assertEqual(sondeo.format, SHA256)

    def test_an_empty_sha1_repository(self):
        bare = init_bare(self.tmp, "vacio1", object_format=SHA1)
        sondeo = probe_remote(self.git, bare, self.folder)
        self.assertTrue(sondeo.reached)
        self.assertEqual(sondeo.format, SHA1)

    def test_repositories_with_commits(self):
        for fmt in (SHA1, SHA256):
            with self.subTest(formato=fmt):
                bare = init_bare(self.tmp, f"lleno-{fmt}", object_format=fmt)
                self.with_commit(bare, fmt)
                self.assertEqual(probe_remote(self.git, bare,
                                              self.folder).format, fmt)

    def test_the_trace_never_reaches_the_console(self):
        vistos = []
        g = Git(log=lambda texto, tag="dim": vistos.append(texto))
        bare = init_bare(self.tmp, "callado", object_format=SHA256)
        probe_remote(g, bare, self.folder)
        self.assertFalse(any("packet:" in v for v in vistos), vistos)

    def test_an_unreachable_repository_is_unknown_not_sha1(self):
        sondeo = probe_remote(self.git, str(self.tmp / "no-existe.git"),
                              self.folder)
        self.assertFalse(sondeo.reached)
        self.assertEqual(sondeo.format, "")
        # Lo que dijo git, tal cual: con eso se reconoce después un fallo de
        # credenciales (y se reintenta sin el token).
        self.assertIn("does not appear to be a git repository", sondeo.output)
        self.assertNotIn("packet:", sondeo.output)

    def test_a_url_that_looks_like_an_option_is_never_run(self):
        """Una «URL» que empieza por «-» sería una opción de git (por
        ejemplo, --upload-pack=ORDEN ejecuta esa orden)."""
        from unittest import mock
        llamadas = []

        def apunta(gself, args, *a, **kw):
            llamadas.append(list(args))
            raise AssertionError("no debía llamarse a git")
        with mock.patch.object(Git, "run", apunta):
            for url in ("", "--upload-pack=touch /tmp/x", "-c"):
                with self.subTest(url=url):
                    sondeo = probe_remote(self.git, url, self.folder)
                    self.assertFalse(sondeo.reached)
                    self.assertEqual(sondeo.format, "")
        self.assertEqual(llamadas, [])

    def test_without_a_readable_trace_the_branches_tell(self):
        """Otro git que no escriba la traza como se espera: con ramas, el
        largo de sus identificadores sigue diciendo el formato."""
        bare = init_bare(self.tmp, "sin-head", object_format=SHA256)
        self.with_commit(bare, SHA256)
        git(bare, "symbolic-ref", "HEAD", "refs/heads/no-existe")
        real = Git.run

        def sin_traza(gself, args, *a, **kw):
            p = real(gself, args, *a, **kw)
            return subprocess.CompletedProcess(p.args, p.returncode,
                                               p.stdout, "")
        from unittest import mock
        with mock.patch.object(Git, "run", sin_traza):
            sondeo = probe_remote(self.git, bare, self.folder)
        self.assertEqual(sondeo.format, SHA256)

    def test_a_timeout_is_unknown(self):
        from unittest import mock

        def tarda(gself, args, *a, **kw):
            raise StepError("El comando tardó demasiado: git ls-remote")
        with mock.patch.object(Git, "run", tarda):
            sondeo = probe_remote(self.git, "https://github.com/a/b",
                                  self.folder)
        self.assertEqual((sondeo.format, sondeo.reached), ("", False))


class ModuleTests(unittest.TestCase):

    def test_git_can_import_this_module_without_a_cycle(self):
        """`git` usa este módulo para explicar sus errores: si este
        importara `git` al cargarse, ninguno de los dos cargaría."""
        self.assertFalse(hasattr(objectformat, "Git"))


if __name__ == "__main__":
    unittest.main()
