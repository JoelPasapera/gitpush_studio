# -*- coding: utf-8 -*-
"""Nada se toca a través de un enlace.

Una carpeta del proyecto puede acabar siendo un enlace simbólico a otra:
los datos se movieron a otro disco y se dejó el enlace para que todo
siga «en su sitio». El sistema enseña lo de dentro como si estuviera en
el proyecto, pero no lo está: es otra carpeta, quizá de otro programa.
Git lo sabe (da esos archivos por borrados y nunca escribe ni borra
ahí). Estas pruebas exigen lo mismo de todo lo que borra o escribe aquí:

  · traer cambios: lo que GitHub borró «ahí dentro» no se borra al otro
    lado, y lo que GitHub cambió o añadió ahí es un choque;
  · recuperar un respaldo o restaurar una versión: ni se borra ni se
    escribe al otro lado;
  · la copia de seguridad no se lleva lo que hay al otro lado como si
    fuera del proyecto;
  · el borrado verificado (`remove_verified`) se niega aunque el
    contenido coincida byte a byte con lo guardado.

En cada prueba se compara la carpeta del otro lado antes y después.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List
from unittest import mock

from tests.gitenv import HAVE_GIT, git, init_repo
from tests.test_backups import (commit, rev, show, snapshot, tree_with,
                                write)
from tests.test_pull_merge import PullCase

from gitpush_studio.core import history, integrate, safekeeping, sync
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git

LINKS = os.name == "posix" and hasattr(os, "symlink")


def move_out_and_link(folder: Path, rel: str, outside: Path) -> None:
    """Mueve `folder/rel` a `outside` y deja un enlace en su sitio."""
    shutil.move(str(folder / rel), str(outside))
    os.symlink(str(outside), str(folder / rel))


def tree_paths(folder: Path, ref: str) -> Dict[str, str]:
    """{ruta: modo} de todo lo que guarda un commit."""
    salida = git(folder, "ls-tree", "-r", ref)
    return {linea.split("\t", 1)[1]: linea.split()[0]
            for linea in salida.splitlines()}


# ------------------------------------------------------------------ #
#  La comprobación en sí                                              #
# ------------------------------------------------------------------ #
class WhatCountsAsARealFolder(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.raiz = self.tmp / "proyecto"
        write(self.raiz, "real/dentro/x.txt", "X\n")
        write(self.raiz, "archivo", "soy un archivo\n")

    def inside(self, rel: str) -> bool:
        return safekeeping.inside_real_folders(self.raiz, rel)

    def test_real_folders_and_missing_ones_do_not_get_in_the_way(self):
        self.assertTrue(self.inside("suelto.txt"))
        self.assertTrue(self.inside("real/dentro/x.txt"))
        self.assertTrue(self.inside("real/dentro/no-existe.txt"))
        self.assertTrue(self.inside("aun/no/existe/x.txt"))
        # Solo cuentan los tramos ANTERIORES al último.
        self.assertTrue(self.inside("archivo"))
        self.assertTrue(self.inside("real/dentro"))

    def test_a_file_in_the_way_is_not_a_folder(self):
        self.assertFalse(self.inside("archivo/x.txt"))
        self.assertFalse(self.inside("archivo/mas/x.txt"))
        self.assertFalse(self.inside("real/dentro/x.txt/y"))

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_in_the_way_is_not_a_folder_wherever_it_points(self):
        fuera = self.tmp / "fuera"
        write(fuera, "x.txt", "X\n")
        os.symlink(str(fuera), str(self.raiz / "a-fuera"))
        os.symlink("real", str(self.raiz / "a-dentro"))
        os.symlink("archivo", str(self.raiz / "a-archivo"))
        os.symlink("no-existe", str(self.raiz / "roto"))
        os.symlink(str(fuera), str(self.raiz / "real" / "hondo"))
        for rel in ("a-fuera/x.txt", "a-dentro/dentro/x.txt",
                    "a-archivo/x.txt", "roto/x.txt", "real/hondo/x.txt"):
            with self.subTest(rel=rel):
                self.assertFalse(self.inside(rel))
        # El enlace en sí (último tramo) no es «a través de» nada.
        self.assertTrue(self.inside("a-fuera"))
        self.assertTrue(self.inside("real/hondo"))

    def test_a_folder_that_cannot_be_looked_at_is_not_trusted(self):
        real = os.lstat

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            if os.path.basename(os.fspath(ruta)) == "dentro":
                raise PermissionError(13, "Permiso denegado")
            return real(ruta, *a, **kw)
        with mock.patch.object(os, "lstat", lstat):
            self.assertFalse(self.inside("real/dentro/x.txt"))
            self.assertTrue(self.inside("real/otro.txt"))

    def test_what_was_already_looked_at_is_remembered(self):
        vistos: Dict[str, bool] = {}
        miradas: List[str] = []
        real = os.lstat

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            miradas.append(os.path.relpath(os.fspath(ruta), self.raiz))
            return real(ruta, *a, **kw)
        with mock.patch.object(os, "lstat", lstat):
            for rel in ("real/dentro/x.txt", "real/dentro/y.txt",
                        "real/z.txt", "archivo/x.txt", "archivo/y.txt"):
                safekeeping.inside_real_folders(self.raiz, rel, vistos)
        self.assertEqual(vistos, {"real": True, "real/dentro": True,
                                  "archivo": False})
        self.assertEqual(sorted(miradas),
                         ["archivo", "real", os.path.join("real", "dentro")])


# ------------------------------------------------------------------ #
#  Traer cambios                                                      #
# ------------------------------------------------------------------ #
@unittest.skipUnless(LINKS, "enlaces de POSIX")
class PullingWithAFolderThatIsALink(PullCase):

    def setUp(self) -> None:
        super().setUp()
        write(self.pc1, "d/x.txt", "X importante\n")
        write(self.pc1, "d/y.txt", "Y importante\n")
        self.publish_pc1()
        self.assertEqual(self.pull().status, "ok")
        self.fuera = self.tmp / "en-otro-disco"

    def link_the_folder(self) -> Dict[str, str]:
        move_out_and_link(self.pc2, "d", self.fuera)
        return snapshot(self.fuera)

    def assert_other_side_intact(self, antes: Dict[str, str]) -> None:
        self.assertEqual(snapshot(self.fuera), antes)
        self.assertTrue(os.path.islink(self.pc2 / "d"))
        self.assertEqual(os.readlink(self.pc2 / "d"), str(self.fuera))

    def test_what_github_deleted_is_not_deleted_on_the_other_side(self):
        otro_lado = self.link_the_folder()
        (self.pc1 / "d" / "x.txt").unlink()
        (self.pc1 / "b.txt").unlink()
        self.publish_pc1()
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_other_side_intact(otro_lado)
        # Lo demás sí llegó: «b.txt» estaba de verdad en la carpeta.
        self.assertFalse((self.pc2 / "b.txt").exists())
        self.assertEqual(rev(self.pc2), self.remote_head())
        self.assertEqual(git(self.pc2, "ls-files", "d/x.txt"), "")

    def test_what_github_changed_there_is_a_conflict(self):
        otro_lado = self.link_the_folder()
        write(self.pc1, "d/x.txt", "X cambiado en GitHub\n")
        self.publish_pc1()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn(("d/x.txt", "«d» es un enlace en tu carpeta y en "
                                  "GitHub una carpeta"), rep.conflicts)
        self.assert_untouched(self.pull(), antes, cabeza)
        self.assert_other_side_intact(otro_lado)

    def test_what_github_adds_there_is_a_conflict(self):
        otro_lado = self.link_the_folder()
        write(self.pc1, "d/nuevo.txt", "de GitHub\n")
        self.publish_pc1()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("«d» es un enlace", r.message)
        self.assert_other_side_intact(otro_lado)

    def test_a_submodule_arriving_there_is_a_conflict(self):
        otro_lado = self.link_the_folder()
        pc3 = self.other_team()
        git(pc3, "update-index", "--add", "--cacheinfo",
            f"160000,{rev(pc3)},d/lib")
        self.push_from(pc3, "un submódulo dentro de d/")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("«d» es un enlace", r.message)
        self.assert_other_side_intact(otro_lado)
        self.assertFalse((self.fuera / "lib").exists())

    def test_mirror_makes_a_real_folder_and_saves_the_link(self):
        otro_lado = self.link_the_folder()
        write(self.pc1, "d/x.txt", "X cambiado en GitHub\n")
        self.publish_pc1()
        r = sync.apply(self.pc2, self.bare, mode="mirror")
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(self.fuera), otro_lado)
        self.assertFalse(os.path.islink(self.pc2 / "d"))
        self.assertEqual((self.pc2 / "d" / "x.txt").read_bytes(),
                         b"X cambiado en GitHub\n")
        # En la copia queda el enlace, no los archivos del otro lado.
        guardado = tree_paths(self.pc2, r.backup_branch)
        self.assertEqual(guardado.get("d"), "120000")
        self.assertEqual([ruta for ruta in guardado
                          if ruta.startswith("d/")], [])
        self.assertEqual(show(self.pc2, r.backup_branch, "d"),
                         os.fsencode(str(self.fuera)))

    def test_a_folder_swapped_for_a_link_after_the_check_stops_it(self):
        # El plan se hizo con la carpeta de verdad; justo después alguien
        # la cambia por un enlace a una copia idéntica (mismas fechas).
        (self.pc1 / "d" / "x.txt").unlink()
        self.publish_pc1()
        plan = self.plan()
        self.assertEqual(plan.remove, ["d/x.txt"])
        otro_lado = self.link_the_folder()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        indice = git(self.pc2, "ls-files", "-s")
        with self.assertRaises(StepError) as error:
            integrate.execute(self.git, self.pc2, plan)
        self.assertIn("«d/x.txt»", str(error.exception))
        self.assert_other_side_intact(otro_lado)
        self.assertEqual(snapshot(self.pc2), antes)
        self.assertEqual(rev(self.pc2), cabeza)
        self.assertEqual(git(self.pc2, "ls-files", "-s"), indice)


class WhenTheSystemWillNotDelete(PullCase):
    """En Windows no se puede borrar un archivo abierto en otro programa.
    Aquí se simula ese «acceso denegado»."""

    def test_it_says_which_file_and_a_second_try_finishes(self):
        (self.pc1 / "b.txt").unlink()
        (self.pc1 / "dir" / "c.txt").unlink()
        self.publish_pc1()
        write(self.pc2, "mio.txt", "sin commit\n")
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.fspath(ruta).endswith("c.txt"):
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            r = self.pull()
        self.assertEqual(r.status, "error")
        self.assertIn("No pude borrar «dir/c.txt»", r.message)
        self.assertIn("Acceso denegado", r.message)
        self.assertIn("Lo que ya había quitado (1)", r.message)
        # Lo que no se pudo borrar sigue ahí, y lo tuyo también.
        self.assertEqual((self.pc2 / "dir" / "c.txt").read_bytes(), b"C\n")
        self.assertEqual((self.pc2 / "mio.txt").read_bytes(), b"sin commit\n")
        self.assertNotEqual(rev(self.pc2), self.remote_head())
        # Cerrado el programa, el segundo intento termina el trabajo.
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertFalse((self.pc2 / "dir").exists())
        self.assertFalse((self.pc2 / "b.txt").exists())
        self.assertEqual(rev(self.pc2), self.remote_head())
        self.assertEqual(self.status(), "?? mio.txt\n")

    def test_the_first_file_that_fails_has_nothing_before_it(self):
        mensaje = integrate._cannot_remove(
            "a.txt", PermissionError(13, "Acceso denegado"), 0)
        self.assertNotIn("ya había quitado", mensaje)
        self.assertIn("«a.txt»", mensaje)
        sin_texto = integrate._cannot_remove("a.txt", OSError("raro"), 2)
        self.assertIn("(raro)", sin_texto)
        self.assertIn("ya había quitado (2)", sin_texto)


# ------------------------------------------------------------------ #
#  Copias, respaldos y versiones                                      #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT and LINKS, "git y enlaces de POSIX")
class BackupsWithAFolderThatIsALink(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Path(init_repo(self.tmp / "r"))
        self.g = Git()
        write(self.repo, "a.txt", "v1\n")
        self.v1 = commit(self.repo, "v1")
        write(self.repo, "a.txt", "borrador\n")
        self.sin_d = self.g.backup(self.repo)        # respaldo SIN d/
        write(self.repo, "d/x.txt", "X importante\n")
        write(self.repo, "d/y.txt", "Y importante\n")
        self.v2 = commit(self.repo, "v2 con d/")
        self.fuera = self.tmp / "en-otro-disco"

    def link_the_folder(self, ignored: bool = False) -> Dict[str, str]:
        move_out_and_link(self.repo, "d", self.fuera)
        write(self.fuera, "ajeno.txt", "nunca fue del proyecto\n")
        self.ignore_the_link(ignored)
        return snapshot(self.fuera)

    def ignore_the_link(self, ignored: bool) -> None:
        (self.repo / ".git" / "info" / "exclude").write_text(
            "/d\n" if ignored else "", encoding="utf-8")

    def exact_backup_with_the_folder(self) -> str:
        """Un respaldo byte a byte (hay algo sin commit) que tiene d/."""
        write(self.repo, "a.txt", "otro borrador\n")
        rama = self.g.backup(self.repo)
        self.assertTrue(safekeeping.is_exact_backup(self.g, self.repo, rama))
        return rama

    def test_the_backup_keeps_the_link_and_not_the_other_side(self):
        for ignorado in (False, True):
            with self.subTest(ignorado=ignorado):
                if not os.path.islink(self.repo / "d"):
                    self.link_the_folder()
                self.ignore_the_link(ignorado)
                rama = self.g.backup(self.repo)
                guardado = tree_paths(self.repo, rama)
                self.assertEqual([r for r in guardado if r.startswith("d/")],
                                 [])
                self.assertEqual(guardado.get("d"),
                                 None if ignorado else "120000")
                self.assertEqual(guardado.get("a.txt"), "100644")

    def test_the_verified_delete_never_goes_through_a_link(self):
        otro_lado = self.link_the_folder()
        # El contenido del otro lado es idéntico al de la última versión:
        # justo lo que el borrado verificado comprueba.
        borradas, conservadas = safekeeping.remove_verified(
            self.g, self.repo, self.v2, ["d/x.txt", "d/y.txt", "a.txt"])
        self.assertEqual(borradas, ["a.txt"])
        self.assertEqual(conservadas, ["d/x.txt", "d/y.txt"])
        self.assertEqual(snapshot(self.fuera), otro_lado)

    def test_recovering_a_backup_does_not_delete_on_the_other_side(self):
        for ignorado in (True, False):
            with self.subTest(ignorado=ignorado):
                if os.path.islink(self.repo / "d"):
                    os.unlink(self.repo / "d")
                    shutil.rmtree(self.fuera)
                    git(self.repo, "checkout", "-q", "--", "d")
                otro_lado = self.link_the_folder(ignored=ignorado)
                r = history.restore(self.repo, self.sin_d)
                self.assertEqual(r.status, "ok", r.message)
                self.assertEqual(snapshot(self.fuera), otro_lado)
                # Lo del otro lado ni se considera: no es «algo tuyo que
                # no se pudo tocar», y no se avisa como si lo fuera.
                self.assertNotIn("no se tocaron", r.message)
                self.assertEqual((self.repo / "a.txt").read_bytes(),
                                 b"borrador\n")
                # Ignorado, el enlace no es asunto de nadie y se queda;
                # si no, sobra (no estaba entonces) y está en la copia.
                self.assertEqual(os.path.islink(self.repo / "d"), ignorado)
                if not ignorado:
                    self.assertEqual(
                        tree_paths(self.repo, r.backup_branch).get("d"),
                        "120000")

    def test_recovering_a_backup_never_writes_through_a_link(self):
        con_d = self.exact_backup_with_the_folder()
        shutil.rmtree(self.repo / "d")
        self.fuera.mkdir()
        os.symlink(str(self.fuera), str(self.repo / "d"))
        # Sin copia contra la que comprobar, el enlace no se puede quitar:
        # lo que iba dentro no se escribe, y se dice.
        escritos, borrados, conservados = safekeeping.restore_snapshot(
            self.g, self.repo, con_d, "")
        self.assertEqual(escritos, [])
        self.assertEqual(borrados, [])
        self.assertEqual(sorted(conservados), ["d", "d/x.txt", "d/y.txt"])
        self.assertEqual(os.listdir(self.fuera), [])
        self.assertTrue(os.path.islink(self.repo / "d"))

    def test_recovering_a_backup_replaces_a_saved_link_with_the_folder(self):
        con_d = self.exact_backup_with_the_folder()
        shutil.rmtree(self.repo / "d")
        self.fuera.mkdir()
        os.symlink(str(self.fuera), str(self.repo / "d"))
        r = history.restore(self.repo, con_d)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(os.listdir(self.fuera), [])
        self.assertFalse(os.path.islink(self.repo / "d"))
        self.assertEqual((self.repo / "d" / "x.txt").read_bytes(),
                         b"X importante\n")
        self.assertEqual(tree_paths(self.repo, r.backup_branch).get("d"),
                         "120000")

    def test_a_file_in_the_way_that_cannot_be_removed_is_not_a_crash(self):
        con_d = self.exact_backup_with_the_folder()
        shutil.rmtree(self.repo / "d")
        write(self.repo, "d", "ahora soy un archivo\n")
        escritos, _, conservados = safekeeping.restore_snapshot(
            self.g, self.repo, con_d, "")
        self.assertEqual(escritos, [])
        self.assertEqual(sorted(conservados), ["d", "d/x.txt", "d/y.txt"])
        self.assertEqual((self.repo / "d").read_bytes(),
                         b"ahora soy un archivo\n")

    def test_restoring_a_version_leaves_the_other_side_alone(self):
        otro_lado = self.link_the_folder()
        r = history.restore_version(self.repo, self.v1)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(self.fuera), otro_lado)
        self.assertEqual(snapshot(self.repo), {"a.txt": snapshot(
            self.repo)["a.txt"]})
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"v1\n")
        self.assertEqual(tree_paths(self.repo, r.backup_branch).get("d"),
                         "120000")

    def test_what_is_behind_a_link_is_not_at_risk(self):
        self.link_the_folder(ignored=True)
        # Volver a v2 pondría una carpeta de verdad donde está el enlace:
        # lo que estorba (y se guarda) es el enlace, no lo del otro lado.
        self.assertEqual(safekeeping.files_at_risk(self.g, self.repo,
                                                   self.v2), ["d"])
        # Tampoco si la otra versión trae un archivo que se llama como
        # uno que hay al otro lado y que git no conoce («ajeno.txt»).
        blob = git(self.repo, "rev-parse", f"{self.v2}:a.txt").strip()
        con_ajeno = tree_with(self.repo, {"d/ajeno.txt": ("100644", blob),
                                          "a.txt": ("100644", blob)})
        self.assertEqual(safekeeping.files_at_risk(self.g, self.repo,
                                                   con_ajeno), ["d"])


if __name__ == "__main__":
    unittest.main()
