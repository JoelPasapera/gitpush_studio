# -*- coding: utf-8 -*-
"""Lo que solo se puede comprobar en un Windows de verdad.

El resto de la suite simula los fallos de Windows («acceso denegado»,
archivos de solo lectura…) para poder ejecutarse en cualquier sistema.
Estas pruebas no simulan nada: usan el cifrado de Windows y los bloqueos
de archivos reales, así que en Linux y macOS se saltan. Se ejecutan en
el flujo de GitHub Actions (`.github/workflows/pruebas.yml`), que corre
la suite en `windows-latest` en cada cambio.

  · el token se guarda cifrado con DPAPI y vuelve tal cual;
  · un archivo abierto por otro programa no se puede borrar ni
    reemplazar: nada se pierde, y lo que no se pudo hacer se dice;
  · los archivos de solo lectura (los paquetes de git lo son) no dejan
    carpetas temporales a medias;
  · la salida redirigida a un archivo no falla por un símbolo.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fakegithub import token_like
from tests.gitenv import HAVE_GIT, clone, git, init_bare
from tests.test_backups import commit, rev, snapshot, write

from gitpush_studio.core import atomic, safekeeping, secrets, sync
from gitpush_studio.core import snapshot as snapshot_module
from gitpush_studio.core.git import Git
from gitpush_studio.core.publish import PublishJob, publish

WINDOWS = os.name == "nt"


@unittest.skipUnless(WINDOWS, "solo en Windows")
class TheTokenIsEncryptedByWindows(unittest.TestCase):

    def test_it_goes_through_dpapi_and_comes_back_identical(self):
        token = token_like()
        entrada = secrets.protect_token(token)
        self.assertEqual(entrada["mode"], "dpapi")
        self.assertNotIn(token, str(entrada))
        self.assertEqual(secrets.unprotect_token(entrada), token)
        self.assertFalse(secrets.is_plaintext(entrada))

    def test_what_is_stored_cannot_be_read_as_plain_base64(self):
        import base64
        token = "ghp_otroTokenDePrueba"
        entrada = secrets.protect_token(token)
        crudo = base64.b64decode(entrada["v"])
        self.assertNotIn(token.encode("utf-8"), crudo)

    def test_something_that_is_not_ours_does_not_decrypt(self):
        import base64
        falso = {"mode": "dpapi",
                 "v": base64.b64encode(b"esto no lo cifro nadie").decode()}
        self.assertEqual(secrets.unprotect_token(falso), "")


@unittest.skipUnless(WINDOWS, "solo en Windows")
class AFileOpenInAnotherProgram(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_writing_over_it_still_ends_with_the_new_content(self):
        destino = self.tmp / "config.txt"
        destino.write_bytes(b"lo de antes\n")
        with open(destino, "rb"):
            # Reemplazarlo falla mientras esté abierto; tras unos
            # reintentos se copia el contenido encima.
            atomic.write_bytes(destino, b"lo nuevo\n")
        self.assertEqual(destino.read_bytes(), b"lo nuevo\n")
        self.assertEqual([n for n in os.listdir(self.tmp)
                          if n.endswith(atomic.TEMP_SUFFIX)], [])

    @unittest.skipUnless(HAVE_GIT, "git no disponible")
    def test_the_verified_delete_keeps_it_and_says_so(self):
        from tests.gitenv import init_repo
        repo = Path(init_repo(self.tmp / "r"))
        write(repo, "a.txt", "A\n")
        commit(repo, "primera")
        write(repo, "abierto.txt", "en uso\n")
        write(repo, "libre.txt", "L\n")
        g = Git()
        rama = g.backup(repo)
        with open(repo / "abierto.txt", "rb"):
            borradas, conservadas = safekeeping.remove_verified(
                g, repo, rama, ["abierto.txt", "libre.txt"])
        self.assertEqual((borradas, conservadas),
                         (["libre.txt"], ["abierto.txt"]))
        self.assertEqual((repo / "abierto.txt").read_bytes(), b"en uso\n")

    @unittest.skipUnless(HAVE_GIT, "git no disponible")
    def test_pulling_what_github_deleted_stops_and_a_second_try_finishes(self):
        bare = init_bare(self.tmp, "remote")
        pc1 = self.tmp / "pc1"
        write(pc1, "a.txt", "A\n")
        write(pc1, "b.txt", "B\n")
        trabajo = PublishJob(folder=str(pc1), url=bare, user="T",
                             email="t@x.y", preview=False, check=False)
        self.assertEqual(publish(trabajo).status, "ok")
        pc2 = Path(clone(bare, self.tmp / "pc2"))
        (pc1 / "b.txt").unlink()
        self.assertEqual(publish(trabajo).status, "ok")
        antes = snapshot(pc2)
        with open(pc2 / "b.txt", "rb"):
            r = sync.apply(pc2, bare, mode="merge")
        self.assertEqual(r.status, "error", r.message)
        self.assertIn("No pude borrar «b.txt»", r.message)
        self.assertEqual(snapshot(pc2), antes)
        r = sync.apply(pc2, bare, mode="merge")
        self.assertEqual(r.status, "ok", r.message)
        self.assertFalse((pc2 / "b.txt").exists())
        self.assertEqual(rev(pc2), git(bare, "rev-parse", "main").strip())


@unittest.skipUnless(WINDOWS, "solo en Windows")
class ReadOnlyFiles(unittest.TestCase):

    def test_a_temporary_folder_with_read_only_files_is_removed_whole(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        carpeta = tmp / ".proyecto.clonando-abc"
        paquete = write(carpeta, ".git/objects/pack/paquete.pack", "datos")
        os.chmod(paquete, stat.S_IREAD)
        snapshot_module.remove_tree(carpeta)
        self.assertFalse(carpeta.exists())


@unittest.skipUnless(WINDOWS and HAVE_GIT, "solo en Windows")
class ConversionLeftoversWithReadOnlyPacks(unittest.TestCase):
    """Git deja de solo lectura sus paquetes: lo que quede de una conversión
    de formato a medias (la carpeta de trabajo, dentro de .git) se tiene
    que poder recoger igual, o no se podría volver a convertir."""

    def test_a_leftover_with_read_only_files_is_removed(self):
        from gitpush_studio.core import convertformat
        from tests.gitenv import init_repo
        carpeta = Path(tempfile.mkdtemp())
        try:
            proj = carpeta / "proyecto"
            init_repo(proj)
            write(proj, "a.txt", "a\n")
            commit(proj, "uno")
            resto = proj / ".git" / (convertformat.WORK_PREFIX + "x")
            paquetes = resto / "nuevo" / "objects" / "pack"
            paquetes.mkdir(parents=True)
            paquete = paquetes / "pack-prueba.pack"
            paquete.write_bytes(b"PACK")
            os.chmod(str(paquete), stat.S_IREAD)
            self.assertFalse(convertformat.finish_interrupted(Git(),
                                                              str(proj)))
            self.assertFalse(resto.exists())
        finally:
            snapshot_module.remove_tree(str(carpeta))


@unittest.skipUnless(WINDOWS, "solo en Windows")
class OutputSentToAFile(unittest.TestCase):

    def test_the_command_line_does_not_crash_on_a_symbol(self):
        # Con la salida en un archivo, Python escribe en la codificación
        # ANSI del sistema: el «✔» del resultado no existe ahí.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        vacia = tmp / "vacia"
        vacia.mkdir()
        raiz = Path(__file__).resolve().parent.parent
        entorno = dict(os.environ)
        for variable in ("PYTHONUTF8", "PYTHONIOENCODING"):
            entorno.pop(variable, None)
        with open(tmp / "salida.txt", "wb") as salida:
            orden = [sys.executable, "-m", "gitpush_studio.cli", "scan",
                     str(vacia)]
            proceso = subprocess.run(orden, cwd=str(raiz), stdout=salida,
                                     stderr=subprocess.PIPE, env=entorno)
        self.assertEqual(proceso.returncode, 0,
                         proceso.stderr.decode("utf-8", "replace"))
        texto = (tmp / "salida.txt").read_bytes()
        self.assertIn(b"Sin archivos grandes ni secretos a la vista.", texto)


if __name__ == "__main__":
    unittest.main()
