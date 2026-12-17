# -*- coding: utf-8 -*-
"""Convertir el repositorio de una carpeta de SHA-1 a SHA-256 (y al revés)
sin perder nada (ver `core.convertformat`).

Es lo más delicado de la 3.9.7: se cambian de sitio las piezas de la
carpeta `.git` del usuario. Lo que fijan estas pruebas:

  1. Los ARCHIVOS de la carpeta no se tocan nunca: ni un byte, ni la
     fecha de modificación, ni los permisos. Tampoco los que git ignora.
  2. El historial pasa entero: las mismas ramas y etiquetas, los mismos
     commits, autores, fechas y mensajes, la lista de «git stash» y las
     marcas de «no mirar este archivo». La prueba más fuerte: SHA-1 →
     SHA-256 → SHA-1 devuelve EXACTAMENTE los mismos identificadores.
  3. El repositorio anterior queda entero como respaldo, y se puede
     clonar con sus identificadores de siempre.
  4. Si no es seguro convertir, no se toca NADA (`.git` byte a byte).
  5. Si algo falla a mitad, todo vuelve a como estaba, byte a byte.
  6. Si el programa se corta a mitad (un corte de luz), la próxima vez
     se deshace y queda como estaba; si el corte llegó con todo hecho,
     se recoge y queda convertido.
  7. Un diario manipulado no puede mover nada de fuera de `.git`, y dos
     publicaciones a la vez no pueden convertir la misma carpeta.
"""

import contextlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterator, List, Tuple
from unittest import mock

from tests.gitenv import (HAVE_GIT, clone, commit_all, failing_git, git,
                          git_version, init_bare, init_repo)

from gitpush_studio.core import convertformat, interlock
from gitpush_studio.core.convertformat import (BACKUP_PREFIX, LOCK_NAME,
                                               README, WORK_PREFIX,
                                               convert, finish_interrupted)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git
from gitpush_studio.core.objectformat import SHA1, SHA256, local_format

POSIX = os.name == "posix"


class Killed(BaseException):
    """Un corte de luz: lo que venía después ya no llega a ejecutarse (ni
    los `except` que deshacen)."""


# ------------------------------------------------------------------ #
#  Fotos de la carpeta para comparar antes y después                  #
# ------------------------------------------------------------------ #
def files_snapshot(folder: Path) -> Dict[str, Tuple[str, bytes, int, int]]:
    """Cada archivo y enlace de la carpeta, FUERA de .git: (tipo,
    contenido o destino, permisos, fecha de modificación en ns)."""
    foto: Dict[str, Tuple[str, bytes, int, int]] = {}
    for raiz, carpetas, archivos in os.walk(str(folder)):
        if ".git" in carpetas:
            carpetas.remove(".git")
        for nombre in carpetas + archivos:
            ruta = Path(raiz) / nombre
            info = os.lstat(str(ruta))
            rel = ruta.relative_to(folder).as_posix()
            if stat.S_ISLNK(info.st_mode):
                foto[rel] = ("enlace", os.fsencode(os.readlink(str(ruta))),
                             0, info.st_mtime_ns)
            elif stat.S_ISDIR(info.st_mode):
                foto[rel] = ("carpeta", b"", 0, 0)
            else:
                foto[rel] = ("archivo", ruta.read_bytes(),
                             stat.S_IMODE(info.st_mode), info.st_mtime_ns)
    return foto


def gitdir_snapshot(folder: Path) -> Dict[str, bytes]:
    """Cada archivo de .git, byte a byte (menos el del cerrojo, que se
    queda vacío a propósito: ver `interlock`)."""
    gd = folder / ".git"
    foto: Dict[str, bytes] = {}
    for raiz, _carpetas, archivos in os.walk(str(gd)):
        for nombre in archivos:
            ruta = Path(raiz) / nombre
            rel = ruta.relative_to(gd).as_posix()
            if rel != LOCK_NAME:
                foto[rel] = ruta.read_bytes()
    return foto


def refs_of(repo, *extra: str) -> Dict[str, str]:
    """{referencia: identificador} (y HEAD), de una carpeta o un .git."""
    salida = git(repo, *extra, "for-each-ref",
                 "--format=%(refname) %(objectname)")
    refs = dict(linea.split(" ", 1) for linea in salida.splitlines())
    cabeza = git(repo, *extra, "rev-parse", "--verify", "-q", "HEAD",
                 check=False).strip()
    if cabeza:
        refs["HEAD"] = cabeza
    return refs


def converted(refs: Dict[str, str]) -> Dict[str, str]:
    """Las referencias que pasan al repositorio convertido: todas menos las
    copias de lo que hay en el remoto (se vuelven a traer)."""
    return {ref: oid for ref, oid in refs.items()
            if not ref.startswith(convertformat.SKIPPED_REFS)}


def stash_list(folder) -> List[str]:
    return git(folder, "stash", "list", "--format=%gs").splitlines()


def flags_of(folder) -> List[str]:
    return sorted(git(folder, "ls-files", "-v").splitlines())


def unsigned(folder) -> None:
    """Commits sin firmar en este repositorio (la configuración global de
    quien ejecuta las pruebas podría firmarlos, y las firmas se quitan al
    convertir: la vuelta no daría los mismos identificadores)."""
    git(folder, "config", "commit.gpgsign", "false")
    git(folder, "config", "tag.gpgsign", "false")


def rich_repo(folder: Path) -> str:
    """Un repositorio con todo lo que tiene que sobrevivir: ramas,
    etiquetas anotadas y ligeras, tres «git stash», un archivo con
    marca «assume unchanged» (cambiado en la carpeta) y otro con «skip
    worktree», binarios, nombres raros, archivos ignorados y sin seguir,
    un remoto configurado, un gancho y la lista privada."""
    init_repo(folder, object_format=SHA1)
    unsigned(folder)
    (folder / "src").mkdir()
    (folder / "src" / "app.py").write_text("print('hola')\n",
                                           encoding="utf-8")
    (folder / "datos.bin").write_bytes(bytes(range(256)) * 4)
    (folder / "crlf.txt").write_bytes(b"una\r\ndos\r\n")
    (folder / "vacío ñandú.txt").write_bytes(b"")
    (folder / "config.local").write_text("clave=EJEMPLO\n", encoding="utf-8")
    (folder / "plantilla.cfg").write_text("modo=normal\n", encoding="utf-8")
    (folder / ".gitignore").write_text("*.log\n", encoding="utf-8")
    if POSIX:
        script = folder / "correr.sh"
        script.write_text("#!/bin/sh\necho hola\n", encoding="utf-8")
        script.chmod(0o755)
        os.symlink("src/app.py", str(folder / "enlace"))
    commit_all(folder, "primero")
    git(folder, "tag", "-a", "v1", "-m", "versión 1")
    git(folder, "tag", "ligera")
    git(folder, "checkout", "-q", "-b", "otra")
    (folder / "otra.txt").write_text("rama\n", encoding="utf-8")
    commit_all(folder, "en otra")
    git(folder, "checkout", "-q", "main")
    (folder / "src" / "app.py").write_text("print('adiós')\n",
                                           encoding="utf-8")
    commit_all(folder, "segundo")
    for numero in range(3):
        (folder / "src" / "app.py").write_text(f"borrador {numero}\n",
                                               encoding="utf-8")
        git(folder, "stash", "push", "-q", "-m", f"borrador {numero}")
    git(folder, "remote", "add", "origin",
        "https://github.com/ejemplo/proyecto.git")
    # Lo que dejan un `git fetch` y el mantenimiento automático de git.
    git(folder, "update-ref", "refs/remotes/origin/main", "main~1")
    git(folder, "update-ref", "refs/prefetch/remotes/origin/main", "main~1")
    git(folder, "update-index", "--assume-unchanged", "config.local")
    (folder / "config.local").write_text("clave=LOCAL-NO-SUBIR\n",
                                         encoding="utf-8")
    git(folder, "update-index", "--skip-worktree", "plantilla.cfg")
    (folder / "plantilla.cfg").write_text("modo=mío\n", encoding="utf-8")
    (folder / "registro.log").write_text("ignorado\n", encoding="utf-8")
    (folder / "nuevo sin seguir.txt").write_text("x\n", encoding="utf-8")
    (folder / ".git" / "hooks" / "pre-commit").write_text(
        "#!/bin/sh\nexit 0\n", encoding="utf-8")
    with open(folder / ".git" / "info" / "exclude", "a",
              encoding="utf-8") as fh:
        fh.write("privado/\n")
    return str(folder)


class Case(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git = Git()

    def count_moves(self, folder: Path) -> int:
        """Cuántas piezas se cambian de sitio al convertir `folder` (se
        mide convirtiendo una copia)."""
        copia = self.tmp / f"medida-{len(list(self.tmp.iterdir()))}"
        shutil.copytree(str(folder), str(copia), symlinks=True)
        real = convertformat._move
        cuenta = [0]

        def cuenta_y_mueve(src, dst):
            cuenta[0] += 1
            real(src, dst)
        with mock.patch.object(convertformat, "_move", cuenta_y_mueve):
            convert(self.git, str(copia), SHA256)
        shutil.rmtree(str(copia), ignore_errors=True)
        self.assertGreaterEqual(cuenta[0], 4)     # objects, refs, index…
        return cuenta[0]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def leftovers(self, folder: Path) -> List[str]:
        return sorted(p.name for p in (folder / ".git").glob(WORK_PREFIX
                                                              + "*"))

    def backups(self, folder: Path) -> List[Path]:
        return sorted((folder / ".git").glob(BACKUP_PREFIX + "*"))

    def assert_untouched(self, folder: Path, files, gitdir) -> None:
        self.assertEqual(files_snapshot(folder), files,
                         "los archivos de la carpeta cambiaron")
        self.assertEqual(gitdir_snapshot(folder), gitdir,
                         ".git no quedó como estaba")
        self.assertEqual(self.leftovers(folder), [])
        self.assertEqual(self.backups(folder), [])


# ------------------------------------------------------------------ #
#  1-3. Convertir                                                     #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ConvertTests(Case):

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        rich_repo(self.proj)
        self.files = files_snapshot(self.proj)
        self.refs = refs_of(self.proj)
        self.stash = stash_list(self.proj)
        self.flags = flags_of(self.proj)
        self.status = git(self.proj, "status", "--porcelain")
        self.config = git(self.proj, "config", "--list", "--local")

    def test_sha1_to_sha256_keeps_everything(self):
        hecho = convert(self.git, str(self.proj), SHA256)
        self.assertTrue(hecho.converted)
        self.assertEqual((hecho.source, hecho.target), (SHA1, SHA256))
        self.assertEqual(local_format(self.git, str(self.proj)), SHA256)
        despues = refs_of(self.proj)
        self.assertEqual(sorted(despues), sorted(converted(self.refs)))
        self.assertTrue(all(len(oid) == 64 for oid in despues.values()))
        self.assertEqual(hecho.refs, len(converted(self.refs)) - 1)  # sin HEAD
        for rama in ("main", "otra"):
            self.assertEqual(git(self.proj, "log", "--format=%an|%ae|%ad|%s",
                                 "--date=raw", rama),
                             git(hecho.backup, "log",
                                 "--format=%an|%ae|%ad|%s", "--date=raw",
                                 rama))
        self.assertEqual(git(self.proj, "cat-file", "-t", "v1").strip(),
                         "tag")
        self.assertEqual(subprocess.run(
            ["git", "fsck", "--strict", "--no-progress"], cwd=str(self.proj),
            capture_output=True).returncode, 0)

    def test_copies_of_the_remote_are_not_converted_but_kept(self):
        """`refs/remotes` y `refs/prefetch` son copias de lo que hay en el
        remoto: no se convierten (se vuelven a traer al publicar) y siguen
        en el respaldo, con todo lo demás."""
        hecho = convert(self.git, str(self.proj), SHA256)
        self.assertEqual(git(self.proj, "for-each-ref", "refs/remotes/",
                             "refs/prefetch/"), "")
        respaldo = refs_of(hecho.backup, f"--git-dir={hecho.backup}")
        self.assertEqual(respaldo["refs/remotes/origin/main"],
                         self.refs["refs/remotes/origin/main"])
        self.assertIn("refs/prefetch/remotes/origin/main", respaldo)

    def test_the_files_are_not_touched_at_all(self):
        convert(self.git, str(self.proj), SHA256)
        self.assertEqual(files_snapshot(self.proj), self.files)
        # Lo que git ve en la carpeta tampoco cambia: lo cambiado bajo una
        # marca sigue sin verse (y la publicación no lo subirá).
        self.assertEqual(git(self.proj, "status", "--porcelain"),
                         self.status)

    def test_the_marks_and_the_stash_list_survive(self):
        convert(self.git, str(self.proj), SHA256)
        self.assertEqual(flags_of(self.proj), self.flags)
        self.assertIn("h config.local", self.flags)
        self.assertIn("S plantilla.cfg", self.flags)
        self.assertEqual(stash_list(self.proj), self.stash)
        self.assertEqual(len(self.stash), 3)
        git(self.proj, "stash", "show", "-p", "stash@{2}")

    def test_config_hooks_and_private_list_stay(self):
        convert(self.git, str(self.proj), SHA256)
        config = git(self.proj, "config", "--list", "--local")
        self.assertIn("remote.origin.url=https://github.com/ejemplo/"
                      "proyecto.git", config)
        quitar = ("extensions.objectformat", "core.repositoryformatversion")
        self.assertEqual(
            [x for x in config.splitlines() if not x.startswith(quitar)],
            [x for x in self.config.splitlines() if not x.startswith(quitar)])
        self.assertIn("exit 0", (self.proj / ".git" / "hooks" /
                                 "pre-commit").read_text(encoding="utf-8"))
        self.assertIn("privado/", (self.proj / ".git" / "info" /
                                   "exclude").read_text(encoding="utf-8"))

    def test_the_backup_is_the_whole_old_repository(self):
        hecho = convert(self.git, str(self.proj), SHA256)
        respaldo = Path(hecho.backup)
        self.assertEqual(respaldo.parent, self.proj / ".git")
        self.assertTrue(respaldo.name.startswith(BACKUP_PREFIX + "sha1-"))
        self.assertIn("git clone", (respaldo / README).read_text(
            encoding="utf-8"))
        self.assertEqual(refs_of(respaldo, f"--git-dir={respaldo}"),
                         self.refs)
        copia = clone(respaldo, self.tmp / "recuperado")
        self.assertEqual(git(copia, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)
        self.assertEqual(git(copia, "rev-parse", "HEAD").strip(),
                         self.refs["refs/heads/main"])

    def test_nothing_is_left_behind(self):
        convert(self.git, str(self.proj), SHA256)
        self.assertEqual(self.leftovers(self.proj), [])
        self.assertEqual(git(self.proj, "for-each-ref", "refs/gitpush/"), "")
        cerrojo = self.proj / ".git" / LOCK_NAME
        self.assertEqual(cerrojo.read_bytes(), b"")

    def test_there_and_back_gives_the_same_identifiers(self):
        """La prueba más fuerte de que no se pierde ni se cambia nada:
        volver a SHA-1 da los MISMOS identificadores (un solo byte
        distinto en cualquier commit, árbol o archivo los cambiaría)."""
        convert(self.git, str(self.proj), SHA256)
        vuelta = convert(self.git, str(self.proj), SHA1)
        self.assertEqual((vuelta.source, vuelta.target), (SHA256, SHA1))
        self.assertEqual(refs_of(self.proj), converted(self.refs))
        self.assertEqual(stash_list(self.proj), self.stash)
        self.assertEqual(flags_of(self.proj), self.flags)
        self.assertEqual(files_snapshot(self.proj), self.files)
        self.assertEqual(len(self.backups(self.proj)), 2)

    def test_staged_changes_are_reported_and_stay_in_the_files(self):
        (self.proj / "preparado.txt").write_text("listo\n", encoding="utf-8")
        git(self.proj, "add", "preparado.txt")
        antes = files_snapshot(self.proj)
        hecho = convert(self.git, str(self.proj), SHA256)
        self.assertTrue(hecho.staged_reset)
        self.assertEqual(files_snapshot(self.proj), antes)
        self.assertIn("?? preparado.txt",
                      git(self.proj, "status", "--porcelain"))

    def test_the_command_is_shown_in_the_console(self):
        vistos = []
        convert(self.git, str(self.proj), SHA256,
                lambda texto, tag="dim": vistos.append((tag, texto)))
        self.assertTrue(any(tag == "cmd" and "fast-export" in texto and
                            "fast-import" in texto for tag, texto in vistos))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ShapesTests(Case):

    def test_a_repository_without_commits(self):
        proj = self.tmp / "vacio"
        init_repo(proj, object_format=SHA1)
        (proj / "a.txt").write_text("a\n", encoding="utf-8")
        git(proj, "add", "a.txt")
        antes = files_snapshot(proj)
        hecho = convert(self.git, str(proj), SHA256)
        self.assertEqual((hecho.converted, hecho.commits), (True, 0))
        self.assertEqual(local_format(self.git, str(proj)), SHA256)
        self.assertEqual(files_snapshot(proj), antes)
        self.assertEqual(git(proj, "symbolic-ref", "HEAD").strip(),
                         "refs/heads/main")

    def test_a_detached_head(self):
        proj = self.tmp / "suelto"
        init_repo(proj, object_format=SHA1)
        unsigned(proj)
        (proj / "a.txt").write_text("1\n", encoding="utf-8")
        commit_all(proj, "uno")
        (proj / "a.txt").write_text("2\n", encoding="utf-8")
        commit_all(proj, "dos")
        git(proj, "checkout", "-q", "--detach", "HEAD~1")
        refs = refs_of(proj)
        antes = files_snapshot(proj)
        convert(self.git, str(proj), SHA256)
        self.assertNotEqual(git(proj, "symbolic-ref", "-q", "HEAD",
                                check=False).strip(), "refs/heads/main")
        self.assertEqual(git(proj, "log", "-1", "--format=%s").strip(), "uno")
        self.assertEqual(git(proj, "log", "-1", "--format=%s", "main"
                             ).strip(), "dos")
        self.assertEqual(files_snapshot(proj), antes)
        self.assertEqual(git(proj, "for-each-ref", "refs/gitpush/"), "")
        convert(self.git, str(proj), SHA1)
        self.assertEqual(refs_of(proj), refs)

    def test_a_relative_folder(self):
        """Con una ruta relativa (la terminal: «publicar .»), git se lanza
        desde sitios distintos: nada puede acabar dentro de los archivos
        del proyecto."""
        proj = self.tmp / "relativa"
        rich_repo(proj)
        antes = files_snapshot(proj)
        refs = refs_of(proj)
        anterior = os.getcwd()
        os.chdir(str(self.tmp))
        try:
            hecho = convert(self.git, "relativa", SHA256)
            self.assertTrue(os.path.isabs(hecho.backup))
            convert(self.git, os.path.join(".", "relativa"), SHA1)
            self.assertFalse(finish_interrupted(self.git, "relativa"))
        finally:
            os.chdir(anterior)
        self.assertEqual(files_snapshot(proj), antes)
        self.assertEqual(refs_of(proj), converted(refs))

    def test_the_same_format_changes_nothing(self):
        proj = self.tmp / "igual"
        rich_repo(proj)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        hecho = convert(self.git, str(proj), SHA1)
        self.assertFalse(hecho.converted)
        self.assertEqual(files_snapshot(proj), archivos)
        self.assertEqual(gitdir_snapshot(proj), gd)
        self.assertFalse((proj / ".git" / LOCK_NAME).exists())

    def test_an_unknown_format_is_a_programming_error(self):
        with self.assertRaises(ValueError):
            convert(self.git, str(self.tmp), "md5")

    def test_a_signed_commit_loses_only_its_signature(self):
        """La firma se hizo sobre el identificador viejo: ya no valdría.
        Todo lo demás del commit queda igual."""
        proj = self.tmp / "firmado"
        init_repo(proj, object_format=SHA1)
        unsigned(proj)
        (proj / "a.txt").write_text("a\n", encoding="utf-8")
        commit_all(proj, "base")
        arbol = git(proj, "rev-parse", "HEAD^{tree}").strip()
        padre = git(proj, "rev-parse", "HEAD").strip()
        firma = ("gpgsig -----BEGIN PGP SIGNATURE-----\n"
                 " iQEzBAABCAAdFiEEdatosdeprueba\n"
                 " -----END PGP SIGNATURE-----\n")
        objeto = (f"tree {arbol}\nparent {padre}\n"
                  "author Ana <ana@x.y> 1700000000 +0100\n"
                  "committer Ana <ana@x.y> 1700000000 +0100\n"
                  f"{firma}\nfirmado\n")
        oid = subprocess.run(["git", "hash-object", "-t", "commit", "-w",
                              "--stdin", "--literally"], cwd=str(proj),
                             input=objeto.encode("utf-8"),
                             capture_output=True, check=True
                             ).stdout.decode().strip()
        git(proj, "update-ref", "refs/heads/main", oid)
        git(proj, "reset", "-q")
        convert(self.git, str(proj), SHA256)
        crudo = git(proj, "cat-file", "-p", "main")
        self.assertNotIn("gpgsig", crudo)
        self.assertIn("author Ana <ana@x.y> 1700000000 +0100", crudo)
        self.assertTrue(crudo.endswith("\nfirmado\n"))

    def test_a_light_tag_of_a_file_is_caught_before_touching_anything(self):
        """fast-export se salta una etiqueta ligera que apunta a un archivo
        (no a un commit). La comprobación de antes de cambiar nada lo ve:
        no se convierte, y nada cambia."""
        proj = self.tmp / "rara"
        init_repo(proj, object_format=SHA1)
        unsigned(proj)
        (proj / "a.txt").write_text("a\n", encoding="utf-8")
        commit_all(proj, "uno")
        blob = git(proj, "rev-parse", "HEAD:a.txt").strip()
        git(proj, "tag", "de-un-archivo", blob)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(proj), SHA256)
        self.assertIn("de-un-archivo", str(cm.exception))
        self.assertIn("No he tocado nada", str(cm.exception))
        self.assert_untouched(proj, archivos, gd)


# ------------------------------------------------------------------ #
#  4. Cuando no es seguro, no se toca nada                            #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class RefusalTests(Case):

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        init_repo(self.proj, object_format=SHA1)
        unsigned(self.proj)
        (self.proj / "a.txt").write_text("a\n", encoding="utf-8")
        (self.proj / "b.txt").write_text("b\n", encoding="utf-8")
        commit_all(self.proj, "uno")

    def refuses(self, *fragments: str) -> str:
        archivos = files_snapshot(self.proj)
        gd = gitdir_snapshot(self.proj)
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(self.proj), SHA256)
        self.assert_untouched(self.proj, archivos, gd)
        mensaje = str(cm.exception)
        for fragmento in fragments:
            self.assertIn(fragmento, mensaje)
        return mensaje

    def test_a_merge_in_progress(self):
        (self.proj / ".git" / "MERGE_HEAD").write_text(
            git(self.proj, "rev-parse", "HEAD"), encoding="utf-8")
        self.refuses("combinación")

    def test_another_git_program_working(self):
        for cerrojo in ("index.lock", "HEAD.lock"):
            with self.subTest(cerrojo=cerrojo):
                ruta = self.proj / ".git" / cerrojo
                ruta.write_bytes(b"")
                self.refuses(cerrojo, "No he tocado nada")
                ruta.unlink()

    def test_a_cherry_pick_of_several_commits_in_progress(self):
        (self.proj / ".git" / "sequencer").mkdir()
        self.refuses("cherry-pick")

    def test_linked_worktrees(self):
        git(self.proj, "worktree", "add", "-q", str(self.tmp / "otra-copia"))
        self.refuses("worktree")

    def test_a_shallow_copy(self):
        bare = init_bare(self.tmp, "origen", object_format=SHA1)
        git(self.proj, "push", "-q", bare, "main")
        superficial = self.tmp / "superficial"
        subprocess.run(["git", "clone", "-q", "--depth", "1",
                        f"file://{Path(bare).as_posix()}", str(superficial)],
                       check=True, capture_output=True)
        self.proj = superficial
        self.refuses("superficial")

    def test_git_notes(self):
        """Las notas se guardan con el identificador de cada commit como
        nombre: al cambiar todos, quedarían desenganchadas."""
        git(self.proj, "notes", "add", "-m", "una nota", "HEAD")
        self.refuses("notas de git")

    def test_replaced_commits(self):
        git(self.proj, "replace", "-f", git(self.proj, "rev-parse",
                                            "HEAD").strip(),
            git(self.proj, "rev-parse", "HEAD").strip())
        self.refuses("sustituciones")

    def test_grafts(self):
        (self.proj / ".git" / "info" / "grafts").write_text(
            git(self.proj, "rev-parse", "HEAD"), encoding="utf-8")
        self.refuses("sustituciones")

    def test_a_partial_copy(self):
        git(self.proj, "config", "extensions.partialclone", "origin")
        git(self.proj, "config", "core.repositoryformatversion", "1")
        self.refuses("parcial")

    def test_a_sparse_checkout(self):
        git(self.proj, "config", "core.sparseCheckout", "true")
        self.refuses("sparse")

    def test_a_submodule_in_the_history(self):
        sub = self.tmp / "sub"
        init_repo(sub, object_format=SHA1)
        unsigned(sub)
        (sub / "s.txt").write_text("s\n", encoding="utf-8")
        commit_all(sub, "sub")
        git(self.proj, "update-index", "--add", "--cacheinfo",
            f"160000,{git(sub, 'rev-parse', 'HEAD').strip()},libreria")
        git(self.proj, "commit", "-q", "-m", "con submódulo")
        self.refuses("submódulos", "No he tocado nada")

    def test_lfs_files_without_lfs_installed(self):
        (self.proj / ".gitattributes").write_text(
            "*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
        (self.proj / "grande.bin").write_text(
            "version https://git-lfs.github.com/spec/v1\n", encoding="utf-8")
        commit_all(self.proj, "con lfs")
        with mock.patch.object(convertformat, "lfs_available",
                               lambda g: False):
            self.refuses("Git LFS")

    def test_a_git_file_instead_of_a_folder(self):
        """Una copia de `git worktree`: su `.git` es un archivo que apunta
        al repositorio de otra carpeta."""
        otra = self.tmp / "copia"
        git(self.proj, "worktree", "add", "-q", str(otra))
        archivos, gd = files_snapshot(self.proj), gitdir_snapshot(self.proj)
        antes = (otra / ".git").read_bytes()
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(otra), SHA256)
        self.assertIn("otro repositorio", str(cm.exception))
        self.assertEqual((otra / ".git").read_bytes(), antes)
        self.assertEqual(files_snapshot(self.proj), archivos)
        self.assertEqual(gitdir_snapshot(self.proj), gd)

    @unittest.skipUnless(git_version() >= (2, 45), "git sin reftable")
    def test_branches_kept_in_another_format(self):
        proj = self.tmp / "reftable"
        proj.mkdir()
        git(proj, "init", "-q", "--ref-format=reftable", "--object-format=sha1")
        self.proj = proj
        self.refuses("formato")

    def test_another_publication_converting_the_same_folder(self):
        with interlock.hold(str(self.proj / ".git" / LOCK_NAME)):
            self.refuses("Otra publicación", "No he tocado nada")

    def test_leftovers_of_an_unfinished_conversion(self):
        (self.proj / ".git" / (WORK_PREFIX + "x")).mkdir()
        archivos, gd = files_snapshot(self.proj), gitdir_snapshot(self.proj)
        with self.assertRaises(StepError) as cm:
            convert(self.git, str(self.proj), SHA256)
        self.assertIn("sin terminar", str(cm.exception))
        self.assertEqual(files_snapshot(self.proj), archivos)
        self.assertEqual(gitdir_snapshot(self.proj), gd)


# ------------------------------------------------------------------ #
#  5. Un fallo a mitad lo deja todo como estaba                       #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class RollbackTests(Case):

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        rich_repo(self.proj)
        (self.proj / ".git" / "FETCH_HEAD").write_text(
            git(self.proj, "rev-parse", "HEAD").strip() + "\t\tbranch 'main'\n",
            encoding="utf-8")
        self.files = files_snapshot(self.proj)
        self.gitdir = gitdir_snapshot(self.proj)

    def fails_cleanly(self, **patches) -> str:
        with contextlib.ExitStack() as pila:
            for nombre, valor in patches.items():
                pila.enter_context(mock.patch.object(convertformat, nombre,
                                                     valor))
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(self.proj), SHA256)
        self.assert_untouched(self.proj, self.files, self.gitdir)
        self.assertEqual(local_format(self.git, str(self.proj)), SHA1)
        return str(cm.exception)

    def test_a_failure_at_every_single_move(self):
        movimientos = self.count_moves(self.proj)
        real = convertformat._move
        for fallo in range(1, movimientos + 1):
            with self.subTest(movimiento=fallo):
                cuenta = [0]

                def mueve(src, dst, fallo=fallo, cuenta=cuenta):
                    cuenta[0] += 1
                    if cuenta[0] == fallo:
                        raise PermissionError("retenido por otro programa")
                    real(src, dst)
                mensaje = self.fails_cleanly(_move=mueve)
                self.assertIn("exactamente como estaba", mensaje)

    def test_a_failure_writing_the_configuration(self):
        def falla(git, gd, target):
            raise StepError("No pude actualizar la configuración")
        self.fails_cleanly(_set_format_config=falla)

    def test_a_failure_rebuilding_the_index(self):
        with failing_git(["read-tree"], code=128):
            self.fails_cleanly()

    def test_a_failure_restoring_the_marks(self):
        def falla(git, folder, flags):
            raise StepError("no pude conservar las marcas")
        self.fails_cleanly(_restore_flags=falla)

    def test_a_failure_rebuilding_the_stash_list(self):
        with failing_git(["stash", "store"], code=128):
            self.fails_cleanly()

    def test_a_failure_in_the_last_check(self):
        def falla(git, folder, target, head, total):
            raise StepError("el índice no quedó igual")
        self.fails_cleanly(_check_result=falla)

    def test_a_failure_exporting(self):
        def falla(git, folder, new_repo, log):
            raise StepError("No pude pasar el historial")
        self.fails_cleanly(_export_import=falla)

    def test_an_import_that_does_not_match_is_caught(self):
        """Si al repositorio nuevo le llegara algo distinto (un commit de
        más), la comprobación lo ve antes de cambiar nada."""
        real = convertformat._export_import

        def con_extra(git, folder, new_repo, log):
            real(git, folder, new_repo, log)
            vacio = subprocess.run(
                ["git", f"--git-dir={new_repo}", "hash-object", "-t", "tree",
                 "-w", "--stdin"], input=b"", capture_output=True,
                check=True).stdout.decode().strip()
            extra = subprocess.run(
                ["git", "-c", "user.name=x", "-c", "user.email=x@y",
                 "-c", "commit.gpgsign=false", f"--git-dir={new_repo}",
                 "commit-tree", vacio, "-p", "refs/heads/otra", "-m",
                 "intruso"], capture_output=True, check=True
            ).stdout.decode().strip()
            subprocess.run(["git", f"--git-dir={new_repo}", "update-ref",
                            "refs/heads/otra", extra], check=True)
        mensaje = self.fails_cleanly(_export_import=con_extra)
        self.assertIn("No he tocado nada", mensaje)

    def test_an_unexpected_error_is_not_hidden_after_undoing(self):
        def revienta(git, folder, target, head, total):
            raise KeyboardInterrupt()
        with mock.patch.object(convertformat, "_check_result", revienta):
            with self.assertRaises(KeyboardInterrupt):
                convert(self.git, str(self.proj), SHA256)
        self.assert_untouched(self.proj, self.files, self.gitdir)


# ------------------------------------------------------------------ #
#  6. Un corte a mitad se deshace la próxima vez                      #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class CrashTests(Case):

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        rich_repo(self.proj)
        self.files = files_snapshot(self.proj)
        self.gitdir = gitdir_snapshot(self.proj)
        self.refs = refs_of(self.proj)

    @contextlib.contextmanager
    def power_cut(self, **patches) -> Iterator[None]:
        """Lo que se pase en `patches` lanza Killed en su momento, y nadie
        deshace nada (como si el proceso muriera ahí)."""
        def sin_deshacer(state, gd, journal=None):
            raise Killed()
        with contextlib.ExitStack() as pila:
            pila.enter_context(mock.patch.object(convertformat, "_undo",
                                                 sin_deshacer))
            for nombre, valor in patches.items():
                pila.enter_context(mock.patch.object(convertformat, nombre,
                                                     valor))
            with self.assertRaises(Killed):
                convert(self.git, str(self.proj), SHA256)
            yield

    def recovers(self, folder=None) -> None:
        folder = folder or self.proj
        avisos = []
        self.assertTrue(finish_interrupted(
            self.git, str(folder), lambda t, tag="dim": avisos.append(t)))
        self.assertTrue(any("a medias" in a for a in avisos))
        self.assert_untouched(folder, self.files, self.gitdir)
        self.assertEqual(refs_of(folder), self.refs)
        self.assertFalse(finish_interrupted(self.git, str(folder)))

    def test_a_cut_around_every_single_move(self):
        real = convertformat._move
        movimientos = self.count_moves(self.proj)
        for corte in range(1, movimientos + 1):
            for despues in (False, True):
                with self.subTest(movimiento=corte, ya_movido=despues):
                    cuenta = [0]

                    def mueve(src, dst, corte=corte, despues=despues,
                              cuenta=cuenta):
                        cuenta[0] += 1
                        if cuenta[0] == corte:
                            if despues:
                                real(src, dst)
                            raise Killed()
                        real(src, dst)
                    with self.power_cut(_move=mueve):
                        pass
                    self.recovers()

    def cut_after(self, nombre: str) -> None:
        real = getattr(convertformat, nombre)

        def y_se_corta(*args, **kw):
            real(*args, **kw)
            raise Killed()
        with self.power_cut(**{nombre: y_se_corta}):
            # A medias, git ni siquiera tiene por qué entender el
            # repositorio: los archivos siguen intactos igualmente.
            self.assertEqual(files_snapshot(self.proj), self.files)
        self.recovers()

    def test_a_cut_after_writing_the_configuration(self):
        self.cut_after("_set_format_config")

    def test_a_cut_after_rebuilding_the_stash_list(self):
        self.cut_after("_rebuild_stash")

    def test_a_cut_after_rebuilding_the_index(self):
        self.cut_after("_restore_flags")

    def test_a_cut_right_before_finishing(self):
        self.cut_after("_check_result")

    def test_a_cut_after_moving_a_detached_head(self):
        git(self.proj, "checkout", "-q", "--detach", "HEAD~1")
        self.files = files_snapshot(self.proj)
        self.gitdir = gitdir_snapshot(self.proj)
        self.refs = refs_of(self.proj)
        self.cut_after("_rebuild_stash")

    def cut_forward_at_the_end(self) -> None:
        """Un corte con todas las piezas ya cambiadas de sitio."""
        real = convertformat._check_result

        def y_se_corta(*args, **kw):
            real(*args, **kw)
            raise Killed()
        with self.power_cut(_check_result=y_se_corta):
            pass

    def test_a_cut_while_undoing_is_finished_next_time(self):
        """Deshacer también se apunta paso a paso: si se corta a mitad, la
        próxima vez sigue desde ahí. Deshacer dos veces lo mismo mandaría
        los objetos de siempre a la carpeta de trabajo, que se borra."""
        real = convertformat._move
        movimientos = self.count_moves(self.proj)
        for corte in range(1, movimientos + 1):
            for despues in (False, True):
                with self.subTest(vuelta=corte, ya_devuelta=despues):
                    self.cut_forward_at_the_end()
                    cuenta = [0]

                    def mueve(src, dst, corte=corte, despues=despues,
                              cuenta=cuenta):
                        cuenta[0] += 1
                        if cuenta[0] == corte:
                            if despues:
                                real(src, dst)
                            raise Killed()
                        real(src, dst)
                    with mock.patch.object(convertformat, "_move", mueve):
                        with self.assertRaises(Killed):
                            finish_interrupted(self.git, str(self.proj))
                    self.assertEqual(files_snapshot(self.proj), self.files)
                    self.recovers()

    def test_a_cut_after_undoing_but_before_cleaning_up(self):
        """Todo devuelto a su sitio, y el corte llega al recoger: la
        próxima vez no queda nada que devolver (y no se devuelve nada)."""
        self.cut_forward_at_the_end()
        real = shutil.rmtree

        def recoge(path, *args, **kw):
            if WORK_PREFIX in str(path):
                raise Killed()
            return real(path, *args, **kw)
        with mock.patch.object(convertformat.shutil, "rmtree", recoge):
            with self.assertRaises(Killed):
                finish_interrupted(self.git, str(self.proj))
        self.recovers()

    def test_a_rollback_that_cannot_finish_is_finished_next_time(self):
        """Si al deshacer un fallo algo retiene una pieza, se dice, se deja
        el diario y la próxima vez se termina."""
        movimientos = self.count_moves(self.proj)
        real = convertformat._move
        cuenta = [0]

        def mueve(src, dst):
            cuenta[0] += 1
            if cuenta[0] == movimientos + 2:          # la segunda vuelta
                raise PermissionError("retenido por otro programa")
            real(src, dst)

        def falla(*args, **kw):
            raise StepError("el índice no quedó igual que el último commit")
        with mock.patch.object(convertformat, "_move", mueve), \
                mock.patch.object(convertformat, "_check_result", falla):
            with self.assertRaises(StepError) as cm:
                convert(self.git, str(self.proj), SHA256)
        self.assertIn("lo terminaré de deshacer", str(cm.exception))
        self.assertEqual(files_snapshot(self.proj), self.files)
        self.recovers()

    def test_a_cut_when_everything_was_done(self):
        """Con todo hecho y solo quedando recoger: la próxima vez se recoge
        y se queda convertido."""
        real = convertformat._drop_temp_refs
        cuenta = [0]

        def recoge(git, folder):
            cuenta[0] += 1
            if cuenta[0] == 2:          # la de después del cambio
                raise Killed()
            real(git, folder)
        with self.power_cut(_drop_temp_refs=recoge):
            pass
        self.assertEqual(len(self.leftovers(self.proj)), 1)
        self.assertFalse(finish_interrupted(self.git, str(self.proj)))
        self.assertEqual(self.leftovers(self.proj), [])
        self.assertEqual(local_format(self.git, str(self.proj)), SHA256)
        self.assertEqual(files_snapshot(self.proj), self.files)
        self.assertEqual(git(self.proj, "for-each-ref", "refs/gitpush/"), "")
        self.assertEqual(sorted(refs_of(self.proj)),
                         sorted(converted(self.refs)))

    def test_a_cut_then_the_project_folder_is_moved(self):
        """El diario guarda rutas relativas a .git: se deshace igual en la
        carpeta nueva."""
        real = convertformat._move
        corte = self.count_moves(self.proj) - 1     # ya llegando lo nuevo
        cuenta = [0]

        def mueve(src, dst):
            cuenta[0] += 1
            if cuenta[0] == corte:
                raise Killed()
            real(src, dst)
        with self.power_cut(_move=mueve):
            pass
        nueva = self.tmp / "en otro sitio"
        shutil.move(str(self.proj), str(nueva))
        self.recovers(nueva)

    def test_a_cut_blocks_a_new_conversion_until_undone(self):
        real = convertformat._move
        cuenta = [0]

        def mueve(src, dst):
            cuenta[0] += 1
            if cuenta[0] == 2:
                raise Killed()
            real(src, dst)
        with self.power_cut(_move=mueve):
            pass
        with self.assertRaises(StepError):
            convert(self.git, str(self.proj), SHA256)
        self.recovers()

    def test_leftovers_without_a_diary_changed_nothing(self):
        """El diario se escribe ANTES del primer cambio: sin él, solo hay
        que recoger (y quitar las referencias temporales, si quedaron)."""
        resto = self.proj / ".git" / (WORK_PREFIX + "20260101-000000")
        (resto / "nuevo").mkdir(parents=True)
        (resto / "nuevo" / "basura").write_bytes(b"x")
        git(self.proj, "update-ref", convertformat.DETACHED_REF, "HEAD")
        git(self.proj, "update-ref", convertformat.STASH_PREFIX + "0000",
            "HEAD")
        self.assertFalse(finish_interrupted(self.git, str(self.proj)))
        self.assertFalse(resto.exists())
        self.assertEqual(git(self.proj, "for-each-ref", "refs/gitpush/"), "")
        self.assertEqual(files_snapshot(self.proj), self.files)
        self.assertEqual(refs_of(self.proj), self.refs)


# ------------------------------------------------------------------ #
#  7. El diario y el cerrojo                                          #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class JournalAndLockTests(Case):

    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proyecto"
        init_repo(self.proj, object_format=SHA1)
        (self.proj / "a.txt").write_text("a\n", encoding="utf-8")
        commit_all(self.proj, "uno")

    def leftover_with(self, diario: str) -> Path:
        resto = self.proj / ".git" / (WORK_PREFIX + "manipulado")
        resto.mkdir()
        (resto / convertformat.JOURNAL).write_text(diario, encoding="utf-8")
        return resto

    def test_a_tampered_diary_cannot_move_anything_from_outside(self):
        victima = self.tmp / "victima.txt"
        victima.write_text("no me toques\n", encoding="utf-8")
        dentro = self.proj / "dentro.txt"
        dentro.write_text("tampoco\n", encoding="utf-8")
        archivos = files_snapshot(self.proj)
        for origen in ("../../victima.txt", str(victima), "../dentro.txt"):
            with self.subTest(origen=origen):
                diario = (
                    '{"version": 1, "fase": "cambiando", "respaldo": '
                    f'"{BACKUP_PREFIX}x", "movimientos": [["robado", '
                    f'{origen!r}]], "hechos": 1, "config_tocada": false, '
                    '"head_tocada": false, "creados": []}'
                ).replace("'", '"')
                resto = self.leftover_with(diario)
                self.assertFalse(finish_interrupted(self.git, str(self.proj)))
                self.assertFalse(resto.exists())
                self.assertEqual(victima.read_text(encoding="utf-8"),
                                 "no me toques\n")
                self.assertEqual(files_snapshot(self.proj), archivos)

    def test_a_broken_repository_without_a_diary_is_not_guessed(self):
        """Sin diario válido y con el repositorio a medias (algo de fuera
        lo tocó): no se adivina ni se borra nada."""
        resto = self.leftover_with("{esto no es json")
        objetos = self.proj / ".git" / "objects"
        apartado = self.proj / ".git" / (BACKUP_PREFIX + "sha1-x")
        apartado.mkdir()
        shutil.move(str(objetos), str(apartado / "objects"))
        with self.assertRaises(StepError) as cm:
            finish_interrupted(self.git, str(self.proj))
        self.assertIn("no la borres", str(cm.exception))
        self.assertTrue(resto.exists())
        self.assertTrue((apartado / "objects").is_dir())

    def test_finishing_waits_for_a_conversion_in_progress(self):
        resto = self.leftover_with("{}")
        with interlock.hold(str(self.proj / ".git" / LOCK_NAME)):
            with self.assertRaises(StepError) as cm:
                finish_interrupted(self.git, str(self.proj))
        self.assertIn("Otra publicación", str(cm.exception))
        self.assertTrue(resto.exists())

    def test_nothing_to_finish_is_cheap_and_silent(self):
        with mock.patch.object(Git, "run", side_effect=AssertionError):
            self.assertFalse(finish_interrupted(self.git, str(self.proj)))
            self.assertFalse(finish_interrupted(self.git,
                                                str(self.tmp / "no-existe")))

    def test_the_lock_is_exclusive_and_released(self):
        ruta = str(self.tmp / "cerrojo")
        with interlock.hold(ruta):
            with self.assertRaises(interlock.Busy):
                with interlock.hold(ruta):
                    pass
        with interlock.hold(ruta):
            pass
        self.assertTrue(os.path.exists(ruta))


if __name__ == "__main__":
    unittest.main()
