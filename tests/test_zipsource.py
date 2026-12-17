# -*- coding: utf-8 -*-
"""Leer un zip sin fiarse de él (`core.zipsource`).

Un zip que te pasan puede traer de todo en sus nombres y en sus datos. Lo
que aquí se defiende es que nada de eso llegue a usarse: rutas que se
salen de la carpeta, la carpeta .git, enlaces simbólicos, archivos
cifrados, nombres repetidos, tamaños desproporcionados o datos dañados.
Y que, al leer, el zip siga siendo el mismo que se revisó.
"""

import dataclasses
import os
import shutil
import stat
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from typing import Dict, Sequence, Tuple
from unittest import mock

from gitpush_studio.core import zipsource
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.zipsource import (ZipEntry, ZipReader, path_key,
                                           read_listing, zip_signature)

# (nombre dentro del zip, contenido, opciones de la entrada)
Item = Tuple[str, bytes, Dict[str, int]]


def item(name: str, data: bytes = b"x\n", **options: int) -> Item:
    """Una entrada para `build_zip`. Las opciones son atributos de
    `ZipInfo`: `create_system`, `external_attr`, `flag_bits`,
    `compress_type`."""
    return (name, data, dict(options))


def unix_mode(mode: int) -> Dict[str, int]:
    """Opciones de una entrada hecha en Unix con esos permisos."""
    return {"create_system": 3, "external_attr": mode << 16}


def build_zip(path: Path, items: Sequence[Item]) -> Path:
    """Un zip con exactamente esas entradas (repetidas incluidas)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")            # «Duplicate name»
        with zipfile.ZipFile(str(path), "w") as archive:
            for name, data, options in items:
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = options.pop("compress_type",
                                                 zipfile.ZIP_DEFLATED)
                for key, value in options.items():
                    setattr(info, key, value)
                archive.writestr(info, data)
    return path


def mark_encrypted(path: Path, name: str) -> None:
    """Pone la marca de «cifrado» a la entrada `name` (en su cabecera y en
    el directorio central). `zipfile` no sabe escribir entradas cifradas,
    pero un zip de otro programa puede traerlas."""
    datos = bytearray(path.read_bytes())
    nombre = name.encode("utf-8")
    for firma, desfase_flags, desfase_nombre in ((b"PK\x03\x04", 6, 30),
                                                 (b"PK\x01\x02", 8, 46)):
        inicio = datos.find(firma)
        while inicio >= 0:
            if datos[inicio + desfase_nombre:
                     inicio + desfase_nombre + len(nombre)] == nombre:
                datos[inicio + desfase_flags] |= 0x1
            inicio = datos.find(firma, inicio + 4)
    path.write_bytes(bytes(datos))


def entry_named(entries: Sequence[ZipEntry], name: str) -> ZipEntry:
    for entry in entries:
        if entry.name == name:
            return entry
    raise AssertionError(f"no está «{name}»: {[e.name for e in entries]}")


class ZipCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def listing(self, items: Sequence[Item], name: str = "app_1.0.zip"):
        return read_listing(str(build_zip(self.tmp / name, items)))


# ------------------------------------------------------------------ #
#  Los nombres                                                        #
# ------------------------------------------------------------------ #
class DangerousNames(ZipCase):

    def test_names_that_leave_the_folder_or_enter_git_are_rejected(self):
        malos = ["/etc/passwd", "C:\\Windows\\x.txt", "C:x.txt",
                 "\\\\servidor\\compartido\\x", "../vecino.txt",
                 "app/../../vecino.txt", ".git/config",
                 "app/sub/.GIT/hooks/pre-commit", "~/x.txt",
                 "app/tab\there.txt"]
        listing = self.listing([item(name) for name in malos]
                               + [item("app/bueno.txt")])
        for name in malos:
            with self.subTest(name=name):
                entry = entry_named(listing.entries, name)
                self.assertFalse(entry.usable)
                self.assertEqual(entry.path, "")
                self.assertTrue(entry.problem)
                self.assertEqual(entry.shown, name)
        bueno = entry_named(listing.entries, "app/bueno.txt")
        self.assertTrue(bueno.usable)
        self.assertEqual(bueno.path, "app/bueno.txt")

    def test_a_rejected_entry_can_never_be_read(self):
        listing = self.listing([item("../vecino.txt", b"pisado")])
        malo = listing.entries[0]
        with ZipReader(listing) as reader:
            with self.assertRaises(StepError) as caught:
                reader.read(malo)
        self.assertIn("no se puede leer", str(caught.exception))

    def test_backslashes_and_dots_become_a_clean_path(self):
        listing = self.listing([item("app\\src\\.\\main.py")])
        self.assertEqual(listing.entries[0].path, "app/src/main.py")

    def test_names_come_out_in_their_composed_form(self):
        """macOS guarda «canción» con la tilde suelta; Windows, junta.
        Para el disco de Windows son dos nombres distintos."""
        suelta = "cancio\u0301n.txt"
        listing = self.listing([item(suelta)])
        self.assertEqual(listing.entries[0].path, "canci\u00f3n.txt")
        self.assertEqual(path_key("Canci\u00f3n.TXT"),
                         path_key(suelta.upper()))


class EntryKinds(ZipCase):

    def test_symbolic_links_are_rejected(self):
        listing = self.listing([
            item("app/enlace", b"/etc/passwd",
                 **unix_mode(stat.S_IFLNK | 0o777)),
            item("app/normal.txt", **unix_mode(stat.S_IFREG | 0o644))])
        enlace = entry_named(listing.entries, "app/enlace")
        self.assertFalse(enlace.usable)
        self.assertIn("enlace simbólico", enlace.problem)
        self.assertTrue(entry_named(listing.entries,
                                    "app/normal.txt").usable)

    def test_devices_and_pipes_are_rejected(self):
        for tipo in (stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK,
                     stat.S_IFSOCK):
            with self.subTest(tipo=oct(tipo)):
                listing = self.listing([item("app/raro", b"",
                                             **unix_mode(tipo | 0o644))],
                                       name=f"z{tipo}.zip")
                self.assertIn("no es un archivo normal",
                              listing.entries[0].problem)

    def test_windows_attributes_are_not_read_as_unix_permissions(self):
        """Un zip hecho en Windows guarda atributos de DOS donde Unix
        guarda permisos: no son un enlace ni un ejecutable."""
        listing = self.listing([item("app/x.txt", create_system=0,
                                     external_attr=0xA1FF0020)])
        entry = listing.entries[0]
        self.assertTrue(entry.usable)
        self.assertFalse(entry.executable)

    def test_execute_permission_is_noticed(self):
        listing = self.listing([
            item("app/run.sh", b"#!/bin/sh\n",
                 **unix_mode(stat.S_IFREG | 0o755)),
            item("app/doc.txt", **unix_mode(stat.S_IFREG | 0o644))])
        self.assertTrue(entry_named(listing.entries, "app/run.sh").executable)
        self.assertFalse(entry_named(listing.entries,
                                     "app/doc.txt").executable)

    def test_encrypted_entries_are_rejected(self):
        ruta = build_zip(self.tmp / "c.zip", [item("app/secreto.txt"),
                                              item("app/claro.txt")])
        mark_encrypted(ruta, "app/secreto.txt")
        listing = read_listing(str(ruta))
        self.assertIn("cifrado", entry_named(listing.entries,
                                             "app/secreto.txt").problem)
        self.assertTrue(entry_named(listing.entries, "app/claro.txt").usable)

    def test_unknown_compression_is_rejected(self):
        with mock.patch.object(zipsource, "_KNOWN_COMPRESSIONS",
                               (zipfile.ZIP_STORED,)):
            listing = self.listing([item("app/x.txt")])
        self.assertIn("compresión", listing.entries[0].problem)

    def test_folders_are_not_entries(self):
        listing = self.listing([item("app/", b""), item("app\\sub\\", b""),
                                item("app/sub/x.txt"),
                                item("app/otra", b"",
                                     **unix_mode(stat.S_IFDIR | 0o755))])
        self.assertEqual([entry.name for entry in listing.entries],
                         ["app/sub/x.txt"])

    def test_macos_leftovers_are_skipped(self):
        listing = self.listing([item("__MACOSX/app/._x.txt"),
                                item("__MACOSX/._app"), item("app/x.txt")])
        self.assertEqual(listing.skipped_junk, 2)
        self.assertEqual([entry.name for entry in listing.entries],
                         ["app/x.txt"])
        self.assertEqual(listing.top_folder, "app")


class RepeatedAndConflicting(ZipCase):

    def test_the_same_file_twice_is_rejected_every_time(self):
        listing = self.listing([item("app/x.txt", b"uno"),
                                item("app/x.txt", b"dos"),
                                item("app/X.TXT", b"tres"),
                                item("app/y.txt")])
        repetidos = [entry for entry in listing.entries
                     if path_key(entry.path) == "app/x.txt"]
        self.assertEqual(len(repetidos), 3)
        for entry in repetidos:
            self.assertIn("3 veces", entry.problem)
        self.assertTrue(entry_named(listing.entries, "app/y.txt").usable)

    def test_a_name_that_is_a_file_and_a_folder_is_rejected(self):
        listing = self.listing([item("app/a"), item("app/A/b.txt"),
                                item("app/c.txt")])
        self.assertIn("archivo y una carpeta",
                      entry_named(listing.entries, "app/a").problem)
        self.assertIn("archivo y una carpeta",
                      entry_named(listing.entries, "app/A/b.txt").problem)
        self.assertTrue(entry_named(listing.entries, "app/c.txt").usable)

    def test_an_earlier_problem_is_not_hidden_by_a_later_one(self):
        ruta = build_zip(self.tmp / "r.zip", [item("app/y.txt"),
                                              item("app/x.txt")])
        # La segunda «app/x.txt» se cuela renombrando «app/y.txt» en los
        # bytes del zip (misma longitud), y la primera va cifrada.
        mark_encrypted(ruta, "app/y.txt")
        ruta.write_bytes(ruta.read_bytes().replace(b"app/y.txt",
                                                   b"app/x.txt"))
        listing = read_listing(str(ruta))
        problemas = [entry.problem for entry in listing.entries]
        self.assertEqual(len(problemas), 2)
        self.assertTrue(any("cifrado" in p for p in problemas), problemas)
        self.assertTrue(any("2 veces" in p for p in problemas), problemas)


class Sizes(ZipCase):

    def test_an_entry_too_big_is_rejected(self):
        with mock.patch.object(zipsource, "MAX_ENTRY_BYTES", 10):
            listing = self.listing([item("app/grande.bin", b"0" * 11),
                                    item("app/justo.bin", b"0" * 10)])
        self.assertIn("demasiado grande",
                      entry_named(listing.entries, "app/grande.bin").problem)
        self.assertTrue(entry_named(listing.entries, "app/justo.bin").usable)

    def test_a_zip_too_big_or_with_too_many_entries_is_refused(self):
        with mock.patch.object(zipsource, "MAX_TOTAL_BYTES", 15):
            with self.assertRaises(StepError) as caught:
                self.listing([item("a/1", b"0" * 8), item("a/2", b"0" * 8)])
            self.assertIn("demasiado", str(caught.exception))
            # Lo que no se va a usar no cuenta.
            self.listing([item("a/1", b"0" * 8),
                          item("../2", b"0" * 8)], name="b.zip")
        with mock.patch.object(zipsource, "MAX_ENTRIES", 2):
            with self.assertRaises(StepError):
                self.listing([item("a/1"), item("a/2"), item("a/3")],
                             name="c.zip")
            self.listing([item("a/1"), item("a/2")], name="d.zip")

    def test_something_that_is_not_a_zip_is_an_error(self):
        falso = self.tmp / "no-es.zip"
        falso.write_bytes(b"PK esto no es un zip")
        with self.assertRaises(StepError) as caught:
            read_listing(str(falso))
        self.assertIn("no es un zip", str(caught.exception))
        with self.assertRaises(StepError):
            read_listing(str(self.tmp))

    def test_a_zip_that_is_not_there_says_why(self):
        perdido = self.tmp / "no-existe.zip"
        try:
            os.stat(str(perdido))
        except OSError as error:
            motivo = error.strerror
        with self.assertRaises(StepError) as caught:
            read_listing(str(perdido))
        self.assertEqual(str(caught.exception), "No puedo leer el zip "
                         f"«no-existe.zip» ({motivo}).")


class TheEntries(ZipCase):

    def test_they_come_out_in_path_order(self):
        listing = self.listing([item("app/b.txt"), item("app/A.txt"),
                                item("app/c/d.txt"), item("app/a2.txt")])
        self.assertEqual([entry.path for entry in listing.entries],
                         ["app/A.txt", "app/a2.txt", "app/b.txt",
                          "app/c/d.txt"])

    def test_an_entry_cannot_be_changed_after_the_review(self):
        """Lo revisado no se puede retocar después (que una ruta pase a
        ser otra, o que un rechazado deje de estarlo)."""
        listing = self.listing([item("../fuera.txt")])
        entry = listing.entries[0]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            entry.problem = ""
        with self.assertRaises(dataclasses.FrozenInstanceError):
            entry.path = "dentro.txt"
        self.assertFalse(entry.usable)

    def test_an_entry_that_says_nothing_is_not_executable(self):
        self.assertFalse(ZipEntry(name="a", path="a", size=1, crc=0)
                         .executable)
        self.assertTrue(ZipEntry(name="a", path="a", size=1, crc=0).usable)


class TopFolder(ZipCase):

    def test_everything_under_one_folder(self):
        self.assertEqual(self.listing([item("app/a.txt"),
                                       item("app/src/b.py")]).top_folder,
                         "app")

    def test_loose_files_or_several_folders_have_none(self):
        self.assertEqual(self.listing([item("a.txt"),
                                       item("app/b.txt")]).top_folder, "")
        self.assertEqual(self.listing([item("uno/a.txt"),
                                       item("dos/b.txt")],
                                      name="b.zip").top_folder, "")
        self.assertEqual(self.listing([], name="c.zip").top_folder, "")

    def test_rejected_names_do_not_decide_it(self):
        listing = self.listing([item("app/a.txt"), item("../fuera.txt")])
        self.assertEqual(listing.top_folder, "app")


# ------------------------------------------------------------------ #
#  Leer                                                               #
# ------------------------------------------------------------------ #
def corrupt_stored_byte(zip_path: Path, name: str) -> None:
    """Cambia un byte de los datos de `name` (guardado sin comprimir) sin
    cambiar el tamaño ni la fecha del zip: solo el CRC lo delata."""
    antes = os.stat(str(zip_path))
    with zipfile.ZipFile(str(zip_path)) as archive:
        info = archive.getinfo(name)
    with open(str(zip_path), "r+b") as handle:
        handle.seek(info.header_offset + 26)
        largo_nombre = int.from_bytes(handle.read(2), "little")
        largo_extra = int.from_bytes(handle.read(2), "little")
        inicio = info.header_offset + 30 + largo_nombre + largo_extra
        handle.seek(inicio)
        original = handle.read(1)
        handle.seek(inicio)
        handle.write(bytes([original[0] ^ 0xFF]))
    os.utime(str(zip_path), ns=(antes.st_atime_ns, antes.st_mtime_ns))


class Reading(ZipCase):

    def test_reads_what_was_reviewed(self):
        listing = self.listing([item("app/a.txt", b"hola\n"),
                                item("app/b.bin", bytes(range(256)) * 9000)])
        with ZipReader(listing) as reader:
            self.assertEqual(reader.read(listing.entries[0]), b"hola\n")
            grande = reader.read(listing.entries[1])
            self.assertEqual(grande, bytes(range(256)) * 9000)
            reader.verify(listing.entries[1])
            trozos = list(reader.chunks(listing.entries[1], size=1000))
        self.assertEqual(b"".join(trozos), grande)
        self.assertGreater(len(trozos), 1)

    def test_a_zip_that_changed_after_review_is_not_read(self):
        ruta = build_zip(self.tmp / "v.zip", [item("app/a.txt", b"uno")])
        listing = read_listing(str(ruta))
        build_zip(ruta, [item("app/a.txt", b"otra cosa distinta")])
        with self.assertRaises(StepError) as caught:
            with ZipReader(listing):
                pass
        self.assertIn("cambió", str(caught.exception))

    def test_damaged_data_is_noticed(self):
        ruta = build_zip(self.tmp / "d.zip",
                         [item("app/a.txt", b"contenido bueno\n",
                               compress_type=zipfile.ZIP_STORED)])
        listing = read_listing(str(ruta))
        corrupt_stored_byte(ruta, "app/a.txt")
        self.assertEqual(zip_signature(str(ruta)), listing.signature)
        with ZipReader(listing) as reader:
            with self.assertRaises(StepError) as caught:
                reader.read(listing.entries[0])
            self.assertIn("dañado", str(caught.exception))
            with self.assertRaises(StepError):
                reader.verify(listing.entries[0])

    def test_an_entry_described_differently_is_not_read(self):
        listing = self.listing([item("app/a.txt", b"hola")])
        real = listing.entries[0]
        otra = ZipEntry(name=real.name, path=real.path, size=real.size,
                        crc=real.crc ^ 1)
        perdida = ZipEntry(name="app/no.txt", path="app/no.txt", size=1,
                           crc=0)
        with ZipReader(listing) as reader:
            with self.assertRaises(StepError) as caught:
                reader.read(otra)
            self.assertIn("cambió dentro del zip", str(caught.exception))
            with self.assertRaises(StepError) as caught:
                reader.read(perdida)
            self.assertIn("ya no está", str(caught.exception))

    def test_what_comes_out_must_measure_what_was_reviewed(self):
        listing = self.listing([item("app/a.txt", b"hola")])
        real = listing.entries[0]
        mas_larga = ZipEntry(name=real.name, path=real.path,
                             size=real.size + 5, crc=real.crc)
        with ZipReader(listing) as reader:
            # Sin la comprobación de la descripción (que ya lo pararía),
            # lo que sale tiene que medir lo que se revisó.
            sin_descripcion = mock.patch.object(
                reader, "_info",
                lambda entry: reader._archive.getinfo(entry.name))
            with sin_descripcion:
                with self.assertRaises(StepError) as caught:
                    reader.read(mas_larga)
            self.assertIn("no sale entero", str(caught.exception))
            self.assertEqual(reader.read(real), b"hola")

    def test_the_zip_is_closed_when_done(self):
        """En Windows un zip que se queda abierto no se puede mover ni
        borrar («está en uso») hasta cerrar la app."""
        listing = self.listing([item("app/a.txt", b"hola")])
        with ZipReader(listing) as reader:
            abierto = reader._archive
            reader.read(listing.entries[0])
        self.assertIsNone(abierto.fp)
        self.assertIsNone(reader._archive)

    def test_nothing_can_be_read_with_the_reader_closed(self):
        listing = self.listing([item("app/a.txt", b"hola")])
        reader = ZipReader(listing)
        with self.assertRaises(StepError):
            reader.read(listing.entries[0])
        with reader:
            pass
        with self.assertRaises(StepError):
            reader.read(listing.entries[0])


if __name__ == "__main__":
    unittest.main()
