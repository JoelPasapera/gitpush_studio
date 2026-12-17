# -*- coding: utf-8 -*-
"""Las defensas de la conversión de formato, una a una (ver
`test_convertformat` para el recorrido completo).

Cada comprobación de `convertformat` existe para un caso que «no debería
pasar»: git que contesta otra cosa, un disco que no deja escribir, un
diario a medias, una importación que no cuadra. Aquí se provoca cada uno
y se mira que la respuesta sea la prevista: parar sin tocar nada, o
deshacer hasta dejarlo todo como estaba.
"""

import dataclasses
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gitenv import HAVE_GIT, commit_all, failing_git, git, init_repo
from tests.test_convertformat import (files_snapshot, gitdir_snapshot,
                                      rich_repo, unsigned)

from gitpush_studio.core import convertformat, interlock, objectformat
from gitpush_studio.core.convertformat import (BACKUP_PREFIX, JOURNAL,
                                               WORK_PREFIX, convert,
                                               finish_interrupted)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.objectformat import SHA1, SHA256


class Case(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git = Git()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def small_repo(self, name="proyecto", fmt=SHA1):
        proj = self.tmp / name
        init_repo(proj, object_format=fmt)
        unsigned(proj)
        (proj / "a.txt").write_text("a\n", encoding="utf-8")
        commit_all(proj, "uno")
        (proj / "a.txt").write_text("b\n", encoding="utf-8")
        commit_all(proj, "dos")
        return proj

    def assert_unchanged_after(self, proj, error_fragment, **patches):
        """Convierte con `patches` puestos: tiene que fallar con ese texto y
        dejar los archivos y .git exactamente como estaban."""
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with mock.patch.multiple(convertformat, **patches):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn(error_fragment, str(cm.exception))
        self.assertEqual(files_snapshot(proj), archivos)
        self.assertEqual(gitdir_snapshot(proj), gd)
        self.assertEqual(list((proj / ".git").glob(WORK_PREFIX + "*")), [])
        self.assertEqual(list((proj / ".git").glob(BACKUP_PREFIX + "*")), [])
        return str(cm.exception)


# ------------------------------------------------------------------ #
#  Antes de empezar                                                   #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PreconditionTests(Case):

    def test_branches_kept_in_another_format(self):
        proj = self.small_repo()
        real = convertformat._extensions
        self.assert_unchanged_after(
            proj, "reftable",
            _extensions=lambda g, f: dict(real(g, f), refstorage="reftable"))

    def test_with_git_lfs_installed_its_files_are_no_problem(self):
        proj = self.small_repo()
        with mock.patch.object(convertformat, "lfs_available",
                               lambda g: True), \
                mock.patch.object(convertformat, "lfs_tracked",
                                  lambda *a: True):
            convertformat._require_lfs_if_used(self.git, str(proj))

    def test_git_using_another_git_folder(self):
        """Con GIT_DIR apuntando a otro repositorio, git no usaría la
        carpeta .git de este proyecto: no se convierte ninguno."""
        proj = self.small_repo()
        otro = self.small_repo("otro")
        archivos, gd = files_snapshot(otro), gitdir_snapshot(otro)
        with mock.patch.dict(os.environ, {"GIT_DIR": str(otro / ".git")}):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("GIT_DIR", str(cm.exception))
        self.assertEqual(files_snapshot(otro), archivos)
        self.assertEqual(gitdir_snapshot(otro), gd)

    def test_git_cannot_say_which_git_folder_it_uses(self):
        proj = self.small_repo()
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with mock.patch.dict(os.environ,
                             {"GIT_DIR": str(self.tmp / "no-existe")}):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("GIT_DIR", str(cm.exception))
        self.assertIn("No he tocado nada", str(cm.exception))
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))

    def test_nothing_to_do_says_nothing_was_done(self):
        proj = self.small_repo()
        hecho = convert(self.git, str(proj), SHA1)
        self.assertEqual((hecho.converted, hecho.refs, hecho.commits,
                          hecho.backup, hecho.staged_reset),
                         (False, 0, 0, "", False))

    def test_what_is_read_at_the_start_cannot_change_on_the_way(self):
        """La foto de HEAD y de las marcas se toma al empezar y se usa al
        final: que nada la cambie por error entre medias. Y el resultado
        que se entrega, igual."""
        proj = self.small_repo()
        cabeza = convertformat._head(self.git, str(proj))
        marcas = convertformat._index_flags(self.git, str(proj))
        hecho = convert(self.git, str(proj), SHA256)
        for objeto, campo in ((cabeza, "oid"), (marcas, "skip_worktree"),
                              (hecho, "backup")):
            with self.subTest(tipo=type(objeto).__name__):
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(objeto, campo, "otra cosa")

    def test_a_head_that_points_nowhere(self):
        proj = self.small_repo()
        real = Git.run

        def suelto(gself, args, *a, **kw):
            if args[:1] == ["symbolic-ref"]:
                return subprocess.CompletedProcess(args, 1, "", "")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", suelto), \
                mock.patch.object(Git, "sha", lambda *a, **kw: ""):
            with self.assertRaises(StepError) as cm:
                convertformat._head(self.git, str(proj))
        self.assertIn("HEAD", str(cm.exception))

    def test_lfs_installed_lets_lfs_projects_through(self):
        proj = self.small_repo()
        (proj / ".gitattributes").write_text("*.bin filter=lfs -text\n",
                                             encoding="utf-8")
        commit_all(proj, "lfs")
        with mock.patch.object(convertformat, "lfs_available",
                               lambda g: True):
            convertformat._require_lfs_if_used(self.git, str(proj))

    def test_a_free_name_for_the_work_folder(self):
        (self.tmp / "x-1").mkdir()
        (self.tmp / "x-1-2").mkdir()
        self.assertEqual(convertformat._free_dir(self.tmp, "x-", "1").name,
                         "x-1-3")
        self.assertEqual(convertformat._free_dir(self.tmp, "y-", "1").name,
                         "y-1")


# ------------------------------------------------------------------ #
#  Exportar e importar                                                #
# ------------------------------------------------------------------ #
class FakeProcess:
    """Un proceso que sale con `code` sin escribir nada."""

    def __init__(self, args, code=1, **kw):
        self.args = args
        self.code = code
        self.stdout = io.BytesIO()
        self.killed = False

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        self.killed = True


class HangingExport(FakeProcess):
    """Un fast-export que no termina solo: solo sale cuando se le mata."""

    def wait(self, timeout=None):
        if timeout is not None and not self.killed:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return -9 if self.killed else 0


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ExportImportTests(Case):

    def test_newer_git_also_strips_commit_signatures(self):
        g = Git(exe="git-con-firmas")
        with mock.patch.dict(convertformat._SIGNED_COMMITS, {g.exe: True}):
            orden = convertformat._export_command(g)
        self.assertIn("--signed-commits=strip", orden)
        self.assertIn("--signed-tags=strip", orden)
        self.assertEqual(orden[-1], "--glob=*")

    def test_the_reason_of_a_failure(self):
        self.assertEqual(convertformat._reason(
            b"aviso\nfatal: Invalid dataref\nfast-import: dumping crash"),
            "fatal: Invalid dataref")
        self.assertEqual(convertformat._reason(b"uno\ndos\n"), "dos")
        self.assertEqual(convertformat._reason(b""), "")

    def test_git_missing(self):
        g = Git(exe=str(self.tmp / "no-existe" / "git"))
        nuevo = self.tmp / "nuevo"
        with mock.patch.dict(convertformat._SIGNED_COMMITS, {g.exe: False}):
            with self.assertRaises(StepError) as cm:
                convertformat._export_import(g, str(self.tmp), nuevo,
                                             lambda *a: None)
        self.assertIn("No encuentro git", str(cm.exception))

    def test_an_exporter_that_never_ends_is_stopped(self):
        """fast-import ya terminó y fast-export no acaba: se le para (la
        publicación nunca se queda colgada) y cuenta como fallo."""
        procesos = []

        def arranca(args, **kw):
            proceso = HangingExport(args) if "fast-export" in args \
                else FakeProcess(args, code=0)
            procesos.append(proceso)
            return proceso
        with mock.patch.object(convertformat.subprocess, "Popen", arranca), \
                mock.patch.dict(convertformat._SIGNED_COMMITS,
                                {self.git.exe: False}):
            with self.assertRaises(StepError) as cm:
                convertformat._export_import(self.git, str(self.tmp),
                                             self.tmp / "nuevo",
                                             lambda *a: None)
        self.assertTrue(procesos[0].killed)
        self.assertIn("No he tocado nada", str(cm.exception))

    def test_a_silent_failure_still_says_something(self):
        with mock.patch.object(convertformat.subprocess, "Popen",
                               FakeProcess), \
                mock.patch.dict(convertformat._SIGNED_COMMITS,
                                {self.git.exe: False}):
            with self.assertRaises(StepError) as cm:
                convertformat._export_import(self.git, str(self.tmp),
                                             self.tmp / "nuevo",
                                             lambda *a: None)
        self.assertIn("sin mensaje de git", str(cm.exception))
        self.assertIn("No he tocado nada", str(cm.exception))

    def test_an_error_preparing_is_explained(self):
        proj = self.small_repo()

        def falla(*a, **kw):
            raise OSError("disco lleno")
        self.assert_unchanged_after(proj, "No pude preparar la conversión",
                                    _export_import=falla)

    def test_a_work_folder_that_cannot_be_created(self):
        proj = self.small_repo()
        real = Path.mkdir

        def sin_permiso(ruta, *a, **kw):
            if ruta.name.startswith(WORK_PREFIX):
                raise PermissionError("solo lectura")
            return real(ruta, *a, **kw)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with mock.patch.object(Path, "mkdir", sin_permiso):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("carpeta de trabajo", str(cm.exception))
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))


# ------------------------------------------------------------------ #
#  La comprobación de antes de cambiar nada                           #
# ------------------------------------------------------------------ #
def rewrite_commit(new_repo, rev, tree=None, parents=None, more_message=b""):
    """Un commit IGUAL que `rev` (autor, committer, fechas y mensaje, byte a
    byte) con otro árbol, otros padres o algo más al final del mensaje."""
    def g(*args, entrada=None):
        return subprocess.run(["git", f"--git-dir={new_repo}", *args],
                              input=entrada, capture_output=True,
                              check=True).stdout
    crudo = g("cat-file", "commit", rev)
    cabeza, _, mensaje = crudo.partition(b"\n\n")
    lineas = cabeza.split(b"\n")
    arbol = tree.encode() if tree else lineas[0][len(b"tree "):]
    padres = [p.encode() for p in parents] if parents is not None else [
        linea[len(b"parent "):] for linea in lineas
        if linea.startswith(b"parent ")]
    resto = [linea for linea in lineas
             if not linea.startswith((b"tree ", b"parent "))]
    objeto = b"\n".join([b"tree " + arbol] + [b"parent " + p for p in padres]
                        + resto) + b"\n\n" + mensaje + more_message
    return g("hash-object", "-t", "commit", "-w", "--stdin",
             entrada=objeto).decode().strip()


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class VerifyTests(Case):
    """Se altera el repositorio nuevo justo después de importar: la
    comprobación de antes de cambiar nada tiene que verlo, y no se toca
    nada. Cada alteración está hecha para que solo la vea UNA de las
    comprobaciones (las demás cuadran), y así se prueba cada una."""

    def setUp(self):
        super().setUp()
        self.proj = self.small_repo()
        git(self.proj, "branch", "corta", "main~1")
        self.real_export = convertformat._export_import

    def altered(self, cambio):
        real = self.real_export

        def importa_y_cambia(git, folder, new_repo, log):
            real(git, folder, new_repo, log)

            def g(*args, entrada=None):
                return subprocess.run(
                    ["git", "-c", "user.name=x", "-c", "user.email=x@y",
                     "-c", "commit.gpgsign=false", f"--git-dir={new_repo}",
                     *args], input=entrada, capture_output=True, check=True
                ).stdout.decode().strip()
            cambio(g, new_repo)
        return importa_y_cambia

    def test_a_tag_that_changed_type(self):
        git(self.proj, "tag", "-a", "v1", "-m", "versión 1")

        def cambio(g, nuevo):
            g("tag", "-f", "v1", "refs/tags/v1^{commit}")
        self.assert_unchanged_after(self.proj, "refs/tags/v1",
                                    _export_import=self.altered(cambio))

    def test_two_tags_swapped(self):
        """Mismas referencias y mismos commits en total: solo lo que lleva
        cada una (el commit al que apunta) delata el cambio."""
        git(self.proj, "tag", "vieja", "main~1")
        git(self.proj, "tag", "nueva", "main")

        def cambio(g, nuevo):
            vieja, nueva = g("rev-parse", "vieja"), g("rev-parse", "nueva")
            g("update-ref", "refs/tags/vieja", nueva)
            g("update-ref", "refs/tags/nueva", vieja)
        self.assert_unchanged_after(self.proj, "refs/tags/",
                                    _export_import=self.altered(cambio))

    def test_an_extra_commit_only_the_total_can_see(self):
        """La etiqueta apunta a un commit igual que el de antes (mismos
        datos, mismo árbol) pero con un padre de más: solo el total de
        commits lo delata."""
        git(self.proj, "tag", "ligera", "main~1")

        def cambio(g, nuevo):
            intruso = g("commit-tree", "ligera^{tree}", "-m", "intruso")
            igual = rewrite_commit(nuevo, "ligera", parents=[intruso])
            g("update-ref", "refs/tags/ligera", igual)
        self.assert_unchanged_after(self.proj, "mismo número de commits",
                                    _export_import=self.altered(cambio))

    def test_a_branch_with_less_history(self):
        """El último commit de la rama es igual que el de antes, pero sin
        su padre: solo la cuenta de commits de cada rama lo delata."""
        def cambio(g, nuevo):
            g("update-ref", "refs/heads/main",
              rewrite_commit(nuevo, "main", parents=[]))
        self.assert_unchanged_after(self.proj, "no quedó con los mismos",
                                    _export_import=self.altered(cambio))

    def test_another_content_of_the_same_size(self):
        """Un archivo con otro contenido del MISMO tamaño en el último
        commit (todo lo demás igual): se comparan contenidos, no tamaños."""
        def cambio(g, nuevo):
            blob = g("hash-object", "-w", "--stdin", entrada=b"c\n")
            arbol = g("mktree", entrada=f"100644 blob {blob}\ta.txt\n"
                      .encode())
            g("update-ref", "refs/heads/main",
              rewrite_commit(nuevo, "main", tree=arbol))
        self.assert_unchanged_after(self.proj, "mismos archivos",
                                    _export_import=self.altered(cambio))

    def test_another_message_body_in_the_last_commit(self):
        """El mismo título y todo lo demás igual: solo cambia el cuerpo del
        mensaje."""
        def cambio(g, nuevo):
            g("update-ref", "refs/heads/main",
              rewrite_commit(nuevo, "main", more_message=b"\nOtro texto.\n"))
        self.assert_unchanged_after(self.proj, "autor, la fecha o el mensaje",
                                    _export_import=self.altered(cambio))


# ------------------------------------------------------------------ #
#  El diario                                                          #
# ------------------------------------------------------------------ #
class JournalTests(Case):

    def journal(self, **cambios):
        estado = {"version": 1, "fase": "cambiando",
                  "respaldo": BACKUP_PREFIX + "x",
                  "movimientos": [["objects", BACKUP_PREFIX + "x/objects"]],
                  "hechos": 1, "deshechos": 0, "creados": []}
        estado.update(cambios)
        ruta = self.tmp / JOURNAL
        ruta.write_text(json.dumps(estado), encoding="utf-8")
        return convertformat._read_journal(ruta)

    def test_a_good_journal(self):
        self.assertIsNotNone(self.journal())

    def test_journals_that_are_not_trusted(self):
        malos = {
            "otra versión": dict(version=2),
            "no es una lista": dict(movimientos="objects"),
            "un par roto": dict(movimientos=[["objects"]]),
            "hechos de más": dict(hechos=5),
            "hechos negativo": dict(hechos=-1),
            "hechos no es número": dict(hechos="1"),
            "hechos es verdadero": dict(hechos=True),
            "deshechos de más": dict(deshechos=3),
            "respaldo vacío": dict(respaldo=""),
            "respaldo no es texto": dict(respaldo=7),
            "respaldo absoluto": dict(respaldo=str(self.tmp)),
            "creado de fuera": dict(creados=["../fuera"]),
            "movimiento de fuera": dict(movimientos=[["../../x", "y"]]),
        }
        for motivo, cambio in malos.items():
            with self.subTest(motivo=motivo):
                self.assertIsNone(self.journal(**cambio))
        ruta = self.tmp / "lista.json"
        ruta.write_text("[1, 2]", encoding="utf-8")
        self.assertIsNone(convertformat._read_journal(ruta))
        self.assertIsNone(convertformat._read_journal(self.tmp / "no.json"))


# ------------------------------------------------------------------ #
#  Mover y deshacer                                                   #
# ------------------------------------------------------------------ #
class UndoTests(Case):

    def setUp(self):
        super().setUp()
        self.gd = self.tmp / "dotgit"
        (self.gd / BACKUP_PREFIX / "x").mkdir(parents=True)
        self.backup = BACKUP_PREFIX + "/x"

    def state(self, movimientos, hechos, **extra):
        estado = {"movimientos": movimientos, "hechos": hechos,
                  "respaldo": self.backup, "creados": [], "deshechos": 0}
        estado.update(extra)
        return estado

    def test_moving_waits_for_a_folder_held_for_a_moment(self):
        intentos = []
        real = os.replace

        def retenida(src, dst):
            intentos.append(src)
            if len(intentos) < 3:
                raise PermissionError("en uso")
            real(src, dst)
        (self.tmp / "a").write_text("a", encoding="utf-8")
        with mock.patch.object(convertformat.os, "replace", retenida), \
                mock.patch.object(convertformat.time, "sleep"):
            convertformat._move(str(self.tmp / "a"), str(self.tmp / "b"))
        self.assertEqual(len(intentos), 3)
        self.assertTrue((self.tmp / "b").exists())

    def test_moving_gives_up_if_it_stays_held(self):
        def siempre(src, dst):
            raise PermissionError("en uso")
        with mock.patch.object(convertformat.os, "replace", siempre), \
                mock.patch.object(convertformat.time, "sleep"):
            with self.assertRaises(PermissionError):
                convertformat._move("a", "b")

    def test_something_in_the_way_is_set_aside_not_deleted(self):
        (self.gd / "pieza").write_text("nueva que estorba", encoding="utf-8")
        (self.gd / self.backup / "pieza").write_text("original",
                                                     encoding="utf-8")
        estado = self.state([["pieza", self.backup + "/pieza"]], 1)
        self.assertEqual(convertformat._undo(estado, self.gd), [])
        self.assertEqual((self.gd / "pieza").read_text(encoding="utf-8"),
                         "original")
        apartadas = list(self.gd.glob("pieza.gitpush-descartado-*"))
        self.assertEqual(len(apartadas), 1)
        self.assertEqual(apartadas[0].read_text(encoding="utf-8"),
                         "nueva que estorba")

    def test_a_move_that_never_happened_is_left_alone(self):
        (self.gd / "pieza").write_text("original", encoding="utf-8")
        (self.gd / self.backup / "pieza").write_text("otra",
                                                     encoding="utf-8")
        estado = self.state([["pieza", self.backup + "/pieza"]], 0)
        self.assertEqual(convertformat._undo(estado, self.gd), [])
        self.assertEqual((self.gd / "pieza").read_text(encoding="utf-8"),
                         "original")
        self.assertTrue((self.gd / self.backup / "pieza").exists())

    def test_moves_that_never_started_are_never_reversed(self):
        """Corte en la primera pieza, y la carpeta de trabajo a medio borrar
        (un antivirus, alguien a mano): la pieza nueva ya no está allí.
        «Deshacer» un cambio que nunca empezó mandaría la pieza ORIGINAL
        a la carpeta de trabajo, que después se borra."""
        (self.gd / "objects").mkdir()
        (self.gd / "objects" / "original").write_text("historial",
                                                      encoding="utf-8")
        trabajo = WORK_PREFIX + "x/nuevo"
        estado = self.state([["objects", self.backup + "/objects"],
                             [trabajo + "/objects", "objects"]], 0)
        self.assertEqual(convertformat._undo(estado, self.gd), [])
        self.assertEqual((self.gd / "objects" / "original").read_text(
            encoding="utf-8"), "historial")
        self.assertFalse((self.gd / trabajo / "objects").exists())

    def test_a_piece_missing_everywhere_is_reported(self):
        estado = self.state([["pieza", self.backup + "/pieza"]], 1)
        self.assertEqual(convertformat._undo(estado, self.gd),
                         [str(self.gd / "pieza")])

    def test_what_cannot_be_removed_stops_the_undo(self):
        (self.gd / "logs").mkdir()
        estado = self.state([], 0, creados=["logs"])

        def no_deja(*a, **kw):
            raise OSError("en uso")
        with mock.patch.object(convertformat.shutil, "rmtree", no_deja):
            problemas = convertformat._undo(estado, self.gd)
        self.assertEqual(problemas, [str(self.gd / "logs")])
        self.assertFalse(estado.get("creados_quitados"))
        self.assertTrue((self.gd / "logs").is_dir())

    def test_created_files_and_folders_are_removed(self):
        (self.gd / "index").write_bytes(b"nuevo")
        (self.gd / "logs" / "refs").mkdir(parents=True)
        estado = self.state([], 0, creados=["index", "logs", "ORIG_HEAD"])
        self.assertEqual(convertformat._undo(estado, self.gd), [])
        self.assertFalse((self.gd / "index").exists())
        self.assertFalse((self.gd / "logs").exists())
        self.assertTrue(estado["creados_quitados"])

    def test_a_configuration_that_cannot_be_restored_is_reported(self):
        estado = self.state([], 0, config_tocada=True)
        self.assertEqual(convertformat._undo(estado, self.gd),
                         [str(self.gd / "config")])

    def test_only_real_backups_are_removed(self):
        ajena = self.tmp / "no-es-respaldo"
        ajena.mkdir()
        convertformat._remove_backup_shell(ajena)
        self.assertTrue(ajena.exists())
        con_piezas = self.tmp / (BACKUP_PREFIX + "lleno")
        (con_piezas / "objects").mkdir(parents=True)
        convertformat._remove_backup_shell(con_piezas)
        self.assertTrue((con_piezas / "objects").exists())
        vacia = self.tmp / (BACKUP_PREFIX + "vacio")
        vacia.mkdir()
        (vacia / "HEAD").write_text("ref: refs/heads/main\n",
                                    encoding="utf-8")
        convertformat._remove_backup_shell(vacia)
        self.assertFalse(vacia.exists())


# ------------------------------------------------------------------ #
#  Fallos al cambiar las piezas (se deshace todo)                     #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class SwapFailureTests(Case):

    def test_the_journal_cannot_be_written(self):
        proj = self.small_repo()

        def no_escribe(path, state):
            raise OSError("disco lleno")
        self.assert_unchanged_after(proj, "No pude escribir el diario",
                                    _write_journal=no_escribe)

    def test_the_format_setting_cannot_be_removed(self):
        """De SHA-256 a SHA-1 se quita «extensions.objectformat»."""
        proj = self.small_repo(fmt=SHA256)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        real = Git.run

        def no_deja(gself, args, *a, **kw):
            if "--unset-all" in args:
                return subprocess.CompletedProcess(args, 3, "", "error")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", no_deja):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA1)
        self.assertIn("configuración", str(cm.exception))
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))

    def test_the_marks_do_not_stick(self):
        proj = self.tmp / "marcas"
        rich_repo(proj)
        real = Git.run

        def ignora(gself, args, *a, **kw):
            if args[:1] == ["update-index"]:
                return subprocess.CompletedProcess(args, 0, b"", b"")
            return real(gself, args, *a, **kw)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with mock.patch.object(Git, "run", ignora):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("marcas", str(cm.exception))
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))

    def test_the_detached_commit_is_not_found_after_the_swap(self):
        proj = self.small_repo()
        git(proj, "checkout", "-q", "--detach", "HEAD~1")
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        real = Git.sha
        llamadas = []

        def sin_suelto(gself, folder, ref="HEAD"):
            if ref == convertformat.DETACHED_REF:
                llamadas.append(ref)
                return ""
            return real(gself, folder, ref)
        with mock.patch.object(Git, "sha", sin_suelto):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("commit actual", str(cm.exception))
        self.assertTrue(llamadas)
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))

    def test_the_explanation_can_fail_without_spoiling_the_conversion(self):
        proj = self.small_repo()
        real = convertformat.atomic.write_text

        def sin_leeme(path, text, *a, **kw):
            if path.endswith(convertformat.README):
                raise OSError("disco lleno")
            return real(path, text, *a, **kw)
        with mock.patch.object(convertformat.atomic, "write_text",
                               sin_leeme):
            hecho = convert(self.git, str(proj), SHA256)
        self.assertTrue(hecho.converted)
        self.assertFalse((Path(hecho.backup) / convertformat.README).exists())
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA256)

    def test_leftovers_that_cannot_be_removed_are_reported(self):
        """Mientras quede la carpeta de trabajo, convertir se negaría (la
        tomaría por una conversión a medias): se dice cuál es y por qué."""
        proj = self.small_repo()
        resto = proj / ".git" / (WORK_PREFIX + "20260101-000000")
        (resto / "nuevo").mkdir(parents=True)
        with mock.patch.object(convertformat, "remove_tree",
                               lambda path: None):
            with self.assertRaises(StepError) as cm:
                finish_interrupted(self.git, str(proj))
        self.assertIn(resto.name, str(cm.exception))
        self.assertIn("No pude borrar", str(cm.exception))
        self.assertTrue(resto.exists())
        self.assertFalse(finish_interrupted(self.git, str(proj)))
        self.assertFalse(resto.exists())

    def test_an_undo_that_cannot_finish_after_a_cut(self):
        proj = self.small_repo()
        real_check = convertformat._check_result

        class Killed(BaseException):
            pass

        def corta(*a, **kw):
            real_check(*a, **kw)
            raise Killed()

        def sin_deshacer(state, gd, journal=None):
            raise Killed()
        with mock.patch.multiple(convertformat, _check_result=corta,
                                 _undo=sin_deshacer):
            with self.assertRaises(Killed):
                convert(self.git, str(proj), SHA256)

        def retenida(src, dst):
            raise PermissionError("en uso")
        with mock.patch.object(convertformat, "_move", retenida):
            with self.assertRaises(StepError) as cm:
                finish_interrupted(self.git, str(proj))
        self.assertIn("no he podido deshacerla del todo", str(cm.exception))
        self.assertEqual(len(list((proj / ".git").glob(WORK_PREFIX + "*"))),
                         1)
        self.assertTrue(finish_interrupted(self.git, str(proj)))
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)


# ------------------------------------------------------------------ #
#  Piezas sueltas del cambio                                          #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PiecesTests(Case):

    def test_rebuilding_the_stash_without_its_temporary_references(self):
        proj = self.small_repo(fmt=SHA256)
        with self.assertRaises(StepError) as cm:
            convertformat._rebuild_stash(self.git, str(proj), SHA256,
                                         [("0" * 64, "borrador")])
        self.assertIn("no encontré un cambio guardado (git stash)",
                      str(cm.exception))

    def test_a_stash_list_that_does_not_come_out_equal(self):
        # El «git stash» se hace en SHA-1 y se convierte: algunos git (la
        # 2.43) no saben hacer «git stash push» en un repositorio SHA-256.
        proj = self.small_repo()
        (proj / "a.txt").write_text("borrador\n", encoding="utf-8")
        git(proj, "stash", "push", "-q", "-m", "borrador")
        convert(self.git, str(proj), SHA256)
        oid = git(proj, "rev-parse", "refs/stash").strip()
        git(proj, "update-ref", convertformat.STASH_PREFIX + "0000", oid)
        with mock.patch.object(convertformat, "_stash_entries",
                               lambda g, f: []):
            with self.assertRaises(StepError) as cm:
                convertformat._rebuild_stash(self.git, str(proj), SHA256,
                                             [(oid, "On main: borrador")])
        self.assertIn("lista de cambios guardados", str(cm.exception))

    def test_the_last_check(self):
        proj = self.small_repo(fmt=SHA256)
        cabeza = convertformat._head(self.git, str(proj))
        convertformat._check_result(self.git, str(proj), SHA256, cabeza, 2)
        casos = [
            ("formato pedido", SHA1, 2, {}),
            ("más commits", SHA256, 1, {}),
        ]
        for fragmento, destino, total, _ in casos:
            with self.subTest(fragmento=fragmento):
                with self.assertRaises(StepError) as cm:
                    convertformat._check_result(self.git, str(proj), destino,
                                                cabeza, total)
                self.assertIn(fragmento, str(cm.exception))
        with mock.patch.object(convertformat, "local_format",
                               lambda g, f: SHA1):
            with self.assertRaises(StepError) as cm:
                convertformat._check_result(self.git, str(proj), SHA1,
                                            cabeza, 2)
        self.assertIn("HEAD no quedó", str(cm.exception))
        (proj / "a.txt").write_text("preparado\n", encoding="utf-8")
        git(proj, "add", "a.txt")
        with self.assertRaises(StepError) as cm:
            convertformat._check_result(self.git, str(proj), SHA256, cabeza,
                                        2)
        self.assertIn("índice", str(cm.exception))


# ------------------------------------------------------------------ #
#  Averiguar formatos: lo que solo pasa con otros git                 #
# ------------------------------------------------------------------ #
class OlderGitTests(Case):

    def answers(self, respuestas):
        """Git falso: cada orden que empieza por una clave contesta lo
        suyo (código, salida, errores)."""
        def run(gself, args, *a, **kw):
            for principio, (codigo, salida, errores) in respuestas.items():
                if " ".join(args).startswith(principio):
                    if isinstance(errores, Exception):
                        raise errores
                    if codigo != 0 and kw.get("check", True):
                        raise StepError("Falló: git " + " ".join(args))
                    return subprocess.CompletedProcess(args, codigo, salida,
                                                       errores)
            raise AssertionError(f"orden inesperada: {args}")
        return mock.patch.object(Git, "run", run)

    def test_a_git_older_than_2_29_reads_the_setting(self):
        """Repite «--show-object-format» tal cual: manda la configuración
        (y sin ella solo existe SHA-1)."""
        for config, esperado in (("sha256\n", SHA256), ("", SHA1)):
            with self.subTest(config=config):
                with self.answers({
                        "rev-parse --show-object-format":
                            (0, "--show-object-format\n", ""),
                        "config --get extensions.objectformat":
                            (0 if config else 1, config, "")}):
                    self.assertEqual(objectformat.local_format(self.git,
                                                               "."),
                                     esperado)

    def test_a_git_that_knows_the_format_is_believed(self):
        """Un git que conoce la opción contesta, y eso vale tal cual: la
        configuración ya no se lee."""
        with self.answers({"rev-parse --show-object-format":
                           (0, "sha256\n", "")}):
            self.assertEqual(objectformat.local_format(self.git, "."), SHA256)

    def test_the_head_line_alone_tells_the_format(self):
        """GitHub contesta con su HEAD y la traza no se entiende (otro git):
        el largo de ese identificador basta, aunque listar las ramas falle.
        Y lo que dijo git se guarda tal cual."""
        oid = "a" * 64
        with self.answers({
                "ls-remote https://x/y HEAD": (0, f"{oid}\tHEAD\n", ""),
                "ls-remote --heads": (128, "", "fatal: se cortó")}):
            sondeo = objectformat.probe_remote(self.git, "https://x/y", ".")
        self.assertEqual((sondeo.format, sondeo.reached), (SHA256, True))
        self.assertIn(f"{oid}\tHEAD", sondeo.output)

    def test_removing_a_setting_that_was_not_there(self):
        """Al volver a SHA-1 se quita «extensions.objectformat»; si no estaba
        (git contesta 5), no pasa nada. Cualquier otro fallo para."""
        gd = self.tmp / "dotgit"
        gd.mkdir()
        orden = (f"config --file {gd / 'config'} --unset-all "
                 "extensions.objectformat")
        for codigo in (0, 5):
            with self.subTest(codigo=codigo):
                with self.answers({orden: (codigo, "", "")}):
                    convertformat._set_format_config(self.git, gd, SHA1)
        with self.answers({orden: (1, "", "")}):
            with self.assertRaises(StepError) as cm:
                convertformat._set_format_config(self.git, gd, SHA1)
        self.assertIn("No pude actualizar la configuración", str(cm.exception))

    def test_a_server_that_announces_nothing_is_sha1(self):
        traza = ("12:00:00.000000 pkt-line.c:85  packet:  git< version 2\n"
                 "12:00:00.000000 pkt-line.c:85  packet:  git< 0000")
        with self.answers({"ls-remote": (0, "", traza)}):
            sondeo = objectformat.probe_remote(self.git, "https://x/y", ".")
        self.assertEqual((sondeo.format, sondeo.reached), (SHA1, True))

    def test_a_slow_fallback_is_unknown(self):
        with self.answers({
                "ls-remote https://x/y HEAD": (0, "", ""),
                "ls-remote --heads": (0, "", StepError("tardó demasiado"))}):
            sondeo = objectformat.probe_remote(self.git, "https://x/y", ".")
        self.assertEqual((sondeo.format, sondeo.reached), ("", True))


class WindowsLockTests(unittest.TestCase):
    """El cerrojo de Windows (`msvcrt`), con un `msvcrt` falso: toma y
    suelta UN byte desde el principio del archivo, sin esperar."""

    def test_lock_and_unlock_one_byte_without_waiting(self):
        llamadas = []

        class FakeMsvcrt:
            LK_NBLCK, LK_UNLCK = "sin esperar", "soltar"

            @staticmethod
            def locking(descriptor, modo, cuantos):
                llamadas.append((os.lseek(descriptor, 0, os.SEEK_CUR), modo,
                                 cuantos))
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = os.path.join(carpeta, "cerrojo")
            with mock.patch.object(interlock, "IS_WINDOWS", True), \
                    mock.patch.object(interlock, "msvcrt", FakeMsvcrt,
                                      create=True):
                with interlock.hold(ruta):
                    pass
        self.assertEqual(llamadas, [(0, "sin esperar", 1), (0, "soltar", 1)])


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------------ #
#  «No lo sé» no es «no»: git que no contesta                         #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class GitThatDoesNotAnswerTests(Case):
    """Cada pregunta que decide algo (¿hay notas?, ¿qué marcas hay?, ¿qué
    hay en «git stash»?, ¿cuadran los commits?) tiene que contestarse. Si
    git falla, se para y no se toca nada: tomar el fallo por «no hay» o por
    «cero» convertiría a ciegas (perdiendo las notas, las marcas o la lista
    de stash) o se saltaría una comprobación."""

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        rich_repo(self.proj)

    def stops_when(self, fragmento, *extra) -> str:
        archivos, gd = files_snapshot(self.proj), gitdir_snapshot(self.proj)
        with failing_git(fragmento, code=128):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(self.proj), SHA256)
        self.assertEqual(files_snapshot(self.proj), archivos)
        self.assertEqual(gitdir_snapshot(self.proj), gd)
        self.assertEqual(git(self.proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)
        for texto in extra:
            self.assertIn(texto, str(cm.exception))
        return str(cm.exception)

    def test_are_there_notes_or_replacements(self):
        self.stops_when(["for-each-ref", "--count=1"])

    def test_which_marks_does_the_index_have(self):
        self.stops_when(["ls-files", "-v", "-z"])

    def test_what_is_in_the_stash_list(self):
        self.stops_when(["log", "--walk-reflogs"])

    def test_which_files_are_in_the_last_commit(self):
        self.stops_when(lambda args, kw: "ls-tree" in args)

    def test_how_many_commits_there_are(self):
        self.stops_when(lambda args, kw: "rev-list" in args and any(
            a.startswith("--git-dir=") for a in args))

    def test_who_made_the_last_commit(self):
        self.stops_when(lambda args, kw: args[1:3] == ["log", "-1"])

    def test_how_many_commits_head_has_after_the_swap(self):
        self.stops_when(lambda args, kw: args[:1] == ["-C"] and
                        "rev-list" in args, "exactamente como estaba")

    def test_which_paths_the_new_index_has(self):
        self.stops_when(lambda args, kw: list(args) == ["ls-files", "-z"],
                        "exactamente como estaba")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class CleaningUpTests(Case):
    """Lo que se hace después de terminar (recoger temporales) no deshace
    una conversión que ya salió bien."""

    def test_temporary_references_that_cannot_be_removed(self):
        proj = self.small_repo()
        git(proj, "checkout", "-q", "--detach", "HEAD~1")
        with failing_git(["update-ref", "-d"], code=128):
            hecho = convert(self.git, str(proj), SHA256)
        self.assertTrue(hecho.converted)
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA256)
        self.assertEqual(git(proj, "log", "-1", "--format=%s").strip(), "uno")

    def test_temporary_stash_references_that_cannot_be_listed(self):
        proj = self.tmp / "con-stash"
        rich_repo(proj)

        def lista_temporales(args, kw):
            return args[:1] == ["for-each-ref"] and \
                convertformat.STASH_PREFIX in args
        with failing_git(lista_temporales, code=128):
            hecho = convert(self.git, str(proj), SHA256)
        self.assertTrue(hecho.converted)
        self.assertEqual(len(git(proj, "stash", "list").splitlines()), 3)

    def test_a_work_folder_that_cannot_be_removed_at_the_end(self):
        """La conversión vale igual; lo que quede se recoge la próxima vez
        (y entre medias no se toma por una conversión a medias)."""
        proj = self.small_repo()
        real = convertformat.remove_tree

        def no_deja(path):
            if WORK_PREFIX in str(path):
                raise OSError("en uso")
            return real(path)
        with mock.patch.object(convertformat, "remove_tree", no_deja):
            hecho = convert(self.git, str(proj), SHA256)
        self.assertTrue(hecho.converted)
        restos = list((proj / ".git").glob(WORK_PREFIX + "*"))
        self.assertEqual(len(restos), 1)
        self.assertFalse(finish_interrupted(self.git, str(proj)))
        self.assertEqual(list((proj / ".git").glob(WORK_PREFIX + "*")), [])
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA256)

    def test_a_file_named_like_a_work_folder_is_not_a_leftover(self):
        proj = self.small_repo()
        ajeno = proj / ".git" / (WORK_PREFIX + "no-es-mio")
        ajeno.write_text("de otro programa", encoding="utf-8")
        self.assertFalse(finish_interrupted(self.git, str(proj)))
        self.assertTrue(ajeno.exists())
        hecho = convert(self.git, str(proj), SHA256)
        self.assertTrue(hecho.converted)
        self.assertEqual(ajeno.read_text(encoding="utf-8"), "de otro programa")


# ------------------------------------------------------------------ #
#  Exportar e importar: lo que pasa con repositorios grandes          #
# ------------------------------------------------------------------ #
def big_repo_with_a_submodule_first(base: Path) -> Path:
    """Un submódulo en el PRIMER commit (fast-import se para enseguida) y
    después varios MB que fast-export todavía tiene que escribir."""
    proj = base / "grande"
    init_repo(proj, object_format=SHA1)
    unsigned(proj)
    sub = base / "sub-grande"
    init_repo(sub, object_format=SHA1)
    unsigned(sub)
    (sub / "s.txt").write_text("s\n", encoding="utf-8")
    commit_all(sub, "sub")
    git(proj, "update-index", "--add", "--cacheinfo",
        f"160000,{git(sub, 'rev-parse', 'HEAD').strip()},libreria")
    git(proj, "commit", "-q", "-m", "con submódulo")
    (proj / "datos.bin").write_bytes(os.urandom(3 * 1024 * 1024))
    commit_all(proj, "muchos datos")
    return proj


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BigExportTests(Case):

    def test_an_early_import_failure_never_leaves_it_hanging(self):
        """fast-import se para al primer commit; fast-export aún tiene MB por
        escribir y nadie que los lea. Tiene que enterarse enseguida (no
        esperar a que se le pare a la fuerza)."""
        import time
        proj = big_repo_with_a_submodule_first(self.tmp)
        inicio = time.monotonic()
        with mock.patch.object(convertformat, "_WAIT_SECONDS", 8):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("submódulos", str(cm.exception))
        self.assertLess(time.monotonic() - inicio, 6)

    def test_if_the_importer_cannot_start_the_exporter_is_stopped(self):
        proj = big_repo_with_a_submodule_first(self.tmp)
        real = subprocess.Popen
        exportadores = []

        def arranca(args, **kw):
            if "fast-import" in args:
                raise OSError("no se pudo arrancar")
            proceso = real(args, **kw)
            if "fast-export" in args:
                exportadores.append(proceso)
            return proceso
        try:
            with mock.patch.object(convertformat.subprocess, "Popen",
                                   arranca), \
                    mock.patch.object(convertformat, "_WAIT_SECONDS", 5), \
                    mock.patch.dict(convertformat._SIGNED_COMMITS,
                                    {self.git.exe: False}):
                with self.assertRaises(OSError) as cm:
                    convertformat._export_import(self.git, str(proj),
                                                 self.tmp / "nuevo",
                                                 lambda *a: None)
            self.assertIn("no se pudo arrancar", str(cm.exception))
            self.assertIsNotNone(exportadores[0].poll())
        finally:
            for proceso in exportadores:
                if proceso.poll() is None:
                    proceso.kill()
                    proceso.wait()

    def test_a_damaged_repository_says_what_git_could_not_read(self):
        """Falta un objeto: fast-export se para («could not read blob») y
        fast-import solo ve el flujo cortado. Se cuenta lo primero."""
        proj = self.small_repo()
        blob = git(proj, "rev-parse", "HEAD:a.txt").strip()
        objeto = proj / ".git" / "objects" / blob[:2] / blob[2:]
        objeto.chmod(0o644)
        objeto.rename(self.tmp / "objeto-apartado")
        gd = gitdir_snapshot(proj)
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(proj), SHA256)
        self.assertIn("could not read blob", str(cm.exception))
        self.assertIn("No he tocado nada", str(cm.exception))
        self.assertEqual(gitdir_snapshot(proj), gd)

    def test_the_reason_shown_for_each_kind_of_failure(self):
        motivo = convertformat._failure_reason
        self.assertEqual(motivo(128, b"fatal: could not read blob x\n",
                                b"fatal: stream ends early\n"),
                         "fatal: could not read blob x")
        self.assertEqual(motivo(141, b"", b"fatal: Invalid dataref: x\n"),
                         "fatal: Invalid dataref: x")
        self.assertEqual(motivo(0, b"fatal: algo\n",
                                b"fatal: stream ends early\n"),
                         "fatal: stream ends early")
        self.assertEqual(motivo(1, b"", b""), "sin mensaje de git")
        self.assertEqual(motivo(1, b"", b"fatal: stream ends early"),
                         "fatal: stream ends early")
        # fast-import se para por su cuenta y fast-export, al quedarse sin
        # nadie que lea, falla también: el motivo es el de fast-import.
        self.assertEqual(motivo(128, b"fatal: write error: Broken pipe\n",
                                b"fatal: Invalid dataref: x\n"),
                         "fatal: Invalid dataref: x")

    def test_git_speaks_english_to_be_understood(self):
        """Los mensajes de git se reconocen en inglés (LC_ALL=C), aunque el
        equipo esté en español; y git nunca se queda esperando a que alguien
        escriba una contraseña. También el git que lee los archivos para
        compararlos."""
        entornos = {}
        real = subprocess.Popen

        def apunta(args, **kw):
            for orden in ("fast-export", "cat-file"):
                if orden in args:
                    entornos[orden] = kw.get("env") or {}
            return real(args, **kw)
        proj = self.small_repo()
        with mock.patch.dict(os.environ, {"LC_ALL": "es_ES.UTF-8",
                                          "LANG": "es_ES.UTF-8"}), \
                mock.patch.object(convertformat.subprocess, "Popen", apunta):
            convert(self.git, str(proj), SHA256)
        for orden in ("fast-export", "cat-file"):
            with self.subTest(orden=orden):
                self.assertEqual(entornos[orden].get("LC_ALL"), "C")
                self.assertEqual(entornos[orden].get("GIT_TERMINAL_PROMPT"),
                                 "0")

    def test_signed_commits_option_is_read_from_either_output(self):
        """Según la versión, git escribe la ayuda en una salida o en la otra."""
        for salida, errores in (("  --signed-commits <modo>", ""),
                                ("", "  --signed-commits <modo>")):
            with self.subTest(en_la_salida=bool(salida)):
                g = Git(exe=f"git-{len(salida)}")

                def run(gself, args, *a, **kw):
                    return subprocess.CompletedProcess(args, 129, salida,
                                                       errores)
                with mock.patch.object(Git, "run", run), \
                        mock.patch.dict(convertformat._SIGNED_COMMITS, {}):
                    self.assertTrue(convertformat._supports_signed_commits(g))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BlobReadingTests(Case):

    def test_a_missing_file_is_an_error(self):
        proj = self.small_repo(fmt=SHA256)
        with self.assertRaises(StepError) as cm:
            convertformat._sha1_of_blobs(self.git, [f"--git-dir={proj}/.git"],
                                         ["0" * 64])
        self.assertIn("falta el archivo", str(cm.exception))

    def test_nothing_to_read_starts_nothing(self):
        def no_arrancar(*a, **kw):
            raise AssertionError("no hacía falta lanzar git")
        with mock.patch.object(convertformat.subprocess, "Popen",
                               no_arrancar):
            self.assertEqual(convertformat._sha1_of_blobs(self.git, [], []),
                             {})

    def test_something_that_is_not_a_file_is_an_error(self):
        proj = self.small_repo(fmt=SHA256)
        arbol = git(proj, "rev-parse", "HEAD^{tree}").strip()
        with self.assertRaises(StepError) as cm:
            convertformat._sha1_of_blobs(self.git, [f"--git-dir={proj}/.git"],
                                         [arbol])
        self.assertIn("falta el archivo", str(cm.exception))

    def test_git_is_waited_for(self):
        """El proceso se recoge al terminar: ni procesos zombis ni, en
        Windows, manejadores abiertos hasta que se cierre la app."""
        proj = self.small_repo(fmt=SHA256)
        blob = git(proj, "rev-parse", "HEAD:a.txt").strip()
        procesos = []
        real = subprocess.Popen

        def apunta(args, **kw):
            proceso = real(args, **kw)
            procesos.append(proceso)
            return proceso
        with mock.patch.object(convertformat.subprocess, "Popen", apunta):
            convertformat._sha1_of_blobs(self.git,
                                         [f"--git-dir={proj}/.git"], [blob])
        self.assertIsNotNone(procesos[0].returncode)

    def test_a_cut_reading_is_an_error(self):
        class Corta:
            def __init__(self, args, **kw):
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO(b"x blob 10\nabc")

            def wait(self, timeout=None):
                return 0
        with mock.patch.object(convertformat.subprocess, "Popen", Corta):
            with self.assertRaises(StepError) as cm:
                convertformat._sha1_of_blobs(self.git, [], ["x"])
        self.assertIn("cortó la lectura", str(cm.exception))

    def test_git_missing_while_checking(self):
        with self.assertRaises(StepError) as cm:
            convertformat._sha1_of_blobs(Git(exe=str(self.tmp / "no-git")),
                                         [], ["a" * 64])
        self.assertIn("No encuentro git", str(cm.exception))

    def test_pipes_that_fail_to_close_do_not_hide_the_result(self):
        proj = self.small_repo(fmt=SHA256)
        blob = git(proj, "rev-parse", "HEAD:a.txt").strip()
        real = subprocess.Popen

        def con_tubos_quebradizos(args, **kw):
            proceso = real(args, **kw)
            cerrar = proceso.stdin.close

            def falla():
                cerrar()
                raise OSError("tubo roto")
            proceso.stdin.close = falla
            return proceso
        with mock.patch.object(convertformat.subprocess, "Popen",
                               con_tubos_quebradizos):
            ids = convertformat._sha1_of_blobs(
                self.git, [f"--git-dir={proj}/.git"], [blob])
        import hashlib
        self.assertEqual(ids[blob], hashlib.sha1(b"blob 2\0b\n").hexdigest())


# ------------------------------------------------------------------ #
#  Más defensas, una a una                                            #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class MoreDefensesTests(Case):

    def test_only_one_kind_of_mark_is_kept_too(self):
        proj = self.small_repo()
        git(proj, "update-index", "--assume-unchanged", "a.txt")
        (proj / "a.txt").write_text("cambio local que no se sube\n",
                                    encoding="utf-8")
        convert(self.git, str(proj), SHA256)
        self.assertEqual(git(proj, "ls-files", "-v").split(), ["h", "a.txt"])
        self.assertEqual(git(proj, "status", "--porcelain"), "")

    def test_marks_that_only_half_stick(self):
        """Si una de las dos clases de marca no queda puesta, no vale: se
        deshace todo."""
        proj = self.tmp / "marcas"
        rich_repo(proj)
        real = Git.run

        def sin_skip(gself, args, *a, **kw):
            if args[:2] == ["update-index", "--skip-worktree"]:
                return subprocess.CompletedProcess(args, 0, b"", b"")
            return real(gself, args, *a, **kw)
        gd = gitdir_snapshot(proj)
        with mock.patch.object(Git, "run", sin_skip):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("marcas", str(cm.exception))
        self.assertEqual(gitdir_snapshot(proj), gd)

    def test_a_stash_reference_without_its_list_is_kept(self):
        """refs/stash sin su reflog (`git stash list` sale vacía): no hay
        lista que rehacer, y refs/stash se convierte como otra referencia."""
        proj = self.small_repo()
        (proj / "a.txt").write_text("borrador\n", encoding="utf-8")
        git(proj, "stash", "push", "-q", "-m", "borrador")
        (proj / ".git" / "logs" / "refs" / "stash").unlink()
        convert(self.git, str(proj), SHA256)
        self.assertEqual(len(git(proj, "rev-parse", "refs/stash").strip()), 64)

    def test_the_new_stash_list_has_to_say_the_same(self):
        proj = self.small_repo()
        (proj / "a.txt").write_text("borrador\n", encoding="utf-8")
        git(proj, "stash", "push", "-q", "-m", "borrador")
        convert(self.git, str(proj), SHA256)
        oid = git(proj, "rev-parse", "refs/stash").strip()
        git(proj, "update-ref", convertformat.STASH_PREFIX + "0000", oid)
        with mock.patch.object(convertformat, "_stash_entries",
                               lambda g, f: [(oid, "otro mensaje")]):
            with self.assertRaises(StepError) as cm:
                convertformat._rebuild_stash(self.git, str(proj), SHA256,
                                             [(oid, "On main: borrador")])
        self.assertIn("lista de cambios guardados", str(cm.exception))

    def test_a_failure_before_anything_was_copied(self):
        """Falla al crear la carpeta del respaldo: no hay copias de config
        ni de HEAD que devolver, y no hacen falta (nada se tocó)."""
        proj = self.small_repo()
        real = Path.mkdir

        def sin_respaldo(ruta, *a, **kw):
            if ruta.name.startswith(BACKUP_PREFIX):
                raise PermissionError("solo lectura")
            return real(ruta, *a, **kw)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with mock.patch.object(Path, "mkdir", sin_respaldo):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(proj), SHA256)
        self.assertIn("exactamente como estaba", str(cm.exception))
        self.assertEqual((files_snapshot(proj), gitdir_snapshot(proj)),
                         (archivos, gd))

    def test_nothing_staged_is_reported_as_nothing_staged(self):
        proj = self.small_repo()
        self.assertFalse(convert(self.git, str(proj), SHA256).staged_reset)
        vacio = self.tmp / "vacio"
        init_repo(vacio, object_format=SHA1)
        (vacio / "a.txt").write_text("a\n", encoding="utf-8")
        git(vacio, "add", "a.txt")
        self.assertFalse(convert(self.git, str(vacio), SHA256).staged_reset)

    def test_removing_what_git_created_can_fail_for_a_file_too(self):
        gd = self.tmp / "dotgit"
        gd.mkdir()
        (gd / "index").write_bytes(b"nuevo")
        estado = {"movimientos": [], "hechos": 0, "respaldo": "x",
                  "creados": ["index"], "deshechos": 0}
        real = Path.unlink

        def retenido(ruta, *a, **kw):
            if ruta.name == "index":
                raise PermissionError("en uso")
            return real(ruta, *a, **kw)
        with mock.patch.object(Path, "unlink", retenido):
            self.assertEqual(convertformat._undo(estado, gd),
                             [str(gd / "index")])
        self.assertFalse(estado.get("creados_quitados"))

    def test_journals_with_odd_movement_lists(self):
        for valor in (None, 5):
            with self.subTest(movimientos=valor):
                ruta = self.tmp / f"diario-{valor}.json"
                ruta.write_text(json.dumps({
                    "version": 1, "respaldo": BACKUP_PREFIX + "x",
                    "movimientos": valor, "hechos": 0}), encoding="utf-8")
                self.assertIsNone(convertformat._read_journal(ruta))

    def test_moving_waits_a_little_longer_each_time(self):
        intentos = []

        def retenida(src, dst):
            intentos.append(src)
            if len(intentos) < 3:
                raise PermissionError("en uso")
        with mock.patch.object(convertformat.os, "replace", retenida), \
                mock.patch.object(convertformat.time, "sleep") as espera:
            convertformat._move("a", "b")
        self.assertEqual([c.args for c in espera.call_args_list],
                         [(0.1,), (0.2,)])

    def test_the_lock_file_is_closed_after_use(self):
        abiertos = []
        real = os.open

        def apunta(*args, **kw):
            descriptor = real(*args, **kw)
            abiertos.append(descriptor)
            return descriptor
        with mock.patch.object(interlock.os, "open", apunta):
            with interlock.hold(str(self.tmp / "cerrojo")):
                pass
        with self.assertRaises(OSError):
            os.fstat(abiertos[0])


# ------------------------------------------------------------------ #
#  Cada orden de git que prepara o cambia algo: si falla, se dice cuál #
# ------------------------------------------------------------------ #
def _with_stash(proj: Path) -> None:
    (proj / "a.txt").write_text("borrador\n", encoding="utf-8")
    git(proj, "stash", "push", "-q", "-m", "borrador")


def _with_marks(proj: Path) -> None:
    git(proj, "update-index", "--assume-unchanged", "a.txt")


def _detached(proj: Path) -> None:
    git(proj, "checkout", "-q", "--detach", "HEAD~1")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class EveryOrderSaysWhatFailedTests(Case):
    """Si una de estas órdenes falla, la conversión para, todo queda como
    estaba y el mensaje dice QUÉ orden falló (y que no se tocó nada, o que
    se dejó como estaba). Sin comprobar el resultado de la orden, muchas
    de estas roturas las acabaría parando otra comprobación de después,
    pero con un motivo que no es el de verdad; y algunas (quitar la lista
    vieja de «git stash», leer las ramas de los dos lados) pasarían sin
    que nadie se enterara."""

    CASOS = (
        ("versión del formato", None,
         lambda a, kw: a[:2] == ["config", "--file"] and
         "core.repositoryformatversion" in a,
         "core.repositoryformatversion"),
        ("formato de los objetos", None,
         lambda a, kw: a[:2] == ["config", "--file"] and
         "extensions.objectformat" in a,
         "extensions.objectformat"),
        ("marcas del índice", _with_marks,
         lambda a, kw: a[:1] == ["update-index"],
         "update-index --assume-unchanged"),
        ("quitar la lista vieja de stash", _with_stash,
         lambda a, kw: a[:3] == ["update-ref", "-d", "refs/stash"],
         "update-ref -d refs/stash"),
        ("rehacer la lista de stash", _with_stash,
         lambda a, kw: a[:2] == ["stash", "store"],
         "stash store"),
        ("rehacer el índice", None,
         lambda a, kw: a[:2] == ["read-tree", "HEAD"],
         "read-tree HEAD"),
        ("guardar el commit suelto", _detached,
         lambda a, kw: a[:2] == ["update-ref", convertformat.DETACHED_REF],
         "update-ref " + convertformat.DETACHED_REF),
        ("guardar cada cambio de stash", _with_stash,
         lambda a, kw: a[:1] == ["update-ref"] and len(a) > 1 and
         a[1].startswith(convertformat.STASH_PREFIX),
         "update-ref " + convertformat.STASH_PREFIX),
        ("crear el repositorio nuevo", None,
         lambda a, kw: a[:2] == ["init", "--bare"],
         "init --bare"),
        ("leer las ramas y etiquetas", None,
         lambda a, kw: any("%(objecttype)" in x for x in a),
         "for-each-ref"),
    )

    def test_each_order(self):
        for numero, (nombre, forma, orden, texto) in enumerate(self.CASOS):
            with self.subTest(orden=nombre):
                proj = self.small_repo(name=f"proyecto-{numero}")
                if forma:
                    forma(proj)
                archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
                with failing_git(orden, code=128):
                    with self.assertRaises(StepError) as cm:
                        convert(self.git, str(proj), SHA256)
                mensaje = str(cm.exception)
                self.assertIn("Falló: git", mensaje)
                self.assertIn(texto, mensaje)
                self.assertTrue("No he tocado nada" in mensaje or
                                "exactamente como estaba" in mensaje, mensaje)
                self.assertEqual(files_snapshot(proj), archivos)
                self.assertEqual(gitdir_snapshot(proj), gd)
                self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                                     ).strip(), SHA1)

    def test_nothing_touched_is_said_once(self):
        """Lo que ya dice «No he tocado nada» no lo repite."""
        proj = self.small_repo()
        sub = self.small_repo("sub")
        git(proj, "update-index", "--add", "--cacheinfo",
            f"160000,{git(sub, 'rev-parse', 'HEAD').strip()},libreria")
        git(proj, "commit", "-q", "-m", "con submódulo")
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(proj), SHA256)
        self.assertIn("submódulos", str(cm.exception))
        self.assertEqual(str(cm.exception).count("No he tocado nada"), 1)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ByteByByteTests(Case):

    def test_a_message_that_is_not_utf8_is_compared_as_it_is(self):
        """Un mensaje en una codificación que git no sabe convertir (lo dejan
        programas antiguos) sale de git tal cual, sin pasar a UTF-8. Se
        compara así, byte a byte: descodificados, dos mensajes distintos
        podrían salir iguales (todo byte raro se vuelve «�»)."""
        from tests.gitenv import IDENT
        proj = self.small_repo()
        arbol = git(proj, "rev-parse", "HEAD^{tree}").strip()
        hecho = subprocess.run(["git", *IDENT, "-c",
                                "i18n.commitEncoding=x-desconocida",
                                "commit-tree", arbol, "-p", "HEAD"],
                               cwd=str(proj), input=b"caf\xe9\n",
                               capture_output=True, check=True)
        git(proj, "update-ref", "refs/heads/main",
            hecho.stdout.decode("ascii").strip())
        repo = [f"--git-dir={proj / '.git'}"]
        self.assertIn(b"caf\xe9", convertformat._metadata(self.git, repo,
                                                          "HEAD"))
        self.assertTrue(convert(self.git, str(proj), SHA256).converted)
        self.assertIn(b"caf\xe9", convertformat._metadata(self.git, repo,
                                                          "HEAD"))
