# -*- coding: utf-8 -*-
"""¿De qué proyecto es el zip y qué versión trae? (`core.zipproject`).

Son propuestas que la ventana enseña y que se pueden cambiar: la carpeta
donde aplicarlo (entre la del formulario, la de cada perfil y la de la
última vez) y el mensaje con el que publicarlo («Versión 3.8.0: …»).
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Set

from tests.test_zipsource import build_zip, item

from gitpush_studio.core.errors import StepError
from gitpush_studio.core.zipproject import (MAX_SUMMARY, FolderCandidate,
                                            FolderMatch, project_keys,
                                            rank_folders, readme_text,
                                            remember_key, suggested_message,
                                            summary_from_readme,
                                            version_from_name)
from gitpush_studio.core.zipsource import read_listing

README = """# GitPush Studio 3.8.0

Publica sin terminal. Esta línea es la de la portada, no la de la versión.

## Qué cambia en 3.8.0

**Aplicar un zip como nueva versión.** Sueltas el zip en la ventana y la
app enseña qué cambia.

## Qué cambia en 3.7.1

El token que escribes se guarda.
"""


class Versions(unittest.TestCase):

    def test_the_version_in_the_name(self):
        casos = {"gitpush_studio_3.8.0.zip": "3.8.0",
                 "web-v2.1.zip": "2.1",
                 "app_v1.0.0.4_final.zip": "1.0.0.4",
                 "C:/Descargas/app_1.2.zip": "1.2",
                 "proyecto (1).zip": "",
                 "datos_1.5MB.zip": "",
                 "copia-2026-11-27.zip": "",
                 "app_1.0_y_2.0.zip": "2.0",
                 "": ""}
        for nombre, version in casos.items():
            with self.subTest(nombre=nombre):
                self.assertEqual(version_from_name(nombre), version)

    def test_the_summary_is_the_first_sentence_of_its_section(self):
        self.assertEqual(summary_from_readme(README, "3.8.0"),
                         "Aplicar un zip como nueva versión.")
        self.assertEqual(summary_from_readme(README, "3.7.1"),
                         "El token que escribes se guarda.")

    def test_the_title_of_the_readme_is_not_a_section(self):
        solo_titulo = "# App 2.0\n\nPortada.\n"
        self.assertEqual(summary_from_readme(solo_titulo, "2.0"), "")

    def test_a_version_is_matched_whole(self):
        self.assertEqual(summary_from_readme(README, "3.8"), "")
        self.assertEqual(summary_from_readme(README, "8.0"), "")
        self.assertEqual(summary_from_readme(README, ""), "")
        self.assertEqual(summary_from_readme("", "3.8.0"), "")

    def test_markdown_marks_and_list_signs_are_removed(self):
        texto = ("## Novedades de la 1.2\n\n"
                 "- Usa `apply-zip` y [la guía](https://x.y/z) con "
                 "![icono](i.png) <b>nuevo</b> __todo__. Y más.\n")
        self.assertEqual(summary_from_readme(texto, "1.2"),
                         "Usa apply-zip y la guía con icono nuevo todo.")

    def test_a_section_with_nothing_below_gives_nothing(self):
        self.assertEqual(summary_from_readme("## Versión 1.0\n\n## Otra\n",
                                             "1.0"), "")

    def test_long_sentences_are_cut_on_a_word(self):
        larga = "palabra " * 40
        resumen = summary_from_readme(f"## Cambios 1.0\n\n{larga}\n", "1.0")
        self.assertLessEqual(len(resumen), MAX_SUMMARY)
        self.assertTrue(resumen.endswith("…"))
        self.assertTrue(resumen[:-1].endswith("palabra"))
        sin_espacios = summary_from_readme(f"## 1.0\n\n{'x' * 300}\n", "1.0")
        self.assertEqual(len(sin_espacios), MAX_SUMMARY)

    def test_the_suggested_message(self):
        self.assertEqual(suggested_message("app_3.8.0.zip", README),
                         "Versión 3.8.0: Aplicar un zip como nueva versión.")
        self.assertEqual(suggested_message("app_4.0.zip", README),
                         "Versión 4.0")
        self.assertEqual(suggested_message("app.zip", README), "")


class TheZipItself(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_readme_comes_from_the_project_folder_of_the_zip(self):
        ruta = build_zip(self.tmp / "app_3.8.0.zip", [
            item("app/README.md", README.encode("utf-8")),
            item("app/docs/README.md", b"otro")])
        listing = read_listing(str(ruta))
        self.assertEqual(readme_text(listing, "app"), README)
        self.assertEqual(readme_text(listing, "app/docs"), "otro")
        self.assertEqual(readme_text(listing, ""), "")

    def test_a_readme_that_cannot_be_read_gives_no_message(self):
        ruta = build_zip(self.tmp / "a.zip", [item("README.md", b"x")])
        listing = read_listing(str(ruta))
        build_zip(ruta, [item("README.md", b"otra cosa mas larga")])
        self.assertEqual(readme_text(listing, ""), "")

    def test_the_name_it_is_remembered_by(self):
        casos = {("gitpush_studio_3.8.0.zip", "gitpush_studio/a.txt"):
                 "gitpush_studio",
                 ("Mi-Web-v2.1.zip", "index.html"): "mi-web",
                 ("dev_1.0.zip", "a.txt"): "dev",
                 ("dev.zip", "a.txt"): "dev",
                 ("proyecto.ZIP", "a.txt"): "proyecto",
                 ("descargado-sin-extension", "a.txt"):
                 "descargado-sin-extension"}
        for (nombre, dentro), clave in casos.items():
            with self.subTest(nombre=nombre):
                ruta = build_zip(self.tmp / nombre, [item(dentro)])
                self.assertEqual(remember_key(read_listing(str(ruta))), clave)


class WhichFolder(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        ruta = build_zip(self.tmp / "app_2.0.zip", [
            item("app/a.txt"), item("app/b.txt"), item("app/c.txt"),
            item("app/d.txt")])
        self.listing = read_listing(str(ruta))
        self.files: Dict[str, Set[str]] = {}

    def folder(self, name: str, files: Set[str]) -> str:
        ruta = self.tmp / name
        ruta.mkdir(parents=True, exist_ok=True)
        self.files[str(ruta)] = files
        return str(ruta)

    def files_of(self, folder: str) -> Set[str]:
        contenido = self.files[folder]
        if contenido is None:
            raise StepError("no se puede leer")
        return contenido

    def rank(self, *candidates: FolderCandidate):
        return rank_folders(self.listing, candidates, self.files_of)

    def test_the_folder_that_already_has_the_files_wins(self):
        poca = self.folder("otra", {"a.txt"})
        mucha = self.folder("copia", {"a.txt", "b.txt", "c.txt"})
        nada = self.folder("vacia", set())
        orden = self.rank(FolderCandidate(poca, "perfil «otra»"),
                          FolderCandidate(nada, "la del formulario"),
                          FolderCandidate(mucha, "perfil «copia»"))
        self.assertEqual([m.folder for m in orden], [mucha, poca])
        self.assertEqual(orden[0].share, 0.75)
        self.assertIn("75 %", orden[0].reason)
        self.assertIn("perfil «copia»", orden[0].reason)

    def test_between_two_that_have_almost_everything_the_last_one_wins(self):
        recordada = self.folder("de-siempre", {"a.txt", "b.txt", "c.txt"})
        copia = self.folder("copia", {"a.txt", "b.txt", "c.txt", "d.txt"})
        orden = self.rank(FolderCandidate(copia),
                          FolderCandidate(recordada, remembered=True))
        self.assertEqual(orden[0].folder, recordada)
        self.assertIn("la última vez", orden[0].reason)

    def test_the_last_one_does_not_beat_one_with_almost_everything(self):
        recordada = self.folder("antigua", {"a.txt"})
        buena = self.folder("buena", {"a.txt", "b.txt", "c.txt"})
        orden = self.rank(FolderCandidate(recordada, remembered=True),
                          FolderCandidate(buena))
        self.assertEqual(orden[0].folder, buena)

    def test_an_empty_folder_counts_if_remembered_or_named_alike(self):
        recordada = self.folder("nueva", set())
        mismo_nombre = self.folder("x/app", set())
        nada = self.folder("nada", set())
        orden = self.rank(FolderCandidate(nada),
                          FolderCandidate(mismo_nombre),
                          FolderCandidate(recordada, remembered=True))
        self.assertEqual([m.folder for m in orden],
                         [recordada, mismo_nombre])
        self.assertIn("se llama como la carpeta del zip", orden[1].reason)

    def test_files_without_the_zip_folder_also_count(self):
        sin_raiz = self.folder("proyecto", {"a.txt", "b.txt"})
        con_raiz = self.folder("padre", {"app/a.txt"})
        orden = self.rank(FolderCandidate(con_raiz),
                          FolderCandidate(sin_raiz))
        self.assertEqual([round(m.share, 2) for m in orden], [0.5, 0.25])

    def test_missing_repeated_or_unreadable_folders_do_not_count(self):
        buena = self.folder("buena", {"a.txt"})
        ilegible = self.folder("ilegible", None)
        orden = self.rank(FolderCandidate(str(self.tmp / "no-existe")),
                          FolderCandidate(""),
                          FolderCandidate(buena),
                          FolderCandidate(buena + "/"),
                          FolderCandidate(ilegible))
        self.assertEqual([m.folder for m in orden], [buena])

    def test_a_zip_with_nothing_usable_matches_nothing_by_files(self):
        ruta = build_zip(self.tmp / "malo.zip", [item("../x.txt")])
        malo = read_listing(str(ruta))
        carpeta = self.folder("algo", {"x.txt"})
        self.assertEqual(rank_folders(malo, [FolderCandidate(carpeta)],
                                      self.files_of), [])

    def test_the_reason_reads_well_in_every_case(self):
        self.assertEqual(FolderMatch("f", "", 0.5, False, True).reason,
                         "ya tiene el 50 % de los archivos del zip")
        self.assertEqual(FolderMatch("f", "", 0, False, True).reason,
                         "se llama como la carpeta del zip")
        self.assertEqual(FolderMatch("f", "perfil «x»", 0, True, True).reason,
                         "perfil «x» · es la que usaste la última vez con "
                         "este zip")

    def test_the_real_project_files_are_read_from_disk(self):
        carpeta = self.tmp / "real"
        (carpeta / "Sub").mkdir(parents=True)
        (carpeta / "Sub" / "A.txt").write_text("a", encoding="utf-8")
        (carpeta / ".gitignore").write_text("*.log\n", encoding="utf-8")
        (carpeta / "x.log").write_text("x", encoding="utf-8")
        self.assertEqual(project_keys(str(carpeta)),
                         {"sub/a.txt", ".gitignore"})


if __name__ == "__main__":
    unittest.main()
