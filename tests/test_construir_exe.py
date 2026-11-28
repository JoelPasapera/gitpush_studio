# -*- coding: utf-8 -*-
"""`tools/construir_exe.py` y el flujo que publica los binarios.

Sin PyInstaller y sin construir nada de verdad (eso lo hace GitHub en
cada sistema): se comprueba la orden que se le daría a PyInstaller en
Windows, macOS y Linux, el archivo que se sube a la versión de cada uno
(con carpetas de mentira), y que el flujo de GitHub construye los tres y
solo después de que pasen las pruebas en su sistema.

Y lo que hace falta para que funcione con doble clic: que diga lo que
falta y solo lo instale si se le contesta que sí; que en Windows la
ventana espere a que se pulse Enter (también tras un error) en vez de
cerrarse sin dejar leer nada; que abra la carpeta del programa
construido; que escribir «✔» no lo tumbe en un registro en cp1252 (como
el de GitHub en Windows); y que lo generado se quede en «dist/» y
«build/», fuera de Git, sin tocar nada más.
"""

import contextlib
import ctypes
import inspect
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, Iterable, List, Optional
from unittest import mock

from tests import gitenv

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools"))

import construir_exe as ce  # noqa: E402

POSIX = os.name == "posix"
WINDOWS = os.name == "nt"


def pair_after(args: List[str], flag: str) -> List[str]:
    """Los valores que siguen a cada aparición de `flag`."""
    valores: List[str] = []
    for posicion, parte in enumerate(args[:-1]):
        if parte == flag:
            valores.append(args[posicion + 1])
    return valores


def snapshot(carpeta: Path) -> Dict[str, bytes]:
    """Cada archivo de `carpeta` (ruta relativa → bytes)."""
    contenido: Dict[str, bytes] = {}
    for ruta in sorted(carpeta.rglob("*")):
        if ruta.is_file():
            contenido[ruta.relative_to(carpeta).as_posix()] = ruta.read_bytes()
    return contenido


class TemporaryFolderTest(unittest.TestCase):
    """Una carpeta temporal por prueba, que se borra al terminar."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="binario-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------------- #
#  La orden de PyInstaller y lo que deja                                  #
# ---------------------------------------------------------------------- #
class CommandTests(unittest.TestCase):

    def test_the_same_essentials_in_every_system(self):
        for sistema in (ce.WINDOWS, ce.MACOS, ce.LINUX):
            with self.subTest(sistema=sistema):
                args = ce.orden(sistema=sistema)
                self.assertEqual(args[:3], [sys.executable, "-m",
                                            "PyInstaller"])
                self.assertIn("--windowed", args)
                self.assertEqual(pair_after(args, "--name"), [ce.NOMBRE])
                self.assertEqual(pair_after(args, "--collect-data"),
                                 ["customtkinter"])
                self.assertEqual(pair_after(args, "--exclude-module"),
                                 ["pkg_resources"])
                self.assertEqual(args[-1], str(RAIZ / "GitPushStudio.pyw"))
                self.assertNotIn("--onefile", args)

    def test_everything_generated_stays_in_dist_and_build(self):
        """Lo construido, el trabajo intermedio y la receta («.spec»), en
        las dos carpetas que Git no sube; nada suelto en el proyecto."""
        for sistema in (ce.WINDOWS, ce.MACOS, ce.LINUX):
            with self.subTest(sistema=sistema):
                args = ce.orden(sistema=sistema)
                self.assertEqual(pair_after(args, "--distpath"),
                                 [str(RAIZ / "dist")])
                self.assertEqual(pair_after(args, "--workpath"),
                                 [str(RAIZ / "build")])
                self.assertEqual(pair_after(args, "--specpath"),
                                 [str(RAIZ / "build")])

    def test_every_data_folder_goes_inside(self):
        args = ce.orden(sistema=ce.LINUX)
        datos = pair_after(args, "--add-data")
        for carpeta in ce.DATOS:
            origen = RAIZ / "gitpush_studio" / carpeta
            self.assertTrue(origen.is_dir(), carpeta)
            self.assertIn(f"{origen}{os.pathsep}gitpush_studio/{carpeta}",
                          datos)

    def test_the_icon_of_each_system(self):
        windows = pair_after(ce.orden(sistema=ce.WINDOWS), "--icon")
        macos = pair_after(ce.orden(sistema=ce.MACOS), "--icon")
        self.assertEqual(windows, [str(RAIZ / "gitpush_studio" / "assets" /
                                       "gitpush.ico")])
        self.assertEqual(macos, [str(RAIZ / "gitpush_studio" / "assets" /
                                     "gitpush.icns")])
        for icono in windows + macos:
            self.assertTrue(Path(icono).is_file(), icono)
        self.assertEqual(pair_after(ce.orden(sistema=ce.LINUX), "--icon"),
                         [])

    def test_one_file_except_on_macos(self):
        self.assertIn("--onefile", ce.orden(True, ce.WINDOWS))
        self.assertIn("--onefile", ce.orden(True, ce.LINUX))
        with self.assertRaises(ValueError):
            ce.orden(True, ce.MACOS)

    def test_the_current_system(self):
        for plataforma, esperado in (("win32", ce.WINDOWS),
                                     ("darwin", ce.MACOS),
                                     ("linux", ce.LINUX),
                                     ("freebsd13", ce.LINUX)):
            with mock.patch.object(ce.sys, "platform", plataforma):
                self.assertEqual(ce.sistema_actual(), esperado)

    def test_where_each_build_is_left(self):
        dist = Path("dist")
        self.assertEqual(ce.resultado(ce.WINDOWS, dist=dist),
                         dist / "GitPush Studio")
        self.assertEqual(ce.resultado(ce.WINDOWS, True, dist),
                         dist / "GitPush Studio.exe")
        self.assertEqual(ce.resultado(ce.LINUX, True, dist),
                         dist / "GitPush Studio")
        self.assertEqual(ce.resultado(ce.MACOS, dist=dist),
                         dist / "GitPush Studio.app")

    def test_what_is_opened_with_double_click(self):
        """El programa de dentro de la carpeta, no la carpeta: es lo que
        queda señalado al terminar."""
        dist = Path("dist")
        self.assertEqual(ce.ejecutable(ce.WINDOWS, dist=dist),
                         dist / "GitPush Studio" / "GitPush Studio.exe")
        self.assertEqual(ce.ejecutable(ce.LINUX, dist=dist),
                         dist / "GitPush Studio" / "GitPush Studio")
        self.assertEqual(ce.ejecutable(ce.WINDOWS, True, dist),
                         dist / "GitPush Studio.exe")
        self.assertEqual(ce.ejecutable(ce.LINUX, True, dist),
                         dist / "GitPush Studio")
        self.assertEqual(ce.ejecutable(ce.MACOS, dist=dist),
                         dist / "GitPush Studio.app")

    def test_next_steps(self):
        carpeta = " ".join(ce.next_steps(ce.WINDOWS))
        self.assertIn("doble clic", carpeta)
        self.assertIn("copia la carpeta «GitPush Studio» entera", carpeta)
        unico = " ".join(ce.next_steps(ce.LINUX, True))
        self.assertIn("único archivo", unico)
        self.assertNotIn("carpeta", unico)
        self.assertEqual(ce.next_steps(ce.MACOS), ["Ábrelo con doble clic."])


class OutputFoldersTests(TemporaryFolderTest):
    """«dist/» y «build/» llevan un «.gitignore» que deja fuera de Git
    todo lo generado, sin tocar uno que ya estuviera."""

    def folders(self) -> List[Path]:
        return [self.tmp / "dist", self.tmp / "build"]

    def test_by_default_the_project_folders(self):
        defecto = inspect.signature(ce.prepare_output_folders).parameters[
            "carpetas"].default
        self.assertEqual(tuple(defecto), (RAIZ / "dist", RAIZ / "build"))

    def test_both_folders_get_a_gitignore_that_ignores_everything(self):
        ce.prepare_output_folders(self.folders())
        for carpeta in self.folders():
            ignorar = carpeta / ".gitignore"
            self.assertEqual(ignorar.read_bytes(),
                             ce.IGNORAR_TODO.encode("utf-8"))
            lineas = ignorar.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lineas[-1], "*")

    def test_preparing_twice_changes_nothing(self):
        ce.prepare_output_folders(self.folders())
        antes = snapshot(self.tmp)
        ce.prepare_output_folders(self.folders())
        self.assertEqual(snapshot(self.tmp), antes)

    def test_an_existing_gitignore_and_its_neighbours_are_left_alone(self):
        dist = self.tmp / "dist"
        (dist / "GitPush Studio").mkdir(parents=True)
        (dist / ".gitignore").write_bytes(b"# el mio\n*.exe\n")
        (dist / "notas.txt").write_bytes(b"no me toques")
        (dist / "GitPush Studio" / "dato.bin").write_bytes(b"\x00\x01")
        antes = snapshot(dist)
        ce.prepare_output_folders(self.folders())
        self.assertEqual(snapshot(dist), antes)
        self.assertTrue((self.tmp / "build" / ".gitignore").is_file())

    @unittest.skipUnless(POSIX, "enlaces simbólicos de POSIX")
    def test_a_gitignore_link_is_not_followed(self):
        dist = self.tmp / "dist"
        dist.mkdir()
        fuera = self.tmp / "fuera.txt"
        os.symlink(str(fuera), str(dist / ".gitignore"))
        ce.prepare_output_folders([dist])
        self.assertFalse(fuera.exists())
        self.assertTrue((dist / ".gitignore").is_symlink())

    @unittest.skipUnless(gitenv.HAVE_GIT, "requiere git")
    def test_git_does_not_see_anything_generated(self):
        """Con lo que deja una construcción de verdad, Git solo ve los
        archivos del proyecto."""
        proyecto = self.tmp / "proyecto"
        proyecto.mkdir()
        (proyecto / "app.py").write_text("print('hola')\n", encoding="utf-8")
        ce.prepare_output_folders([proyecto / "dist", proyecto / "build"])
        generados = (
            "dist/GitPush Studio/GitPush Studio.exe",
            "dist/GitPush Studio/_internal/python312.dll",
            "dist/GitPush-Studio-windows.zip",
            "build/GitPush Studio.spec",
            "build/GitPush Studio/base_library.zip")
        for relativo in generados:
            ruta = proyecto / relativo
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(b"generado")
        subprocess.run(["git", "init", "-q"], cwd=str(proyecto), check=True)
        estado = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=str(proyecto), capture_output=True, text=True,
            encoding="utf-8", check=True).stdout
        self.assertEqual(estado.splitlines(), ["?? app.py"])


class PackageTests(TemporaryFolderTest):
    """El archivo que se sube a la versión, hecho con lo que deja
    PyInstaller (aquí, carpetas de mentira con la misma forma)."""

    def setUp(self) -> None:
        super().setUp()
        self.dist = self.tmp / "dist"
        self.out = self.tmp / "salida"
        self.out.mkdir()

    def fake_build(self, programa: str) -> Path:
        carpeta = self.dist / ce.NOMBRE
        (carpeta / "_internal").mkdir(parents=True)
        ejecutable = carpeta / programa
        ejecutable.write_bytes(b"\x7fELF programa")
        ejecutable.chmod(0o755)
        (carpeta / "_internal" / "libpython.so").write_bytes(b"lib")
        return carpeta

    def test_by_default_into_dist(self):
        destino = inspect.signature(ce.empaquetar).parameters[
            "destino"].default
        self.assertEqual(destino, RAIZ / "dist")

    def test_windows_zip_has_the_folder(self):
        self.fake_build("GitPush Studio.exe")
        archivo = ce.empaquetar(ce.WINDOWS, dist=self.dist, destino=self.out)
        self.assertEqual(archivo, self.out / "GitPush-Studio-windows.zip")
        with zipfile.ZipFile(str(archivo)) as zipeado:
            self.assertEqual(sorted(zipeado.namelist()), [
                "GitPush Studio/GitPush Studio.exe",
                "GitPush Studio/_internal/libpython.so"])

    def test_windows_single_file(self):
        self.dist.mkdir()
        (self.dist / "GitPush Studio.exe").write_bytes(b"MZ")
        archivo = ce.empaquetar(ce.WINDOWS, True, self.dist, self.out)
        with zipfile.ZipFile(str(archivo)) as zipeado:
            self.assertEqual(zipeado.namelist(), ["GitPush Studio.exe"])

    def test_linux_tar_keeps_the_program_executable(self):
        carpeta = self.fake_build("GitPush Studio")
        if POSIX:
            os.symlink("libpython.so", str(carpeta / "_internal" /
                                           "libpython3.so"))
        archivo = ce.empaquetar(ce.LINUX, dist=self.dist, destino=self.out)
        self.assertEqual(archivo.name, "GitPush-Studio-linux.tar.gz")
        with tarfile.open(str(archivo)) as tar:
            miembros = {m.name: m for m in tar.getmembers()}
        programa = miembros["GitPush Studio/GitPush Studio"]
        self.assertTrue(programa.mode & stat.S_IXUSR)
        self.assertIn("GitPush Studio/_internal/libpython.so", miembros)
        if POSIX:
            enlace = miembros["GitPush Studio/_internal/libpython3.so"]
            self.assertTrue(enlace.issym())
            self.assertEqual(enlace.linkname, "libpython.so")

    def test_macos_uses_ditto_on_the_app(self):
        (self.dist / "GitPush Studio.app" / "Contents").mkdir(parents=True)
        with mock.patch.object(ce.subprocess, "run") as ejecutar:
            archivo = ce.empaquetar(ce.MACOS, dist=self.dist,
                                    destino=self.out)
        self.assertEqual(archivo.name, "GitPush-Studio-macos.zip")
        ejecutar.assert_called_once_with(
            ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent",
             str(self.dist / "GitPush Studio.app"), str(archivo)],
            check=True)

    def test_an_old_package_is_replaced(self):
        self.fake_build("GitPush Studio.exe")
        viejo = self.out / "GitPush-Studio-windows.zip"
        viejo.write_bytes(b"de otra vez")
        ce.empaquetar(ce.WINDOWS, dist=self.dist, destino=self.out)
        self.assertTrue(zipfile.is_zipfile(str(viejo)))

    def test_nothing_else_in_the_destination_is_touched(self):
        """Solo se sustituye el archivo del paquete: el de otro sistema,
        una copia con otro nombre o cualquier otra cosa siguen igual."""
        self.fake_build("GitPush Studio.exe")
        vecinos = {
            "notas.txt": b"no me toques",
            "GitPush-Studio-linux.tar.gz": b"el de otro sistema",
            "GitPush-Studio-windows.zip.bak": b"una copia",
            "GitPush Studio/dato.bin": b"\x00\x01"}
        for relativo, contenido in vecinos.items():
            ruta = self.out / relativo
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
        ce.empaquetar(ce.WINDOWS, dist=self.dist, destino=self.out)
        despues = snapshot(self.out)
        self.assertIn("GitPush-Studio-windows.zip", despues)
        del despues["GitPush-Studio-windows.zip"]
        self.assertEqual(despues, vecinos)

    def test_nothing_built_yet(self):
        with self.assertRaises(FileNotFoundError):
            ce.empaquetar(ce.LINUX, dist=self.dist, destino=self.out)


# ---------------------------------------------------------------------- #
#  Lo que hace falta antes de empezar                                     #
# ---------------------------------------------------------------------- #
class RequirementsTests(unittest.TestCase):
    """PyInstaller y customtkinter: se dice qué falta, y solo se instala
    si se contesta que sí."""

    def missing_with(self, ausentes: Iterable[str]) -> List[str]:
        ausentes = set(ausentes)
        mirados: List[str] = []

        def buscar(modulo: str) -> Optional[object]:
            mirados.append(modulo)
            return None if modulo in ausentes else object()

        with mock.patch.object(ce.importlib.util, "find_spec",
                               side_effect=buscar):
            faltan = ce.missing_requirements()
        self.assertEqual(mirados, ["PyInstaller", "customtkinter"])
        return faltan

    def test_what_is_missing(self):
        self.assertEqual(self.missing_with([]), [])
        self.assertEqual(self.missing_with(["PyInstaller"]), ["pyinstaller"])
        self.assertEqual(self.missing_with(["customtkinter"]),
                         ["customtkinter"])
        self.assertEqual(self.missing_with(["PyInstaller", "customtkinter"]),
                         ["pyinstaller", "customtkinter"])

    def test_installed_with_this_same_python(self):
        self.assertEqual(ce.pip_command(["pyinstaller", "customtkinter"]),
                         [sys.executable, "-m", "pip", "install",
                          "pyinstaller", "customtkinter"])

    def test_how_a_command_is_shown(self):
        self.assertEqual(ce.shown(["C:/Mis cosas/python.exe", "-m", "pip"]),
                         '"C:/Mis cosas/python.exe" -m pip')

    def test_what_counts_as_a_yes(self):
        for respuesta in ("s", "S", " sí ", "si", "Sí", "y", "yes"):
            with self.subTest(respuesta=respuesta):
                self.assertTrue(ce.ask_yes("¿?", lambda _p: respuesta))
        for respuesta in ("", "n", "no", "x", "sss", "vale"):
            with self.subTest(respuesta=respuesta):
                self.assertFalse(ce.ask_yes("¿?", lambda _p: respuesta))

    def test_closing_the_input_is_a_no(self):
        for error in (EOFError, KeyboardInterrupt):
            with self.subTest(error=error.__name__):
                leer = mock.Mock(side_effect=error)
                self.assertFalse(ce.ask_yes("¿?", leer))

    def ensure(self, faltan: List[str], respuesta: Optional[str] = None,
               interactivo: bool = True, codigo_pip: int = 0
               ) -> SimpleNamespace:
        preguntas: List[str] = []
        impreso: List[str] = []

        def leer(pregunta: str) -> str:
            preguntas.append(pregunta)
            if respuesta is None:
                raise EOFError
            return respuesta

        def escribir(*partes: object, **_opciones: object) -> None:
            impreso.append(" ".join(str(parte) for parte in partes))

        with mock.patch.object(ce, "missing_requirements",
                               return_value=list(faltan)), \
                mock.patch.object(ce, "is_interactive",
                                  return_value=interactivo), \
                mock.patch.object(ce.subprocess, "run",
                                  return_value=mock.Mock(
                                      returncode=codigo_pip)) as ejecutar, \
                mock.patch("builtins.print", side_effect=escribir):
            listo = ce.ensure_requirements(leer)
        return SimpleNamespace(listo=listo, preguntas=preguntas,
                               ejecutar=ejecutar,
                               impreso="\n".join(impreso))

    def test_nothing_missing_asks_nothing(self):
        hecho = self.ensure([])
        self.assertTrue(hecho.listo)
        self.assertEqual(hecho.preguntas, [])
        hecho.ejecutar.assert_not_called()
        self.assertEqual(hecho.impreso, "")

    def test_installs_only_after_a_yes(self):
        hecho = self.ensure(["pyinstaller"], "s")
        self.assertTrue(hecho.listo)
        self.assertEqual(hecho.preguntas, ["¿Lo instalo ahora? (s/n) "])
        hecho.ejecutar.assert_called_once_with(
            ce.pip_command(["pyinstaller"]))
        self.assertIn("falta: pyinstaller.", hecho.impreso)

    def test_two_missing_are_asked_together(self):
        hecho = self.ensure(["pyinstaller", "customtkinter"], "sí")
        self.assertEqual(hecho.preguntas, ["¿Los instalo ahora? (s/n) "])
        hecho.ejecutar.assert_called_once_with(
            ce.pip_command(["pyinstaller", "customtkinter"]))

    def test_a_no_installs_nothing_and_says_how(self):
        hecho = self.ensure(["pyinstaller"], "n")
        self.assertFalse(hecho.listo)
        hecho.ejecutar.assert_not_called()
        self.assertIn(ce.shown(ce.pip_command(["pyinstaller"])),
                      hecho.impreso)

    def test_a_closed_input_installs_nothing(self):
        hecho = self.ensure(["pyinstaller"], None)
        self.assertFalse(hecho.listo)
        hecho.ejecutar.assert_not_called()

    def test_without_anyone_in_front_it_does_not_ask(self):
        hecho = self.ensure(["customtkinter"], "s", interactivo=False)
        self.assertFalse(hecho.listo)
        self.assertEqual(hecho.preguntas, [])
        hecho.ejecutar.assert_not_called()
        self.assertIn("pip install customtkinter", hecho.impreso)

    def test_a_failed_install(self):
        hecho = self.ensure(["pyinstaller"], "s", codigo_pip=1)
        self.assertFalse(hecho.listo)
        self.assertIn("No se pudo instalar", hecho.impreso)
        self.assertIn("pip install pyinstaller", hecho.impreso)

    def test_who_is_in_front(self):
        consola = mock.Mock()
        consola.isatty.return_value = True
        registro = mock.Mock()
        registro.isatty.return_value = False
        cerrada = mock.Mock()
        cerrada.isatty.side_effect = ValueError("I/O operation on closed")
        for entrada, esperado in ((consola, True), (registro, False),
                                  (cerrada, False), (None, False)):
            with mock.patch.object(ce.sys, "stdin", entrada):
                self.assertEqual(ce.is_interactive(), esperado)


class ObsoleteCopiesTests(unittest.TestCase):
    """`typing`, `enum34` y `pathlib` antiguos: PyInstaller no construye
    con ellos. Se explica, y solo se desinstalan si se contesta que sí."""

    def found_with(self, instalados: Iterable[str]) -> List[str]:
        from importlib import metadata
        instalados = set(instalados)
        mirados: List[str] = []

        def buscar(nombre: str) -> object:
            mirados.append(nombre)
            if nombre not in instalados:
                raise metadata.PackageNotFoundError(nombre)
            return object()

        with mock.patch.object(metadata, "distribution", side_effect=buscar):
            encontrados = ce.obsolete_backports()
        self.assertEqual(mirados, list(ce.OBSOLETOS))
        return encontrados

    def test_what_is_found(self):
        self.assertEqual(self.found_with([]), [])
        self.assertEqual(self.found_with(["typing"]), ["typing"])
        self.assertEqual(self.found_with(["pathlib", "enum34", "typing"]),
                         ["enum34", "typing", "pathlib"])

    def test_the_same_list_as_pyinstaller(self):
        self.assertEqual(ce.OBSOLETOS, ("enum34", "typing", "pathlib"))

    def test_removed_with_pip_or_with_conda(self):
        with mock.patch.object(ce, "is_conda", return_value=False):
            self.assertEqual(ce.uninstall_command(["typing"]),
                             [sys.executable, "-m", "pip", "uninstall",
                              "--yes", "typing"])
        with mock.patch.object(ce, "is_conda", return_value=True):
            self.assertEqual(ce.uninstall_command(["typing", "enum34"]),
                             ["conda", "remove", "--yes", "typing",
                              "enum34"])

    def test_a_conda_python_is_recognised(self):
        carpeta = Path(tempfile.mkdtemp(prefix="conda-"))
        self.addCleanup(shutil.rmtree, str(carpeta), True)
        with mock.patch.object(ce.sys, "prefix", str(carpeta)), \
                mock.patch.object(ce.sys, "base_prefix", str(carpeta)):
            self.assertFalse(ce.is_conda())
            (carpeta / "conda-meta").mkdir()
            self.assertTrue(ce.is_conda())

    def ensure(self, obsoletos: List[str], respuesta: Optional[str] = None,
               interactivo: bool = True, codigo_pip: int = 0,
               conda: bool = False) -> SimpleNamespace:
        preguntas: List[str] = []
        impreso: List[str] = []

        def leer(pregunta: str) -> str:
            preguntas.append(pregunta)
            if respuesta is None:
                raise EOFError
            return respuesta

        def escribir(*partes: object, **_opciones: object) -> None:
            impreso.append(" ".join(str(parte) for parte in partes))

        with mock.patch.object(ce, "obsolete_backports",
                               return_value=list(obsoletos)), \
                mock.patch.object(ce, "is_conda", return_value=conda), \
                mock.patch.object(ce, "is_interactive",
                                  return_value=interactivo), \
                mock.patch.object(ce.subprocess, "run",
                                  return_value=mock.Mock(
                                      returncode=codigo_pip)) as ejecutar, \
                mock.patch("builtins.print", side_effect=escribir):
            listo = ce.ensure_no_obsolete(leer)
        return SimpleNamespace(listo=listo, preguntas=preguntas,
                               ejecutar=ejecutar,
                               impreso="\n".join(impreso))

    def test_nothing_old_asks_nothing(self):
        hecho = self.ensure([])
        self.assertTrue(hecho.listo)
        self.assertEqual(hecho.preguntas, [])
        hecho.ejecutar.assert_not_called()
        self.assertEqual(hecho.impreso, "")

    def test_removed_only_after_a_yes(self):
        hecho = self.ensure(["typing"], "s")
        self.assertTrue(hecho.listo)
        self.assertEqual(hecho.preguntas, ["¿Lo desinstalo ahora? (s/n) "])
        hecho.ejecutar.assert_called_once_with(
            [sys.executable, "-m", "pip", "uninstall", "--yes", "typing"])
        self.assertIn("«typing»", hecho.impreso)
        self.assertIn("ya trae de serie", hecho.impreso)

    def test_several_are_asked_together(self):
        hecho = self.ensure(["enum34", "typing"], "sí")
        self.assertEqual(hecho.preguntas, ["¿Los desinstalo ahora? (s/n) "])
        self.assertIn("«enum34», «typing»", hecho.impreso)
        hecho.ejecutar.assert_called_once()

    def test_a_no_removes_nothing_and_says_how(self):
        hecho = self.ensure(["typing"], "n")
        self.assertFalse(hecho.listo)
        hecho.ejecutar.assert_not_called()
        self.assertIn("pip uninstall --yes typing", hecho.impreso)

    def test_a_closed_input_removes_nothing(self):
        hecho = self.ensure(["typing"], None)
        self.assertFalse(hecho.listo)
        hecho.ejecutar.assert_not_called()

    def test_without_anyone_in_front_it_does_not_ask(self):
        hecho = self.ensure(["typing"], "s", interactivo=False)
        self.assertFalse(hecho.listo)
        self.assertEqual(hecho.preguntas, [])
        hecho.ejecutar.assert_not_called()

    def test_with_conda_it_only_says_how(self):
        hecho = self.ensure(["typing"], "s", conda=True)
        self.assertFalse(hecho.listo)
        self.assertEqual(hecho.preguntas, [])
        hecho.ejecutar.assert_not_called()
        self.assertIn("conda remove --yes typing", hecho.impreso)

    def test_a_failed_removal(self):
        hecho = self.ensure(["typing"], "s", codigo_pip=1)
        self.assertFalse(hecho.listo)
        self.assertIn("No se pudo desinstalar", hecho.impreso)
        self.assertIn("pip uninstall --yes typing", hecho.impreso)


# ---------------------------------------------------------------------- #
#  La consola                                                             #
# ---------------------------------------------------------------------- #
class DoubleClickTests(unittest.TestCase):
    """En Windows, con doble clic, la consola es solo de Python y se
    cierra al terminar: entonces hay que esperar a que se pulse Enter."""

    def detect(self, nombres: Optional[List[str]] = None,
               sistema: str = ce.WINDOWS, interactivo: bool = True,
               error: Optional[Exception] = None) -> bool:
        programas = mock.Mock(return_value=nombres, side_effect=error)
        with mock.patch.object(ce, "is_interactive",
                               return_value=interactivo):
            return ce.opened_with_double_click(programas, sistema)

    def test_only_on_windows(self):
        for sistema in (ce.LINUX, ce.MACOS):
            with self.subTest(sistema=sistema):
                self.assertFalse(self.detect(["python.exe"], sistema))

    def test_never_without_anyone_in_front(self):
        self.assertFalse(self.detect(["py.exe", "python.exe"],
                                     interactivo=False))

    def test_a_console_with_only_python_is_a_double_click(self):
        for nombres in (["py.exe", "python.exe"], ["python.exe"],
                        ["pythonw.exe"], ["python3.12.exe", "py.exe"],
                        ["pyw.exe", "pythonw.exe"]):
            with self.subTest(nombres=nombres):
                self.assertTrue(self.detect(nombres))

    def test_a_terminal_is_not(self):
        for nombres in (["cmd.exe", "py.exe", "python.exe"],
                        ["powershell.exe", "python.exe"],
                        ["pwsh.exe", "python.exe"],
                        ["bash.exe", "python.exe"],
                        ["pycharm64.exe", "python.exe"]):
            with self.subTest(nombres=nombres):
                self.assertFalse(self.detect(nombres))

    def test_in_doubt_it_waits(self):
        self.assertTrue(self.detect(None))
        self.assertTrue(self.detect([]))
        self.assertTrue(self.detect(error=OSError("sin permiso")))

    def test_waiting_for_enter(self):
        leer = mock.Mock(return_value="")
        ce.wait_for_enter(leer)
        leer.assert_called_once_with(ce.PREGUNTA_ENTER)
        self.assertIn("Enter", ce.PREGUNTA_ENTER)
        for error in (EOFError, KeyboardInterrupt):
            with self.subTest(error=error.__name__):
                ce.wait_for_enter(mock.Mock(side_effect=error))

    def test_the_folder_of_the_program_is_opened(self):
        programa = Path("dist") / "GitPush Studio" / "GitPush Studio.exe"
        with mock.patch("gitpush_studio.core.desktop.reveal_in_folder",
                        return_value=True) as revelar:
            self.assertTrue(ce.reveal(programa))
        revelar.assert_called_once_with(programa)

    def test_not_being_able_to_open_it_is_not_an_error(self):
        with mock.patch("gitpush_studio.core.desktop.reveal_in_folder",
                        side_effect=OSError("sin explorador")):
            self.assertFalse(ce.reveal(Path("dist")))


class DllFunction:
    """Una función de la DLL de mentira: como las de verdad, admite que se
    le declaren `argtypes` y `restype`."""

    def __init__(self, hacer: Callable[..., int]) -> None:
        self.hacer = hacer
        self.argtypes: Optional[tuple] = None
        self.restype: Optional[type] = None

    def __call__(self, *argumentos: object) -> int:
        return self.hacer(*argumentos)


class FakeKernel32:
    """kernel32 de mentira: una consola con unos programas dados
    (identificador → ruta del programa)."""

    def __init__(self, programas: Dict[int, str],
                 cuantos: Optional[int] = None,
                 sin_abrir: Iterable[int] = (),
                 sin_nombre: Iterable[int] = ()) -> None:
        self.programas = dict(programas)
        self.cuantos = len(self.programas) if cuantos is None else cuantos
        self.sin_abrir = set(sin_abrir)
        self.sin_nombre = set(sin_nombre)
        self.permisos: List[int] = []
        self.abiertos: List[int] = []
        self.cerrados: List[int] = []
        self.GetConsoleProcessList = DllFunction(self.lista)
        self.OpenProcess = DllFunction(self.abrir)
        self.QueryFullProcessImageNameW = DllFunction(self.nombre)
        self.CloseHandle = DllFunction(self.cerrar)

    def lista(self, identificadores, hueco: int) -> int:
        if self.cuantos > hueco:
            return self.cuantos
        for posicion, identificador in enumerate(self.programas):
            identificadores[posicion] = identificador
        return self.cuantos

    def abrir(self, permiso: int, _heredar: bool, identificador: int) -> int:
        self.permisos.append(permiso)
        if identificador in self.sin_abrir:
            return 0
        manejador = 1000 + identificador
        self.abiertos.append(manejador)
        return manejador

    def nombre(self, manejador: int, _opciones: int, ruta, _tamano) -> int:
        identificador = manejador - 1000
        if identificador in self.sin_nombre:
            return 0
        ruta.value = self.programas[identificador]
        return 1

    def cerrar(self, manejador: int) -> int:
        self.cerrados.append(manejador)
        return 1


class ConsoleProgramsTests(unittest.TestCase):
    """Quién está conectado a la consola de Windows (con un kernel32 de
    mentira, para probarlo en cualquier sistema)."""

    def programs(self, falso: FakeKernel32) -> Optional[List[str]]:
        with mock.patch.object(ctypes, "WinDLL", create=True,
                               return_value=falso) as cargar:
            nombres = ce.console_programs()
        cargar.assert_called_once_with("kernel32", use_last_error=True)
        return nombres

    def test_the_names_in_lowercase(self):
        falso = FakeKernel32({
            10: "C:\\Windows\\py.exe",
            20: "C:\\Program Files\\Python312\\PYTHON.EXE"})
        self.assertEqual(self.programs(falso), ["py.exe", "python.exe"])
        self.assertEqual(falso.permisos, [ce.SOLO_CONSULTAR] * 2)
        self.assertEqual(falso.cerrados, falso.abiertos)

    def test_the_types_of_the_functions_are_declared(self):
        """Sin declarar que OpenProcess devuelve un HANDLE, ctypes lo
        recortaría a un entero de 32 bits en un Windows de 64."""
        falso = FakeKernel32({10: "C:\\py.exe"})
        self.programs(falso)
        self.assertIs(falso.OpenProcess.restype, wintypes.HANDLE)
        self.assertEqual(falso.CloseHandle.argtypes, (wintypes.HANDLE,))
        self.assertEqual(falso.QueryFullProcessImageNameW.argtypes[0],
                         wintypes.HANDLE)
        self.assertIs(falso.GetConsoleProcessList.restype, wintypes.DWORD)

    def test_without_a_console(self):
        falso = FakeKernel32({}, cuantos=0)
        self.assertIsNone(self.programs(falso))
        self.assertEqual(falso.abiertos, [])

    def test_too_many_to_fit(self):
        falso = FakeKernel32({10: "C:\\py.exe"},
                             cuantos=ce.MAX_EN_CONSOLA + 1)
        self.assertIsNone(self.programs(falso))

    def test_a_program_it_cannot_open(self):
        falso = FakeKernel32({10: "C:\\cmd.exe", 20: "C:\\python.exe"},
                             sin_abrir=[20])
        self.assertIsNone(self.programs(falso))
        self.assertEqual(falso.cerrados, [1010])

    def test_a_name_it_cannot_read_still_closes_the_handle(self):
        falso = FakeKernel32({10: "C:\\py.exe"}, sin_nombre=[10])
        self.assertIsNone(self.programs(falso))
        self.assertEqual(falso.cerrados, [1010])

    @unittest.skipUnless(WINDOWS, "solo en Windows")
    def test_the_real_console(self):
        nombres = ce.console_programs()
        if nombres is not None:
            self.assertTrue(nombres)
            for nombre in nombres:
                self.assertTrue(nombre.endswith(".exe"), nombre)
                self.assertEqual(nombre, nombre.lower())


# ---------------------------------------------------------------------- #
#  main(): construir, y con doble clic esperar antes de cerrar            #
# ---------------------------------------------------------------------- #
class MainTests(unittest.TestCase):
    """main() con PyInstaller, pip, el empaquetado y la consola de
    mentira: nada se construye, se instala ni se abre de verdad."""

    def patch(self, pila: contextlib.ExitStack, objetivo: object,
              nombre: str, **opciones: object) -> mock.Mock:
        return pila.enter_context(mock.patch.object(objetivo, nombre,
                                                    **opciones))

    def run_main(self, argv: Iterable[str] = (), codigo: int = 0,
                 sistema: str = ce.LINUX, doble_clic: bool = False,
                 faltan: Iterable[str] = (), respuestas: Iterable[str] = (),
                 error: Optional[BaseException] = None,
                 obsoletos: Iterable[str] = ()) -> SimpleNamespace:
        preguntas: List[str] = []
        pendientes = list(respuestas)
        impreso: List[str] = []

        def leer(pregunta: str) -> str:
            preguntas.append(pregunta)
            if not pendientes:
                raise EOFError
            return pendientes.pop(0)

        def escribir(*partes: object, **_opciones: object) -> None:
            impreso.append(" ".join(str(parte) for parte in partes))

        with contextlib.ExitStack() as pila:
            self.patch(pila, ce, "sistema_actual", return_value=sistema)
            self.patch(pila, ce, "opened_with_double_click",
                       return_value=doble_clic)
            self.patch(pila, ce, "missing_requirements",
                       return_value=list(faltan))
            self.patch(pila, ce, "obsolete_backports",
                       return_value=list(obsoletos))
            self.patch(pila, ce, "is_conda", return_value=False)
            self.patch(pila, ce, "is_interactive", return_value=True)
            preparar = self.patch(pila, ce, "prepare_output_folders")
            ejecutar = self.patch(pila, ce.subprocess, "run",
                                  return_value=mock.Mock(returncode=codigo),
                                  side_effect=error)
            paquete = self.patch(pila, ce, "empaquetar",
                                 return_value=Path("p.tar.gz"))
            revelar = self.patch(pila, ce, "reveal", return_value=True)
            self.patch(pila, ce.traceback, "print_exc")
            self.patch(pila, ce.sys, "stderr", new=io.StringIO())
            pila.enter_context(mock.patch("builtins.print",
                                          side_effect=escribir))
            resultado = ce.main(list(argv), leer)
        return SimpleNamespace(resultado=resultado, ejecutar=ejecutar,
                               paquete=paquete, revelar=revelar,
                               preparar=preparar, preguntas=preguntas,
                               impreso="\n".join(impreso))

    def test_build_only(self):
        hecho = self.run_main()
        self.assertEqual(hecho.resultado, 0)
        hecho.ejecutar.assert_called_once()
        self.assertEqual(hecho.ejecutar.call_args.args[0],
                         ce.orden(False, ce.LINUX))
        self.assertEqual(hecho.ejecutar.call_args.kwargs["cwd"], str(RAIZ))
        hecho.preparar.assert_called_once_with()
        hecho.paquete.assert_not_called()
        hecho.revelar.assert_not_called()
        self.assertEqual(hecho.preguntas, [])

    def test_success_says_where_the_program_is_and_what_to_do(self):
        hecho = self.run_main()
        self.assertIn(f"✔ Programa construido: {ce.ejecutable(ce.LINUX)}",
                      hecho.impreso)
        self.assertIn("copia la carpeta «GitPush Studio» entera",
                      hecho.impreso)

    def test_build_and_package(self):
        hecho = self.run_main(["--paquete"])
        self.assertEqual(hecho.resultado, 0)
        hecho.paquete.assert_called_once_with(ce.LINUX, False)
        self.assertIn("✔ Listo para subir: p.tar.gz", hecho.impreso)

    def test_a_failed_build_is_not_packaged(self):
        hecho = self.run_main(["--paquete"], codigo=1)
        self.assertEqual(hecho.resultado, 1)
        hecho.paquete.assert_not_called()
        self.assertIn("PyInstaller terminó con un error (código 1)",
                      hecho.impreso)
        self.assertNotIn("✔", hecho.impreso)

    def test_one_file_on_macos_is_refused_before_building(self):
        hecho = self.run_main(["--un-archivo"], sistema=ce.MACOS)
        self.assertEqual(hecho.resultado, 2)
        hecho.ejecutar.assert_not_called()
        hecho.preparar.assert_not_called()

    def test_missing_and_declined_builds_nothing(self):
        hecho = self.run_main(faltan=["pyinstaller"], respuestas=["n"])
        self.assertEqual(hecho.resultado, 1)
        hecho.ejecutar.assert_not_called()
        hecho.preparar.assert_not_called()

    def test_missing_and_installed_then_builds(self):
        faltan = ["pyinstaller", "customtkinter"]
        hecho = self.run_main(faltan=faltan, respuestas=["s"])
        self.assertEqual(hecho.resultado, 0)
        llamadas = hecho.ejecutar.call_args_list
        self.assertEqual(len(llamadas), 2)
        self.assertEqual(llamadas[0], mock.call(ce.pip_command(faltan)))
        self.assertEqual(llamadas[1].args[0], ce.orden(False, ce.LINUX))

    def test_an_old_copy_declined_builds_nothing(self):
        hecho = self.run_main(obsoletos=["typing"], respuestas=["n"])
        self.assertEqual(hecho.resultado, 1)
        hecho.ejecutar.assert_not_called()
        hecho.preparar.assert_not_called()
        self.assertIn("pip uninstall --yes typing", hecho.impreso)

    def test_an_old_copy_removed_then_builds(self):
        hecho = self.run_main(obsoletos=["typing"], respuestas=["s"])
        self.assertEqual(hecho.resultado, 0)
        llamadas = hecho.ejecutar.call_args_list
        self.assertEqual(len(llamadas), 2)
        self.assertEqual(llamadas[0],
                         mock.call(ce.uninstall_command(["typing"])))
        self.assertEqual(llamadas[1].args[0], ce.orden(False, ce.LINUX))

    def test_missing_and_old_copies_are_asked_one_after_the_other(self):
        hecho = self.run_main(faltan=["pyinstaller"], obsoletos=["typing"],
                              respuestas=["s", "s"])
        self.assertEqual(hecho.resultado, 0)
        self.assertEqual(hecho.preguntas, ["¿Lo instalo ahora? (s/n) ",
                                           "¿Lo desinstalo ahora? (s/n) "])
        self.assertEqual(len(hecho.ejecutar.call_args_list), 3)

    def test_double_click_waits_after_an_old_copy_is_declined(self):
        hecho = self.run_main(doble_clic=True, obsoletos=["typing"],
                              respuestas=["n"])
        self.assertEqual(hecho.resultado, 1)
        self.assertEqual(hecho.preguntas, ["¿Lo desinstalo ahora? (s/n) ",
                                           ce.PREGUNTA_ENTER])

    def test_double_click_opens_the_folder_and_waits(self):
        hecho = self.run_main(doble_clic=True)
        self.assertEqual(hecho.resultado, 0)
        hecho.revelar.assert_called_once_with(ce.ejecutable(ce.LINUX))
        self.assertEqual(hecho.preguntas, [ce.PREGUNTA_ENTER])

    def test_double_click_waits_after_a_failed_build(self):
        hecho = self.run_main(doble_clic=True, codigo=1)
        self.assertEqual(hecho.resultado, 1)
        hecho.revelar.assert_not_called()
        self.assertEqual(hecho.preguntas, [ce.PREGUNTA_ENTER])

    def test_double_click_waits_when_something_is_missing(self):
        hecho = self.run_main(doble_clic=True, faltan=["pyinstaller"],
                              respuestas=["n"])
        self.assertEqual(hecho.resultado, 1)
        self.assertEqual(hecho.preguntas, ["¿Lo instalo ahora? (s/n) ",
                                           ce.PREGUNTA_ENTER])

    def test_double_click_waits_after_an_unexpected_error(self):
        hecho = self.run_main(doble_clic=True, error=OSError("sin permiso"))
        self.assertEqual(hecho.resultado, 1)
        self.assertIn("✖ Error inesperado: OSError: sin permiso",
                      hecho.impreso)
        self.assertEqual(hecho.preguntas, [ce.PREGUNTA_ENTER])

    def test_double_click_waits_after_ctrl_c(self):
        hecho = self.run_main(doble_clic=True, error=KeyboardInterrupt())
        self.assertEqual(hecho.resultado, 130)
        self.assertEqual(hecho.preguntas, [ce.PREGUNTA_ENTER])

    def test_double_click_waits_after_a_wrong_option(self):
        hecho = self.run_main(["--no-existe"], doble_clic=True)
        self.assertEqual(hecho.resultado, 2)
        hecho.ejecutar.assert_not_called()
        self.assertEqual(hecho.preguntas, [ce.PREGUNTA_ENTER])

    def test_from_a_terminal_it_never_waits(self):
        casos = (dict(), dict(codigo=1), dict(error=OSError("x")),
                 dict(argv=["--no-existe"]),
                 dict(faltan=["pyinstaller"], respuestas=["n"]))
        for caso in casos:
            with self.subTest(caso=caso):
                hecho = self.run_main(**caso)
                self.assertNotIn(ce.PREGUNTA_ENTER, hecho.preguntas)
                hecho.revelar.assert_not_called()

    def test_exit_codes(self):
        self.assertEqual(ce.exit_code(SystemExit()), 0)
        self.assertEqual(ce.exit_code(SystemExit(2)), 2)
        with mock.patch.object(ce.sys, "stderr", new=io.StringIO()) as error:
            self.assertEqual(ce.exit_code(SystemExit("mal")), 1)
        self.assertEqual(error.getvalue(), "mal\n")


class ScriptTests(TemporaryFolderTest):
    """El archivo ejecutado de verdad, de la línea de órdenes al último
    mensaje, en una copia del proyecto y con un PyInstaller de mentira que
    termina bien sin construir nada: no toca el proyecto ni tarda minutos.
    Sin nadie delante (la entrada cerrada), así que nunca espera."""

    def setUp(self) -> None:
        super().setUp()
        herramientas = self.tmp / "tools"
        herramientas.mkdir()
        for nombre in ("construir_exe.py", "consola.py"):
            shutil.copy2(str(RAIZ / "tools" / nombre),
                         str(herramientas / nombre))
        self.script = herramientas / "construir_exe.py"
        self.falsos = self.tmp / "falsos"
        pyinstaller = self.falsos / "PyInstaller"
        pyinstaller.mkdir(parents=True)
        (pyinstaller / "__init__.py").write_text("", encoding="utf-8")
        (pyinstaller / "__main__.py").write_text(
            "print('PyInstaller de mentira')\n", encoding="utf-8")
        (self.falsos / "customtkinter").mkdir()
        (self.falsos / "customtkinter" / "__init__.py").write_text(
            "", encoding="utf-8")

    def run_script(self, *argumentos: str, codificacion: Optional[str] = None,
                   script: Optional[Path] = None
                   ) -> subprocess.CompletedProcess:
        """Con `-S`: sin el site-packages de este equipo, para que lo que
        tenga instalado quien ejecuta las pruebas (un `typing` antiguo,
        por ejemplo) no cambie el resultado. Lo de mentira llega por
        PYTHONPATH, que `-S` no quita."""
        entorno = dict(os.environ, PYTHONPATH=str(self.falsos))
        entorno.pop("PYTHONUTF8", None)
        entorno.pop("PYTHONIOENCODING", None)
        if codificacion is not None:
            entorno["PYTHONIOENCODING"] = codificacion
        return subprocess.run(
            [sys.executable, "-S", str(script or self.script), *argumentos],
            cwd=str(self.tmp), env=entorno, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)

    def test_a_whole_build(self):
        hecho = self.run_script()
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        salida = hecho.stdout.decode("utf-8", "replace")
        self.assertIn("PyInstaller de mentira", salida)
        self.assertIn("Programa construido: ", salida)
        self.assertIn(str(self.tmp / "dist" / "GitPush Studio"), salida)
        for carpeta in ("dist", "build"):
            self.assertTrue((self.tmp / carpeta / ".gitignore").is_file())
        hijos = sorted(hijo.name for hijo in self.tmp.iterdir())
        self.assertEqual(hijos, ["build", "dist", "falsos", "tools"])

    def test_the_last_message_does_not_crash_a_cp1252_log(self):
        """Lo que pasaba en GitHub en Windows: la salida va a un registro
        en cp1252, y el «✔» del final tumbaba la construcción ya hecha.
        Sin `preparar_salida()` (la copia «sin_arreglo») se ve el error; con
        él, sale «?» en su lugar y termina bien."""
        codigo = self.script.read_text(encoding="utf-8")
        arreglo = "    preparar_salida()\n    sys.exit(main())\n"
        self.assertEqual(codigo.count(arreglo), 1)
        sin_arreglo = self.script.with_name("sin_arreglo.py")
        sin_arreglo.write_text(codigo.replace(arreglo,
                                              "    sys.exit(main())\n"),
                               encoding="utf-8")
        roto = self.run_script(codificacion="cp1252", script=sin_arreglo)
        self.assertNotEqual(roto.returncode, 0)
        self.assertIn(b"UnicodeEncodeError", roto.stderr)
        hecho = self.run_script(codificacion="cp1252")
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertIn("? Programa construido: ",
                      hecho.stdout.decode("cp1252"))

    def test_an_old_typing_stops_it_before_pyinstaller(self):
        """Lo que le pasó a un Python 3.14 de verdad: un `typing` antiguo
        instalado. Aquí, uno de mentira (solo su ficha de paquete), que
        `importlib.metadata` encuentra igual que el de verdad."""
        ficha = self.falsos / "typing-3.7.4.3.dist-info"
        ficha.mkdir()
        (ficha / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: typing\nVersion: 3.7.4.3\n",
            encoding="utf-8")
        hecho = self.run_script()
        salida = hecho.stdout.decode("utf-8", "replace")
        self.assertEqual(hecho.returncode, 1, hecho.stderr)
        self.assertIn("«typing»", salida)
        self.assertIn("uninstall --yes typing", salida)
        self.assertNotIn("PyInstaller de mentira", salida)
        self.assertTrue(ficha.is_dir())
        self.assertFalse((self.tmp / "dist").exists())

    def test_help(self):
        hecho = self.run_script("--help")
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertIn(b"--un-archivo", hecho.stdout)
        self.assertIn(b"--paquete", hecho.stdout)
        self.assertFalse((self.tmp / "dist").exists())

    def test_an_option_that_does_not_exist(self):
        hecho = self.run_script("--no-existe")
        self.assertEqual(hecho.returncode, 2)
        self.assertIn(b"--no-existe", hecho.stderr)
        self.assertFalse((self.tmp / "dist").exists())


# ---------------------------------------------------------------------- #
#  El flujo de GitHub                                                     #
# ---------------------------------------------------------------------- #
class WorkflowTests(unittest.TestCase):
    """El flujo de GitHub (leído como texto: las pruebas no instalan nada
    para leer YAML)."""

    TEXTO = (RAIZ / ".github" / "workflows" / "binarios.yml").read_text(
        encoding="utf-8")

    def test_runs_on_version_tags(self):
        self.assertIn('tags: ["v*"]', self.TEXTO)

    def test_three_systems_and_their_packages(self):
        for sistema, archivo in (("windows-latest",
                                  "GitPush-Studio-windows.zip"),
                                 ("macos-latest", "GitPush-Studio-macos.zip"),
                                 ("ubuntu-22.04",
                                  "GitPush-Studio-linux.tar.gz")):
            self.assertIn(sistema, self.TEXTO)
            self.assertIn(f"archivo: {archivo}", self.TEXTO)
            self.assertEqual(ce.PAQUETES[{"windows-latest": ce.WINDOWS,
                                          "macos-latest": ce.MACOS,
                                          "ubuntu-22.04": ce.LINUX}[sistema]],
                             archivo)

    def jobs(self):
        """(cabecera, pruebas, binario, versión): el texto de cada parte."""
        cabecera, trabajos = self.TEXTO.split("\njobs:\n", 1)
        pruebas, resto = trabajos.split("\n  binario:\n", 1)
        binario, version = resto.split("\n  version:\n", 1)
        return cabecera, pruebas, binario, version

    def test_binaries_only_after_the_tests_pass(self):
        _, pruebas, binario, version = self.jobs()
        for sistema in ("windows-latest", "macos-latest", "ubuntu-22.04"):
            self.assertIn(sistema, pruebas)
        self.assertIn("needs: pruebas", binario)
        self.assertIn("python tools/construir_exe.py --paquete", binario)
        self.assertNotIn("softprops/action-gh-release", binario)

    def test_the_package_is_taken_from_dist(self):
        """`--paquete` lo deja en «dist/»: si se buscara en otro sitio, la
        versión se quedaría sin él (y así falla en vez de seguir)."""
        _, _, binario, _ = self.jobs()
        self.assertIn("path: dist/${{ matrix.archivo }}", binario)
        self.assertIn("if-no-files-found: error", binario)

    def test_the_three_are_attached_together_and_only_for_a_tag(self):
        _, _, _, version = self.jobs()
        self.assertIn("needs: binario", version)
        self.assertIn("if: startsWith(github.ref, 'refs/tags/')", version)
        self.assertNotIn("always()", version)
        self.assertIn("merge-multiple: true", version)
        self.assertIn("softprops/action-gh-release", version)
        self.assertIn("files: binarios/*", version)

    def test_only_the_job_that_attaches_can_write(self):
        cabecera, pruebas, binario, version = self.jobs()
        self.assertIn("permissions:\n  contents: read", cabecera)
        self.assertNotIn("contents: write", pruebas)
        self.assertNotIn("contents: write", binario)
        self.assertIn("contents: write", version)

    def test_the_old_windows_only_workflow_is_gone(self):
        self.assertFalse((RAIZ / ".github" / "workflows" /
                          "windows-exe.yml").exists())


if __name__ == "__main__":
    unittest.main()
