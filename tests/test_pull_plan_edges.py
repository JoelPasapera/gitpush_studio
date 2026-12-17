# -*- coding: utf-8 -*-
"""«Traer cambios»: los bordes del plan que ninguna prueba defendía.

`test_pull_merge` recorre lo que llega de GitHub caso a caso. Estas
pruebas salieron de romper a propósito, línea a línea, el código que
decide qué se escribe, qué se borra y qué se combina
(`tools/mutaciones_auto.py`): cada una defiende una línea que se podía
estropear sin que ninguna otra prueba fallara.

  · con commits tuyos y nada nuevo en GitHub no se toca NADA (romper esa
    comprobación movía tu rama hacia atrás, sin copia);
  · un nombre entre comillas no se confunde con el archivo sin comillas;
  · lo que no se pudo leer se dice por su nombre, y un git que falla no
    se cree aunque escriba algo;
  · un archivo marcado como «no combinar» no se combina;
  · con un git antiguo, cada fallo de la copia temporal tiene su mensaje
    y «Comprobar» no llega a crearla;
  · cada choque se cuenta una vez, y lo que choca no entra además en la
    lista de lo que se escribe;
  · cuando gana GitHub se dice, una vez por archivo, y cuando no hacía
    falta que ganara nadie no se dice;
  · el `.gitattributes` nuevo se escribe antes que los archivos a los que
    afecta;
  · no se quedan archivos abiertos.
"""

import os
import unittest
from pathlib import Path
from typing import List, Tuple
from unittest import mock

from tests.gitenv import (GIT_FATAL, HAVE_GIT, clone, failing_git, git,
                          git_failing_at, links_in_git)
from tests.test_backups import (backup_branches, commit, rev, show, snapshot,
                                write)
from tests.test_pull_merge import POSIX, TEN_LINES, PullCase

from gitpush_studio.core import history, integrate, safekeeping, sync
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.gitobj import blob_id

CHOQUE = "GitHub y tú cambiasteis esto de formas incompatibles"
# El árbol vacío de git (en repositorios SHA-1, como los de las pruebas).
EMPTY_TREE_SHA1 = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def old_git() -> "mock._patch":
    """Como un git sin `merge-tree --write-tree` (anterior a 2.40)."""
    return mock.patch.object(integrate, "merge_tree", return_value=None)


def open_files() -> int:
    """Cuántos archivos tiene abiertos este proceso (solo en Linux)."""
    return len(os.listdir("/proc/self/fd"))


# ------------------------------------------------------------------ #
#  Nada que traer                                                     #
# ------------------------------------------------------------------ #
class NothingToBring(PullCase):

    def test_commits_of_yours_and_nothing_new_on_github_touch_nothing(self):
        # Vas por delante de GitHub. Lo que se «traería» es un commit
        # anterior al tuyo: aplicarlo movería tu rama hacia atrás.
        write(self.pc2, "local.txt", "mío, con commit\n")
        cabeza = commit(self.pc2, "mío")
        write(self.pc2, "borrador.txt", "sin commit\n")
        antes = snapshot(self.pc2)
        plan = self.plan()
        self.assertTrue(plan.nothing_incoming)
        self.assertEqual((plan.tree, plan.changes), ("", []))
        r = self.pull()
        self.assertEqual((r.status, r.message),
                         ("ok", "Tu carpeta ya estaba al día."))
        self.assertEqual(rev(self.pc2), cabeza)
        self.assertEqual(snapshot(self.pc2), antes)
        self.assertEqual(backup_branches(self.pc2), [])
        self.assertEqual(self.status(), "?? borrador.txt\n")

    def test_when_there_is_nothing_incoming(self):
        Plan = integrate.Plan
        # Estás donde GitHub, o GitHub no trae árbol nuevo: nada.
        self.assertTrue(Plan(head="a", remote="a", tree="t").nothing_incoming)
        self.assertTrue(Plan(head="a", remote="b", tree="").nothing_incoming)
        # Historias que se juntan sin cambiar archivos: sí hay algo que
        # hacer (el commit que las une).
        self.assertFalse(Plan(head="a", remote="b",
                              tree="t").nothing_incoming)
        # Y si no se sabe (git antiguo), tampoco se da por «nada».
        self.assertFalse(Plan(head="a", remote="a", tree="t",
                              unknown=True).nothing_incoming)

    def test_the_empty_tree_is_not_guessed_if_git_fails(self):
        with failing_git(["hash-object", "-t", "tree"], code=GIT_FATAL):
            with self.assertRaises(StepError):
                integrate.empty_tree(self.git, self.pc2)
        self.assertEqual(integrate.empty_tree(self.git, self.pc2),
                         EMPTY_TREE_SHA1)


# ------------------------------------------------------------------ #
#  Leer lo que hay en el disco                                        #
# ------------------------------------------------------------------ #
class ReadingWhatIsOnDisk(PullCase):

    @unittest.skipUnless(POSIX, "comillas en un nombre: solo en POSIX")
    def test_a_quoted_name_is_not_taken_for_the_unquoted_file(self):
        # A git, por la entrada estándar, «"a.txt"» le parece «a.txt»
        # entre comillas: leería el otro archivo. Con los identificadores
        # cruzados se decide mal qué has tocado, y la copia de seguridad
        # guardaría el contenido de uno con el nombre del otro.
        comillas = '"a.txt"'
        write(self.pc2, comillas, "soy el de las comillas\n")
        esperado = {comillas: blob_id(b"soy el de las comillas\n"),
                    "a.txt": blob_id(TEN_LINES.encode("utf-8"))}
        self.assertEqual(
            integrate.normalized_ids(self.git, self.pc2, [comillas, "a.txt"]),
            esperado)
        self.assertEqual(
            safekeeping._hash_files(self.git, self.pc2, [comillas, "a.txt"]),
            esperado)
        rama = self.git.backup(self.pc2)
        self.assertEqual(show(self.pc2, rama, comillas),
                         b"soy el de las comillas\n")
        self.assertEqual(show(self.pc2, rama, "a.txt"),
                         TEN_LINES.encode("utf-8"))

    def test_what_cannot_be_read_is_named(self):
        with failing_git(["hash-object"], code=GIT_FATAL):
            with self.assertRaises(StepError) as error:
                integrate.normalized_ids(self.git, self.pc2, ["a.txt"])
        self.assertEqual(str(error.exception),
                         "No pude leer «a.txt» (¿está abierto en otro "
                         "programa o sin permisos?). No he tocado nada.")
        with failing_git(["hash-object"], code=GIT_FATAL):
            with self.assertRaises(StepError) as error:
                self.git.backup(self.pc2)
        self.assertEqual(str(error.exception),
                         "No pude leer «a.txt» para guardarlo en la copia "
                         "de seguridad (¿está abierto en otro programa o "
                         "sin permisos?). No he tocado nada.")
        self.assertEqual(backup_branches(self.pc2), [])

    def test_a_git_that_fails_is_not_believed_whatever_it_prints(self):
        # Sale con error, pero escribe algo con pinta de identificador.
        inventado = "f" * 40 + "\n"
        with failing_git(["hash-object"], code=1, stdout=inventado):
            with self.assertRaises(StepError) as error:
                integrate.normalized_ids(self.git, self.pc2, ["a.txt"])
            self.assertIn("No pude leer «a.txt»", str(error.exception))
            with self.assertRaises(StepError) as error:
                self.git.backup(self.pc2)
            self.assertIn("No pude leer «a.txt» para guardarlo",
                          str(error.exception))
        self.assertEqual(backup_branches(self.pc2), [])

    def test_a_git_that_says_nothing_is_not_an_answer_either(self):
        # Sale bien y no escribe ningún identificador.
        with failing_git(["hash-object"], code=0, stdout=""):
            with self.assertRaises(StepError):
                integrate.normalized_ids(self.git, self.pc2, ["a.txt"])
            with self.assertRaises(StepError):
                self.git.backup(self.pc2)


# ------------------------------------------------------------------ #
#  Combinar, o no                                                     #
# ------------------------------------------------------------------ #
class WhatGetsCombined(PullCase):

    def both_change(self, rel: str, github: str, mine: str) -> None:
        write(self.pc1, rel, github)
        self.publish_pc1()
        write(self.pc2, rel, mine)

    def lists(self, plan: integrate.Plan) -> Tuple[List[str], List[str],
                                                   List[str]]:
        """(lo que se escribe, donde gana GitHub, lo combinado)."""
        return (sorted(plan.write), sorted(plan.overwritten),
                sorted(plan.combined))

    def test_changes_in_different_lines_are_combined_and_nobody_wins(self):
        self.both_change("a.txt",
                         TEN_LINES.replace("línea 2\n", "GITHUB\n"),
                         TEN_LINES.replace("línea 9\n", "MÍA\n"))
        self.assertEqual(self.lists(self.plan()), ([], [], ["a.txt"]))

    def test_a_file_marked_as_not_to_be_combined_is_not(self):
        # «-merge» (o «merge=binary») en .gitattributes: aunque sea
        # texto, no se mezcla línea a línea. Gana GitHub; lo tuyo, copia.
        pc3 = self.other_team()
        write(pc3, ".gitattributes", "a.txt -merge\nbin.dat merge=binary\n")
        git(pc3, "add", "-A")
        self.push_from(pc3, "atributos")
        self.assertEqual(self.pull().status, "ok")
        self.both_change("a.txt",
                         TEN_LINES.replace("línea 2\n", "GITHUB\n"),
                         TEN_LINES.replace("línea 9\n", "MÍA\n"))
        self.assertEqual(integrate._merge_attrs(self.git, self.pc2,
                                                ["a.txt", "b.txt"]),
                         {"a.txt": "unset", "b.txt": "unspecified"})
        plan = self.plan()
        self.assertEqual(self.lists(plan), (["a.txt"], ["a.txt"], []))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("En 1 ganó la versión de GitHub.", r.message)
        self.assertEqual((self.pc2 / "a.txt").read_text(encoding="utf-8"),
                         TEN_LINES.replace("línea 2\n", "GITHUB\n"))
        self.assertEqual(show(self.pc2, r.backup_branch, "a.txt"),
                         TEN_LINES.replace("línea 9\n", "MÍA\n")
                         .encode("utf-8"))

    def test_binary_on_both_sides_is_one_win_for_github(self):
        self.both_change("bin.dat", b"\x00\x01de GitHub\x00",
                         b"\x00\x01mio\x00")
        self.assertEqual(self.lists(self.plan()),
                         (["bin.dat"], ["bin.dat"], []))

    def test_a_file_git_cannot_combine_is_one_win_for_github(self):
        self.both_change("a.txt",
                         TEN_LINES.replace("línea 2\n", "GITHUB\n"),
                         TEN_LINES.replace("línea 9\n", "MÍA\n"))
        with failing_git(["merge-file"], code=255):
            plan = self.plan()
        self.assertEqual(self.lists(plan), (["a.txt"], ["a.txt"], []))

    def test_the_same_line_changed_on_both_sides_is_a_win_for_github(self):
        # Donde chocan gana GitHub. Si de lo tuyo no queda nada, no se
        # dice que «se juntaron tus cambios»: se dice que ganó GitHub.
        self.both_change("a.txt",
                         TEN_LINES.replace("línea 5\n", "GITHUB\n"),
                         TEN_LINES.replace("línea 5\n", "MÍA\n"))
        plan = self.plan()
        self.assertEqual(self.lists(plan), (["a.txt"], ["a.txt"], []))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("En 1 ganó la versión de GitHub.", r.message)
        self.assertNotIn("se juntaron", r.message)

    def test_a_change_only_in_the_index_is_a_plain_update(self):
        # Preparaste un cambio (git add) y dejaste el archivo como
        # estaba: en el disco no hay nada tuyo. Llega lo de GitHub sin
        # más: ni se combina ni «gana» nadie.
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        write(self.pc2, "b.txt", "preparado y arrepentido\n")
        git(self.pc2, "add", "b.txt")
        write(self.pc2, "b.txt", "B\n")
        plan = self.plan()
        self.assertEqual(plan.write, ["b.txt"])
        self.assertEqual((plan.overwritten, plan.combined), ([], {}))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertNotIn("ganó", r.message)
        self.assertNotIn("se juntaron", r.message)


# ------------------------------------------------------------------ #
#  Choques                                                            #
# ------------------------------------------------------------------ #
class Clashes(PullCase):

    def test_a_folder_of_yours_where_github_changed_a_file_counts_once(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        (self.pc2 / "b.txt").unlink()
        write(self.pc2, "b.txt/mio.txt", "mi carpeta\n")
        plan = self.plan()
        self.assertEqual(plan.conflicts,
                         [("b.txt", "en tu carpeta es una carpeta y en "
                                    "GitHub es un archivo")])
        self.assertEqual((plan.write, plan.remove), ([], []))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "tuberías con nombre")
    def test_something_that_is_not_a_file_counts_once_and_is_not_written(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        (self.pc2 / "b.txt").unlink()
        os.mkfifo(self.pc2 / "b.txt")
        plan = self.plan()
        self.assertEqual(plan.conflicts,
                         [("b.txt", "en tu carpeta no es un archivo normal")])
        self.assertEqual((plan.write, plan.remove), ([], []))

    def test_a_prepared_file_that_became_a_folder_on_github(self):
        # «b.txt» pasa a ser una carpeta en GitHub. Tú lo tenías
        # preparado para borrar (git rm --cached) pero en el disco sigue
        # idéntico: se quita y llega la carpeta, sin choque.
        (self.pc1 / "b.txt").unlink()
        write(self.pc1, "b.txt/dentro.txt", "ahora soy una carpeta\n")
        self.publish_pc1()
        git(self.pc2, "rm", "-q", "--cached", "b.txt")
        antes = snapshot(self.pc2)
        plan = self.plan()
        self.assertEqual(plan.conflicts, [])
        self.assertEqual(plan.remove, ["b.txt"])
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assert_folder(antes, removed=["b.txt"], added={
            "b.txt/dentro.txt": b"ahora soy una carpeta\n"})

    @unittest.skipUnless(links_in_git(), "enlaces simbólicos")
    def test_a_link_in_the_way_of_a_new_folder_counts_once(self):
        # GitHub trae «nueva/sub/c.txt». Aquí «nueva» es un enlace a una
        # carpeta tuya en la que «sub» es un archivo: el choque es el
        # enlace, y no se sigue mirando a través de él.
        write(self.pc1, "nueva/sub/c.txt", "de GitHub\n")
        self.publish_pc1()
        fuera = self.tmp / "otra-carpeta"
        write(fuera, "sub", "un archivo mío, fuera del proyecto\n")
        os.symlink(str(fuera), self.pc2 / "nueva")
        plan = self.plan()
        self.assertEqual(plan.conflicts,
                         [("nueva/sub/c.txt", "«nueva» es un enlace en tu "
                                              "carpeta y en GitHub una "
                                              "carpeta")])

    def test_histories_that_clash_leave_the_plan_with_only_the_clash(self):
        write(self.pc2, "b.txt", "B cambiado y con commit\n")
        commit(self.pc2, "mi cambio")
        (self.pc1 / "b.txt").unlink()
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        self.publish_pc1()
        plan = self.plan()
        self.assertEqual(plan.conflicts, [("b.txt", CHOQUE)])
        self.assertEqual((plan.changes, plan.write, plan.remove),
                         ([], [], []))
        # Y «Comprobar» enseña el choque, no lo que llegaría si no lo
        # hubiera.
        rep = sync.inspect(self.pc2, self.bare)
        self.assertEqual(rep.conflicts, [("b.txt", CHOQUE)])
        self.assertEqual((rep.added, rep.modified, rep.deleted), ([], [], []))


# ------------------------------------------------------------------ #
#  Con un git antiguo                                                 #
# ------------------------------------------------------------------ #
class WithAnOldGit(PullCase):
    """Sin `merge-tree --write-tree`, dos historias se combinan en una
    copia de trabajo temporal, fuera de tu carpeta."""

    def setUp(self) -> None:
        super().setUp()
        write(self.pc2, "local.txt", "commit local\n")
        commit(self.pc2, "local")
        write(self.pc1, "nuevo.txt", "de GitHub\n")
        self.publish_pc1()

    def clash(self) -> None:
        write(self.pc2, "b.txt", "B cambiado y con commit\n")
        commit(self.pc2, "mi cambio")
        (self.pc1 / "b.txt").unlink()
        self.publish_pc1()

    def test_checking_does_not_make_the_temporary_copy(self):
        ordenes: List[Tuple[List[str], bool]] = []
        with old_git(), git_failing_at(-1, ordenes):
            plan = self.plan()
        self.assertTrue(plan.unknown)
        self.assertEqual((plan.tree, plan.merge_commit, plan.changes),
                         ("", "", []))
        self.assertEqual([args for args, _check in ordenes
                          if "worktree" in args], [])

    def test_a_copy_that_cannot_be_made_says_so(self):
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)

        def crear_la_copia(args: List[str], opciones: dict) -> bool:
            return "worktree" in args and "add" in args
        with old_git(), failing_git(crear_la_copia, code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertEqual(r.message,
                         "No pude preparar la combinación (git worktree).")

    def test_not_knowing_which_files_clash_still_says_there_is_a_clash(self):
        self.clash()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        with old_git(), failing_git(["diff", "--name-only"],
                                    code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("No pude combinar automáticamente 1 archivo(s) — "
                      "«(desconocido)»", r.message)

    def test_a_merge_that_cannot_be_called_off_does_not_hide_the_clash(self):
        # La copia temporal se borra entera justo después: que «git merge
        # --abort» falle dentro de ella no cambia nada.
        self.clash()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        with old_git(), failing_git(["merge", "--abort"], code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertIn("No pude combinar automáticamente 1 archivo(s) — "
                      "«b.txt»", r.message)
        self.assertEqual(
            git(self.pc2, "worktree", "list").strip().count("\n"), 0)


# ------------------------------------------------------------------ #
#  Escribir                                                           #
# ------------------------------------------------------------------ #
class WritingWhatArrives(PullCase):

    def test_new_attributes_are_written_before_the_files_they_rule(self):
        # GitHub cambia el .gitattributes (los .txt, con finales de línea
        # de Windows) y, a la vez, un .txt. Si el .txt se escribiera
        # primero, saldría con las reglas VIEJAS, que aún están en el
        # disco.
        pc3 = self.other_team()
        write(pc3, ".gitattributes", "# sin reglas todavía\n")
        write(pc3, "dir/.gitattributes", "# tampoco aquí\n")
        git(pc3, "add", "-A")
        self.push_from(pc3, "atributos vacíos")
        self.assertEqual(self.pull().status, "ok")
        write(pc3, ".gitattributes", "*.txt text eol=crlf\n")
        write(pc3, "dir/.gitattributes", "c.txt text eol=lf\n")
        write(pc3, "b.txt", "B\nde GitHub\n")
        write(pc3, "dir/c.txt", "C\nde GitHub\n")
        git(pc3, "add", "-A")
        self.push_from(pc3, "reglas y archivos a la vez")
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        como_git = Path(clone(self.bare, self.tmp / "recien-clonado"))
        self.assertEqual((como_git / "b.txt").read_bytes(),
                         b"B\r\nde GitHub\r\n")
        for rel in ("b.txt", "dir/c.txt"):
            self.assertEqual((self.pc2 / rel).read_bytes(),
                             (como_git / rel).read_bytes(), rel)
        self.assertEqual(self.status(), "")

    def test_the_order_puts_attributes_first_at_every_depth(self):
        self.assertEqual(
            integrate._attributes_first(["b.txt", "dir/c.txt",
                                         "dir/.gitattributes", "a.txt",
                                         ".gitattributes"]),
            [".gitattributes", "dir/.gitattributes", "a.txt", "b.txt",
             "dir/c.txt"])

    def test_a_folder_that_appeared_in_the_meantime_is_not_a_problem(self):
        # Llega un submódulo: hay que crear su carpeta. Si entre preparar
        # el plan y aplicarlo ya la has creado tú, vale la tuya.
        pc3 = self.other_team()
        puntero = rev(pc3)
        write(pc3, ".gitmodules", '[submodule "lib"]\n\tpath = lib\n'
                                  "\turl = https://example.com/lib.git\n")
        git(pc3, "add", ".gitmodules")
        git(pc3, "update-index", "--add", "--cacheinfo",
            f"160000,{puntero},lib")
        self.push_from(pc3, "submódulo")
        plan = self.plan()
        self.assertEqual(plan.make_dirs, ["lib"])
        (self.pc2 / "lib").mkdir()
        integrate.execute(self.git, self.pc2, plan)
        self.assertTrue((self.pc2 / "lib").is_dir())
        self.assertEqual(rev(self.pc2), self.remote_head())

    def test_if_the_new_versions_cannot_be_noted_down_nothing_is_done(self):
        """GitHub solo CAMBIÓ un archivo (no trae ninguno nuevo). Si git
        no consigue apuntar la versión nueva en su índice, lo que
        escribiría después en la carpeta sería la VIEJA, con la rama ya en
        la versión nueva: los cambios de GitHub quedarían «deshechos» por
        ti sin haber tocado nada, listos para publicarse así. Se para ahí."""
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)

        def el_del_indice_de_verdad(args: List[str], opciones: dict) -> bool:
            return args[:1] == ["update-index"] and \
                not opciones.get("env_extra")
        with failing_git(el_del_indice_de_verdad, code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertTrue(r.message.startswith(
            "Falló: git update-index -z --index-info"), r.message)
        # Sin el fallo, llega.
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual((self.pc2 / "b.txt").read_bytes(), b"B de GitHub\n")

    def test_the_error_names_the_step_that_failed(self):
        # Lo combinado se escribe con un índice aparte. Si falla prepararlo
        # se dice ESO, no el fallo del paso siguiente.
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 2\n", "GITHUB\n"))
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 9\n", "MÍA\n"))

        con_indice_aparte: List[List[str]] = []

        def el_de_lo_combinado(args: List[str], opciones: dict) -> bool:
            # Con un índice aparte se preparan dos cosas: primero la copia
            # de seguridad y después lo combinado. Falla la segunda.
            if args[:1] != ["update-index"] or not opciones.get("env_extra"):
                return False
            con_indice_aparte.append(args)
            return len(con_indice_aparte) == 2
        with failing_git(el_de_lo_combinado, code=GIT_FATAL):
            r = self.pull()
        self.assertEqual(len(con_indice_aparte), 2)
        self.assertEqual(r.status, "error")
        self.assertTrue(r.message.startswith(
            "Falló: git update-index -z --index-info"), r.message)
        self.assertIn(f"en la rama «{r.backup_branch}»", r.message)


# ------------------------------------------------------------------ #
#  Archivos abiertos                                                  #
# ------------------------------------------------------------------ #
@unittest.skipUnless(os.path.isdir("/proc/self/fd"),
                     "contar archivos abiertos: solo en Linux")
class NothingIsLeftOpen(PullCase):
    """Un archivo temporal que se queda abierto no se nota en Linux,
    pero en Windows no se puede borrar ni reemplazar mientras lo esté:
    la operación siguiente fallaría."""

    def test_backing_up_bringing_and_recovering_close_what_they_open(self):
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 2\n", "GITHUB\n"))
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 9\n", "MÍA\n"))
        write(self.pc2, "borrador.txt", "sin commit\n")
        # Un respaldo «de antes» (sin la marca de copia exacta): se
        # recupera con los filtros de git, por otro camino.
        git(self.pc2, "branch", "respaldo-antiguo", "HEAD")
        abiertos = open_files()
        rama = self.git.backup(self.pc2)
        self.assertEqual(open_files(), abiertos, "al hacer la copia")
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("En 1 se juntaron tus cambios", r.message)
        self.assertEqual(open_files(), abiertos, "al traer cambios")
        for respaldo in (rama, "respaldo-antiguo"):
            recuperado = history.restore(self.pc2, respaldo)
            self.assertEqual(recuperado.status, "ok", recuperado.message)
            self.assertEqual(open_files(), abiertos,
                             f"al recuperar «{respaldo}»")


# ------------------------------------------------------------------ #
#  Lo que se dice                                                     #
# ------------------------------------------------------------------ #
class WhatIsReported(PullCase):
    """El mensaje final dice exactamente lo que pasó, ni más ni menos:
    cuántos archivos, si se juntó algo, si ganó GitHub en algo y dónde
    está la copia (solo si se hizo)."""

    def test_a_plain_update_says_only_how_many_files(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        write(self.pc1, "nuevo.txt", "N\n")
        self.publish_pc1()
        r = self.pull()
        self.assertEqual((r.status, r.message, r.backup_branch, r.changed),
                         ("ok", "2 archivo(s) actualizados desde GitHub.",
                          "", 2))
        self.assertEqual(backup_branches(self.pc2), [])

    def test_combining_and_losing_are_each_told_with_their_count(self):
        write(self.pc1, "a.txt", TEN_LINES.replace("línea 2\n", "GITHUB\n"))
        write(self.pc1, "bin.dat", b"\x00\x01de GitHub\x00")
        self.publish_pc1()
        write(self.pc2, "a.txt", TEN_LINES.replace("línea 9\n", "MÍA\n"))
        write(self.pc2, "bin.dat", b"\x00\x01mio\x00")
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(
            r.message,
            "2 archivo(s) actualizados desde GitHub. En 1 se juntaron tus "
            "cambios con los de GitHub (lo tuyo sigue sin publicar). En 1 "
            "ganó la versión de GitHub. Tu versión anterior está en la rama "
            f"«{r.backup_branch}».")
        self.assertEqual(backup_branches(self.pc2), [r.backup_branch])

    def test_more_than_three_clashes_are_counted_not_listed(self):
        choques = [(f"archivo{n}.txt", "motivo") for n in range(1, 6)]
        self.assertEqual(
            sync._conflict_message(choques[:2]),
            "No pude combinar automáticamente 2 archivo(s) — «archivo1.txt»: "
            "motivo; «archivo2.txt»: motivo. No he tocado nada. Prueba el "
            "modo «Espejo de GitHub»: deja la carpeta igual que GitHub y "
            "guarda tu versión en una rama de respaldo.")
        self.assertNotIn("más)", sync._conflict_message(choques[:3]))
        self.assertIn("«archivo3.txt»: motivo (y 2 más). No he tocado nada.",
                      sync._conflict_message(choques))

    def test_an_empty_report_claims_nothing(self):
        informe = sync.SyncReport()
        self.assertEqual(
            (informe.remote_exists, informe.unborn, informe.up_to_date,
             informe.identical, informe.merge_unknown, informe.local_ahead),
            (True, False, False, False, False, False))
        self.assertEqual((informe.incoming, informe.mirror_incoming,
                          informe.needs_backup), (0, 0, False))
        self.assertEqual(informe.blocked("mirror"), "")

    def test_checking_tells_whether_you_have_any_version_yet(self):
        write(self.pc1, "nuevo.txt", "N\n")
        self.publish_pc1()
        con_versiones = sync.inspect(self.pc2, self.bare)
        self.assertFalse(con_versiones.unborn)
        self.assertEqual(con_versiones.mirror_added, ["nuevo.txt"])
        # Una carpeta recién iniciada, sin ningún commit todavía: todo lo
        # de GitHub es nuevo.
        nueva = self.tmp / "sin-commits"
        git(self.tmp, "init", "-q", str(nueva))
        git(nueva, "symbolic-ref", "HEAD", "refs/heads/main")
        sin_versiones = sync.inspect(nueva, self.bare)
        self.assertTrue(sin_versiones.unborn)
        self.assertEqual(sin_versiones.mirror_added,
                         ["a.txt", "b.txt", "bin.dat", "dir/c.txt",
                          "nuevo.txt"])
        self.assertEqual(sin_versiones.added, sin_versiones.mirror_added)


class TheMirror(PullCase):

    def mirror(self) -> sync.SyncResult:
        return self.pull(mode="mirror")

    def test_already_the_same_does_nothing(self):
        r = self.mirror()
        self.assertEqual((r.status, r.message, r.backup_branch),
                         ("ok", "Tu carpeta ya estaba igual que GitHub.", ""))
        self.assertEqual(backup_branches(self.pc2), [])

    def test_a_clean_folder_that_is_only_behind_needs_no_copy(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        self.publish_pc1()
        r = self.mirror()
        self.assertEqual((r.status, r.message, r.backup_branch, r.changed),
                         ("ok", "1 archivo(s) actualizados desde GitHub.",
                          "", 1))
        self.assertEqual(backup_branches(self.pc2), [])

    def test_only_changes_of_yours_are_saved_and_discarded(self):
        # GitHub está donde tú; lo único distinto es lo tuyo sin publicar.
        write(self.pc2, "b.txt", "B con un cambio mío\n")
        r = self.mirror()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(r.message,
                         "Carpeta igual que GitHub. Tu versión anterior "
                         f"está en la rama «{r.backup_branch}».")
        self.assertEqual((self.pc2 / "b.txt").read_bytes(), b"B\n")
        self.assertEqual(show(self.pc2, r.backup_branch, "b.txt"),
                         b"B con un cambio m\xc3\xado\n")

    def test_it_counts_what_changes_from_your_last_version(self):
        write(self.pc1, "b.txt", "B de GitHub\n")
        write(self.pc1, "nuevo.txt", "N\n")
        self.publish_pc1()
        write(self.pc2, "mio.txt", "sin rastrear\n")
        r = self.mirror()
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(r.message,
                         "2 archivo(s) actualizados desde GitHub. Tu versión "
                         f"anterior está en la rama «{r.backup_branch}».")
        self.assertEqual(r.changed, 2)

    def test_a_file_of_yours_in_the_way_of_a_folder_is_watched(self):
        # GitHub trae «nueva/c.txt»; aquí «nueva» es un archivo tuyo
        # ignorado. Se guarda en la copia; si cambia DESPUÉS de hacerla,
        # no se toca nada.
        write(self.pc1, "nueva/c.txt", "de GitHub\n")
        self.publish_pc1()
        excluidos = self.pc2 / ".git" / "info" / "exclude"
        excluidos.write_text("nueva\n", encoding="utf-8")
        write(self.pc2, "nueva", "mío, ignorado\n")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        real = sync.make_backup

        def copia_y_cambio(*args: object, **kwargs: object) -> str:
            rama = real(*args, **kwargs)
            write(self.pc2, "nueva", "mío, cambiado en el último momento\n")
            return rama
        with mock.patch.object(sync, "make_backup", copia_y_cambio):
            r = self.mirror()
        self.assertEqual(r.status, "error", r.message)
        self.assertIn("Algo cambió en la carpeta", r.message)
        self.assertIn("«nueva»", r.message)
        self.assertEqual(rev(self.pc2), cabeza)
        despues = snapshot(self.pc2)
        self.assertEqual(set(despues), set(antes))
        self.assertEqual((self.pc2 / "nueva").read_bytes(),
                         "mío, cambiado en el último momento\n"
                         .encode("utf-8"))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class LinksAlreadyThere(PullCase):

    @unittest.skipUnless(links_in_git(), "enlaces simbólicos")
    def test_a_new_link_you_already_have_identical_is_left_alone(self):
        pc3 = self.other_team()
        os.symlink("a.txt", pc3 / "enlace")
        git(pc3, "add", "enlace")
        self.push_from(pc3, "un enlace")
        os.symlink("a.txt", self.pc2 / "enlace")
        antes = snapshot(self.pc2)
        plan = self.plan()
        self.assertEqual((plan.write, plan.overwritten, plan.conflicts),
                         ([], [], []))
        r = self.pull()
        self.assertEqual(r.status, "ok", r.message)
        self.assertNotIn("ganó", r.message)
        self.assertEqual(snapshot(self.pc2), antes)
        self.assertEqual(self.status(), "")

    @unittest.skipUnless(links_in_git(), "enlaces simbólicos")
    def test_a_link_git_cannot_measure_stops_before_touching_anything(self):
        pc3 = self.other_team()
        os.symlink("a.txt", pc3 / "enlace")
        git(pc3, "add", "enlace")
        self.push_from(pc3, "un enlace")
        os.symlink("b.txt", self.pc2 / "enlace")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        with failing_git(["hash-object", "-w", "--stdin"], code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)

    @unittest.skipUnless(links_in_git(), "enlaces simbólicos")
    def test_it_stops_right_at_the_link_it_could_not_measure(self):
        """Si solo falla ESA medida, lo de después (la copia de seguridad,
        que mide el enlace otra vez) saldría bien: lo que para la
        operación tiene que ser la propia medida, no un fallo posterior
        que por suerte también llega."""
        pc3 = self.other_team()
        os.symlink("a.txt", pc3 / "enlace")
        git(pc3, "add", "enlace")
        self.push_from(pc3, "un enlace")
        os.symlink("b.txt", self.pc2 / "enlace")
        antes, cabeza = snapshot(self.pc2), rev(self.pc2)
        medidas: List[List[str]] = []

        def solo_la_primera_medida(args: List[str], opciones: dict) -> bool:
            if args != ["hash-object", "-w", "--stdin"]:
                return False
            medidas.append(args)
            return len(medidas) == 1
        with failing_git(solo_la_primera_medida, code=GIT_FATAL):
            r = self.pull()
        self.assert_untouched(r, antes, cabeza)
        self.assertEqual(len(medidas), 1)
        self.assertEqual(backup_branches(self.pc2), [])


if __name__ == "__main__":
    unittest.main()
