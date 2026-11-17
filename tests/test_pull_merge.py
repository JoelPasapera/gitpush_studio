# -*- coding: utf-8 -*-
"""«Traer cambios» en modo combinar: todo lo que puede llegar de GitHub,
y lo que le pasa a tu carpeta con cada cosa.

`test_backups` defiende la copia de seguridad y las carreras; aquí se
recorre, caso a caso, lo que el plan decide y lo que `execute` hace de
verdad en el disco (antes solo se comprobaba el plan de varios de estos
casos, y la parte que BORRA no la ejecutaba ninguna prueba):

  · lo que GitHub borró y tú no tocaste se borra, y NADA más cambia;
    si lo cambiaste, es un choque y no se toca nada;
  · lo nuevo llega entero, también en carpetas que no tenías;
  · lo que solo estaba preparado en el índice no cuenta como cambio tuyo
    en el disco;
  · los enlaces y los binarios no se combinan: gana GitHub y lo tuyo
    queda en la copia;
  · los submódulos se dejan como los deja git (su carpeta vacía): sin
    ella, la siguiente publicación los quitaba de GitHub sin pedirlo;
  · si las dos historias chocan de verdad, o git no puede leer algo, se
    para ANTES de tocar nada.

En cada prueba se compara la carpeta entera antes y después: lo único
que puede cambiar es lo que la prueba dice.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from unittest import mock

from tests.gitenv import (HAVE_GIT, clone, git, init_bare, init_repo,
                          links_in_git)
from tests.test_backups import (backup_branches, commit, rev, show, snapshot,
                                write)

from gitpush_studio.core import integrate, sync
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.publish import PublishJob, publish

POSIX = os.name == "posix"
TEN_LINES = "".join(f"línea {i}\n" for i in range(1, 11))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PullCase(unittest.TestCase):
    """«pc1» publica en GitHub (un repositorio local); «pc2» trae los
    cambios. «pc3» es otro equipo que usa git a mano, para lo que la
    aplicación no publica por sí sola (enlaces, submódulos)."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bare = init_bare(self.tmp, "remote")
        self.pc1 = self.tmp / "pc1"
        write(self.pc1, "a.txt", TEN_LINES)
        write(self.pc1, "b.txt", "B\n")
        write(self.pc1, "dir/c.txt", "C\n")
        write(self.pc1, "bin.dat", b"\x00\x01binario v1\x00")
        self.publish_pc1()
        self.pc2 = Path(clone(self.bare, self.tmp / "pc2"))
        self.git = Git()

    # ---- utilidades -------------------------------------------------------
    def publish_pc1(self) -> None:
        resultado = publish(PublishJob(folder=str(self.pc1), url=self.bare,
                                       user="T", email="t@x.y",
                                       preview=False, check=False))
        self.assertEqual(resultado.status, "ok", resultado.message)

    def pull(self, **kw: object) -> sync.SyncResult:
        kw.setdefault("mode", "merge")
        return sync.apply(self.pc2, self.bare, **kw)

    def other_team(self) -> Path:
        """Una copia aparte («pc3») para preparar commits con git."""
        pc3 = self.tmp / "pc3"
        if not pc3.exists():
            clone(self.bare, pc3)
        else:
            git(pc3, "pull", "-q", "origin", "main")
        return pc3

    def push_from(self, folder: Path, message: str = "otro equipo") -> None:
        git(folder, "commit", "-q", "--no-gpg-sign", "-m", message)
        git(folder, "push", "-q", "origin", "main")

    def remote_head(self) -> str:
        return git(self.bare, "rev-parse", "main").strip()

    def plan(self, **kw: object) -> integrate.Plan:
        """El plan de traer lo que hay ahora en GitHub (descargándolo
        antes, como hace «Comprobar»)."""
        traido = sync.fetch_branch(self.git, self.pc2, self.bare, "main")
        self.assertTrue(traido.sha, traido.error)
        return integrate.plan_merge(self.git, self.pc2, traido.sha, **kw)

    def status(self) -> str:
        return git(self.pc2, "status", "--porcelain")

    def assert_folder(self, before: Dict[str, str],
                      removed: Iterable[str] = (),
                      changed: Optional[Dict[str, bytes]] = None,
                      added: Optional[Dict[str, bytes]] = None) -> None:
        """La carpeta es la de `before` salvo exactamente eso."""
        esperado = dict(before)
        for rel in removed:
            self.assertIn(rel, esperado, f"«{rel}» no estaba antes")
            del esperado[rel]
        ahora = snapshot(self.pc2)
        for rel, datos in {**(changed or {}), **(added or {})}.items():
            self.assertEqual((self.pc2 / rel).read_bytes(), datos, rel)
            esperado[rel] = ahora.get(rel, "falta")
        self.assertEqual(ahora, esperado)

    def assert_untouched(self, result: sync.SyncResult,
                         before: Dict[str, str], head: str) -> None:
        """Un error que no tocó nada: ni la carpeta ni la rama."""
        self.assertEqual(result.status, "error", result.message)
        self.assertEqual(snapshot(self.pc2), before)
        self.assertEqual(rev(self.pc2), head)


# ------------------------------------------------------------------ #
#  Lo que GitHub borró                                                #
# ------------------------------------------------------------------ #
class WhatGitHubDeleted(PullCase):

    def delete_on_github(self, *rels: str) -> None:
        for rel in rels:
            (self.pc1 / rel).unlink()
        self.publish_pc1()

    def test_untouched_here_it_goes_away_and_nothing_else_changes(self):
        self.delete_on_github("b.txt")
        # Lo tuyo: un cambio en otro archivo, uno nuevo y uno ignorado.
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 1\n", "MÍA\n"))
        write(self.pc2, "mio.txt", "nuevo mío\n")
        (self.pc2 / ".git" / "info" / "exclude").write_text("*.env\n", encoding="utf-8")
        write(self.pc2, "secreto.env", "CLAVE=1\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["b.txt"])
        self.assertEqual(rev(self.pc2), self.remote_head())
        # Git ya no lo cuenta como tuyo, y lo tuyo sigue sin commit.
        self.assertEqual(sorted(self.status().splitlines()),
                         [" M a.txt", "?? mio.txt"])
        self.assertNotIn("b.txt", git(self.pc2, "ls-files"))
        # Lo borrado sigue en tu versión anterior y en la copia.
        self.assertEqual(show(self.pc2, cabeza, "b.txt"), b"B\n")
        self.assertEqual(show(self.pc2, r.backup_branch, "b.txt"), b"B\n")

    def test_without_changes_of_yours_no_backup_is_needed(self):
        self.delete_on_github("b.txt")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["b.txt"])
        self.assertEqual(self.status(), "")
        self.assertEqual(backup_branches(self.pc2), [])
        self.assertEqual(show(self.pc2, cabeza, "b.txt"), b"B\n")

    def test_an_emptied_folder_goes_away(self):
        self.delete_on_github("dir/c.txt")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["dir/c.txt"])
        self.assertFalse((self.pc2 / "dir").exists())

    def test_a_folder_stays_if_you_keep_something_in_it(self):
        self.delete_on_github("dir/c.txt")
        write(self.pc2, "dir/borrador.txt", "mío, sin publicar\n")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["dir/c.txt"])
        self.assertEqual((self.pc2 / "dir" / "borrador.txt").read_text(
            encoding="utf-8"), "mío, sin publicar\n")

    def test_changed_here_it_is_a_conflict_and_nothing_moves(self):
        self.delete_on_github("b.txt")
        write(self.pc2, "b.txt", "B con mis cambios\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn(("b.txt", "lo cambiaste tú y en GitHub se borró"),
                      rep.conflicts)
        r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("b.txt", r.message)
        self.assertEqual(backup_branches(self.pc2), [])

    def test_deleted_on_both_sides_just_agrees(self):
        self.delete_on_github("b.txt")
        (self.pc2 / "b.txt").unlink()
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes)
        self.assertEqual(self.status(), "")
        self.assertEqual(rev(self.pc2), self.remote_head())

    def test_a_change_only_in_the_index_does_not_keep_the_file(self):
        # Preparaste un cambio (git add) y luego dejaste el archivo como
        # estaba: en el disco no hay nada tuyo que perder.
        self.delete_on_github("b.txt")
        write(self.pc2, "b.txt", "preparado y arrepentido\n")
        git(self.pc2, "add", "b.txt")
        write(self.pc2, "b.txt", "B\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["b.txt"])
        self.assertEqual(self.status(), "")
        self.assertEqual(show(self.pc2, cabeza, "b.txt"), b"B\n")

    def test_a_file_that_became_a_folder(self):
        # En GitHub «b.txt» deja de ser un archivo y pasa a ser una
        # carpeta: el tuyo, sin cambios, se quita antes de crear la carpeta.
        (self.pc1 / "b.txt").unlink()
        write(self.pc1, "b.txt/dentro.txt", "ahora soy una carpeta\n")
        self.publish_pc1()
        antes = snapshot(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertEqual(rep.conflicts, [])
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["b.txt"], added={
            "b.txt/dentro.txt": b"ahora soy una carpeta\n"})
        self.assertEqual(self.status(), "")

    def test_a_folder_of_yours_where_a_deleted_file_was_is_left_alone(self):
        # Cambiaste el archivo por una carpeta, y GitHub lo borró: no hay
        # archivo que borrar, y tu carpeta no se toca.
        self.delete_on_github("b.txt")
        (self.pc2 / "b.txt").unlink()
        write(self.pc2, "b.txt/mio.txt", "mi carpeta\n")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes)

    def test_it_stops_if_the_file_changes_at_the_last_moment(self):
        # Entre mirar y borrar, un editor guarda el archivo: no se borra.
        self.delete_on_github("b.txt")
        write(self.pc2, "a.txt", TEN_LINES + "mío\n")     # obliga a la copia
        cabeza = rev(self.pc2)
        real = sync.make_backup

        def copia_y_luego_editan(*a: object, **kw: object) -> str:
            nombre = real(*a, **kw)
            write(self.pc2, "b.txt", "lo edito justo ahora\n")
            return nombre
        with mock.patch.object(sync, "make_backup", copia_y_luego_editan):
            r = self.pull()
        self.assertEqual(r.status, "error")
        self.assertIn("cambió en la carpeta", r.message)
        self.assertEqual((self.pc2 / "b.txt").read_text(encoding="utf-8"),
                         "lo edito justo ahora\n")
        self.assertEqual(rev(self.pc2), cabeza)

    def test_a_plan_with_conflicts_is_never_applied(self):
        self.delete_on_github("b.txt")
        write(self.pc2, "b.txt", "B con mis cambios\n")
        plan = self.plan()
        self.assertTrue(plan.conflicts)
        antes = snapshot(self.pc2)
        with self.assertRaises(StepError) as error:
            integrate.execute(self.git, self.pc2, plan)
        self.assertIn("no aplico nada", str(error.exception))
        self.assertEqual(snapshot(self.pc2), antes)

    def test_a_file_already_gone_when_applying_is_not_an_error(self):
        # (Sin guardián: quien llama a `execute` a pelo.) El archivo que
        # había que borrar ya no está: no hay nada que hacer con él.
        self.delete_on_github("b.txt", "dir/c.txt")
        plan = self.plan()
        self.assertEqual(sorted(plan.remove), ["b.txt", "dir/c.txt"])
        (self.pc2 / "b.txt").unlink()
        antes = snapshot(self.pc2)
        integrate.execute(self.git, self.pc2, plan)
        self.assert_folder(antes, removed=["dir/c.txt"])
        self.assertEqual(self.status(), "")


# ------------------------------------------------------------------ #
#  Lo que GitHub añade o cambia                                       #
# ------------------------------------------------------------------ #
class WhatGitHubAddsOrChanges(PullCase):

    def test_new_folders_arrive_whole(self):
        write(self.pc1, "nueva/sub/x.txt", "X\n")
        write(self.pc1, "otra/y.txt", "Y\n")
        self.publish_pc1()
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, added={"nueva/sub/x.txt": b"X\n",
                                         "otra/y.txt": b"Y\n"})
        self.assertEqual(self.status(), "")

    def test_a_new_file_you_already_have_identical_is_left_alone(self):
        write(self.pc1, "nuevo.txt", "el mismo contenido\n")
        self.publish_pc1()
        write(self.pc2, "nuevo.txt", "el mismo contenido\n")
        antes = snapshot(self.pc2)
        plan = self.plan()
        self.assertEqual([c.path for c in plan.changes], ["nuevo.txt"])
        self.assertEqual((plan.write, plan.overwritten, plan.conflicts),
                         ([], [], []))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes)
        self.assertEqual(self.status(), "")

    def test_the_same_edit_on_both_sides_is_not_a_change_of_yours(self):
        nuevo = TEN_LINES.replace("línea 5\n", "línea 5 igual en los dos\n")
        write(self.pc1, "a.txt", nuevo)
        self.publish_pc1()
        write(self.pc2, "a.txt", nuevo)
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes)
        self.assertEqual(self.status(), "")

    def test_a_change_only_in_the_index_takes_githubs_version(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        write(self.pc2, "b.txt", "preparado y arrepentido\n")
        git(self.pc2, "add", "b.txt")
        write(self.pc2, "b.txt", "B\n")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, changed={"b.txt": b"B de GitHub\n"})
        self.assertEqual(self.status(), "")

    def test_a_prepared_file_that_vanished_takes_githubs(self):
        # Lo añadiste al índice (git add) y luego lo borraste del disco;
        # GitHub trae un archivo con ese nombre: llega el de GitHub.
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        self.publish_pc1()
        write(self.pc2, "nuevo.txt", "preparado\n")
        git(self.pc2, "add", "nuevo.txt")
        (self.pc2 / "nuevo.txt").unlink()
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, added={"nuevo.txt": b"de GitHub\n"})
        self.assertEqual(self.status(), "")

    def test_binary_changed_on_both_sides_takes_githubs_and_saves_yours(self):
        write(self.pc1, "bin.dat", b"\x00\x01binario de GitHub\x00")
        self.publish_pc1()
        write(self.pc2, "bin.dat", b"\x00\x01binario mio\x00")
        antes = snapshot(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn("bin.dat", rep.overwritten)
        r = self.pull(expected=rep.remote_sha)
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, changed={
            "bin.dat": b"\x00\x01binario de GitHub\x00"})
        self.assertEqual(show(self.pc2, r.backup_branch, "bin.dat"),
                         b"\x00\x01binario mio\x00")
        self.assertIn("ganó la versión de GitHub", r.message)

    def test_when_git_cannot_combine_a_file_github_wins_and_yours_is_saved(self):
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 9\n", "GITHUB\n"))
        self.publish_pc1()
        mio = TEN_LINES.replace("línea 1\n", "MÍA\n")
        write(self.pc2, "a.txt", mio)
        antes = snapshot(self.pc2)
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["merge-file"]:
                return subprocess.CompletedProcess(args, 255, b"", b"fatal")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, changed={
            "a.txt": TEN_LINES.replace("línea 9\n", "GITHUB\n")
            .encode("utf-8")})
        self.assertEqual(show(self.pc2, r.backup_branch, "a.txt"),
                         mio.encode("utf-8"))

    def test_attributes_that_cannot_be_read_do_not_stop_the_merge(self):
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 9\n", "GITHUB\n"))
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 1\n", "MÍA\n"))
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["check-attr"]:
                return subprocess.CompletedProcess(args, 128, b"", b"fatal")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        texto = (self.pc2 / "a.txt").read_text(encoding="utf-8")
        self.assertIn("MÍA\n", texto)
        self.assertIn("GITHUB\n", texto)
        self.assertEqual(integrate._merge_attrs(self.git, self.pc2, []), {})


# ------------------------------------------------------------------ #
#  Submódulos y enlaces                                               #
# ------------------------------------------------------------------ #
class Submodules(PullCase):
    """Un submódulo es otro repositorio dentro del proyecto: git guarda
    solo un puntero. Aquí no se descarga su contenido, pero se deja su
    carpeta como la deja git."""

    def add_on_github(self, path: str = "lib") -> str:
        """Otro equipo añade un submódulo (su puntero y su .gitmodules)."""
        pc3 = self.other_team()
        puntero = rev(pc3)
        write(pc3, ".gitmodules", f'[submodule "{path}"]\n\tpath = {path}\n'
                                  "\turl = https://example.com/lib.git\n")
        git(pc3, "add", ".gitmodules")
        git(pc3, "update-index", "--add", "--cacheinfo",
            f"160000,{puntero},{path}")
        self.push_from(pc3, "submódulo")
        return puntero

    def entry(self, folder: Path, path: str) -> str:
        """«modo sha» de una ruta en el índice de `folder` ("" si no está)."""
        campos = git(folder, "ls-files", "-s", "--", path).split()
        return " ".join(campos[:2])

    def remote_entry(self, path: str) -> str:
        campos = git(self.bare, "ls-tree", "main", "--", path).split()
        return " ".join(campos[:1] + campos[2:3])

    def test_one_that_arrives_gets_its_empty_folder(self):
        puntero = self.add_on_github()
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertTrue((self.pc2 / "lib").is_dir())
        self.assertEqual(list((self.pc2 / "lib").iterdir()), [])
        self.assertEqual(self.entry(self.pc2, "lib"), f"160000 {puntero}")
        self.assertEqual(self.status(), "", "git no lo ve como un cambio tuyo")
        self.assert_folder(antes, added={
            ".gitmodules": (self.pc2 / ".gitmodules").read_bytes()})

    def test_publishing_afterwards_keeps_it_on_github(self):
        # El fallo: sin su carpeta, git lo veía «borrado» y publicar lo
        # quitaba de GitHub sin que nadie lo hubiera pedido.
        puntero = self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        write(self.pc2, "a.txt", TEN_LINES + "una línea más\n")
        resultado = publish(PublishJob(folder=str(self.pc2), url=self.bare,
                                       user="T", email="t@x.y",
                                       preview=False, check=False))
        self.assertEqual(resultado.status, "ok", resultado.message)
        self.assertEqual(self.remote_entry("lib"), f"160000 {puntero}")

    def test_a_new_pointer_leaves_what_you_have_in_its_folder(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        write(self.pc2, "lib/trabajo.txt", "lo mío dentro del submódulo\n")
        pc3 = self.other_team()
        write(pc3, "a.txt", TEN_LINES + "otro commit\n")
        git(pc3, "add", "a.txt")
        self.push_from(pc3, "avanza")
        nuevo = rev(pc3)
        git(pc3, "update-index", "--cacheinfo", f"160000,{nuevo},lib")
        self.push_from(pc3, "puntero nuevo")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.entry(self.pc2, "lib"), f"160000 {nuevo}")
        self.assert_folder(antes, changed={
            "a.txt": (TEN_LINES + "otro commit\n").encode("utf-8")})

    def test_one_removed_on_github_keeps_your_folder(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        write(self.pc2, "lib/trabajo.txt", "lo mío dentro del submódulo\n")
        pc3 = self.other_team()
        git(pc3, "rm", "-q", "--cached", "lib")
        git(pc3, "rm", "-q", ".gitmodules")
        self.push_from(pc3, "sin submódulo")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.entry(self.pc2, "lib"), "")
        self.assert_folder(antes, removed=[".gitmodules"])

    def test_a_file_of_yours_in_its_place_is_a_conflict(self):
        self.add_on_github()
        for ignorado in (False, True):
            with self.subTest(ignorado=ignorado):
                if ignorado:
                    # Git no lo lista como tuyo, pero sigue siendo tuyo.
                    (self.pc2 / ".git" / "info" / "exclude").write_text(
                        "/lib\n", encoding="utf-8")
                write(self.pc2, "lib", "un archivo mío que se llama igual\n")
                antes, cabeza = snapshot(self.pc2), rev(self.pc2)
                rep = sync.inspect(self.pc2, self.bare)
                self.assertIn("lib", [ruta for ruta, _ in rep.conflicts])
                self.assert_untouched(self.pull(), antes, cabeza)

    def test_a_clean_file_that_became_one_is_replaced_by_its_folder(self):
        pc3 = self.other_team()
        puntero = rev(pc3)
        git(pc3, "rm", "-q", "b.txt")
        git(pc3, "update-index", "--add", "--cacheinfo",
            f"160000,{puntero},b.txt")
        self.push_from(pc3, "archivo que pasa a ser submódulo")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertTrue((self.pc2 / "b.txt").is_dir())
        self.assert_folder(antes, removed=["b.txt"])
        self.assertEqual(self.status(), "")
        self.assertEqual(show(self.pc2, cabeza, "b.txt"), b"B\n")

    def test_a_changed_file_that_became_one_is_a_conflict(self):
        pc3 = self.other_team()
        git(pc3, "rm", "-q", "b.txt")
        git(pc3, "update-index", "--add", "--cacheinfo",
            f"160000,{rev(pc3)},b.txt")
        self.push_from(pc3, "archivo que pasa a ser submódulo")
        write(self.pc2, "b.txt", "B con mis cambios\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        self.assert_untouched(self.pull(), antes, cabeza)

    def become_a_file_on_github(self) -> None:
        pc3 = self.other_team()
        git(pc3, "rm", "-q", "--cached", "lib")
        if (pc3 / "lib").is_dir():
            (pc3 / "lib").rmdir()
        write(pc3, "lib", "ahora soy un archivo\n")
        git(pc3, "add", "lib")
        self.push_from(pc3, "submódulo que pasa a ser archivo")

    def test_one_that_became_a_file_replaces_its_empty_folder(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        self.become_a_file_on_github()
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, added={"lib": b"ahora soy un archivo\n"})
        self.assertEqual(self.status(), "")

    def test_one_that_became_a_file_never_wipes_a_folder_with_content(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        write(self.pc2, "lib/trabajo.txt", "lo mío dentro del submódulo\n")
        self.become_a_file_on_github()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn("lib", [ruta for ruta, _ in rep.conflicts])
        self.assert_untouched(self.pull(), antes, cabeza)

    def test_one_that_became_a_file_where_you_have_nothing(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        (self.pc2 / "lib").rmdir()
        self.become_a_file_on_github()
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual((self.pc2 / "lib").read_bytes(),
                         b"ahora soy un archivo\n")
        self.assertEqual(self.status(), "")

    def test_a_folder_that_fills_up_at_the_last_moment_is_not_cleared(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        self.become_a_file_on_github()
        plan = self.plan()
        self.assertEqual(plan.clear_dirs, ["lib"])
        write(self.pc2, "lib/recien.txt", "llego justo ahora\n")
        antes, indice = snapshot(self.pc2), git(self.pc2, "ls-files", "-s")
        with self.assertRaises(StepError) as error:
            integrate.execute(self.git, self.pc2, plan)
        self.assertIn("dejó de estar vacía", str(error.exception))
        self.assertEqual(snapshot(self.pc2), antes)
        self.assertEqual(git(self.pc2, "ls-files", "-s"), indice)

    def test_a_folder_already_gone_is_not_a_problem(self):
        self.add_on_github()
        self.assertEqual(self.pull().status, "ok")
        self.become_a_file_on_github()
        plan = self.plan()
        (self.pc2 / "lib").rmdir()
        integrate.execute(self.git, self.pc2, plan)
        self.assertEqual((self.pc2 / "lib").read_bytes(),
                         b"ahora soy un archivo\n")

    def test_a_folder_that_cannot_be_looked_into_is_not_empty(self):
        self.assertFalse(integrate._empty_dir(self.pc2 / "no-existe"))
        self.assertFalse(integrate._empty_dir(self.pc2 / "a.txt"))
        self.assertFalse(integrate._empty_dir(self.pc2 / "dir"))
        (self.pc2 / "vacia").mkdir()
        self.assertTrue(integrate._empty_dir(self.pc2 / "vacia"))


@unittest.skipUnless(links_in_git(), "git no saca enlaces en este equipo")
class Links(PullCase):

    def setUp(self) -> None:
        super().setUp()
        pc3 = self.other_team()
        os.symlink("a.txt", pc3 / "enlace")
        git(pc3, "add", "enlace")
        self.push_from(pc3, "un enlace")
        self.assertEqual(self.pull().status, "ok")
        self.assertEqual(os.readlink(self.pc2 / "enlace"), "a.txt")

    def retarget_on_github(self, target: str) -> None:
        pc3 = self.other_team()
        (pc3 / "enlace").unlink()
        os.symlink(target, pc3 / "enlace")
        git(pc3, "add", "enlace")
        self.push_from(pc3, "el enlace apunta a otro sitio")

    def test_changed_on_both_sides_takes_githubs_and_saves_yours(self):
        self.retarget_on_github("b.txt")
        (self.pc2 / "enlace").unlink()
        os.symlink("dir/c.txt", self.pc2 / "enlace")
        antes = snapshot(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn("enlace", rep.overwritten)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(os.readlink(self.pc2 / "enlace"), "b.txt")
        self.assertEqual(show(self.pc2, r.backup_branch, "enlace"),
                         b"dir/c.txt")
        esperado = dict(antes, enlace="link:b.txt")
        self.assertEqual(snapshot(self.pc2), esperado)
        # A lo que apuntaban no se le ha hecho nada.
        self.assertEqual((self.pc2 / "dir" / "c.txt").read_bytes(), b"C\n")

    def test_the_same_new_target_on_both_sides_is_left_alone(self):
        self.retarget_on_github("b.txt")
        (self.pc2 / "enlace").unlink()
        os.symlink("b.txt", self.pc2 / "enlace")
        antes = snapshot(self.pc2)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(self.pc2), antes)
        self.assertEqual(self.status(), "")


# ------------------------------------------------------------------ #
#  Dos historias que se separaron                                     #
# ------------------------------------------------------------------ #
class HistoriesThatDiverged(PullCase):

    def clash(self) -> None:
        """Tú hiciste commit de un cambio en «b.txt»; en GitHub se borró."""
        write(self.pc2, "b.txt", "B cambiado y con commit\n")
        commit(self.pc2, "mi cambio")
        (self.pc1 / "b.txt").unlink()
        self.publish_pc1()

    def old_git(self) -> "mock._patch":
        """Como un git sin `merge-tree --write-tree` (anterior a 2.40)."""
        return mock.patch.object(integrate, "merge_tree", return_value=None)

    def worktrees(self) -> List[str]:
        return git(self.pc2, "worktree", "list").strip().splitlines()

    def test_commits_that_clash_stop_everything(self):
        self.clash()
        write(self.pc2, "borrador.txt", "sin commit\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        rep = sync.inspect(self.pc2, self.bare)
        self.assertIn(("b.txt", "GitHub y tú cambiasteis esto de formas "
                                "incompatibles"), rep.conflicts)
        r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("No he tocado nada", r.message)
        self.assertEqual(backup_branches(self.pc2), [])

    def test_with_an_old_git_they_stop_everything_too(self):
        self.clash()
        write(self.pc2, "borrador.txt", "sin commit\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        with self.old_git():
            r = self.pull(identity=("t", "t@x"))
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("b.txt", r.message)
        # La copia de trabajo temporal no deja rastro.
        self.assertEqual(len(self.worktrees()), 1)
        self.assertEqual(self.status(), "?? borrador.txt\n")

    def test_an_old_git_says_it_will_know_when_applying(self):
        write(self.pc2, "local.txt", "commit local\n")
        commit(self.pc2, "local")
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        (self.pc1 / "b.txt").unlink()
        self.publish_pc1()
        with self.old_git():
            rep = sync.inspect(self.pc2, self.bare)
        self.assertTrue(rep.merge_unknown)
        # Lo que GitHub cambió desde el punto común, aproximado.
        self.assertEqual((rep.added, rep.deleted), (["nuevo.txt"], ["b.txt"]))
        self.assertEqual(rep.conflicts, [])

    def test_an_old_git_with_nothing_in_common_counts_from_nothing(self):
        """Si GitHub tiene otra historia, git contesta a «¿dónde os
        separasteis?» con un código de error. No es un fallo: no hay
        punto común, y lo que llega se cuenta desde cero."""
        otra = Path(init_repo(self.tmp / "otra-historia"))
        write(otra, "suyo.txt", "de otra historia\n")
        commit(otra, "otra raíz")
        git(otra, "push", "-q", "-f", self.bare, "HEAD:main")
        with self.old_git():
            rep = sync.inspect(self.pc2, self.bare)
        self.assertEqual(rep.error, "")
        self.assertTrue(rep.merge_unknown)
        self.assertEqual(rep.added, ["suyo.txt"])

    def test_a_temporary_copy_that_cannot_be_made_stops_cleanly(self):
        write(self.pc2, "local.txt", "commit local\n")
        commit(self.pc2, "local")
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        self.publish_pc1()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if "worktree" in args and "add" in args:
                return subprocess.CompletedProcess(args, 128, "", "fatal")
            return real(gself, args, *a, **kw)
        with self.old_git(), mock.patch.object(Git, "run", run):
            r = self.pull(identity=("t", "t@x"))
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("No pude preparar la combinación", r.message)
        self.assertEqual(len(self.worktrees()), 1)

    def test_the_same_change_on_both_sides_only_joins_the_histories(self):
        # Tú y GitHub hicisteis el MISMO cambio, cada uno en su commit:
        # no hay nada que escribir, pero la rama tiene que conocer lo de
        # GitHub (si no, la siguiente publicación sería rechazada).
        igual = TEN_LINES.replace("línea 5\n", "la misma corrección\n")
        write(self.pc2, "a.txt", igual)
        commit(self.pc2, "mi corrección")
        mio = rev(self.pc2)
        write(self.pc1, "a.txt", igual)
        self.publish_pc1()
        write(self.pc2, "borrador.txt", "sin commit\n")
        antes = snapshot(self.pc2)
        plan = self.plan()
        self.assertEqual(plan.changes, [])
        self.assertFalse(plan.nothing_incoming)
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("Carpeta sincronizada con GitHub.", r.message)
        self.assertEqual(r.changed, 0)
        self.assertEqual(snapshot(self.pc2), antes)
        padres = git(self.pc2, "rev-list", "--parents", "-n", "1",
                     "HEAD").split()[1:]
        self.assertEqual(padres, [mio, self.remote_head()])
        self.assertEqual(self.status(), "?? borrador.txt\n")
        # Como la rama iba por delante, queda una copia de cómo estaba.
        self.assertEqual(backup_branches(self.pc2), [r.backup_branch])

    def test_a_git_that_cannot_combine_in_memory_gives_no_result(self):
        # Fuera de un repositorio git responde con un error (128); con un
        # commit que no conoce, con 1 y sin árbol. Ninguno es un resultado.
        fuera = self.tmp / "sin-repositorio"
        fuera.mkdir()
        self.assertIsNone(integrate.merge_tree(self.git, fuera, "a", "b"))
        self.assertIsNone(integrate.merge_tree(self.git, self.pc2, "HEAD",
                                               "no-existe"))
        # …y un resultado de verdad sí lo es.
        arbol, conflictos = integrate.merge_tree(self.git, self.pc2, "HEAD",
                                                 "HEAD")
        self.assertEqual(arbol, git(self.pc2, "rev-parse",
                                    "HEAD^{tree}").strip())
        self.assertEqual(conflictos, [])



# ------------------------------------------------------------------ #
#  Cuando git no puede leer algo                                      #
# ------------------------------------------------------------------ #
class ReadingProblems(PullCase):

    def test_a_file_git_cannot_read_stops_before_touching_anything(self):
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 9\n", "GITHUB\n"))
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 1\n", "MÍA\n"))
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            # Solo la lectura «como la guardaría git» (la de la copia de
            # seguridad lleva --no-filters y no llega a hacerse).
            if args[:1] == ["hash-object"] and "--no-filters" not in args \
                    and ("--stdin-paths" in args or "a.txt" in args):
                return subprocess.CompletedProcess(args, 128, b"", b"fatal")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("No pude leer «a.txt»", r.message)
        self.assertEqual(backup_branches(self.pc2), [])

    @unittest.skipUnless(POSIX, "comillas en un nombre: solo en POSIX")
    def test_names_git_would_unquote_are_read_one_by_one(self):
        nombre = '"entre comillas".txt'
        pc3 = self.other_team()
        write(pc3, nombre, TEN_LINES)
        git(pc3, "add", "-A")
        self.push_from(pc3, "un nombre raro")
        self.assertEqual(self.pull().status, "ok")
        write(pc3, nombre, TEN_LINES.replace("línea 9\n", "GITHUB\n"))
        git(pc3, "add", "-A")
        self.push_from(pc3, "cambia")
        write(self.pc2, nombre, TEN_LINES.replace("línea 1\n", "MÍA\n"))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        texto = (self.pc2 / nombre).read_text(encoding="utf-8")
        self.assertIn("MÍA\n", texto)
        self.assertIn("GITHUB\n", texto)

    def test_git_output_that_is_not_understood_is_skipped(self):
        salida = (b"basura sin dos puntos\0"
                  b":100644 100644 " + b"a" * 40 + b" " + b"b" * 40
                  + b" M\0a.txt\0"
                  b":corta\0otra.txt\0")

        class GitDeMentira:
            def run(self, args: List[str], **kw: object):
                return subprocess.CompletedProcess(args, 0, salida, b"")
        cambios = integrate.diff_trees(GitDeMentira(), self.pc2, "x", "y")
        self.assertEqual([(c.path, c.old_sha, c.new_sha) for c in cambios],
                         [("a.txt", "a" * 40, "b" * 40)])


# ------------------------------------------------------------------ #
#  Cuando GitHub no contesta lo esperado                              #
# ------------------------------------------------------------------ #
class WhenGitHubDoesNotAnswer(PullCase):
    """Si no se puede saber qué hay en GitHub, no se trae nada: la carpeta
    y la rama quedan como estaban, y el mensaje dice qué ha pasado."""

    GITHUB = "https://github.com/alguien/proyecto.git"

    def setUp(self) -> None:
        super().setUp()
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        (self.pc1 / "b.txt").unlink()
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES + "sin commit\n")
        self.antes, self.cabeza = snapshot(self.pc2), rev(self.pc2)

    def failing_fetch(self, stderr: str, calls: List[dict]) -> "mock._patch":
        """`git fetch` falla con ese mensaje; lo demás es git de verdad."""
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["fetch"]:
                calls.append({"args": list(args),
                              "env": dict(kw.get("env_extra") or {})})
                if kw.get("check", True):
                    # Como git de verdad: quien pide «check» se entera
                    # con una excepción (y entonces ya no puede leer el
                    # motivo para explicarlo).
                    raise StepError("Falló: git " + " ".join(args))
                return subprocess.CompletedProcess(args, 128, "", stderr)
            return real(gself, args, *a, **kw)
        return mock.patch.object(Git, "run", run)

    def assert_nothing_happened(self, r: sync.SyncResult) -> None:
        self.assert_untouched(r, self.antes, self.cabeza)
        self.assertEqual(backup_branches(self.pc2), [])
        self.assertEqual(r.backup_branch, "")
        # La referencia temporal de la descarga no se queda.
        self.assertEqual(git(self.pc2, "for-each-ref", "refs/gitpush"), "")

    def test_each_failure_gets_its_own_explanation(self):
        casos = [
            ("remote: Invalid username or password.\n"
             "fatal: Authentication failed for 'https://github.com/a/b/'",
             "rechazó las credenciales"),
            ("remote: Repository not found.\n"
             "fatal: repository 'https://github.com/a/b/' not found",
             "ese repositorio no existe"),
            ("fatal: unable to access 'https://github.com/a/b/': "
             "Could not resolve host: github.com",
             "No pude conectar con GitHub"),
            ("fatal: algo que nadie esperaba", "Revisa la consola"),
        ]
        for stderr, esperado in casos:
            with self.subTest(esperado=esperado):
                with self.failing_fetch(stderr, []):
                    rep = sync.inspect(self.pc2, self.bare)
                    r = self.pull()
                self.assertIn(esperado, rep.error)
                self.assertTrue(rep.remote_exists)
                self.assertEqual(rep.remote_sha, "")
                self.assertEqual((rep.added, rep.deleted), ([], []))
                self.assertIn(esperado, r.message)
                self.assert_nothing_happened(r)

    def test_a_branch_that_is_not_there_is_not_an_error_to_report(self):
        with self.failing_fetch("fatal: couldn't find remote ref "
                                "refs/heads/main", []):
            rep = sync.inspect(self.pc2, self.bare)
            r = self.pull()
        self.assertFalse(rep.remote_exists)
        self.assertEqual(rep.error, "")
        self.assertIn("no existe en GitHub", r.message)
        self.assert_nothing_happened(r)

    def test_a_real_place_with_no_repository_is_explained_too(self):
        # Sin simular nada: git de verdad contra una ruta sin repositorio.
        vacio = str(self.tmp / "no-hay-nada")
        rep = sync.inspect(self.pc2, vacio)
        self.assertIn("ese repositorio no existe", rep.error)
        r = sync.apply(self.pc2, vacio)
        self.assertIn("ese repositorio no existe", r.message)
        self.assert_nothing_happened(r)

    def test_a_rejected_token_is_retried_once_without_it(self):
        llamadas: List[dict] = []
        with self.failing_fetch("fatal: Authentication failed", llamadas):
            r = sync.apply(self.pc2, self.GITHUB, token="tok-secreto")
        self.assert_nothing_happened(r)
        self.assertIn("rechazó las credenciales", r.message)
        self.assertEqual(len(llamadas), 2)
        con_token, sin_token = llamadas
        self.assertIn("AUTHORIZATION", "".join(con_token["env"].values()))
        self.assertEqual(sin_token["env"], {})
        # El token viaja en el entorno, nunca en la línea de órdenes.
        for llamada in llamadas:
            self.assertNotIn("tok-secreto", " ".join(llamada["args"]))

    def test_other_failures_are_not_retried(self):
        casos = [("fatal: Could not resolve host: github.com", "tok"),
                 ("fatal: Authentication failed", "")]
        for stderr, token in casos:
            with self.subTest(stderr=stderr, token=token):
                llamadas: List[dict] = []
                with self.failing_fetch(stderr, llamadas):
                    r = sync.apply(self.pc2, self.GITHUB, token=token)
                self.assert_nothing_happened(r)
                self.assertEqual(len(llamadas), 1)

    def test_an_address_that_git_would_take_as_an_option_never_runs(self):
        for url in ("", "--upload-pack=touch /tmp/pwned", "-x"):
            with self.subTest(url=url):
                llamadas: List[dict] = []
                with self.failing_fetch("no debería llegar", llamadas):
                    with self.assertRaises(StepError) as error:
                        sync.fetch_branch(self.git, self.pc2, url, "main")
                    r = sync.apply(self.pc2, url)
                self.assertIn("no es válida", str(error.exception))
                self.assertIn("no es válida", r.message)
                self.assertEqual(llamadas, [])
                self.assert_nothing_happened(r)

    def test_a_branch_that_is_not_a_commit_is_refused(self):
        # Una «rama» que apunta a un archivo suelto (un repositorio
        # dañado o malicioso): se descarga, pero no es un commit.
        suelto = git(self.pc1, "rev-parse", "HEAD:a.txt").strip()
        (Path(self.bare) / "refs" / "heads" / "rara").write_bytes(
            suelto.encode("ascii") + b"\n")
        rep = sync.inspect(self.pc2, self.bare, branch="rara")
        self.assertIn("no devolvió un commit válido", rep.error)
        r = sync.apply(self.pc2, self.bare, branch="rara")
        self.assertIn("no devolvió un commit válido", r.message)
        self.assert_nothing_happened(r)

    def test_a_mode_that_does_not_exist_does_nothing(self):
        llamadas: List[dict] = []
        with self.failing_fetch("no debería llegar", llamadas):
            r = sync.apply(self.pc2, self.bare, mode="borrar-todo")
        self.assertEqual(r.message, "Modo desconocido.")
        self.assertEqual(llamadas, [])
        self.assert_nothing_happened(r)

    def test_something_unexpected_before_starting_touches_nothing(self):
        with mock.patch.object(sync, "fetch_branch",
                               side_effect=RuntimeError("se rompió algo")):
            r = self.pull()
        self.assertEqual(r.message, "Error inesperado: se rompió algo")
        self.assert_nothing_happened(r)

    def test_something_unexpected_halfway_says_where_your_copy_is(self):
        registro: List[str] = []
        with mock.patch.object(integrate, "execute",
                               side_effect=RuntimeError("se rompió algo")):
            r = self.pull(log=lambda texto, tag="dim": registro.append(texto))
        self.assertEqual(r.status, "error")
        self.assertEqual(snapshot(self.pc2), self.antes)
        self.assertEqual(rev(self.pc2), self.cabeza)
        self.assertEqual(backup_branches(self.pc2), [r.backup_branch])
        self.assertTrue(r.backup_branch)
        self.assertEqual(r.message,
                         "Error inesperado: se rompió algo Tu versión "
                         f"anterior está completa en la rama "
                         f"«{r.backup_branch}».")
        self.assertIn("✖ " + r.message, registro)
        # Y la copia tiene lo que estaba sin commit.
        self.assertEqual(show(self.pc2, r.backup_branch, "a.txt"),
                         (TEN_LINES + "sin commit\n").encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
