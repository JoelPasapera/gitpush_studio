# -*- coding: utf-8 -*-
"""Revisar lee cada carpeta una sola vez, y eso no cambia ninguna decisión.

`resolve_target` comprueba, tramo a tramo, si cada nombre existe tal cual
o con otras mayúsculas. Antes leía la carpeta en cada archivo: con 2.000
archivos en una carpeta, 2.000 lecturas de 2.000 nombres cada una, y en
Windows leer una carpeta es lento. Ahora, al revisar un zip o un TXT,
cada carpeta se lee una vez (`FolderListings`). Aquí se comprueba:

  · que con lo leído recordado se llega a EXACTAMENTE la misma respuesta
    que leyendo cada vez, en todo lo que distingue `resolve_target`
    (existe, no existe, otras mayúsculas, enlace, archivo en vez de
    carpeta, nombres que Windows no admite, carpetas que no se pueden
    leer…);
  · que cada carpeta se lee una sola vez por revisión;
  · que solo vale para revisar: al aplicar se vuelve a mirar el disco, y
    lo que cambió entre revisar y aplicar se sigue detectando.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import List, Sequence, Tuple
from unittest import mock

from tests.test_apply_txt import fenced
from tests.test_zipsource import build_zip, item

from gitpush_studio.core import apply_txt
from gitpush_studio.core.apply_txt import (FolderListings,
                                           _exact_name_present, plan_apply,
                                           resolve_target)
from gitpush_studio.core.apply_zip import (STATUS_NEW, apply_zip, plan_zip)
from gitpush_studio.core.errors import StepError

LINKS = os.name == "posix" and hasattr(os, "symlink")


def case_sensitive(folder: Path) -> bool:
    """¿Distingue el sistema de archivos «a» de «A»? (Linux sí; Windows y
    macOS, normalmente no)."""
    prueba = folder / "_mayusculas_"
    prueba.mkdir()
    try:
        (prueba / "a").write_bytes(b"")
        return not (prueba / "A").exists()
    finally:
        shutil.rmtree(str(prueba))


class FolderCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="listados-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.folder = self.tmp / "proyecto"
        self.folder.mkdir()

    def put(self, rel: str, data: bytes = b"x\n") -> Path:
        ruta = self.folder / rel
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(data)
        return ruta


class SameAnswers(FolderCase):
    """Con la caché, lo mismo que sin ella, en cada caso."""

    def build_tree(self) -> List[Tuple[str, ...]]:
        """Un proyecto con un poco de todo, y las rutas que se preguntan."""
        self.put("a.txt")
        self.put("Mayus.txt")
        self.put("README.md")
        self.put("sub/b.txt")
        self.put("sub/readme.MD")
        self.put("sub/deep/c.txt")
        self.put("archivo")
        (self.folder / "dir").mkdir()
        rutas: List[Tuple[str, ...]] = [
            ("a.txt",), ("mayus.txt",), ("MAYUS.TXT",), ("nuevo.txt",),
            ("readme.md",), ("sub", "readme.md"), ("sub", "a.txt"),
            ("sub", "b.txt"), ("SUB", "b.txt"), ("sub", "deep", "c.txt"),
            ("sub", "deep", "C.txt"), ("sub", "nueva", "z.txt"),
            ("archivo", "x.txt"), ("dir",), ("dir", "nuevo.txt"),
            ("con.txt",), ("nueva", "aux", "x.txt"), ("mal:nombre",),
            ("espacio ",), ("punto.",)]
        if LINKS:
            fuera = self.tmp / "fuera"
            fuera.mkdir()
            (fuera / "x").write_bytes(b"de fuera\n")
            os.symlink(str(fuera), str(self.folder / "enlace"))
            rutas += [("enlace", "x"), ("enlace", "nuevo.txt"), ("enlace",)]
        return rutas

    def test_the_same_answer_with_and_without_remembering(self):
        rutas = self.build_tree()
        compartido = FolderListings()
        for partes in rutas:
            with self.subTest(ruta="/".join(partes)):
                sin = resolve_target(self.folder, partes)
                self.assertEqual(resolve_target(self.folder, partes,
                                                compartido), sin)
                self.assertEqual(resolve_target(self.folder, partes,
                                                FolderListings()), sin)

    def test_the_answers_still_say_what_they_said(self):
        """Por si las dos cosas se equivocaran igual: lo que tiene que
        decir cada caso, con la caché."""
        self.build_tree()
        listados = FolderListings()

        def motivo(*partes: str) -> str:
            return resolve_target(self.folder, partes, listados)[2]
        self.assertEqual(motivo("a.txt"), "")
        self.assertIn("ya existe «Mayus.txt»", motivo("mayus.txt"))
        self.assertIn("ya existe «readme.MD»", motivo("sub", "readme.md"))
        self.assertIn("es un archivo, no una carpeta",
                      motivo("archivo", "x.txt"))
        self.assertEqual(motivo("dir"), "es una carpeta, no un archivo")
        self.assertIn("reservado de Windows", motivo("con.txt"))
        nuevo = resolve_target(self.folder, ("sub", "nueva", "z.txt"),
                               listados)
        self.assertEqual(nuevo, (self.folder / "sub" / "nueva" / "z.txt",
                                 False, ""))
        if LINKS:
            self.assertIn("enlace simbólico", motivo("enlace", "x"))

    def test_two_names_that_differ_only_in_case_answer_like_before(self):
        if not case_sensitive(self.tmp):
            self.skipTest("este sistema no distingue mayúsculas")
        self.put("Notas.md")
        self.put("NOTAS.md")
        listados = FolderListings()
        for nombre in ("notas.md", "Notas.md", "NOTAS.md", "nOtAs.md"):
            with self.subTest(nombre=nombre):
                self.assertEqual(listados.lookup(self.folder, nombre),
                                 _exact_name_present(self.folder, nombre))

    def test_a_folder_that_cannot_be_read_looks_empty_like_before(self):
        listados = FolderListings()
        ausente = self.folder / "no-existe"
        self.assertEqual(listados.lookup(ausente, "x"), (False, ""))
        self.assertEqual(_exact_name_present(ausente, "x"), (False, ""))
        with mock.patch.object(apply_txt, "_read_listing",
                               wraps=apply_txt._read_listing) as leer:
            self.assertEqual(listados.lookup(ausente, "y"), (False, ""))
        leer.assert_not_called()


class EachFolderOnce(FolderCase):
    """Cuántas veces se lee cada carpeta."""

    def many_files(self) -> List[Tuple[str, ...]]:
        rutas: List[Tuple[str, ...]] = []
        for numero in range(50):
            self.put(f"js/m{numero}.js")
            rutas.append(("js", f"m{numero}.js"))
        for numero in range(30):
            self.put(f"css/e{numero}.css")
            rutas.append(("css", f"e{numero}.css"))
        return rutas

    def count_reads(self, rutas: Sequence[Tuple[str, ...]],
                    listados: object) -> int:
        with mock.patch.object(apply_txt.os, "listdir",
                               wraps=os.listdir) as leer:
            for partes in rutas:
                resolve_target(self.folder, partes, listados)
        return leer.call_count

    def test_each_folder_is_read_once(self):
        rutas = self.many_files()
        self.assertEqual(self.count_reads(rutas, FolderListings()), 3)
        # Sin recordar: la raíz y su carpeta, en cada uno de los 80.
        self.assertEqual(self.count_reads(rutas, None), 160)

    def test_the_real_place_of_the_project_is_worked_out_once(self):
        rutas = self.many_files()
        listados = FolderListings()
        with mock.patch.object(apply_txt.os.path, "realpath",
                               wraps=os.path.realpath) as real:
            for partes in rutas:
                resolve_target(self.folder, partes, listados)
        de_la_carpeta = [c for c in real.call_args_list
                         if c.args[0] == str(self.folder)]
        self.assertEqual(len(de_la_carpeta), 1)
        self.assertEqual(listados.real_base(self.folder),
                         os.path.normcase(os.path.realpath(str(self.folder))))

    def test_reviewing_a_zip_reads_each_folder_once(self):
        entradas = []
        for numero in range(40):
            self.put(f"js/m{numero}.js", b"viejo\n")
            entradas.append(item(f"app/js/m{numero}.js", b"nuevo\n"))
        for numero in range(20):
            entradas.append(item(f"app/css/e{numero}.css"))
        zip_path = build_zip(self.tmp / "app.zip", entradas)
        with mock.patch.object(apply_txt, "_read_listing",
                               wraps=apply_txt._read_listing) as leer, \
                mock.patch.object(apply_txt, "_exact_name_present",
                                  wraps=_exact_name_present) as cada_vez:
            plan = plan_zip(str(zip_path), str(self.folder))
        # La raíz, «js» y «css» (que no existe: se lee la raíz y ya).
        self.assertLessEqual(leer.call_count, 3)
        cada_vez.assert_not_called()
        self.assertEqual(sum(1 for c in plan.changes
                             if c.status == STATUS_NEW), 20)

    def test_reviewing_a_txt_reads_each_folder_once(self):
        texto = ""
        for numero in range(30):
            self.put(f"src/f{numero}.py", b"x = 1\n")
            texto += fenced(f"src/f{numero}.py", "x = 2")
        with mock.patch.object(apply_txt, "_read_listing",
                               wraps=apply_txt._read_listing) as leer, \
                mock.patch.object(apply_txt, "_exact_name_present",
                                  wraps=_exact_name_present) as cada_vez:
            plan = plan_apply(str(self.folder), texto)
        self.assertEqual(leer.call_count, 2)
        cada_vez.assert_not_called()
        self.assertEqual(len(plan.changes), 30)


class OnlyForReviewing(FolderCase):
    """Al aplicar se vuelve a mirar el disco."""

    def test_a_name_that_appears_after_reviewing_stops_the_zip(self):
        self.put("sub/viejo.txt", b"estaba\n")
        zip_path = build_zip(self.tmp / "app.zip", [
            item("app/sub/viejo.txt", b"estaba\n"),
            item("app/sub/nuevo.txt", b"del zip\n")])
        plan = plan_zip(str(zip_path), str(self.folder))
        self.assertEqual([c.path for c in plan.changes
                          if c.status == STATUS_NEW], ["sub/nuevo.txt"])
        # Entre revisar y aplicar aparece el mismo nombre con mayúsculas:
        # lo leído al revisar ya no vale, y al aplicar se ve.
        intruso = self.put("sub/NUEVO.txt", b"mio\n")
        with self.assertRaises(StepError):
            apply_zip(plan, ["sub/nuevo.txt"],
                      backup_root=self.tmp / "respaldos")
        self.assertEqual(intruso.read_bytes(), b"mio\n")
        self.assertEqual(sorted(p.name for p in (self.folder / "sub")
                                .iterdir()), ["NUEVO.txt", "viejo.txt"])

    def test_applying_never_uses_what_was_read_while_reviewing(self):
        zip_path = build_zip(self.tmp / "app.zip", [
            item("app/a.txt", b"nuevo\n")])
        self.put("a.txt", b"viejo\n")
        plan = plan_zip(str(zip_path), str(self.folder))
        with mock.patch.object(FolderListings, "lookup",
                               side_effect=AssertionError("caché")):
            resultado = apply_zip(plan, ["a.txt"],
                                  backup_root=self.tmp / "respaldos")
        self.assertEqual(resultado.written, ["a.txt"])
        self.assertEqual((self.folder / "a.txt").read_bytes(), b"nuevo\n")


if __name__ == "__main__":
    unittest.main()
