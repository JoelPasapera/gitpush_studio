# -*- coding: utf-8 -*-
"""Escrituras que no dejan archivos a medias (`core.atomic`).

Por aquí pasa todo lo que la aplicación escribe en tu carpeta: el
.gitignore, la lista privada de git, la licencia, el TXT del proyecto,
los archivos que se aplican desde un TXT. Lo que se exige:

  · o queda el archivo viejo o el nuevo ENTERO, nunca un trozo, también
    si algo falla a mitad;
  · no quedan temporales olvidados, y los que quedaron de un cierre
    brusco se limpian sin tocar NADA que no sea nuestro;
  · en Windows, un «acceso denegado» pasajero (antivirus, indexador) se
    reintenta; si no cede, se copia encima, pero JAMÁS a través de un
    enlace;
  · crear «solo si no existe» nunca pisa lo que otro creó entre medias.

Los fallos de Windows se simulan: `os.replace` devuelve «acceso
denegado» las veces que haga falta.
"""

import contextlib
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from typing import List
from unittest import mock

from gitpush_studio.core import atomic

LINKS = os.name == "posix" and hasattr(os, "symlink")


def denied() -> PermissionError:
    return PermissionError(13, "Acceso denegado")


class AtomicCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.destino = self.tmp / "config.txt"
        self.destino.write_bytes(b"lo de antes\n")

    def leftovers(self) -> List[str]:
        return sorted(n for n in os.listdir(self.tmp) if n.endswith(".tmp"))

    def failing_replace(self, veces: int) -> "mock._patch":
        """`os.replace` falla con «acceso denegado» `veces` veces."""
        real = os.replace
        cuenta = {"n": 0}

        def replace(origen: str, destino: str) -> None:
            cuenta["n"] += 1
            if cuenta["n"] <= veces:
                raise denied()
            real(origen, destino)
        self.intentos = cuenta
        return mock.patch.object(os, "replace", replace)


class ReplacingTheFile(AtomicCase):

    def test_the_new_content_replaces_the_old_and_leaves_no_leftovers(self):
        atomic.write_bytes(self.destino, b"lo nuevo\n")
        self.assertEqual(self.destino.read_bytes(), b"lo nuevo\n")
        atomic.write_text(self.destino, "más nuevo: ñ\n")
        self.assertEqual(self.destino.read_bytes(),
                         "más nuevo: ñ\n".encode("utf-8"))
        atomic.write_text(self.destino, "ñ", encoding="latin-1")
        self.assertEqual(self.destino.read_bytes(), b"\xf1")
        self.assertEqual(self.leftovers(), [])

    def test_a_failure_halfway_keeps_the_old_file_whole(self):
        with self.assertRaises(RuntimeError):
            with atomic.atomic_open(self.destino) as salida:
                salida.write(b"medio archivo")
                raise RuntimeError("se fue la luz")
        self.assertEqual(self.destino.read_bytes(), b"lo de antes\n")
        self.assertEqual(self.leftovers(), [])

    def test_a_leftover_that_cannot_be_removed_does_not_hide_the_error(self):
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.fspath(ruta).endswith(atomic.TEMP_SUFFIX):
                raise denied()
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            with self.assertRaises(RuntimeError) as error:
                with atomic.atomic_open(self.destino) as salida:
                    salida.write(b"medio archivo")
                    raise RuntimeError("se fue la luz")
        self.assertEqual(str(error.exception), "se fue la luz")
        self.assertEqual(self.destino.read_bytes(), b"lo de antes\n")

    def test_a_passing_denial_is_retried_with_growing_pauses(self):
        pausas: List[float] = []
        with self.failing_replace(3), \
                mock.patch.object(time, "sleep", pausas.append):
            atomic.write_bytes(self.destino, b"lo nuevo\n")
        self.assertEqual(self.destino.read_bytes(), b"lo nuevo\n")
        self.assertEqual(self.intentos["n"], 4)
        self.assertEqual([round(p, 2) for p in pausas], [0.05, 0.1, 0.15])
        self.assertEqual(self.leftovers(), [])

    def test_a_denial_that_does_not_pass_ends_in_a_copy_over_the_file(self):
        pausas: List[float] = []
        with self.failing_replace(99), \
                mock.patch.object(time, "sleep", pausas.append):
            atomic.write_bytes(self.destino, b"lo nuevo\n")
        self.assertEqual(self.destino.read_bytes(), b"lo nuevo\n")
        # Seis intentos, y ninguna pausa después del último.
        self.assertEqual(self.intentos["n"], 6)
        self.assertEqual(len(pausas), 5)
        self.assertEqual(self.leftovers(), [])

    def test_the_copy_still_counts_if_the_leftover_cannot_be_removed(self):
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.fspath(ruta).endswith(atomic.TEMP_SUFFIX):
                raise denied()
            real(ruta, *a, **kw)
        with self.failing_replace(99), \
                mock.patch.object(time, "sleep", lambda s: None), \
                mock.patch.object(os, "unlink", unlink):
            atomic.write_bytes(self.destino, b"lo nuevo\n")
        self.assertEqual(self.destino.read_bytes(), b"lo nuevo\n")
        self.assertEqual(len(self.leftovers()), 1)

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_the_copy_never_goes_through_a_link(self):
        ajeno = self.tmp / "ajeno.txt"
        ajeno.write_bytes(b"de otro\n")
        enlace = self.tmp / "enlace.txt"
        os.symlink(str(ajeno), str(enlace))
        with self.failing_replace(99), \
                mock.patch.object(time, "sleep", lambda s: None):
            with self.assertRaises(PermissionError):
                atomic.write_bytes(enlace, b"lo nuevo\n")
        self.assertEqual(ajeno.read_bytes(), b"de otro\n")
        self.assertTrue(os.path.islink(enlace))
        self.assertEqual(self.leftovers(), [])

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_replacing_a_link_replaces_the_link_not_its_target(self):
        ajeno = self.tmp / "ajeno.txt"
        ajeno.write_bytes(b"de otro\n")
        enlace = self.tmp / "enlace.txt"
        os.symlink(str(ajeno), str(enlace))
        atomic.write_bytes(enlace, b"lo nuevo\n")
        self.assertEqual(ajeno.read_bytes(), b"de otro\n")
        self.assertFalse(os.path.islink(enlace))
        self.assertEqual(enlace.read_bytes(), b"lo nuevo\n")

    @unittest.skipUnless(os.name == "posix", "permisos de POSIX")
    def test_the_file_keeps_its_permissions_and_a_new_one_stays_private(self):
        self.destino.chmod(0o640)
        atomic.write_bytes(self.destino, b"lo nuevo\n")
        self.assertEqual(os.stat(self.destino).st_mode & 0o7777, 0o640)
        nuevo = self.tmp / "sub" / "nuevo.txt"
        atomic.write_bytes(nuevo, b"x")
        self.assertEqual(os.stat(nuevo).st_mode & 0o7777, 0o600)

    def test_missing_folders_are_created_however_deep(self):
        hondo = self.tmp / "a" / "b" / "c" / "nuevo.txt"
        atomic.write_bytes(hondo, b"x")
        self.assertEqual(hondo.read_bytes(), b"x")
        # Y que la carpeta ya exista no es un problema.
        atomic.write_bytes(hondo, b"y")
        self.assertEqual(hondo.read_bytes(), b"y")


class WhatReachesTheDisk(AtomicCase):
    """Antes de cambiar el archivo bueno por el nuevo, el nuevo tiene que
    estar ENTERO en el disco (no en la memoria del programa ni en la del
    sistema): si se va la luz justo después, lo que queda es un archivo
    completo. Aquí se espía `os.fsync` para ver qué había en ese momento."""

    def spy(self) -> "mock._patch":
        """Apunta, en cada `fsync`, cuánto medía ya ese archivo en el
        disco y qué había todavía en el destino."""
        self.forzados: List[tuple] = []
        real = os.fsync

        def fsync(descriptor: int) -> None:
            self.forzados.append((os.fstat(descriptor).st_size,
                                  self.destino.read_bytes()
                                  if self.destino.exists() else None))
            real(descriptor)
        return mock.patch.object(os, "fsync", fsync)

    def test_the_whole_new_file_is_on_disk_before_the_old_one_goes(self):
        nuevo = b"n" * 5000
        with self.spy():
            atomic.write_bytes(self.destino, nuevo)
        # Una vez, con todo escrito ya, y con el archivo viejo aún ahí.
        self.assertEqual(self.forzados, [(5000, b"lo de antes\n")])
        self.assertEqual(self.destino.read_bytes(), nuevo)

    def test_every_way_of_writing_forces_it_by_default(self):
        with self.spy():
            atomic.write_text(self.destino, "texto")
            with atomic.atomic_open(self.destino) as salida:
                salida.write(b"abierto")
        self.assertEqual([medida for medida, _ in self.forzados], [5, 7])

    def test_forcing_can_be_skipped_where_speed_matters_more(self):
        with self.spy():
            atomic.write_bytes(self.destino, b"uno", fsync=False)
            atomic.write_text(self.destino, "dos", fsync=False)
            with atomic.atomic_open(self.destino, fsync=False) as salida:
                salida.write(b"tres")
        self.assertEqual(self.forzados, [])
        self.assertEqual(self.destino.read_bytes(), b"tres")

    def test_a_file_created_only_if_missing_is_forced_whole_too(self):
        nuevo = self.tmp / "LICENSE"
        with self.spy():
            atomic.create_exclusive(nuevo, b"L" * 3000)
        self.assertEqual([medida for medida, _ in self.forzados], [3000])
        self.assertEqual(nuevo.read_bytes(), b"L" * 3000)


class CleaningWhatACrashLeftBehind(AtomicCase):

    def old(self, nombre: str, datos: bytes = b"resto") -> Path:
        """Un archivo con fecha de hace dos horas."""
        ruta = self.tmp / nombre
        ruta.write_bytes(datos)
        hace_dos_horas = time.time() - 7200
        os.utime(ruta, (hace_dos_horas, hace_dos_horas))
        return ruta

    def test_only_our_old_leftovers_go(self):
        nuestro = self.old(".config.txt.abc123.tmp")
        otro_nuestro = self.old(".config.txt.zzz.tmp")
        reciente = self.tmp / ".config.txt.nuevo.tmp"
        reciente.write_bytes(b"alguien lo esta escribiendo")
        ajenos = [self.old(nombre) for nombre in (
            "config.txt.abc.tmp",          # sin el punto delante
            ".config.txt.abc.bak",         # otro final
            ".otro.txt.abc.tmp",           # de otro archivo
            "notas.tmp", ".config.txt")]
        carpeta = self.tmp / ".config.txt.carpeta.tmp"
        carpeta.mkdir()
        (carpeta / "dentro.txt").write_bytes(b"x")
        self.assertEqual(atomic.clean_stale(self.destino), 2)
        self.assertFalse(nuestro.exists())
        self.assertFalse(otro_nuestro.exists())
        self.assertTrue(reciente.exists())
        for ruta in ajenos:
            self.assertTrue(ruta.exists(), ruta.name)
        self.assertTrue((carpeta / "dentro.txt").exists())
        self.assertEqual(self.destino.read_bytes(), b"lo de antes\n")

    def test_the_age_limit_is_respected(self):
        resto = self.old(".config.txt.abc.tmp")
        self.assertEqual(atomic.clean_stale(self.destino, older_than=3 * 3600),
                         0)
        self.assertTrue(resto.exists())
        self.assertEqual(atomic.clean_stale(self.destino, older_than=3600), 1)

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_with_our_name_is_not_followed_nor_removed(self):
        ajeno = self.old("ajeno.txt", b"de otro\n")
        enlace = self.tmp / ".config.txt.enlace.tmp"
        os.symlink(str(ajeno), str(enlace))
        # El enlace también es viejo: lo único que lo salva es ser un
        # enlace (si se siguiera, parecería un archivo normal).
        hace_dos_horas = time.time() - 7200
        os.utime(enlace, (hace_dos_horas, hace_dos_horas),
                 follow_symlinks=False)
        self.assertEqual(atomic.clean_stale(self.destino), 0)
        self.assertTrue(os.path.islink(enlace))
        self.assertEqual(ajeno.read_bytes(), b"de otro\n")

    def test_what_cannot_be_removed_is_skipped_and_not_counted(self):
        terco = self.old(".config.txt.terco.tmp")
        docil = self.old(".config.txt.docil.tmp")
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if "terco" in os.fspath(ruta):
                raise denied()
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            self.assertEqual(atomic.clean_stale(self.destino), 1)
        self.assertTrue(terco.exists())
        self.assertFalse(docil.exists())

    def test_a_folder_that_is_not_there_has_nothing_to_clean(self):
        self.assertEqual(atomic.clean_stale(self.tmp / "no" / "existe.txt"), 0)


class CreatingOnlyIfItIsNotThere(AtomicCase):

    def without_hard_links(self) -> "mock._patch":
        """Como en un disco FAT o una carpeta de red."""
        return mock.patch.object(os, "link",
                                 side_effect=OSError(1, "No permitido"))

    def test_it_is_created_whole(self):
        nuevo = self.tmp / "LICENSE"
        atomic.create_exclusive(nuevo, b"texto de la licencia\n")
        self.assertEqual(nuevo.read_bytes(), b"texto de la licencia\n")
        self.assertEqual(self.leftovers(), [])

    def test_what_is_already_there_is_never_overwritten(self):
        for sin_enlaces in (False, True):
            with self.subTest(sin_enlaces=sin_enlaces):
                parche = (self.without_hard_links() if sin_enlaces
                          else contextlib.nullcontext())
                with parche:
                    with self.assertRaises(FileExistsError):
                        atomic.create_exclusive(self.destino, b"lo nuevo\n")
                self.assertEqual(self.destino.read_bytes(), b"lo de antes\n")
                self.assertEqual(self.leftovers(), [])

    def test_where_hard_links_do_not_exist_it_is_still_created(self):
        nuevo = self.tmp / "LICENSE"
        with self.without_hard_links():
            atomic.create_exclusive(nuevo, b"texto de la licencia\n")
        self.assertEqual(nuevo.read_bytes(), b"texto de la licencia\n")
        self.assertEqual(self.leftovers(), [])

    def test_a_leftover_that_cannot_be_removed_does_not_undo_it(self):
        nuevo = self.tmp / "LICENSE"
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.fspath(ruta).endswith(atomic.TEMP_SUFFIX):
                raise denied()
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            atomic.create_exclusive(nuevo, b"texto de la licencia\n")
        self.assertEqual(nuevo.read_bytes(), b"texto de la licencia\n")

    @unittest.skipUnless(os.name == "posix", "permisos de POSIX")
    def test_the_new_file_is_readable_like_any_other(self):
        nuevo = self.tmp / "LICENSE"
        atomic.create_exclusive(nuevo, b"x")
        self.assertEqual(os.stat(nuevo).st_mode & 0o7777, 0o644)


if __name__ == "__main__":
    unittest.main()
