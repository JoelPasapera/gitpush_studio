# -*- coding: utf-8 -*-
"""Bordes sueltos del código delicado que ninguna prueba ejecutaba.

Cada clase es de un módulo distinto; lo que tienen en común es la regla:
ante la duda (no se puede leer, no se puede crear, el nombre está
ocupado), no se pisa ni se borra nada tuyo.

  · dónde se escribe el TXT del proyecto y el del historial de GitHub:
    un archivo que no se puede leer NO es «nuestro», y no se sobrescribe;
  · el identificador de contenido con el que se decide si algo se puede
    borrar: si el archivo cambia mientras se lee, no hay identificador;
  · la licencia: nunca encima de otra, y entera;
  · Git LFS: si no se puede activar, no se toca nada.
"""

import dataclasses
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import List
from unittest import mock

from tests.gitenv import HAVE_GIT, failing_git, init_repo
from tests.test_backups import commit, write

from gitpush_studio.core import (batch_ignore, fs, ghdump, gitobj, history,
                                 lfs, licenses, pack, refnames, remotes,
                                 txtparts)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.ghrender import TITLE_PREFIX
from gitpush_studio.core.git import Git


class TmpCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


def denied_open(nombre: str) -> "mock._patch":
    """Abrir un archivo llamado `nombre` da «permiso denegado»."""
    real = open

    def abrir(ruta, *a: object, **kw: object):
        if os.path.basename(os.fspath(ruta)) == nombre:
            raise PermissionError(13, "Permiso denegado")
        return real(ruta, *a, **kw)
    return mock.patch("builtins.open", abrir)


# ------------------------------------------------------------------ #
#  Dónde se escriben los TXT                                          #
# ------------------------------------------------------------------ #
class WhereTheProjectTxtGoes(TmpCase):

    def ours(self, nombre: str) -> Path:
        ruta = self.tmp / nombre
        ruta.write_bytes(pack.TXT_STARTS[0] + b"\nresto\n")
        return ruta

    def test_what_is_not_there_or_cannot_be_read_is_not_ours(self):
        self.assertFalse(pack.is_generated_txt(self.tmp / "no-existe.txt"))
        nuestro = self.ours("proyecto.txt")
        self.assertTrue(pack.is_generated_txt(nuestro))
        with denied_open("proyecto.txt"):
            self.assertFalse(pack.is_generated_txt(nuestro))

    def test_a_txt_that_cannot_be_read_is_never_overwritten(self):
        nuestro = self.ours("proyecto.txt")
        self.assertEqual(pack.free_txt_path(nuestro), (nuestro, False))
        with denied_open("proyecto.txt"):
            elegido, cambiado = pack.free_txt_path(nuestro)
        self.assertEqual(elegido.name, "proyecto-unificado.txt")
        self.assertTrue(cambiado)

    def test_the_new_name_keeps_the_ending_or_gets_txt(self):
        con_final = write(self.tmp, "notas.md", "mías\n")
        sin_final = write(self.tmp, "apuntes", "míos\n")
        self.assertEqual(pack.free_txt_path(str(con_final)),
                         (self.tmp / "notas-unificado.md", True))
        self.assertEqual(pack.free_txt_path(str(sin_final)),
                         (self.tmp / "apuntes-unificado.txt", True))

    def test_when_every_name_is_taken_it_stops_instead_of_overwriting(self):
        mio = write(self.tmp, "notas.txt", "mis apuntes\n")
        for nombre in ("notas-unificado.txt", "notas-unificado-2.txt",
                       "notas-unificado-3.txt"):
            write(self.tmp, nombre, "también míos\n")
        with self.assertRaises(StepError) as error:
            pack.free_txt_path(mio, limite=3)
        self.assertIn("ya existen 3 variantes", str(error.exception))
        self.assertEqual(pack.free_txt_path(mio, limite=4)[0].name,
                         "notas-unificado-4.txt")
        self.assertEqual(mio.read_bytes(), b"mis apuntes\n")


class WhereTheGitHubHistoryGoes(TmpCase):

    def ours(self, nombre: str) -> Path:
        ruta = self.tmp / nombre
        ruta.write_bytes(TITLE_PREFIX.encode("utf-8") + b" algo\n")
        return ruta

    def test_what_is_not_there_or_cannot_be_read_is_not_ours(self):
        self.assertFalse(ghdump.is_dump(self.tmp / "no-existe.txt"))
        nuestro = self.ours("historial.txt")
        self.assertTrue(ghdump.is_dump(nuestro))
        with denied_open("historial.txt"):
            self.assertFalse(ghdump.is_dump(nuestro))
            elegido, cambiado = ghdump.free_output_path(nuestro)
        self.assertEqual(elegido.name, "historial-historial.txt")
        self.assertTrue(cambiado)

    def test_a_free_place_or_our_own_file_keeps_its_name(self):
        libre = self.tmp / "nuevo.txt"
        self.assertEqual(ghdump.free_output_path(libre),
                         (libre.resolve(), False))
        nuestro = self.ours("historial.txt")
        self.assertEqual(ghdump.free_output_path(nuestro),
                         (nuestro.resolve(), False))

    def test_the_new_name_keeps_the_ending_or_gets_txt(self):
        con_final = write(self.tmp, "notas.md", "mías\n")
        sin_final = write(self.tmp, "apuntes", "míos\n")
        self.assertEqual(ghdump.free_output_path(con_final)[0].name,
                         "notas-historial.md")
        self.assertEqual(ghdump.free_output_path(sin_final)[0].name,
                         "apuntes-historial.txt")

    def test_when_every_name_is_taken_it_stops_instead_of_overwriting(self):
        mio = write(self.tmp, "repo.txt", "mis apuntes\n")
        for nombre in ("repo-historial.txt", "repo-historial-2.txt"):
            write(self.tmp, nombre, "también míos\n")
        with mock.patch.object(ghdump, "MAX_NAME_TRIES", 2):
            with self.assertRaises(StepError) as error:
                ghdump.free_output_path(mio)
        self.assertIn("No encuentro un nombre libre", str(error.exception))
        self.assertEqual(ghdump.free_output_path(mio)[0].name,
                         "repo-historial-3.txt")
        self.assertEqual(mio.read_bytes(), b"mis apuntes\n")


# ------------------------------------------------------------------ #
#  Las partes de un TXT grande                                        #
# ------------------------------------------------------------------ #
class ThePartsOfABigTxt(TmpCase):
    """Al rehacer un TXT partido se quitan las partes de la vez anterior.
    Solo las NUESTRAS: nombre «parte-N-de-M.txt» y contenido que empieza
    como un TXT de la app. Y la carpeta, solo si no queda nada más."""

    def setUp(self) -> None:
        super().setUp()
        self.txt = self.tmp / "proyecto.txt"
        self.carpeta = self.tmp / "proyecto-partes"

    def part(self, nombre: str, carpeta: Path = None) -> Path:
        ruta = (carpeta or self.carpeta) / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(pack.TXT_STARTS[0] + b"\ncontenido\n")
        return ruta

    def test_only_a_file_with_our_name_and_our_start_is_a_part(self):
        buena = self.part("parte-01-de-02.txt")
        self.assertTrue(txtparts.is_part_file(buena))
        otro_nombre = self.part("apuntes.txt")
        self.assertFalse(txtparts.is_part_file(otro_nombre))
        otro_contenido = write(self.carpeta, "parte-02-de-02.txt", "mío\n")
        self.assertFalse(txtparts.is_part_file(otro_contenido))
        (self.carpeta / "parte-03-de-03.txt").mkdir()
        self.assertFalse(txtparts.is_part_file(
            self.carpeta / "parte-03-de-03.txt"))
        self.assertFalse(txtparts.is_part_file(
            self.carpeta / "parte-09-de-09.txt"))          # no existe
        with denied_open("parte-01-de-02.txt"):
            self.assertFalse(txtparts.is_part_file(buena))

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix",
                         "enlaces de POSIX")
    def test_a_link_named_like_a_part_is_not_one(self):
        buena = self.part("parte-01-de-02.txt")
        enlace = self.carpeta / "parte-02-de-02.txt"
        os.symlink(str(buena), str(enlace))
        self.assertFalse(txtparts.is_part_file(enlace))
        txtparts._remove_stale_parts(self.carpeta, [])
        self.assertTrue(os.path.islink(enlace))
        self.assertFalse(buena.exists())

    def test_a_folder_is_ours_only_if_everything_in_it_is(self):
        self.assertTrue(txtparts._folder_is_ours(self.carpeta))   # no existe
        self.part("parte-01-de-02.txt")
        self.part("parte-02-de-02.txt")
        self.assertTrue(txtparts._folder_is_ours(self.carpeta))
        write(self.carpeta, "notas-mias.txt", "N\n")
        self.assertFalse(txtparts._folder_is_ours(self.carpeta))
        # Un archivo con ese nombre no es una carpeta de partes.
        archivo = write(self.tmp, "otro-partes", "soy un archivo\n")
        self.assertFalse(txtparts._folder_is_ours(archivo))

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix",
                         "enlaces de POSIX")
    def test_a_link_to_a_folder_of_parts_is_not_a_folder_of_ours(self):
        # Aunque al otro lado solo haya partes nuestras: lo que hay al
        # otro lado de un enlace no es de aquí, y ahí no se borra nada.
        otra = self.tmp / "en-otro-sitio"
        parte = self.part("parte-01-de-01.txt", otra)
        os.symlink(str(otra), str(self.carpeta))
        self.assertTrue(txtparts._folder_is_ours(otra))
        self.assertFalse(txtparts._folder_is_ours(self.carpeta))
        vacia = self.tmp / "vacia"
        vacia.mkdir()
        enlace_a_vacia = self.tmp / "enlace-a-vacia"
        os.symlink(str(vacia), str(enlace_a_vacia))
        self.assertFalse(txtparts._folder_is_ours(enlace_a_vacia))
        self.assertTrue(parte.is_file())

    def test_a_folder_that_cannot_be_looked_at_is_not_ours(self):
        self.part("parte-01-de-01.txt")
        with mock.patch.object(os, "listdir",
                               side_effect=PermissionError(13, "denegado")):
            self.assertFalse(txtparts._folder_is_ours(self.carpeta))
        real = os.lstat

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            if os.fspath(ruta) == str(self.carpeta):
                raise PermissionError(13, "denegado")
            return real(ruta, *a, **kw)
        with mock.patch.object(os, "lstat", lstat):
            self.assertFalse(txtparts._folder_is_ours(self.carpeta))

    def test_a_folder_with_something_of_yours_gets_another_name(self):
        self.assertEqual(txtparts.parts_folder(self.txt), self.carpeta)
        write(self.carpeta, "notas-mias.txt", "N\n")
        self.assertEqual(txtparts.parts_folder(self.txt).name,
                         "proyecto-partes-2")
        write(self.tmp / "proyecto-partes-2", "mas-notas.txt", "N\n")
        self.assertEqual(txtparts.parts_folder(self.txt).name,
                         "proyecto-partes-3")
        with self.assertRaises(StepError):
            txtparts.parts_folder(self.txt, limit=2)

    def test_stale_parts_go_and_everything_else_stays(self):
        vieja = self.part("parte-03-de-03.txt")
        nueva = self.part("parte-01-de-02.txt")
        mio = write(self.carpeta, "notas-mias.txt", "N\n")
        parecido = write(self.carpeta, "parte-01-de-09.txt", "mío también\n")
        txtparts._remove_stale_parts(self.carpeta, [nueva])
        self.assertFalse(vieja.exists())
        for ruta in (nueva, mio, parecido):
            self.assertTrue(ruta.exists(), ruta.name)
        # Una carpeta que no existe o no se deja listar: nada que hacer.
        txtparts._remove_stale_parts(self.tmp / "no-existe", [])

    def test_a_part_that_cannot_be_removed_does_not_stop_the_rest(self):
        terca = self.part("parte-01-de-02.txt")
        docil = self.part("parte-02-de-02.txt")
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.path.basename(os.fspath(ruta)) == terca.name:
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            txtparts._remove_old_parts(self.txt)
        self.assertTrue(terca.exists())
        self.assertFalse(docil.exists())
        # Como no quedó vacía, la carpeta sigue.
        self.assertTrue(self.carpeta.is_dir())

    def test_old_parts_go_with_their_folder_only_if_nothing_else_is_there(self):
        self.part("parte-01-de-02.txt")
        self.part("parte-02-de-02.txt")
        txtparts._remove_old_parts(self.txt)
        self.assertFalse(self.carpeta.exists())
        # Con algo tuyo dentro, no se toca NADA: ni las partes.
        parte = self.part("parte-01-de-01.txt")
        mio = write(self.carpeta, "notas-mias.txt", "N\n")
        txtparts._remove_old_parts(self.txt)
        self.assertTrue(parte.exists())
        self.assertEqual(mio.read_bytes(), b"N\n")
        # Y sin carpeta de partes no pasa nada.
        txtparts._remove_old_parts(self.tmp / "otro.txt")


# ------------------------------------------------------------------ #
#  A qué repositorio publica una carpeta                              #
# ------------------------------------------------------------------ #
class WhereAFolderPublishes(TmpCase):

    def config(self, texto: str) -> str:
        ruta = self.tmp / ".git" / "config"
        ruta.parent.mkdir(exist_ok=True)
        ruta.write_text(texto, encoding="utf-8")
        return str(self.tmp)

    def test_the_address_is_read_as_git_reads_it(self):
        casos = [
            ("url = https://github.com/ana/proj.git",
             "https://github.com/ana/proj.git"),
            ('url = "https://github.com/ana/proj.git"  # la buena',
             "https://github.com/ana/proj.git"),
            ('url = "https://ejemplo.com/a#b;c.git" ; fin',
             "https://ejemplo.com/a#b;c.git"),
            ("url = C:\\\\repos\\\\proj.git", "C:\\repos\\proj.git"),
            ('url = "con \\"comillas\\" dentro"', 'con "comillas" dentro'),
            ("url = a\\tb", "a\tb"),
            ("url = sin-cerrar\\", "sin-cerrar\\"),
        ]
        for linea, esperado in casos:
            with self.subTest(linea=linea):
                carpeta = self.config(f'[remote "origin"]\n\t{linea}\n')
                self.assertEqual(remotes.configured_origin(carpeta), esperado)

    def test_only_the_origin_section_counts(self):
        carpeta = self.config(
            '[remote "otro"]\n\turl = https://otro\n'
            '[core]\n\turl = https://nada\n'
            '[remote "origin"]\n\tfetch = +refs/*\n\tURL = https://bueno\n'
            '[branch "main"]\n\turl = https://tampoco\n')
        self.assertEqual(remotes.configured_origin(carpeta), "https://bueno")
        self.assertEqual(remotes.configured_origin(self.config(
            "[remote.origin]\n\turl = https://antiguo\n")), "https://antiguo")
        self.assertEqual(remotes.configured_origin(self.config(
            '[remote "otro"]\n\turl = https://otro\n')), "")

    def test_a_loose_line_before_any_section_belongs_to_nobody(self):
        """Lo que haya antes de la primera sección no es de «origin» (ni
        de nadie: para git ese archivo está mal escrito)."""
        suelta = "\turl = https://suelta\n"
        self.assertEqual(remotes.configured_origin(self.config(
            suelta + "[core]\n\tbare = false\n")), "")
        self.assertEqual(remotes.configured_origin(self.config(
            suelta + '[remote "origin"]\n\turl = https://bueno\n')),
            "https://bueno")

    def test_a_config_that_cannot_be_read_gives_nothing(self):
        carpeta = self.config('[remote "origin"]\n\turl = https://x\n')
        with mock.patch.object(Path, "read_text",
                               side_effect=PermissionError(13, "denegado")):
            self.assertEqual(remotes.configured_origin(carpeta), "")
        self.assertEqual(remotes.configured_origin(str(self.tmp / "no")), "")
        with mock.patch.object(remotes, "_MAX_CONFIG", 10):
            self.assertEqual(remotes.configured_origin(carpeta), "")


class BranchNames(unittest.TestCase):

    def test_names_that_cannot_be_written_or_are_too_long_are_refused(self):
        self.assertIn("caracteres que no son válidos",
                      refnames.branch_problem("rama-\udcff"))
        self.assertIn("demasiado largo", refnames.branch_problem("a" * 201))
        self.assertEqual(refnames.branch_problem("a" * 200), "")
        # Lo que cuenta son los bytes: cien «ñ» son doscientos.
        self.assertEqual(refnames.branch_problem("ñ" * 100), "")
        self.assertIn("demasiado largo", refnames.branch_problem("ñ" * 101))

    def test_spaces_are_named_as_what_they_are(self):
        fuera = "El nombre de la rama no puede empezar ni acabar con espacios."
        for nombre in (" main", "main ", "\tmain", "main\n"):
            with self.subTest(nombre=repr(nombre)):
                self.assertEqual(refnames.branch_problem(nombre), fuera)
        self.assertEqual(refnames.branch_problem("mi rama"),
                         "El nombre de la rama no puede llevar «espacio».")
        self.assertEqual(refnames.branch_problem("a b:c"),
                         "El nombre de la rama no puede llevar «espacio» "
                         "«:».")

    def test_valid_is_the_same_as_having_no_problem(self):
        for nombre in ("main", "feature/x", "v1.0"):
            self.assertTrue(refnames.valid_branch_name(nombre), nombre)
        for nombre in ("", "-x", "a..b", "HEAD", "a b", "x.lock", None):
            self.assertFalse(refnames.valid_branch_name(nombre), nombre)


# ------------------------------------------------------------------ #
#  El identificador con el que se decide qué se puede borrar          #
# ------------------------------------------------------------------ #
class ContentIdsOfFilesThatMove(TmpCase):

    def test_a_file_that_changes_size_while_being_read_has_no_id(self):
        ruta = write(self.tmp, "a.txt", "contenido\n")
        real = os.fstat

        class Crecido:
            """Lo que diría el sistema si el archivo hubiera crecido."""

            def __init__(self, info: os.stat_result) -> None:
                self.st_mode = info.st_mode
                self.st_size = info.st_size + 5
        with mock.patch.object(os, "fstat", lambda fd: Crecido(real(fd))):
            with self.assertRaises(OSError) as error:
                gitobj.file_blob_id(ruta)
        self.assertIn("cambió mientras se leía", str(error.exception))
        # Sin el cambio, el identificador es el de git.
        self.assertEqual(gitobj.file_blob_id(ruta),
                         gitobj.blob_id(b"contenido\n"))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "tuberías con nombre")
    def test_a_file_swapped_for_a_pipe_after_looking_is_refused(self):
        normal = write(self.tmp, "normal.txt", "x\n")
        tuberia = self.tmp / "tuberia"
        os.mkfifo(tuberia)
        como_archivo = os.lstat(normal)
        real = os.lstat

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            # Al mirar parecía un archivo normal; al abrir ya no lo es.
            if os.fspath(ruta) == str(tuberia):
                return como_archivo
            return real(ruta, *a, **kw)
        with mock.patch.object(os, "lstat", lstat):
            with self.assertRaises(ValueError) as error:
                gitobj.file_blob_id(tuberia)
        self.assertIn("no es un archivo normal", str(error.exception))

    def test_what_is_not_a_file_is_refused_without_opening_it(self):
        # Una carpeta, una tubería: abrirlas podría bloquear o leer sin
        # fin. Se rechazan mirando, antes de abrir nada.
        carpeta = self.tmp / "carpeta"
        carpeta.mkdir()
        candidatos = [carpeta]
        if hasattr(os, "mkfifo"):
            tuberia = self.tmp / "tuberia"
            os.mkfifo(tuberia)
            candidatos.append(tuberia)
        abrir = AssertionError("se intentó abrir")
        for ruta in candidatos:
            with self.subTest(ruta=ruta.name):
                with mock.patch.object(os, "open", side_effect=abrir):
                    with self.assertRaises(ValueError) as error:
                        gitobj.file_blob_id(ruta)
                self.assertIn("no es un archivo normal",
                              str(error.exception))

    def test_the_format_is_told_by_the_length_of_the_id(self):
        self.assertEqual(gitobj.algorithm_for("a" * 40), "sha1")
        self.assertEqual(gitobj.algorithm_for("a" * 64), "sha256")
        self.assertEqual(gitobj.algorithm_for(""), "sha1")
        self.assertEqual(gitobj.null_oid("a" * 40), "0" * 40)
        self.assertEqual(gitobj.null_oid("a" * 64), "0" * 64)
        self.assertEqual(gitobj.null_oid(""), "0" * 40)


# ------------------------------------------------------------------ #
#  Rutas escritas a mano                                              #
# ------------------------------------------------------------------ #
class PathsTypedByHand(unittest.TestCase):

    def test_a_git_bash_path_becomes_a_drive_only_on_windows(self):
        with mock.patch.object(fs, "IS_WINDOWS", True):
            convertido = fs.normalize_path("/c/Users/ana/proyecto")
        self.assertEqual(Path(convertido).as_posix(), "C:/Users/ana/proyecto")
        with mock.patch.object(fs, "IS_WINDOWS", False):
            self.assertEqual(Path(fs.normalize_path("/c/Users/ana"))
                             .as_posix(), "/c/Users/ana")

    def test_a_name_that_is_not_utf8_is_shown_without_raising(self):
        # Así representa Python un nombre con un byte que no es UTF-8.
        raro = "informe\udcff.txt"
        mostrado = fs.display_name(raro)
        self.assertEqual(mostrado, "informe\ufffd.txt")
        mostrado.encode("utf-8")
        self.assertEqual(fs.display_name("año.txt"), "año.txt")

    def test_quotes_and_blanks_around_are_dropped(self):
        self.assertEqual(fs.normalize_path('  "mi carpeta"  '),
                         str(Path("mi carpeta")))
        self.assertEqual(fs.normalize_path(""), "")
        self.assertEqual(fs.normalize_path(None), "")


# ------------------------------------------------------------------ #
#  Lo que no se dice                                                  #
# ------------------------------------------------------------------ #
class WhatIsNotSaid(unittest.TestCase):

    def test_a_version_is_neither_a_merge_nor_a_backup_unless_said(self):
        version = history.Version("sha", "corto", "fecha", "autor", "asunto")
        self.assertEqual((version.files, version.insertions,
                          version.deletions, version.branch,
                          version.is_merge, version.is_backup),
                         (0, 0, 0, "", False, False))
        respaldo = history.Version("sha", "corto", "fecha", "", "asunto",
                                   branch="respaldo-x")
        self.assertTrue(respaldo.is_backup)

    def test_what_a_project_leaves_out_cannot_be_changed_afterwards(self):
        # Se calcula una vez y se enseña antes de publicar: lo que se
        # publique tiene que ser lo que se enseñó.
        decidido = batch_ignore.ProjectIgnores(
            folder="/una/carpeta", own=("a.txt",), excluded=(),
            candidates=())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            decidido.own = ()
        self.assertEqual(decidido.own, ("a.txt",))


# ------------------------------------------------------------------ #
#  La licencia                                                        #
# ------------------------------------------------------------------ #
class LicenseEdges(TmpCase):

    def test_a_folder_that_cannot_be_listed_has_no_license_to_protect(self):
        self.assertEqual(licenses.existing_license(self.tmp / "no-existe"),
                         "")

    def test_an_entry_that_cannot_be_looked_at_is_skipped(self):
        write(self.tmp, "LICENSE", "la mía\n")
        self.assertEqual(licenses.existing_license(self.tmp), "LICENSE")
        with mock.patch.object(Path, "is_file",
                               side_effect=PermissionError(13, "denegado")):
            self.assertEqual(licenses.existing_license(self.tmp), "")

    def test_no_key_means_no_text_and_no_request(self):
        peticiones: List[tuple] = []

        def api(*args: object, **kwargs: object) -> tuple:
            peticiones.append(args)
            return 404, {"message": "Not Found"}
        with mock.patch.object(licenses.github, "api", api):
            self.assertEqual(licenses.license_text(""), "")
            self.assertEqual(licenses.write_license(self.tmp, "", "Ana"),
                             ("", "Sin licencia: no se añade ninguna."))
        # Ni se pide (un fallo de la petición se callaría: hay que
        # comprobar que no se hizo).
        self.assertEqual(peticiones, [])
        self.assertEqual(os.listdir(self.tmp), [])

    def test_an_answer_that_is_not_what_was_asked_gives_no_text(self):
        respuestas = ((200, "esto no es lo esperado"),
                      (200, ["tampoco"]),
                      (200, {"otra": "cosa"}),
                      (404, {"message": "Not Found"}),
                      (500, {"body": "un texto que llega con un error"}))
        for codigo, cuerpo in respuestas:
            with self.subTest(codigo=codigo, cuerpo=cuerpo):
                with mock.patch.object(licenses.github, "api",
                                       return_value=(codigo, cuerpo)):
                    self.assertEqual(licenses.fetch_text("mit"), "")
        with mock.patch.object(licenses.github, "api",
                               return_value=(200, {"body": "el texto"})):
            self.assertEqual(licenses.fetch_text("mit"), "el texto")

    def test_only_a_text_with_a_blank_for_the_owner_needs_one(self):
        self.assertFalse(licenses.needs_owner("Texto sin ningún hueco."))
        for hueco in licenses.OWNER_HOLES:
            self.assertTrue(licenses.needs_owner(f"Copyright {hueco}"), hueco)
        todos = " ".join(licenses.OWNER_HOLES)
        self.assertTrue(licenses.needs_owner(todos))

    def test_a_license_is_found_by_its_key_or_by_its_name(self):
        for clave, nombre, _ in licenses.CATALOG:
            with self.subTest(clave=clave):
                self.assertEqual(licenses.normalize_key(clave), clave)
                self.assertEqual(licenses.normalize_key(f"  {nombre} "), clave)
                self.assertEqual(licenses.normalize_key(nombre.upper()),
                                 clave)
        self.assertEqual(licenses.normalize_key("ninguna"), licenses.NONE)
        self.assertEqual(licenses.normalize_key(None), licenses.NONE)
        self.assertIsNone(licenses.normalize_key("una que no existe"))

    def test_which_ones_come_with_the_application(self):
        self.assertTrue(licenses.BUNDLED)
        for clave in licenses.BUNDLED:
            self.assertTrue(licenses.is_bundled(clave), clave)
        self.assertFalse(licenses.is_bundled("una-que-no-existe"))
        self.assertFalse(licenses.is_bundled(""))

    def test_a_downloaded_text_is_used_even_if_it_cannot_be_cached(self):
        oficial = "Texto oficial de [fullname] en [year]"
        with mock.patch.object(licenses, "CACHE_DIR", self.tmp / "cache"), \
                mock.patch.object(licenses.github, "api",
                                  return_value=(200, {"body": oficial})), \
                mock.patch.object(licenses, "write_bytes",
                                  side_effect=OSError(28, "sin espacio")):
            self.assertEqual(licenses.license_text("unlicense"), oficial)
        self.assertFalse((self.tmp / "cache").exists())

    def test_the_written_license_always_ends_with_a_newline(self):
        proyecto = self.tmp / "proyecto"
        proyecto.mkdir()
        for texto in ("Sin salto al final", "Con salto al final\n"):
            with self.subTest(texto=texto):
                destino = proyecto / "LICENSE"
                if destino.exists():
                    destino.unlink()
                with mock.patch.object(licenses, "license_text",
                                       return_value=texto):
                    nombre, _ = licenses.write_license(proyecto, "mit", "Ana")
                self.assertEqual(nombre, "LICENSE")
                self.assertEqual(destino.read_text(encoding="utf-8"),
                                 texto.rstrip("\n") + "\n")

    def test_a_license_that_appears_at_the_last_moment_is_not_replaced(self):
        proyecto = self.tmp / "proyecto"
        proyecto.mkdir()
        real = licenses.license_text

        def text_and_someone_writes(key: str, token: str = "") -> str:
            # Entre mirar si había licencia y escribirla, aparece una.
            (proyecto / "LICENSE").write_text("la de otro\n",
                                              encoding="utf-8")
            return real(key, token)
        with mock.patch.object(licenses, "license_text",
                               text_and_someone_writes):
            nombre, mensaje = licenses.write_license(proyecto, "mit", "Ana")
        self.assertEqual(nombre, "")
        self.assertIn("ya tiene «LICENSE»", mensaje)
        self.assertEqual((proyecto / "LICENSE").read_text(encoding="utf-8"),
                         "la de otro\n")


# ------------------------------------------------------------------ #
#  Git LFS                                                            #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class LfsEdges(TmpCase):

    def setUp(self) -> None:
        super().setUp()
        self.repo = Path(init_repo(self.tmp / "r"))
        write(self.repo, "a.txt", "A\n")
        commit(self.repo, "primera")
        write(self.repo, "grande.bin", b"\x00" * 64)
        write(self.repo, "otro.bin", b"\x01" * 64)

    def lfs_answers(self, respuestas: dict, llamadas: List[List[str]]
                    ) -> "mock._patch":
        """`git lfs <orden>` responde lo que diga `respuestas`
        {orden: (código, error)}; lo demás es git de verdad."""
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["lfs"]:
                llamadas.append(list(args))
                codigo, error = respuestas.get(args[1], (0, ""))
                if callable(codigo):
                    codigo, error = codigo(args)
                if codigo != 0 and kw.get("check", True):
                    # Como git de verdad: quien pide «check» se entera
                    # con una excepción, no mirando el código.
                    raise StepError("Falló: git " + " ".join(args))
                return subprocess.CompletedProcess(args, codigo, "", error)
            return real(gself, args, *a, **kw)
        return mock.patch.object(Git, "run", run)

    def test_without_lfs_installed_it_says_so_and_touches_nothing(self):
        llamadas: List[List[str]] = []
        with self.lfs_answers({"version": (1, "no es una orden de git")},
                              llamadas):
            self.assertFalse(lfs.lfs_available(Git()))
            with self.assertRaises(StepError) as caught:
                lfs.track(str(self.repo), ["grande.bin"])
        self.assertEqual(str(caught.exception), lfs.LFS_MISSING)
        self.assertEqual([orden[1] for orden in llamadas],
                         ["version", "version"])
        self.assertFalse((self.repo / ".gitattributes").exists())

    def test_not_knowing_the_history_is_not_having_it_there(self):
        g = Git()
        self.assertTrue(lfs.in_history(g, str(self.repo), "a.txt"))
        self.assertFalse(lfs.in_history(g, str(self.repo), "grande.bin"))
        with failing_git(["--literal-pathspecs", "log"], code=128):
            self.assertFalse(lfs.in_history(g, str(self.repo), "a.txt"))

    def test_if_lfs_cannot_be_enabled_nothing_is_touched(self):
        for error, esperado in (("fallo de permisos", "fallo de permisos"),
                                ("", "error desconocido")):
            with self.subTest(error=error):
                llamadas: List[List[str]] = []
                with self.lfs_answers({"install": (1, error)}, llamadas):
                    with self.assertRaises(StepError) as caught:
                        lfs.track(str(self.repo), ["grande.bin"])
                self.assertIn("No pude activar Git LFS", str(caught.exception))
                self.assertIn(esperado, str(caught.exception))
                self.assertNotIn(["lfs", "track", "--filename", "--",
                                  "grande.bin"], llamadas)
                self.assertFalse((self.repo / ".gitattributes").exists())

    def test_a_file_lfs_refuses_is_reported_with_its_reason(self):
        def segun_archivo(args: List[str]) -> tuple:
            return (1, "no me gusta\n") if args[-1] == "otro.bin" else (0, "")
        llamadas: List[List[str]] = []
        registro: List[str] = []
        with self.lfs_answers({"track": (segun_archivo, "")}, llamadas):
            hechos, problemas = lfs.track(
                str(self.repo), ["grande.bin", "otro.bin"],
                log=lambda texto, tag="dim": registro.append(texto))
        self.assertEqual(hechos, ["grande.bin"])
        self.assertEqual(problemas, [("otro.bin", "no me gusta")])
        self.assertEqual(len(registro), 1)
        self.assertIn("1 archivo(s) grande(s) irán por Git LFS", registro[0])

    def test_a_refusal_without_words_still_says_something(self):
        with self.lfs_answers({"track": (1, "")}, []):
            hechos, problemas = lfs.track(str(self.repo), ["grande.bin"])
        self.assertEqual(hechos, [])
        self.assertEqual(problemas, [("grande.bin", "git lfs track falló")])

    def test_what_is_already_in_history_stops_before_enabling_anything(self):
        llamadas: List[List[str]] = []
        with self.lfs_answers({}, llamadas):
            hechos, problemas = lfs.track(str(self.repo),
                                          ["a.txt", "grande.bin"])
        self.assertEqual(hechos, [])
        self.assertEqual([ruta for ruta, _ in problemas], ["a.txt"])
        self.assertEqual([c for c in llamadas if c[1] != "version"], [])

    def test_asking_which_files_go_by_lfs_never_fails(self):
        g = Git()
        self.assertEqual(lfs.lfs_tracked(g, str(self.repo), []), set())
        self.assertEqual(lfs.lfs_tracked(g, str(self.tmp), ["x.bin"]), set())
        with failing_git(["check-attr"], code=128):
            self.assertEqual(lfs.lfs_tracked(g, str(self.repo),
                                             ["grande.bin"]), set())
        write(self.repo, ".gitattributes", "grande.bin filter=lfs\n")
        self.assertEqual(lfs.lfs_tracked(g, str(self.repo),
                                         ["grande.bin", "otro.bin"]),
                         {"grande.bin"})

    def test_none_of_its_questions_is_shown_in_the_log(self) -> None:
        """Son preguntas internas, y una de ellas se hace por cada
        archivo: si se mostraran, el registro se llenaría de órdenes que
        nadie ha pedido."""
        hechas: List[str] = []
        mostradas: List[str] = []

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            orden = " ".join(args[:2])
            hechas.append(orden)
            se_muestra = kw.get("echo", True)
            if se_muestra:
                mostradas.append(orden)
            vacio = b"" if kw.get("binary") else ""
            return subprocess.CompletedProcess(args, 0, vacio, vacio)
        with mock.patch.object(Git, "run", run):
            g = Git()
            lfs.track(str(self.repo), ["grande.bin"], git=g)
            lfs.lfs_tracked(g, str(self.repo), ["grande.bin"])
        self.assertEqual(hechas, ["lfs version", "--literal-pathspecs log",
                                  "lfs install", "lfs track",
                                  "check-attr -z"])
        self.assertEqual(mostradas, [])


if __name__ == "__main__":
    unittest.main()
