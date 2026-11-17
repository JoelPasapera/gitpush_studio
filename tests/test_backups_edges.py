# -*- coding: utf-8 -*-
"""Copias, borrados verificados y restauraciones: lo que casi nunca pasa.

`test_backups` recorre el camino normal. Aquí están los bordes que hasta
ahora no ejecutaba ninguna prueba, justo en el código que guarda, borra
y sobrescribe:

  · git que falla al guardar varios archivos de golpe (se guardan uno a
    uno, y la copia sigue siendo exacta);
  · una carpeta vacía, o sin commits, donde no hay nada que guardar;
  · lo que dejó de ser un archivo, o que el sistema no deja borrar, se
    conserva en vez de borrarse;
  · nunca se poda nada dentro de la carpeta interna de git;
  · al recuperar un respaldo: los enlaces vuelven como enlaces, un
    archivo que ahora es un enlace se sustituye SIN escribir en su
    destino, y un fallo a medias no deja temporales;
  · versiones que no existen o que parecen una opción de git, y errores
    imprevistos: se dice dónde quedó la copia;
  · restaurar la versión en la que ya estás no hace nada (ni copia);
  · lo que se vigila entre la copia y el momento de escribir: cada ruta
    que se va a pisar o borrar, una por una;
  · git que falla justo al mover la rama, o que es demasiado antiguo.
"""

import contextlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Callable, Iterator, List
from unittest import mock

from tests.gitenv import HAVE_GIT, failing_git, git, init_repo
from tests.test_backups import (backup_branches, commit, nested_repo, rev,
                                show, snapshot, tree_with, write)

from gitpush_studio.core import history, safekeeping
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git

LINKS = os.name == "posix" and hasattr(os, "symlink")


def temporary_leftovers(folder: Path) -> List[str]:
    """Temporales de escritura olvidados en cualquier sitio de la carpeta."""
    restos = []
    for base, _dirs, archivos in os.walk(str(folder)):
        restos += [os.path.join(base, nombre) for nombre in archivos
                   if nombre.startswith((".gitpush-", "gitpush-indice-"))]
    return restos


@contextlib.contextmanager
def right_after(modulo: object, nombre: str,
                accion: Callable[[], None]) -> Iterator[None]:
    """Mientras dura, ejecuta `accion` justo DESPUÉS de cada llamada a
    `modulo.nombre(...)`: lo que haría un editor que guarda en el peor
    momento (con la copia ya hecha y la carpeta todavía sin tocar)."""
    real = getattr(modulo, nombre)

    def y_luego(*args: object, **kwargs: object) -> object:
        resultado = real(*args, **kwargs)
        accion()
        return resultado
    with mock.patch.object(modulo, nombre, y_luego):
        yield


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class RepoCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Path(init_repo(self.tmp / "r"))
        write(self.repo, "a.txt", "A\n")
        write(self.repo, "d/b.txt", "B\n")
        self.head = commit(self.repo, "primera")
        self.g = Git()


# ------------------------------------------------------------------ #
#  Guardar                                                            #
# ------------------------------------------------------------------ #
class SavingWhenGitStruggles(RepoCase):

    def failing_batches(self, stdout: bytes, code: int) -> "mock._patch":
        """`hash-object --stdin-paths` responde eso; lo demás es git."""
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["hash-object"] and "--stdin-paths" in args:
                return subprocess.CompletedProcess(args, code, stdout, b"")
            return real(gself, args, *a, **kw)
        return mock.patch.object(Git, "run", run)

    def test_a_failed_batch_is_saved_file_by_file_and_stays_exact(self):
        write(self.repo, "a.txt", b"cambiado\r\n")
        write(self.repo, "nuevo.bin", b"\x00\x01\x02")
        esperado = {rel: (self.repo / rel).read_bytes()
                    for rel in ("a.txt", "d/b.txt", "nuevo.bin")}
        # Un fallo declarado, y una respuesta con menos resultados que
        # archivos (que emparejaría cada archivo con el contenido de otro).
        for salida, codigo in ((b"", 1), (b"a" * 40 + b"\n", 0)):
            with self.subTest(codigo=codigo):
                with self.failing_batches(salida, codigo):
                    rama = self.g.backup(self.repo)
                self.assertTrue(rama)
                for rel, datos in esperado.items():
                    self.assertEqual(show(self.repo, rama, rel), datos, rel)

    def test_an_empty_folder_without_versions_has_nothing_to_save(self):
        vacio = Path(init_repo(self.tmp / "vacio"))
        self.assertEqual(safekeeping.snapshot_tree(self.g, vacio), ("", 0))
        self.assertEqual(safekeeping.snapshot_commit(self.g, vacio, "x"),
                         ("", 0))
        self.assertEqual(self.g.backup(vacio), "")
        self.assertEqual(self.g.local_branches(vacio), [])

    def test_a_folder_emptied_by_hand_is_remembered_as_its_last_version(self):
        (self.repo / "a.txt").unlink()
        shutil.rmtree(self.repo / "d")
        self.assertEqual(safekeeping.snapshot_tree(self.g, self.repo), ("", 0))
        self.assertEqual(safekeeping.snapshot_commit(self.g, self.repo, "x"),
                         (self.head, 0))
        rama = self.g.backup(self.repo)
        self.assertEqual(rev(self.repo, rama), self.head)

    def test_on_windows_the_executable_bit_comes_from_what_git_knows(self):
        normal = os.lstat(self.repo / "a.txt")
        sha = "a" * 40
        modo = safekeeping._mode_for
        self.assertEqual(modo(normal, ("100755", sha), True), "100755")
        self.assertEqual(modo(normal, ("100644", sha), True), "100644")
        self.assertEqual(modo(normal, None, True), "100644")
        # En git era un enlace o un submódulo y ahora es un archivo: normal.
        self.assertEqual(modo(normal, ("120000", sha), True), "100644")
        self.assertEqual(modo(normal, ("160000", sha), True), "100644")

    @unittest.skipUnless(os.name == "posix", "bit de ejecución de POSIX")
    def test_elsewhere_the_executable_bit_comes_from_the_file(self):
        ruta = self.repo / "a.txt"
        modo = safekeeping._mode_for
        self.assertEqual(modo(os.lstat(ruta), ("100755", "a" * 40), False),
                         "100644")
        ruta.chmod(0o755)
        self.assertEqual(modo(os.lstat(ruta), ("100644", "a" * 40), False),
                         "100755")
        self.assertEqual(modo(os.lstat(ruta), None, False), "100755")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_is_a_link_whatever_git_or_the_system_say(self):
        os.symlink("a.txt", self.repo / "enlace")
        info = os.lstat(self.repo / "enlace")
        for windows in (False, True):
            self.assertEqual(safekeeping._mode_for(info, ("100644", "a" * 40),
                                                   windows), "120000")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_that_vanishes_while_saving_is_left_out(self):
        os.symlink("a.txt", self.repo / "enlace")
        write(self.repo, "otro.txt", "O\n")
        with mock.patch.object(safekeeping, "_hash_link",
                               side_effect=FileNotFoundError(2, "ya no está")):
            rama = self.g.backup(self.repo)
        guardado = git(self.repo, "ls-tree", "-r", "--name-only",
                       rama).split()
        self.assertEqual(guardado, ["a.txt", "d/b.txt", "otro.txt"])


class WhatAVersionPutsAtRisk(RepoCase):

    def test_a_version_git_cannot_read_is_not_taken_for_nothing_at_risk(self):
        # «No sé qué trae esa versión» no es «no pisa nada»: con esa
        # respuesta se decidía qué archivos ignorados guardar antes de
        # pisarlos, y un fallo de git los dejaba sin copia.
        write(self.repo, "a.txt", "mío, ignorado\n")
        with self.assertRaises(StepError):
            safekeeping.tree_entries(self.g, self.repo, "no-existe")
        with self.assertRaises(StepError):
            safekeeping.files_at_risk(self.g, self.repo, "no-existe")

    def test_git_failing_to_answer_is_never_an_empty_answer(self):
        # Las tres preguntas de las que depende qué entra en la copia.
        write(self.repo, "nuevo.txt", "sin rastrear\n")
        preguntas = (
            (["ls-files", "-s"], safekeeping.tracked_index),
            (["ls-files", "-z", "--others"], safekeeping.untracked),
            (["ls-files", "-u"], safekeeping.unmerged_paths),
        )
        for orden, preguntar in preguntas:
            with self.subTest(orden=" ".join(orden)):
                with failing_git(orden, code=128):
                    with self.assertRaises(StepError):
                        preguntar(self.g, self.repo)
        # Y la copia entera se para, en vez de salir a medias.
        ramas = backup_branches(self.repo)
        for orden, _preguntar in preguntas[:2]:
            with self.subTest(copia_sin=" ".join(orden)):
                with failing_git(orden, code=128):
                    with self.assertRaises(StepError):
                        self.g.backup(self.repo)
                self.assertEqual(backup_branches(self.repo), ramas)

    def test_only_who_removes_leftovers_may_take_a_failure_for_nothing(self):
        write(self.repo, "nuevo.txt", "sin rastrear\n")
        with failing_git(["ls-files", "-z", "--others"], code=128):
            self.assertEqual(
                safekeeping.untracked(self.g, self.repo, check=False), [])
        self.assertEqual(safekeeping.untracked(self.g, self.repo),
                         ["nuevo.txt"])

    def test_a_copy_that_cannot_be_read_verifies_nothing(self):
        # Sin poder mirar la copia no se puede comprobar nada contra
        # ella: no se borra nada, y quien llama sigue con lo demás.
        write(self.repo, "nuevo.txt", "sin rastrear\n")
        rama = self.g.backup(self.repo)
        with failing_git(["ls-tree"], code=128):
            borradas, conservadas = safekeeping.remove_verified(
                self.g, self.repo, rama, ["nuevo.txt"])
        self.assertEqual((borradas, conservadas), ([], ["nuevo.txt"]))
        self.assertEqual((self.repo / "nuevo.txt").read_bytes(),
                         b"sin rastrear\n")
        # Leyéndola, sí se borra (está guardada idéntica).
        borradas, conservadas = safekeeping.remove_verified(
            self.g, self.repo, rama, ["nuevo.txt"])
        self.assertEqual((borradas, conservadas), (["nuevo.txt"], []))

    def test_a_file_of_yours_under_several_incoming_files_counts_once(self):
        # La otra versión tiene d/b.txt y d/otro.txt; tú tienes un ARCHIVO
        # llamado «d» (ignorado): es eso lo que se perdería.
        write(self.repo, "d/otro.txt", "O\n")
        con_dos = commit(self.repo, "dos en d/")
        git(self.repo, "rm", "-r", "-q", "d")
        commit(self.repo, "sin d/")
        (self.repo / ".git" / "info" / "exclude").write_text("/d\n", encoding="utf-8")
        write(self.repo, "d", "un archivo mío\n")
        self.assertEqual(safekeeping.files_at_risk(self.g, self.repo,
                                                   con_dos), ["d"])


# ------------------------------------------------------------------ #
#  Borrar                                                             #
# ------------------------------------------------------------------ #
class DeletingOnlyWhatIsSafe(RepoCase):

    def test_nothing_inside_git_s_own_folder_is_ever_pruned(self):
        (self.repo / ".git" / "vacia" / "mas").mkdir(parents=True)
        (self.repo / ".github" / "vacia").mkdir(parents=True)
        (self.repo / "llena").mkdir()
        write(self.repo, "llena/queda.txt", "Q\n")
        safekeeping.prune_empty_dirs(self.repo, [
            ".git/vacia/mas/x.txt", ".git/x.txt", ".github/vacia/x.txt",
            "llena/x.txt", "en-la-raiz.txt"])
        self.assertTrue((self.repo / ".git" / "vacia" / "mas").is_dir())
        self.assertFalse((self.repo / ".github").exists())
        self.assertTrue((self.repo / "llena" / "queda.txt").is_file())
        self.assertTrue(self.repo.is_dir())

    def test_something_that_stopped_being_a_file_is_kept(self):
        write(self.repo, "x.txt", "X\n")
        write(self.repo, "y.txt", "Y\n")
        rama = self.g.backup(self.repo)
        (self.repo / "x.txt").unlink()
        write(self.repo, "x.txt/dentro.txt", "ahora soy una carpeta\n")
        borradas, conservadas = safekeeping.remove_verified(
            self.g, self.repo, rama, ["x.txt", "y.txt"])
        self.assertEqual((borradas, conservadas), (["y.txt"], ["x.txt"]))
        self.assertEqual((self.repo / "x.txt" / "dentro.txt").read_bytes(),
                         b"ahora soy una carpeta\n")

    def test_a_file_the_system_will_not_delete_is_kept(self):
        write(self.repo, "abierto.txt", "en uso\n")
        write(self.repo, "libre.txt", "L\n")
        rama = self.g.backup(self.repo)
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.fspath(ruta).endswith("abierto.txt"):
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            borradas, conservadas = safekeeping.remove_verified(
                self.g, self.repo, rama, ["abierto.txt", "libre.txt"])
        self.assertEqual((borradas, conservadas),
                         (["libre.txt"], ["abierto.txt"]))
        self.assertEqual((self.repo / "abierto.txt").read_bytes(),
                         b"en uso\n")

    def test_asking_to_delete_nothing_does_not_even_ask_git(self):
        with mock.patch.object(Git, "run",
                               side_effect=AssertionError("no hacía falta")):
            self.assertEqual(safekeeping.remove_verified(
                self.g, self.repo, "lo-que-sea", []), ([], []))


# ------------------------------------------------------------------ #
#  Recuperar un respaldo                                              #
# ------------------------------------------------------------------ #
class RecoveringABackup(RepoCase):

    def exact_backup(self) -> str:
        write(self.repo, "a.txt", "mi borrador\n")
        rama = self.g.backup(self.repo)
        self.assertTrue(safekeeping.is_exact_backup(self.g, self.repo, rama))
        return rama

    def test_what_is_already_there_is_not_written_again(self):
        rama = self.exact_backup()
        fechas = {rel: os.lstat(self.repo / rel).st_mtime_ns
                  for rel in ("a.txt", "d/b.txt")}
        antes = snapshot(self.repo)
        r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn(f"La carpeta ya tenía los archivos de «{rama}».",
                      r.message)
        self.assertEqual(snapshot(self.repo), antes)
        for rel, fecha in fechas.items():
            self.assertEqual(os.lstat(self.repo / rel).st_mtime_ns, fecha, rel)
        self.assertEqual(rev(self.repo), self.head)

    def test_folders_that_are_gone_come_back(self):
        rama = self.exact_backup()
        shutil.rmtree(self.repo / "d")
        r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("Recuperados 1 archivo(s)", r.message)
        self.assertEqual((self.repo / "d" / "b.txt").read_bytes(), b"B\n")

    def test_a_submodule_in_the_backup_is_left_as_it_is(self):
        sub = Path(init_repo(self.repo / "lib"))
        write(sub, "x.txt", "X\n")
        commit(sub, "interno")
        git(self.repo, "add", "lib")
        commit(self.repo, "con submódulo")
        rama = self.exact_backup()
        write(sub, "trabajo.txt", "sin commit dentro del submódulo\n")
        (self.repo / "a.txt").write_text("otra cosa\n", encoding="utf-8")
        antes = snapshot(sub)
        r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(snapshot(sub), antes)
        self.assertTrue((sub / ".git").exists())
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"mi borrador\n")
        # Ni se intenta: no cuenta entre lo que «no se pudo reemplazar».
        self.assertNotIn("no se tocaron", r.message)
        self.assertTrue(r.message.startswith(
            f"Recuperados 1 archivo(s) de «{rama}»."), r.message)

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_comes_back_as_a_link(self):
        os.symlink("a.txt", self.repo / "enlace")
        rama = self.exact_backup()
        for ahora in ("borrado", "archivo"):
            with self.subTest(ahora=ahora):
                os.unlink(self.repo / "enlace")
                if ahora == "archivo":
                    write(self.repo, "enlace", "ya no soy un enlace\n")
                r = history.restore(self.repo, rama)
                self.assertEqual(r.status, "ok", r.message)
                self.assertEqual(os.readlink(self.repo / "enlace"), "a.txt")
                if ahora == "archivo":
                    self.assertEqual(show(self.repo, r.backup_branch,
                                          "enlace"), b"ya no soy un enlace\n")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_where_links_cannot_be_made_it_comes_back_as_text(self):
        # Como hace git en Windows sin permiso para crear enlaces.
        os.symlink("a.txt", self.repo / "enlace")
        rama = self.exact_backup()
        for fallo in (OSError(1, "sin privilegio"), NotImplementedError()):
            with self.subTest(fallo=type(fallo).__name__):
                os.unlink(self.repo / "enlace")
                with mock.patch.object(os, "symlink", side_effect=fallo):
                    r = history.restore(self.repo, rama)
                self.assertEqual(r.status, "ok", r.message)
                self.assertFalse(os.path.islink(self.repo / "enlace"))
                self.assertEqual((self.repo / "enlace").read_bytes(), b"a.txt")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_file_that_is_now_a_link_is_replaced_not_written_through(self):
        rama = self.exact_backup()
        fuera = write(self.tmp, "fuera/ajeno.txt", "no me toques\n")
        for destino in ("d/b.txt", str(fuera)):
            with self.subTest(destino=destino):
                os.unlink(self.repo / "a.txt")
                os.symlink(destino, self.repo / "a.txt")
                r = history.restore(self.repo, rama)
                self.assertEqual(r.status, "ok", r.message)
                self.assertFalse(os.path.islink(self.repo / "a.txt"))
                self.assertEqual((self.repo / "a.txt").read_bytes(),
                                 b"mi borrador\n")
                # A lo que apuntaba el enlace no se le ha hecho nada.
                self.assertEqual((self.repo / "d" / "b.txt").read_bytes(),
                                 b"B\n")
                self.assertEqual(fuera.read_bytes(), b"no me toques\n")

    @unittest.skipUnless(os.name == "posix", "bit de ejecución de POSIX")
    def test_the_executable_bit_comes_back_too(self):
        (self.repo / "a.txt").chmod(0o755)
        rama = self.exact_backup()
        for ahora in (0o644, 0o755):
            (self.repo / "a.txt").write_text("otra cosa\n", encoding="utf-8")
            (self.repo / "a.txt").chmod(ahora)
            (self.repo / "d" / "b.txt").write_text("otra cosa\n", encoding="utf-8")
            self.assertEqual(history.restore(self.repo, rama).status, "ok")
            modo = stat.S_IMODE(os.lstat(self.repo / "a.txt").st_mode)
            self.assertEqual(modo, 0o755)
            normal = stat.S_IMODE(os.lstat(self.repo / "d/b.txt").st_mode)
            self.assertEqual(normal, 0o644)

    def test_a_write_that_fails_leaves_the_file_and_no_leftovers(self):
        rama = self.exact_backup()
        (self.repo / "a.txt").write_text("lo de ahora\n", encoding="utf-8")
        registro: List[str] = []
        with mock.patch.object(os, "replace",
                               side_effect=OSError(28, "No queda espacio")):
            r = history.restore(
                self.repo, rama,
                log=lambda texto, tag="dim": registro.append(texto))
        self.assertEqual(r.status, "error")
        self.assertIn("Error inesperado", r.message)
        self.assertIn("No queda espacio", r.message)
        self.assertIn(f"completo en la rama «{r.backup_branch}»", r.message)
        self.assertIn("✖ " + r.message, registro)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"lo de ahora\n")
        self.assertEqual(temporary_leftovers(self.repo), [])
        self.assertEqual(show(self.repo, r.backup_branch, "a.txt"),
                         b"lo de ahora\n")

    def test_a_leftover_that_cannot_be_removed_does_not_hide_the_error(self):
        rama = self.exact_backup()
        (self.repo / "a.txt").write_text("lo de ahora\n", encoding="utf-8")
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.path.basename(os.fspath(ruta)).startswith(".gitpush-"):
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "replace",
                               side_effect=OSError(28, "No queda espacio")), \
                mock.patch.object(os, "unlink", unlink):
            r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "error")
        # El motivo que se cuenta es el de verdad, no el de la limpieza.
        self.assertIn("No queda espacio", r.message)
        self.assertNotIn("Acceso denegado", r.message)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"lo de ahora\n")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "tuberías con nombre")
    def test_something_that_is_not_a_file_gives_way_to_the_saved_file(self):
        rama = self.exact_backup()
        os.unlink(self.repo / "a.txt")
        os.mkfifo(self.repo / "a.txt")
        r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "ok", r.message)
        self.assertTrue(stat.S_ISREG(os.lstat(self.repo / "a.txt").st_mode))
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"mi borrador\n")


# ------------------------------------------------------------------ #
#  Versiones                                                          #
# ------------------------------------------------------------------ #
class VersionsThatAreNotThere(RepoCase):

    def assert_refused(self, r: history.RestoreResult, texto: str) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertIn(texto, r.message)
        self.assertEqual(r.backup_branch, "")

    def test_a_name_that_looks_like_an_option_never_reaches_git(self):
        write(self.repo, "a.txt", "sin commit\n")
        antes = snapshot(self.repo)
        llamadas: List[List[str]] = []
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            llamadas.append(list(args))
            return real(gself, args, *a, **kw)
        for nombre in ("", "-x", "--upload-pack=touch /tmp/pwned"):
            for restaurar in (history.restore_version,
                              history.restore_backup, history.restore):
                with self.subTest(nombre=nombre, con=restaurar.__name__):
                    with mock.patch.object(Git, "run", run):
                        r = restaurar(self.repo, nombre)
                    self.assert_refused(r, "Esa versión no existe")
        self.assertEqual([args for args in llamadas
                          if any(a.startswith("-x") or "upload-pack" in a
                                 for a in args)], [])
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(backup_branches(self.repo), [])
        self.assertEqual(rev(self.repo), self.head)

    def test_a_version_nobody_has_is_refused(self):
        r = history.restore_version(self.repo, "f" * 40)
        self.assert_refused(r, "Esa versión no existe")
        r = history.restore(self.repo, "respaldo-que-no-existe")
        self.assert_refused(r, "Esa versión no existe")

    def test_a_folder_without_versions_says_so(self):
        suelta = self.tmp / "suelta"
        write(suelta, "x.txt", "X\n")
        nuevo = Path(init_repo(self.tmp / "nuevo"))
        write(nuevo, "x.txt", "X\n")
        for carpeta in (suelta, nuevo):
            r = history.restore_version(carpeta, "HEAD")
            self.assert_refused(r, "no tiene versiones todavía")
            self.assertEqual((carpeta / "x.txt").read_bytes(), b"X\n")
        r = history.restore_backup(suelta, "respaldo-x")
        self.assert_refused(r, "aún no es un repositorio")
        self.assertEqual(history.list_versions(suelta), [])
        self.assertEqual(history.list_versions(nuevo), [])

    def test_the_name_decides_between_a_version_and_a_backup(self):
        write(self.repo, "a.txt", "segunda\n")
        segunda = commit(self.repo, "segunda")
        write(self.repo, "a.txt", "borrador\n")
        rama = self.g.backup(self.repo)
        # Un commit: se restaura con un commit NUEVO encima.
        r = history.restore(self.repo, self.head)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("Carpeta restaurada a la versión", r.message)
        self.assertNotIn(rev(self.repo), (self.head, segunda))
        nuevo = rev(self.repo)
        # Un respaldo: vuelven sus archivos, SIN commit.
        r = history.restore(self.repo, rama)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(rev(self.repo), nuevo)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"borrador\n")

    def test_something_unexpected_halfway_says_where_your_copy_is(self):
        write(self.repo, "a.txt", "segunda\n")
        commit(self.repo, "segunda")
        write(self.repo, "a.txt", "sin commit\n")
        write(self.repo, "nuevo.txt", "sin commit tampoco\n")
        antes = {rel: (self.repo / rel).read_bytes()
                 for rel in ("a.txt", "d/b.txt", "nuevo.txt")}
        registro: List[str] = []
        with mock.patch.object(history, "untracked",
                               side_effect=RuntimeError("se rompió algo")):
            r = history.restore_version(
                self.repo, self.head,
                log=lambda texto, tag="dim": registro.append(texto))
        self.assertEqual(r.status, "error")
        self.assertEqual(r.message,
                         "Error inesperado: se rompió algo Lo que tenías "
                         f"antes está completo en la rama «{r.backup_branch}».")
        self.assertIn("✖ " + r.message, registro)
        for rel, datos in antes.items():
            self.assertEqual(show(self.repo, r.backup_branch, rel), datos, rel)

    def test_something_unexpected_before_starting_touches_nothing(self):
        write(self.repo, "a.txt", "sin commit\n")
        antes = snapshot(self.repo)
        for restaurar, donde in ((history.restore_version, "files_at_risk"),
                                 (history.restore_backup, "files_at_risk")):
            with self.subTest(con=restaurar.__name__):
                with mock.patch.object(history, donde,
                                       side_effect=RuntimeError("roto")):
                    r = restaurar(self.repo, self.head)
                self.assertEqual(r.message, "Error inesperado: roto")
                self.assertEqual(snapshot(self.repo), antes)
                self.assertEqual(backup_branches(self.repo), [])


class InALinkedWorktree(RepoCase):
    """Un árbol de trabajo aparte (`git worktree add`): su «.git» es un
    archivo, y la carpeta interna de git está en otro sitio. Los
    temporales de la copia y las marcas de «operación a medias» están
    ALLÍ, no en «carpeta/.git»."""

    def setUp(self) -> None:
        super().setUp()
        self.otro = self.tmp / "otro-arbol"
        git(self.repo, "worktree", "add", "-q", "-b", "aparte",
            str(self.otro))
        self.real = Path(git(self.otro, "rev-parse",
                             "--absolute-git-dir").strip())

    def test_the_real_git_folder_is_found(self):
        self.assertTrue((self.otro / ".git").is_file())
        self.assertNotEqual(self.real, self.otro / ".git")
        self.assertEqual(safekeeping.git_dir(self.g, self.otro), self.real)

    def test_without_an_answer_it_is_the_usual_one(self):
        pregunta = ["rev-parse", "--absolute-git-dir"]
        de_siempre = self.repo / ".git"
        # Git falla (aunque escriba algo), o no dice nada.
        for codigo, salida in ((128, ""), (128, "/otro/sitio\n"), (0, "\n")):
            with self.subTest(codigo=codigo, salida=salida):
                with failing_git(pregunta, code=codigo, stdout=salida):
                    self.assertEqual(safekeeping.git_dir(self.g, self.repo),
                                     de_siempre)

    def test_an_unfinished_operation_is_seen_there(self):
        (self.real / "MERGE_HEAD").write_text(self.head + "\n",
                                              encoding="utf-8")
        self.assertEqual(safekeeping.operation_in_progress(self.otro, self.g),
                         "una combinación (merge) a medias")
        with self.assertRaises(StepError) as error:
            safekeeping.require_quiet_repo(self.otro, self.g)
        self.assertIn("una combinación (merge) a medias",
                      str(error.exception))
        # El otro árbol (el principal) no tiene nada a medias.
        self.assertEqual(safekeeping.operation_in_progress(self.repo, self.g),
                         "")
        # Sin git a quien preguntar solo se puede mirar «carpeta/.git».
        self.assertEqual(safekeeping.operation_in_progress(self.otro), "")

    def test_a_backup_works_there_and_leaves_nothing_behind(self):
        write(self.otro, "a.txt", "cambiado en el otro árbol\n")
        write(self.otro, "nuevo.txt", "sin rastrear\n")
        antes = snapshot(self.otro)
        rama = self.g.backup(self.otro)
        self.assertEqual(show(self.otro, rama, "a.txt"),
                         b"cambiado en el otro \xc3\xa1rbol\n")
        self.assertEqual(show(self.otro, rama, "nuevo.txt"),
                         b"sin rastrear\n")
        self.assertEqual(snapshot(self.otro), antes)
        self.assertEqual(temporary_leftovers(self.real), [])
        self.assertEqual(temporary_leftovers(self.repo), [])


class WhatGoesIntoACopy(RepoCase):

    def test_with_conflicts_in_the_index_your_side_is_what_counts(self):
        # Tres versiones de «a.txt» en el índice (un conflicto a medias):
        # la del índice normal no existe; la «tuya» es la número 2.
        blobs = {}
        for numero, texto in ((1, "base\n"), (2, "la mía\n"),
                              (3, "la suya\n")):
            blobs[numero] = subprocess.run(
                ["git", "hash-object", "-w", "--stdin"], cwd=str(self.repo),
                input=texto, capture_output=True, text=True,
                encoding="utf-8").stdout.strip()
        entradas = "0 " + "0" * 40 + "\ta.txt\n" + "".join(
            f"100644 {blobs[n]} {n}\ta.txt\n" for n in (1, 2, 3))
        subprocess.run(["git", "update-index", "--index-info"],
                       cwd=str(self.repo), input=entradas, text=True,
                       check=True, encoding="utf-8")
        indice = safekeeping.tracked_index(self.g, self.repo)
        self.assertEqual(indice["a.txt"], ("100644", blobs[2]))
        self.assertEqual(sorted(indice), ["a.txt", "d/b.txt"])
        self.assertEqual(safekeeping.unmerged_paths(self.g, self.repo),
                         ["a.txt"])

    @unittest.skipUnless(LINKS, "nombres que Windows no admite")
    def test_names_git_would_read_as_another_keep_their_own_content(self):
        """Al pedir a git que guarde muchos archivos de una vez se le pasa
        un nombre por línea, y git les quita las comillas («"a.txt"» pasa
        a ser «a.txt») y el retorno de carro del final. Si además existe
        el archivo de nombre «limpio», la copia guardaría SU contenido
        con el nombre del otro, sin un solo error. Esos van uno a uno."""
        contenidos = {
            '"a.txt"': b"el de las comillas\n",
            "a.txt": b"el normal\n",
            "nota\r": b"la del retorno de carro\n",
            "nota": b"la nota normal\n",
        }
        for nombre, contenido in contenidos.items():
            (self.repo / nombre).write_bytes(contenido)
        rama = self.g.backup(self.repo)
        for nombre, contenido in contenidos.items():
            with self.subTest(nombre=nombre):
                self.assertEqual(show(self.repo, rama, nombre), contenido)

    @unittest.skipUnless(LINKS, "nombres que Windows no admite")
    def test_a_name_with_a_line_break_is_saved_too(self):
        partido = "dos\nlineas.txt"
        (self.repo / partido).write_bytes(b"el del salto de linea\n")
        rama = self.g.backup(self.repo)
        self.assertEqual(show(self.repo, rama, partido),
                         b"el del salto de linea\n")
        self.assertEqual(show(self.repo, rama, "a.txt"), b"A\n")

    @unittest.skipUnless(LINKS, "permisos de POSIX")
    def test_a_new_program_keeps_its_permission_to_run(self):
        """En Windows el permiso de ejecución se toma de lo que git ya
        sabe (el disco no lo guarda). Aquí manda el disco: un programa
        nuevo, que git aún no conoce, se guarda como programa."""
        programa = write(self.repo, "correr.sh", "#!/bin/sh\necho hola\n")
        os.chmod(programa, 0o755)
        rama = self.g.backup(self.repo)
        guardado = safekeeping.tree_entries(self.g, self.repo, rama)
        self.assertEqual(guardado["correr.sh"][0], "100755")
        self.assertEqual(guardado["a.txt"][0], "100644")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_git_cannot_save_stops_the_copy_and_says_which_step(self):
        os.symlink("a.txt", self.repo / "enlace")
        with failing_git(["hash-object", "-w", "--stdin"], code=128):
            with self.assertRaises(StepError) as fallo:
                self.g.backup(self.repo)
        self.assertEqual(str(fallo.exception),
                         "Falló: git hash-object -w --stdin")
        self.assertEqual(backup_branches(self.repo), [])

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"),
                         "solo donde se pueden contar los archivos abiertos")
    def test_making_a_copy_leaves_nothing_open(self):
        def abiertos() -> int:
            return len(os.listdir("/proc/self/fd"))
        write(self.repo, "a.txt", "primera vez\n")
        self.g.backup(self.repo)
        antes = abiertos()
        for vez in range(3):
            write(self.repo, "a.txt", f"cambio {vez}\n")
            self.g.backup(self.repo)
        self.assertEqual(abiertos(), antes)

    def test_another_repository_inside_is_not_swallowed(self):
        # Una carpeta sin rastrear que es otro repositorio: git la
        # enseña como «vendor/». No es contenido de este proyecto, y no
        # puede hacer que la copia falle.
        intacto = nested_repo(self.repo, "vendor")
        write(self.repo, "a.txt", "sin publicar\n")
        rama = self.g.backup(self.repo)
        self.assertEqual(show(self.repo, rama, "a.txt"), b"sin publicar\n")
        guardado = safekeeping.tree_entries(self.g, self.repo, rama)
        self.assertEqual(sorted(guardado), ["a.txt", "d/b.txt"])
        intacto(self)

    def test_only_a_backup_made_byte_by_byte_counts_as_exact(self):
        write(self.repo, "a.txt", "sin publicar\n")
        rama = self.g.backup(self.repo)
        self.assertTrue(safekeeping.is_exact_backup(self.g, self.repo, rama))
        # Una rama cualquiera (o un respaldo de una versión anterior de la
        # aplicación) existe, pero no lleva la marca.
        git(self.repo, "branch", "respaldo-antiguo", self.head)
        self.assertFalse(safekeeping.is_exact_backup(self.g, self.repo,
                                                     "respaldo-antiguo"))
        self.assertFalse(safekeeping.is_exact_backup(self.g, self.repo,
                                                     "no-existe"))

    def test_what_reaches_the_disk_when_a_backup_comes_back(self):
        # Lo recuperado tiene que estar en el disco de verdad antes de
        # darlo por hecho: se vacía la memoria del archivo y se le pide
        # al sistema que lo escriba.
        write(self.repo, "a.txt", "lo que guardó el respaldo\n")
        rama = self.g.backup(self.repo)
        write(self.repo, "a.txt", "otra cosa\n")
        sincronizados: List[int] = []
        real = os.fsync

        def fsync(descriptor: int) -> None:
            # En ese momento el archivo ya tiene que tener todo dentro.
            sincronizados.append(os.fstat(descriptor).st_size)
            real(descriptor)
        with mock.patch.object(os, "fsync", fsync):
            escritos, _, _ = safekeeping.restore_snapshot(
                self.g, self.repo, rama, rama)
        self.assertEqual(escritos, ["a.txt"])
        self.assertEqual(sincronizados,
                         [len(b"lo que guard\xc3\xb3 el respaldo\n")])

    def test_a_backup_from_before_comes_back_through_git_s_filters(self):
        # Un respaldo sin la marca de copia exacta se saca como lo haría
        # git (con sus finales de línea), con un índice aparte que no
        # deja rastro.
        git(self.repo, "branch", "respaldo-antiguo", self.head)
        write(self.repo, "a.txt", "cambiado después\n")
        (self.repo / "d" / "b.txt").unlink()
        indice_antes = git(self.repo, "ls-files", "-s")
        escritos, _, _ = safekeeping.restore_snapshot(
            self.g, self.repo, "respaldo-antiguo", "")
        self.assertEqual(sorted(escritos), ["a.txt", "d/b.txt"])
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")
        self.assertEqual((self.repo / "d" / "b.txt").read_bytes(), b"B\n")
        self.assertEqual(git(self.repo, "ls-files", "-s"), indice_antes)
        self.assertEqual(temporary_leftovers(self.repo), [])

    def test_a_backup_from_before_is_written_whole(self):
        """Sin la marca de copia exacta, lo guardado pasó por los filtros
        de git (finales de línea, LFS): que los bytes del disco coincidan
        con los guardados no dice que el archivo esté como lo dejaría
        git. Se le pide a git que escriba todos, también el que parece
        igual."""
        git(self.repo, "branch", "respaldo-antiguo", self.head)
        write(self.repo, "a.txt", "cambiado después\n")
        escritos, _, _ = safekeeping.restore_snapshot(
            self.g, self.repo, "respaldo-antiguo", "")
        self.assertEqual(sorted(escritos), ["a.txt", "d/b.txt"])
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")


class ABackupFromBeforeWhenGitFails(RepoCase):
    """Un respaldo de una versión anterior de la aplicación (sin la marca
    de copia exacta) se saca con git, en dos órdenes. Si falla cualquiera
    de las dos no se ha recuperado nada, y no se puede decir que sí."""

    PREPARAR = ["update-index", "-z", "--index-info"]
    ESCRIBIR = ["checkout-index", "-f", "-z", "--stdin"]

    def recover_failing(self, orden: List[str],
                        cual: int = 1) -> history.RestoreResult:
        """Recupera el respaldo antiguo fallando la vez número `cual` que
        se lanza `orden` (la copia de seguridad previa también prepara un
        índice: esa es la primera vez de PREPARAR)."""
        git(self.repo, "branch", "respaldo-antiguo", self.head)
        write(self.repo, "a.txt", "cambiado después\n")
        veces: List[List[str]] = []

        def esa_vez(args: List[str], opciones: dict) -> bool:
            if args != orden:
                return False
            veces.append(args)
            return len(veces) == cual
        with failing_git(esa_vez, code=128):
            return history.restore(self.repo, "respaldo-antiguo")

    def assert_not_recovered(self, r: history.RestoreResult,
                             orden: List[str]) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertEqual(
            r.message,
            f"Falló: git {' '.join(orden)} Lo que tenías antes está "
            f"completo en la rama «{r.backup_branch}».")
        self.assertIn(r.backup_branch, backup_branches(self.repo))
        self.assertEqual(show(self.repo, r.backup_branch, "a.txt"),
                         "cambiado después\n".encode("utf-8"))
        self.assertEqual(temporary_leftovers(self.repo), [])

    def test_if_git_cannot_write_the_files_nothing_was_recovered(self):
        r = self.recover_failing(self.ESCRIBIR)
        self.assert_not_recovered(r, self.ESCRIBIR)
        self.assertEqual((self.repo / "a.txt").read_bytes(),
                         "cambiado después\n".encode("utf-8"))

    def test_if_git_cannot_prepare_them_that_is_the_step_it_names(self):
        r = self.recover_failing(self.PREPARAR, cual=2)
        self.assert_not_recovered(r, self.PREPARAR)


class TheRepositoryInTheWay(RepoCase):

    def test_the_message_names_three_and_counts_the_rest(self):
        pocos = safekeeping.RepoInTheWay(["b", "a"])
        self.assertEqual(pocos.paths, ["a", "b"])
        self.assertIn("«a», «b» es otro repositorio de git", str(pocos))
        self.assertNotIn("más)", str(pocos))
        justos = safekeeping.RepoInTheWay(["a", "b", "c"])
        self.assertNotIn("más)", str(justos))
        muchos = safekeeping.RepoInTheWay(["e", "d", "c", "b", "a"])
        self.assertIn("«a», «b», «c» (y 2 más) es otro repositorio",
                      str(muchos))

    def test_its_own_git_folder_is_never_listed_as_a_file_of_yours(self):
        # La otra versión pone un ARCHIVO donde tú tienes una carpeta sin
        # rastrear con un repositorio dentro. Quien escribe archivo a
        # archivo pide la lista sin bloqueo: en ella no puede salir nada
        # de la carpeta interna de ese repositorio.
        blob = git(self.repo, "hash-object", "-w", "a.txt").strip()
        destino = tree_with(self.repo, {"vendor": ("100644", blob)})
        nested_repo(self.repo, "vendor")
        en_riesgo = safekeeping.files_at_risk(self.g, self.repo, destino,
                                              strict=False)
        self.assertEqual(en_riesgo, ["vendor/borrador.txt",
                                     "vendor/dato.txt"])
        with self.assertRaises(safekeeping.RepoInTheWay) as error:
            safekeeping.files_at_risk(self.g, self.repo, destino)
        self.assertEqual(error.exception.paths, ["vendor"])


class TheVersionYouAreAlreadyOn(RepoCase):
    """Restaurar la versión en la que ya está la carpeta, sin cambios
    tuyos, no tiene nada que hacer: ni copia, ni commit, ni archivos."""

    def test_with_nothing_of_yours_changed_it_does_nothing_at_all(self):
        antes = snapshot(self.repo)
        registro: List[str] = []

        def apuntar(texto: str, tag: str = "dim") -> None:
            registro.append(texto)
        r = history.restore_version(self.repo, self.head, log=apuntar)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(r.message,
                         "La carpeta ya estaba exactamente en esa versión.")
        self.assertEqual(r.backup_branch, "")
        self.assertEqual(r.commit_short, self.head[:7])
        self.assertEqual(backup_branches(self.repo), [])
        self.assertEqual(rev(self.repo), self.head)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(registro,
                         ["  La carpeta ya estaba exactamente así."])

    def test_with_changes_of_yours_they_are_saved_and_then_discarded(self):
        write(self.repo, "a.txt", "sin publicar\n")
        r = history.restore_version(self.repo, self.head)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("se han descartado los cambios sin publicar",
                      r.message)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")
        self.assertEqual(show(self.repo, r.backup_branch, "a.txt"),
                         b"sin publicar\n")
        # No hace falta ningún commit nuevo: la versión es la misma.
        self.assertEqual(rev(self.repo), self.head)


class WhatIsWatchedWhileRestoring(RepoCase):
    """Entre hacer la copia y escribir pasan segundos. Lo que cambie en
    ese rato no está en la copia, así que cada ruta que se va a pisar o
    borrar se vigila, y si alguna cambió no se toca nada.

    Cada prueba cambia UNA ruta que solo una de las vigilancias cubre:
    si se quitara esa vigilancia, el cambio se perdería sin avisar.

    La carpeta: la primera versión tiene «a.txt» y «d/b.txt»; la segunda
    (la actual) ya no tiene «d/b.txt» y añade «nuevo.txt». Entre las dos
    se hizo un respaldo, que conserva «d/b.txt».
    """

    def setUp(self) -> None:
        super().setUp()
        self.respaldo = self.g.backup(self.repo)
        git(self.repo, "rm", "-q", "d/b.txt")
        write(self.repo, "nuevo.txt", "N\n")
        self.segunda = commit(self.repo, "segunda")

    def assert_stopped(self, r: history.RestoreResult, rel: str) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertIn("Algo cambió en la carpeta", r.message)
        self.assertIn(f"«{rel}»", r.message)
        self.assertEqual(rev(self.repo), self.segunda)

    def test_a_file_the_old_version_does_not_have(self):
        # Rastreado ahora, ausente en la versión antigua: se borraría.
        def guardar_tarde() -> None:
            write(self.repo, "nuevo.txt", "guardado en el último momento\n")
        with right_after(history, "make_backup", guardar_tarde):
            r = history.restore_version(self.repo, self.head)
        self.assert_stopped(r, "nuevo.txt")
        self.assertEqual((self.repo / "nuevo.txt").read_bytes(),
                         b"guardado en el \xc3\xbaltimo momento\n")

    def test_a_file_that_appears_where_the_old_version_writes(self):
        # No existe ahora y la versión antigua lo trae: se pisaría.
        def crear_tarde() -> None:
            write(self.repo, "d/b.txt", "recién creado\n")
        with right_after(history, "make_backup", crear_tarde):
            r = history.restore_version(self.repo, self.head)
        self.assert_stopped(r, "d/b.txt")
        self.assertEqual((self.repo / "d" / "b.txt").read_bytes(),
                         "recién creado\n".encode("utf-8"))

    def test_a_file_of_yours_in_the_way_of_a_folder(self):
        # «d» es ahora un archivo tuyo y la versión antigua necesita ahí
        # una carpeta: git lo quitaría para escribir «d/b.txt».
        write(self.repo, "d", "mío, sin publicar\n")

        def cambiar_tarde() -> None:
            write(self.repo, "d", "mío, y cambiado en el último momento\n")
        with right_after(history, "make_backup", cambiar_tarde):
            r = history.restore_version(self.repo, self.head)
        self.assert_stopped(r, "d")
        self.assertEqual((self.repo / "d").read_bytes(),
                         "mío, y cambiado en el último momento\n"
                         .encode("utf-8"))

    def test_recovering_a_backup_watches_that_file_in_the_way_too(self):
        write(self.repo, "d", "mío, sin publicar\n")
        antes = snapshot(self.repo)

        def cambiar_tarde() -> None:
            write(self.repo, "d", "mío, y cambiado en el último momento\n")
        with right_after(history, "make_backup", cambiar_tarde):
            r = history.restore(self.repo, self.respaldo)
        self.assert_stopped(r, "d")
        # Nada más se tocó: ni lo que el respaldo no tenía.
        despues = snapshot(self.repo)
        self.assertEqual(set(despues), set(antes))
        self.assertEqual(despues["nuevo.txt"], antes["nuevo.txt"])
        self.assertEqual((self.repo / "d").read_bytes(),
                         "mío, y cambiado en el último momento\n"
                         .encode("utf-8"))

    def test_the_log_says_which_branch_holds_your_copy(self):
        for restaurar, ref in ((history.restore_version, self.head),
                               (history.restore_backup, self.respaldo)):
            with self.subTest(con=restaurar.__name__):
                registro: List[str] = []

                def apuntar(texto: str, tag: str = "dim") -> None:
                    registro.append(texto)
                r = restaurar(self.repo, ref, log=apuntar)
                self.assertEqual(r.status, "ok", r.message)
                self.assertTrue(r.backup_branch.startswith("respaldo-"))
                self.assertIn(f"  Rama de respaldo: {r.backup_branch}",
                              registro)


class WhenGitFailsAtTheLastStep(RepoCase):
    """Git que falla (o no entiende una opción) en un paso concreto."""

    def setUp(self) -> None:
        super().setUp()
        write(self.repo, "a.txt", "segunda\n")
        self.segunda = commit(self.repo, "segunda")

    def test_a_branch_that_cannot_be_moved_is_not_reported_as_done(self):
        write(self.repo, "a.txt", "sin publicar\n")
        with failing_git(["update-ref", "-m"]):
            r = history.restore_version(self.repo, self.head)
        self.assertEqual(r.status, "error", r.message)
        self.assertEqual(rev(self.repo), self.segunda)
        self.assertIn(f"completo en la rama «{r.backup_branch}»", r.message)
        self.assertEqual(show(self.repo, r.backup_branch, "a.txt"),
                         b"sin publicar\n")

    def test_a_last_refresh_that_fails_does_not_spoil_what_is_done(self):
        # Refrescar el índice al final es un detalle: si falla, la
        # carpeta ya está restaurada y eso es lo que hay que decir.
        with failing_git(["update-index", "-q", "--refresh"]):
            r = history.restore_version(self.repo, self.head)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("Carpeta restaurada a la versión", r.message)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")
        self.assertEqual(show(self.repo, "HEAD", "a.txt"), b"A\n")

    def test_a_git_too_old_for_end_of_options_still_finds_the_version(self):
        intentos: List[List[str]] = []
        nueva = ["rev-parse", "--verify", "-q", "--end-of-options"]
        with failing_git(nueva, code=129, seen=intentos):
            r = history.restore_version(self.repo, self.head)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(len(intentos), 1)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")

    def test_a_git_that_fails_is_not_believed_whatever_it_prints(self):
        antes = snapshot(self.repo)
        impreso = self.head + "\n"
        nueva = ["rev-parse", "--verify", "-q", "--end-of-options"]
        antigua = ["rev-parse", "--verify", "-q", self.head + "^{commit}"]
        with failing_git(nueva, stdout=impreso):
            with failing_git(antigua, stdout=impreso):
                r = history.restore_version(self.repo, self.head)
        self.assertEqual(r.status, "error", r.message)
        self.assertIn("Esa versión no existe", r.message)
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(rev(self.repo), self.segunda)
        self.assertEqual(backup_branches(self.repo), [])


class WhenRestoringHasToWait(RepoCase):
    """Estados en los que restaurar movería o cerraría algo que no es
    suyo: no se empieza."""

    def setUp(self) -> None:
        super().setUp()
        self.respaldo = self.g.backup(self.repo)
        write(self.repo, "a.txt", "segunda\n")
        self.segunda = commit(self.repo, "segunda")

    def assert_not_started(self, r: history.RestoreResult, texto: str,
                           antes: dict) -> None:
        self.assertEqual(r.status, "error", r.message)
        self.assertIn(texto, r.message)
        self.assertEqual(r.backup_branch, "")
        self.assertEqual(snapshot(self.repo), antes)
        self.assertEqual(rev(self.repo), self.segunda)
        self.assertEqual(backup_branches(self.repo), [self.respaldo])

    def test_a_folder_on_no_branch_is_not_restored_to_a_version(self):
        git(self.repo, "checkout", "-q", "--detach")
        antes = snapshot(self.repo)
        r = history.restore_version(self.repo, self.head)
        self.assert_not_started(r, "HEAD suelto", antes)

    def test_recovering_a_backup_waits_for_an_unfinished_merge(self):
        marca = self.repo / ".git" / "MERGE_HEAD"
        marca.write_text(self.head + "\n", encoding="utf-8")
        antes = snapshot(self.repo)
        r = history.restore(self.repo, self.respaldo)
        self.assert_not_started(r, "Termínala o cancélala", antes)


class VersionOrBackup(RepoCase):
    """Solo una RAMA de respaldo se recupera sin commit. Todo lo demás
    (otra rama, una etiqueta que se llame parecido) es una versión."""

    def setUp(self) -> None:
        super().setUp()
        write(self.repo, "a.txt", "segunda\n")
        self.segunda = commit(self.repo, "segunda")

    def assert_restored_as_a_version(self, r: history.RestoreResult) -> None:
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("Carpeta restaurada a la versión", r.message)
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s").strip(),
                         f"Restaurar versión {self.head[:7]}")
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"A\n")

    def test_a_branch_that_is_not_a_backup_is_a_version(self):
        git(self.repo, "branch", "otra", self.head)
        self.assert_restored_as_a_version(history.restore(self.repo, "otra"))

    def test_a_tag_named_like_a_backup_is_a_version(self):
        git(self.repo, "tag", "respaldo-etiqueta", self.head)
        self.assert_restored_as_a_version(
            history.restore(self.repo, "respaldo-etiqueta"))


class TheListOfVersions(RepoCase):

    def test_a_git_that_fails_shortens_the_list_instead_of_breaking_it(self):
        rama = self.g.backup(self.repo)
        with failing_git(["log"]):
            versiones = history.list_versions(self.repo)
        self.assertEqual([v.branch for v in versiones], [rama])
        with failing_git(["for-each-ref"]):
            versiones = history.list_versions(self.repo)
        self.assertEqual([(v.subject, v.branch) for v in versiones],
                         [("primera", "")])

    def test_a_subject_with_a_separator_inside_does_not_break_the_list(self):
        git(self.repo, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m",
            "antes\x1edespués")
        versiones = history.list_versions(self.repo)
        self.assertEqual([v.subject for v in versiones], ["antes", "primera"])
        self.assertEqual(versiones[1].files, 2)

    def test_a_summary_that_does_not_fit_is_cut_with_an_ellipsis(self):
        muchos = [f"datos/tabla{i}.csv" for i in range(120)]
        asunto, cuerpo = history.describe_changes(
            muchos, [f"otros/tabla{i}.json" for i in range(120)],
            [f"viejos/tabla{i}.xml" for i in range(120)])
        # Cortado en el límite, sin dejar un espacio antes de los puntos.
        self.assertEqual(asunto, "Añade 120 archivos de datos, actualiza 120 "
                                 "archivos de datos y elimina…")
        self.assertLessEqual(len(asunto), history.SUBJECT_MAX)
        self.assertEqual(len(cuerpo.splitlines()), 21)
        self.assertEqual(cuerpo.splitlines()[-1], "… y 340 más")


if __name__ == "__main__":
    unittest.main()
