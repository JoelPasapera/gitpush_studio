# -*- coding: utf-8 -*-
"""Clonar y poner al día descargas: nunca se borra lo que ya había.

Antes se clonaba directamente en la carpeta de destino y, si algo fallaba
o se pulsaba «Detener», se «limpiaba» borrando esa carpeta entera. Ningún
test ejecutaba ese borrado. Si en el destino había aparecido algo
mientras tanto (otra descarga con el mismo nombre, o un archivo tuyo), se
iba con lo demás.

Ahora se clona en una carpeta temporal al lado y solo al terminar se pone
en su sitio. Lo único que se borra tras un fallo es esa carpeta temporal,
que es nuestra. Aquí se exige:

  · un fallo o un «Detener» no dejan nada: ni media copia ni temporales;
  · lo que hubiera en el destino (o apareciera a mitad) queda intacto;
  · dos repositorios con el mismo nombre nunca se pisan;
  · el token no aparece ni en la orden ni en los mensajes;
  · poner al día se aparta ante cualquier cosa rara, sin tocar nada.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

from tests.gitenv import (HAVE_GIT, as_git_writes, clone, commit_all,
                          failing_git, git, init_bare, init_repo)
from tests.test_backups import snapshot, write

from gitpush_studio.core import git as git_module
from gitpush_studio.core import snapshot as snapshot_module
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import (MODE_CLONE, MODE_SNAPSHOT,
                                     ON_EXISTS_UPDATE, BulkCloner, Git,
                                     clone_repo, update_clone)


class CloneCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = self.tmp / "descargas"
        self.base.mkdir()
        self.destino = self.base / "proyecto"

    def leftovers(self) -> List[str]:
        return sorted(p.name for p in self.base.iterdir()
                      if ".clonando-" in p.name or ".descargando-" in p.name)

    def pending(self, copia: Path) -> str:
        """Lo que `git status` ve pendiente en una copia que ha hecho la
        APLICACIÓN, preguntado como pregunta ella: con la configuración
        de git tal cual. (El `git` de las pruebas fuerza los finales de
        línea de siempre, y con los de Windows vería cambiado todo lo que
        la aplicación acaba de clonar.)"""
        estado = Git().run(["status", "--porcelain"], cwd=str(copia),
                           echo=False)
        return estado.stdout

    def source(self, nombre: str, archivos: Dict[str, str]) -> str:
        """Un repositorio «en GitHub» (local) con esos archivos."""
        origen = self.tmp / f"origen-{nombre}"
        init_repo(origen)
        for rel, texto in archivos.items():
            write(origen, rel, texto)
        commit_all(origen, "primero")
        bare = init_bare(self.tmp, f"remoto-{nombre}")
        git(origen, "push", "-q", bare, "main")
        return bare


class FakeClone:
    """Un `git` que «clona» como se le diga, sin red ni git de verdad."""

    def __init__(self, code: int = 0, output: str = "",
                 during: Optional[object] = None,
                 raises: Optional[Exception] = None) -> None:
        self.code = code
        self.output = output
        self.during = during
        self.raises = raises
        self.calls: List[dict] = []

    def _clone(self, args: List[str], env_extra: Optional[dict]) -> None:
        self.calls.append({"args": list(args), "env": dict(env_extra or {})})
        donde = Path(args[-1])
        # Lo que git habría escrito hasta ese momento.
        (donde / ".git").mkdir(parents=True, exist_ok=True)
        (donde / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (donde / "a-medias.txt").write_text("parte de la copia\n", encoding="utf-8")
        if self.during is not None:
            self.during()
        if self.raises is not None:
            raise self.raises

    def run(self, args: List[str], cwd: Optional[str] = None,
            check: bool = True, timeout: Optional[float] = None,
            env_extra: Optional[dict] = None, echo: bool = True,
            register: Optional[object] = None):
        self._clone(args, env_extra)
        return subprocess.CompletedProcess(args, self.code, "",
                                           self.output.replace(
                                               "{donde}", args[-1]))

    def stream(self, args: List[str], cwd: str, on_line: object,
               timeout: float = 1800, env_extra: Optional[dict] = None,
               register: Optional[object] = None) -> int:
        self._clone(args, env_extra)
        for linea in self.output.replace("{donde}", args[-1]).splitlines():
            on_line(linea)
        return self.code


# ------------------------------------------------------------------ #
#  Clonar                                                             #
# ------------------------------------------------------------------ #
class CloningNeverDeletes(CloneCase):

    def test_a_failed_clone_leaves_nothing_behind(self):
        falso = FakeClone(128, "fatal: repository not found")
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino)
        self.assertEqual(estado, "fail")
        self.assertIn("no encontrado", error)
        self.assertFalse(self.destino.exists())
        self.assertEqual(os.listdir(self.base), [])

    def test_an_empty_folder_that_was_there_is_still_there_and_empty(self):
        self.destino.mkdir()
        falso = FakeClone(128, "fatal: repository not found")
        self.assertEqual(clone_repo(falso, "https://github.com/a/b.git",
                                    self.destino)[0], "fail")
        self.assertEqual(os.listdir(self.base), ["proyecto"])
        self.assertEqual(os.listdir(self.destino), [])

    def test_a_folder_with_something_in_it_is_not_even_tried(self):
        write(self.destino, "mio.txt", "MÍO\n")
        falso = FakeClone(0)
        self.assertEqual(clone_repo(falso, "https://github.com/a/b.git",
                                    self.destino),
                         ("skip", 0.0, "ya existía"))
        self.assertEqual(falso.calls, [])
        self.assertEqual(snapshot(self.base), {"proyecto/mio.txt":
                                               snapshot(self.base)[
                                                   "proyecto/mio.txt"]})

    def test_what_appears_there_during_a_failed_clone_is_not_deleted(self):
        def aparece() -> None:
            write(self.destino, "mio.txt", "MÍO, puesto a mitad\n")
        falso = FakeClone(128, "fatal: early EOF", during=aparece)
        estado, _, _ = clone_repo(falso, "https://github.com/a/b.git",
                                  self.destino, retries=0)
        self.assertEqual(estado, "fail")
        self.assertEqual((self.destino / "mio.txt").read_bytes(),
                         "MÍO, puesto a mitad\n".encode("utf-8"))
        self.assertEqual(os.listdir(self.destino), ["mio.txt"])
        self.assertEqual(self.leftovers(), [])

    def test_what_appears_there_during_a_good_clone_is_respected(self):
        def aparece() -> None:
            write(self.destino, "mio.txt", "MÍO, puesto a mitad\n")
        falso = FakeClone(0, during=aparece)
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino)
        self.assertEqual(estado, "fail")
        self.assertIn("dejó de estar vacía", error)
        self.assertEqual(os.listdir(self.destino), ["mio.txt"])
        self.assertEqual(self.leftovers(), [])

    def test_a_clone_that_blows_up_leaves_nothing_behind(self):
        falso = FakeClone(raises=StepError("El comando tardó demasiado: "
                                           "git clone\nmás detalle"))
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino)
        self.assertEqual((estado, error),
                         ("fail", "El comando tardó demasiado: git clone"))
        self.assertEqual(os.listdir(self.base), [])

    def test_what_is_shown_names_the_real_folder_not_the_temporary_one(self):
        vistas: List[str] = []
        falso = FakeClone(128, "Cloning into '{donde}'...\n"
                               "fatal: unable to access '{donde}': raro")
        estado, _, error = clone_repo(
            falso, "https://github.com/a/b.git", self.destino,
            on_line=vistas.append, retries=0)
        self.assertEqual(estado, "fail")
        for texto in vistas + [error]:
            self.assertNotIn(".clonando-", texto)
        self.assertEqual(vistas[0], f"Cloning into '{self.destino}'...")
        self.assertIn("--progress", falso.calls[0]["args"])
        # Sin nadie mirando, lo mismo.
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino, retries=0)
        self.assertNotIn(".clonando-", error)
        self.assertNotIn("--progress", falso.calls[1]["args"])

    def test_the_token_is_in_the_environment_and_never_in_what_is_shown(self):
        token = "ghp_unTokenDePrueba123"
        falso = FakeClone(128, f"fatal: could not read from "
                               f"https://x:{token}@github.com/a/b.git")
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino, token=token, retries=0)
        self.assertEqual(estado, "fail")
        self.assertNotIn(token, error)
        self.assertNotIn(token, " ".join(falso.calls[0]["args"]))
        self.assertIn("AUTHORIZATION",
                      "".join(falso.calls[0]["env"].values()))

    def test_a_shallow_clone_asks_only_for_the_tip(self):
        falso = FakeClone(0)
        self.assertEqual(clone_repo(falso, "https://github.com/a/b.git",
                                    self.destino, shallow=True)[0], "ok")
        self.assertEqual(falso.calls[0]["args"][:4],
                         ["clone", "--depth", "1", "--single-branch"])
        self.assertTrue((self.destino / "a-medias.txt").is_file())
        self.assertEqual(self.leftovers(), [])

    def test_unless_asked_it_clones_the_whole_history(self):
        url = "https://github.com/a/b.git"
        falso = FakeClone(0)
        self.assertEqual(clone_repo(falso, url, self.destino)[0], "ok")
        orden = falso.calls[0]["args"]
        self.assertEqual(orden[:2], ["clone", url])
        self.assertEqual(len(orden), 3)        # clone, la URL y la carpeta

    def test_missing_folders_above_the_destination_are_created(self):
        hondo = self.base / "nueva" / "mas" / "proyecto"
        falso = FakeClone(0)
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      hondo)
        self.assertEqual(estado, "ok", error)
        self.assertTrue((hondo / "a-medias.txt").is_file())
        self.assertEqual(os.listdir(hondo.parent), ["proyecto"])

    def test_the_reason_is_told_with_or_without_a_system_message(self):
        casos = [(OSError(28, "No queda espacio"), "No queda espacio"),
                 (OSError("fallo sin número"), "fallo sin número")]
        for fallo, texto in casos:
            with self.subTest(texto=texto):
                with mock.patch.object(git_module.tempfile, "mkdtemp",
                                       side_effect=fallo):
                    estado, _, error = clone_repo(
                        FakeClone(0), "https://github.com/a/b.git",
                        self.destino)
                self.assertEqual((estado, error), (
                    "fail", f"no puedo usar la carpeta de destino: {texto}"))
                with mock.patch.object(snapshot_module, "_rename",
                                       side_effect=fallo):
                    estado, _, error = clone_repo(
                        FakeClone(0), "https://github.com/a/b.git",
                        self.destino)
                self.assertEqual((estado, error), (
                    "fail", f"no pude dejar la copia en su sitio: {texto}"))
                self.assertEqual(os.listdir(self.base), [])

    def test_the_error_is_classified_also_when_someone_is_watching(self):
        vistas: List[str] = []
        falso = FakeClone(128, "remote: Repository not found.")
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.destino, on_line=vistas.append)
        self.assertEqual(estado, "fail")
        self.assertIn("Repositorio no encontrado", error)
        self.assertEqual(vistas, ["remote: Repository not found."])

    def test_a_destination_that_cannot_be_prepared_is_explained(self):
        write(self.base, "archivo", "soy un archivo\n")
        falso = FakeClone(0)
        estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                      self.base / "archivo" / "proyecto")
        self.assertEqual(estado, "fail")
        self.assertIn("no puedo usar la carpeta de destino", error)
        self.assertEqual(falso.calls, [])
        self.assertEqual((self.base / "archivo").read_bytes(),
                         b"soy un archivo\n")

    def test_if_it_cannot_be_put_in_place_the_temporary_copy_goes(self):
        falso = FakeClone(0)
        with mock.patch.object(snapshot_module, "_rename",
                               side_effect=OSError(5, "Error de E/S")):
            estado, _, error = clone_repo(falso, "https://github.com/a/b.git",
                                          self.destino)
        self.assertEqual(estado, "fail")
        self.assertIn("no pude dejar la copia en su sitio", error)
        self.assertIn("Error de E/S", error)
        self.assertEqual(os.listdir(self.base), [])


class RemovingOurTemporaryFolder(CloneCase):

    def test_read_only_files_inside_do_not_stop_it(self):
        # En Windows git deja sus paquetes de solo lectura y borrarlos da
        # «acceso denegado» hasta que se les quita esa marca.
        carpeta = self.base / ".proyecto.clonando-abc"
        write(carpeta, ".git/objects/pack/paquete.pack", "datos")
        write(carpeta, "normal.txt", "x")
        real = os.unlink
        negados: List[str] = []

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            nombre = os.path.basename(os.fspath(ruta))
            if nombre == "paquete.pack" and nombre not in negados:
                negados.append(nombre)
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            snapshot_module.remove_tree(carpeta)
        self.assertEqual(negados, ["paquete.pack"])
        self.assertFalse(carpeta.exists())

    def test_what_still_cannot_be_removed_is_left_without_raising(self):
        carpeta = self.base / ".proyecto.clonando-abc"
        write(carpeta, "terco.txt", "x")
        write(carpeta, "docil.txt", "x")
        real = os.unlink

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.path.basename(os.fspath(ruta)) == "terco.txt":
                raise PermissionError(13, "Acceso denegado")
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            snapshot_module.remove_tree(carpeta)
        self.assertEqual(os.listdir(carpeta), ["terco.txt"])


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class CloningForReal(CloneCase):

    def test_a_real_clone_lands_whole_and_is_a_working_repository(self):
        remoto = self.source("uno", {"a.txt": "A\n", "dir/b.txt": "B\n"})
        write(self.tmp / "origen-uno", "a.txt", "A segunda\n")
        commit_all(self.tmp / "origen-uno", "segundo")
        git(self.tmp / "origen-uno", "push", "-q", remoto, "main")
        estado, _, error = clone_repo(Git(), remoto, self.destino)
        self.assertEqual(estado, "ok", error)
        # Entera: con todo su historial, no solo la punta.
        self.assertFalse(Git().is_shallow(self.destino))
        self.assertEqual(git(self.destino, "rev-list", "--count",
                             "HEAD").strip(), "2")
        # Los mismos archivos que el origen, con los finales de línea que
        # git ponga en este equipo, y sin nada pendiente.
        self.assertEqual(sorted(snapshot(self.destino)),
                         ["a.txt", "dir/b.txt"])
        self.assertEqual((self.destino / "a.txt").read_bytes(),
                         as_git_writes("A segunda\n"))
        self.assertEqual((self.destino / "dir" / "b.txt").read_bytes(),
                         as_git_writes("B\n"))
        self.assertEqual(self.pending(self.destino), "")
        self.assertEqual(git(self.destino, "remote", "get-url",
                             "origin").strip(), remoto)
        self.assertEqual(os.listdir(self.base), ["proyecto"])
        # Y se puede seguir trabajando con ella: poner al día funciona.
        self.assertEqual(update_clone(Git(), self.destino, "main")[0],
                         "uptodate")

    def test_a_real_failure_leaves_nothing_behind(self):
        estado, _, error = clone_repo(Git(), str(self.tmp / "no-existe"),
                                      self.destino, retries=0)
        self.assertEqual(estado, "fail")
        # El motivo es el que da git, clasificado; no «falló la orden».
        self.assertNotIn("Falló: git", error)
        self.assertTrue(error.startswith("Falló la clonación. Última línea: "
                                         "fatal:") or "no encontrado" in error,
                        error)
        self.assertEqual(os.listdir(self.base), [])

    def test_two_repositories_with_the_same_name_never_destroy_each_other(self):
        uno = self.source("uno", {"de-uno.txt": "1\n"})
        dos = self.source("dos", {"de-dos.txt": "2\n"})
        repos = [{"name": "proyecto", "clone_url": uno, "private": False,
                  "owner": "ana", "default_branch": "main"},
                 {"name": "proyecto", "clone_url": dos, "private": False,
                  "owner": "empresa", "default_branch": "main"}]
        for _ in range(5):
            if self.destino.exists():
                shutil.rmtree(self.destino)
            resumen = BulkCloner(workers=2).run(
                repos, self.base, False, "", lambda evento, datos: None)
            self.assertEqual(resumen["ok"], 1, resumen)
            self.assertEqual(resumen["ok"] + resumen["skip"]
                             + resumen["fail"], 2, resumen)
            # Queda UNA copia, entera y sana, de uno de los dos.
            archivos = sorted(snapshot(self.destino))
            self.assertIn(archivos, (["de-uno.txt"], ["de-dos.txt"]))
            self.assertEqual(self.pending(self.destino), "")
            self.assertEqual(self.leftovers(), [])

    def test_a_clone_stopped_halfway_leaves_nothing_behind(self):
        remoto = self.source("uno", {"a.txt": "A\n"})
        procesos: List[subprocess.Popen] = []
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:1] == ["clone"]:
                # Git ya ha creado la carpeta y entonces lo matan.
                (Path(args[-1]) / ".git").mkdir(parents=True)
                (Path(args[-1]) / ".git" / "a-medias").write_text("x", encoding="utf-8")
                return subprocess.CompletedProcess(args, -9, "", "")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            estado, _, _ = clone_repo(Git(), remoto, self.destino,
                                      register=procesos.append, retries=0)
        self.assertEqual(estado, "fail")
        self.assertEqual(os.listdir(self.base), [])


# ------------------------------------------------------------------ #
#  Poner al día                                                       #
# ------------------------------------------------------------------ #
@unittest.skipUnless(HAVE_GIT, "git no disponible")
class UpdatingStepsAside(CloneCase):

    def setUp(self) -> None:
        super().setUp()
        self.remoto = self.source("uno", {"a.txt": "v1\n"})
        self.origen = self.tmp / "origen-uno"
        self.copia = Path(clone(self.remoto, self.destino))
        self.git = Git()

    def publish_change(self, texto: str = "v2\n") -> None:
        write(self.origen, "a.txt", texto)
        commit_all(self.origen, "cambio")
        git(self.origen, "push", "-q", self.remoto, "main")

    def assert_left_alone(self, resultado: tuple, estado: str,
                          motivo: str, antes: dict) -> None:
        self.assertEqual(resultado[0], estado, resultado)
        self.assertIn(motivo, resultado[2])
        self.assertEqual(snapshot(self.copia), antes)

    def test_a_branch_name_that_is_not_one_is_refused(self):
        self.publish_change()
        antes = snapshot(self.copia)
        for rama in ("-x", "a..b", "--upload-pack=x"):
            with self.subTest(rama=rama):
                self.assert_left_alone(
                    update_clone(self.git, self.copia, rama), "fail",
                    "no tiene un nombre válido", antes)

    def test_a_detached_head_is_left_alone(self):
        self.publish_change()
        git(self.copia, "checkout", "-q", "--detach")
        antes = snapshot(self.copia)
        self.assert_left_alone(update_clone(self.git, self.copia, "main"),
                               "skip", "HEAD suelto", antes)

    def test_a_copy_without_a_remote_is_left_alone(self):
        git(self.copia, "remote", "remove", "origin")
        antes = snapshot(self.copia)
        self.assert_left_alone(update_clone(self.git, self.copia, "main"),
                               "skip", "no tiene remoto configurado", antes)

    def test_a_download_that_is_not_a_commit_is_refused(self):
        self.publish_change()
        antes = snapshot(self.copia)
        real = Git.sha

        def sha(gself: Git, folder: object, ref: str = "HEAD") -> str:
            if ref.startswith("FETCH_HEAD"):
                return ""
            return real(gself, folder, ref)
        with mock.patch.object(Git, "sha", sha):
            resultado = update_clone(self.git, self.copia, "main")
        self.assert_left_alone(resultado, "fail", "no encontré la rama «main»",
                               antes)

    def test_without_a_tracking_branch_history_decides(self):
        # Una copia sin «origin/main» (clonada de otra forma): se sabe que
        # está intacta si lo suyo es un antepasado de lo nuevo.
        self.publish_change()
        git(self.copia, "update-ref", "-d", "refs/remotes/origin/main")
        estado, _, mensaje = update_clone(self.git, self.copia, "main")
        self.assertEqual(estado, "ok", mensaje)
        self.assertEqual((self.copia / "a.txt").read_bytes(), b"v2\n")

    def test_without_a_tracking_branch_your_commits_still_stop_it(self):
        self.publish_change()
        git(self.copia, "update-ref", "-d", "refs/remotes/origin/main")
        write(self.copia, "mio.txt", "mío\n")
        commit_all(self.copia, "mío")
        antes = snapshot(self.copia)
        self.assert_left_alone(update_clone(self.git, self.copia, "main"),
                               "skip", "tiene commits propios", antes)

    def test_a_git_that_fails_is_reported_and_nothing_is_touched(self):
        self.publish_change()
        antes = snapshot(self.copia)
        real = Git.run

        def run(gself: Git, args: List[str], *a: object, **kw: object):
            if args[:2] == ["reset", "--hard"]:
                raise StepError("Falló: git reset\nmás detalle")
            return real(gself, args, *a, **kw)
        with mock.patch.object(Git, "run", run):
            resultado = update_clone(self.git, self.copia, "main")
        self.assert_left_alone(resultado, "fail", "Falló: git reset", antes)
        self.assertEqual(resultado[2], "Falló: git reset")

    def test_a_reset_that_fails_is_never_reported_as_updated(self):
        # Git falla al dejar la carpeta como la versión nueva (un archivo
        # bloqueado, el disco lleno): no se puede decir «actualizado».
        self.publish_change()
        antes = snapshot(self.copia)
        with failing_git(["reset", "--hard"]):
            resultado = update_clone(self.git, self.copia, "main")
        self.assert_left_alone(resultado, "fail", "Falló: git reset", antes)

    def test_a_download_that_fails_gives_gits_reason(self):
        self.publish_change()
        antes = snapshot(self.copia)
        vistas: List[List[str]] = []
        for salida in ({"stderr": "remote: Repository not found."},
                       {"stdout": "remote: Repository not found."}):
            with self.subTest(salida=salida):
                with failing_git(["fetch"], 128, seen=vistas, **salida):
                    resultado = update_clone(self.git, self.copia, "main")
                self.assert_left_alone(resultado, "fail",
                                       "Repositorio no encontrado", antes)
        # Se pide la rama por su nombre completo (una etiqueta «main» no
        # puede colarse), a la dirección del remoto.
        self.assertEqual(vistas[0], ["fetch", self.remoto, "refs/heads/main"])

    def test_a_refused_update_does_not_poison_the_next_ones(self):
        # Un archivo tuyo en medio impide actualizar. Antes, ese intento
        # dejaba movida la marca de «lo último descargado», y desde
        # entonces la copia parecía tener «commits propios» para siempre.
        for superficial in (False, True):
            with self.subTest(superficial=superficial):
                copia = self.base / f"copia-{superficial}"
                orden = ["clone", "-q"] + (["--depth", "1"] if superficial
                                           else [])
                # «file://» para que la copia superficial lo sea de verdad.
                git(self.base, *orden, Path(self.remoto).as_uri(), str(copia))
                self.publish_change(f"v-{superficial}\n")
                write(self.origen, "local.env", "de GitHub\n")
                commit_all(self.origen, "trae un .env")
                git(self.origen, "push", "-q", self.remoto, "main")
                (copia / ".git" / "info" / "exclude").write_text(
                    "*.env\n", encoding="utf-8")
                write(copia, "local.env", "MÍO\n")
                for _ in range(2):
                    estado, _, motivo = update_clone(self.git, copia, "main")
                    self.assertEqual(estado, "skip", motivo)
                    self.assertIn("sobrescribiría «local.env»", motivo)
                (copia / "local.env").rename(copia / "mio.env")
                estado, _, motivo = update_clone(self.git, copia, "main")
                self.assertEqual(estado, "ok", motivo)
                self.assertEqual((copia / "a.txt").read_bytes(),
                                 as_git_writes(f"v-{superficial}\n"))
                self.assertEqual((copia / "mio.env").read_bytes(),
                                 "MÍO\n".encode("utf-8"))
                self.assertEqual(self.git.is_shallow(copia), superficial)
                self.assertEqual(update_clone(self.git, copia, "main")[0],
                                 "uptodate")
                (self.origen / "local.env").unlink()
                commit_all(self.origen, "sin el .env")
                git(self.origen, "push", "-q", self.remoto, "main")

    def test_a_copy_already_poisoned_by_an_older_version_recovers(self):
        # La marca quedó movida por una versión anterior de la aplicación:
        # la copia no tiene nada propio, y el historial lo demuestra.
        self.publish_change()
        git(self.copia, "fetch", "-q", "origin")          # mueve la marca
        estado, _, motivo = update_clone(self.git, self.copia, "main")
        self.assertEqual(estado, "ok", motivo)
        self.assertEqual((self.copia / "a.txt").read_bytes(), b"v2\n")

    def test_how_many_files_would_be_overwritten_is_told_right(self):
        (self.copia / ".git" / "info" / "exclude").write_text(
            "*.env\n", encoding="utf-8")
        for cuantos, cola in ((1, "«uno0.env», que no está en git"),
                              (3, "«tres0.env» y 2 más, que no está en git")):
            with self.subTest(cuantos=cuantos):
                nombres = [f"{'uno' if cuantos == 1 else 'tres'}{i}.env"
                           for i in range(cuantos)]
                for nombre in nombres:
                    write(self.origen, nombre, "de GitHub\n")
                commit_all(self.origen, "trae archivos")
                git(self.origen, "push", "-q", self.remoto, "main")
                for nombre in nombres:
                    write(self.copia, nombre, "MÍO\n")
                antes = snapshot(self.copia)
                resultado = update_clone(self.git, self.copia, "main")
                self.assert_left_alone(
                    resultado, "skip",
                    "la versión nueva sobrescribiría " + cola, antes)
                for nombre in nombres:
                    (self.copia / nombre).unlink()
                self.assertEqual(update_clone(self.git, self.copia,
                                              "main")[0], "ok")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class UpdatingWhatWasDownloadedAsASnapshot(CloneCase):

    def test_a_folder_without_git_is_updated_as_a_snapshot(self):
        remoto = self.source("uno", {"a.txt": "v1\n"})
        write(self.destino, "a.txt", "v1\n")
        pedidos: List[dict] = []

        def update_snapshot(owner: str, repo: str, carpeta: Path,
                            **kw: object) -> tuple:
            pedidos.append(dict(owner=owner, repo=repo, carpeta=carpeta,
                                **kw))
            return "ok", 0.1, "actualizado"
        git(self.tmp / "origen-uno", "checkout", "-q", "-b", "otra")
        write(self.tmp / "origen-uno", "en-otra.txt", "O\n")
        commit_all(self.tmp / "origen-uno", "en otra rama")
        git(self.tmp / "origen-uno", "push", "-q", remoto, "otra")
        repos = [{"name": "proyecto", "clone_url": remoto, "owner": "ana",
                  "default_branch": "main", "private": False},
                 {"name": "sin-url", "owner": "", "default_branch": ""},
                 {"name": "en-otra", "clone_url": remoto, "owner": "ana",
                  "default_branch": "otra"},
                 {"name": "sin-rama", "clone_url": remoto, "owner": "ana",
                  "default_branch": ""}]
        for nombre in ("sin-url", "en-otra", "sin-rama"):
            write(self.base / nombre, "x.txt", "x\n")
        with mock.patch.object(git_module, "update_snapshot",
                               update_snapshot):
            resumen = BulkCloner(workers=1).run(
                repos, self.base, False, "tok", lambda evento, datos: None,
                mode=MODE_CLONE, on_exists=ON_EXISTS_UPDATE)
        self.assertEqual(resumen["update"], 4, resumen)
        en_github = git(remoto, "rev-parse", "main").strip()
        primero, segundo, en_otra, sin_rama = pedidos
        # Cada uno con la versión de SU rama; sin rama, la de «main».
        self.assertEqual((en_otra["branch"], en_otra["sha_remoto"]),
                         ("otra", git(remoto, "rev-parse", "otra").strip()))
        self.assertEqual((sin_rama["branch"], sin_rama["sha_remoto"]),
                         ("", en_github))
        self.assertEqual((primero["owner"], primero["repo"],
                          primero["branch"], primero["sha_remoto"],
                          primero["token"]),
                         ("ana", "proyecto", "main", en_github, "tok"))
        self.assertEqual(primero["carpeta"], self.destino)
        # Sin dirección no se puede preguntar la versión: se pide sin ella.
        self.assertEqual((segundo["owner"], segundo["sha_remoto"]), ("", ""))

    def test_a_git_folder_asked_as_snapshot_is_updated_as_a_snapshot(self):
        remoto = self.source("uno", {"a.txt": "v1\n"})
        clone(remoto, self.destino)
        llamadas: List[str] = []
        with mock.patch.object(git_module, "update_snapshot",
                               lambda *a, **kw: (llamadas.append("foto")
                                                 or ("uptodate", 0.0, ""))), \
                mock.patch.object(git_module, "update_clone",
                                  lambda *a, **kw: (llamadas.append("git")
                                                    or ("uptodate", 0.0,
                                                        ""))):
            repo = {"name": "proyecto", "clone_url": remoto, "owner": "ana",
                    "default_branch": "main"}
            for modo in (MODE_SNAPSHOT, MODE_CLONE):
                BulkCloner(workers=1).run(
                    [repo], self.base, False, "", lambda evento, datos: None,
                    mode=modo, on_exists=ON_EXISTS_UPDATE)
        self.assertEqual(llamadas, ["foto", "git"])


if __name__ == "__main__":
    unittest.main()
