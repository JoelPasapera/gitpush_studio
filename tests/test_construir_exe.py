# -*- coding: utf-8 -*-
"""`tools/construir_exe.py` y el flujo que publica los binarios.

Sin PyInstaller y sin construir nada de verdad (eso lo hace GitHub en
cada sistema): se comprueba la orden que se le daría a PyInstaller en
Windows, macOS y Linux, el archivo que se sube a la versión de cada uno
(con carpetas de mentira), y que el flujo de GitHub construye los tres y
solo después de que pasen las pruebas en su sistema.
"""

import os
import stat
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools"))

import construir_exe as ce  # noqa: E402

POSIX = os.name == "posix"


def pair_after(args, flag):
    """Los valores que siguen a cada aparición de `flag`."""
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a == flag]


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


class PackageTests(unittest.TestCase):
    """El archivo que se sube a la versión, hecho con lo que deja
    PyInstaller (aquí, carpetas de mentira con la misma forma)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="binario-"))
        self.dist = self.tmp / "dist"
        self.out = self.tmp / "salida"
        self.out.mkdir()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_build(self, programa: str) -> Path:
        carpeta = self.dist / ce.NOMBRE
        (carpeta / "_internal").mkdir(parents=True)
        ejecutable = carpeta / programa
        ejecutable.write_bytes(b"\x7fELF programa")
        ejecutable.chmod(0o755)
        (carpeta / "_internal" / "libpython.so").write_bytes(b"lib")
        return carpeta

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

    def test_nothing_built_yet(self):
        with self.assertRaises(FileNotFoundError):
            ce.empaquetar(ce.LINUX, dist=self.dist, destino=self.out)


class MainTests(unittest.TestCase):

    def run_main(self, argv, codigo=0, sistema=ce.LINUX):
        salida = mock.Mock(returncode=codigo)
        with mock.patch.object(ce, "sistema_actual", return_value=sistema), \
                mock.patch.object(ce.subprocess, "run",
                                  return_value=salida) as ejecutar, \
                mock.patch.object(ce, "empaquetar",
                                  return_value=Path("p.tar.gz")) as paquete, \
                mock.patch("builtins.print"):
            resultado = ce.main(argv)
        return resultado, ejecutar, paquete

    def test_build_only(self):
        resultado, ejecutar, paquete = self.run_main([])
        self.assertEqual(resultado, 0)
        ejecutar.assert_called_once()
        self.assertEqual(ejecutar.call_args.kwargs["cwd"], str(RAIZ))
        paquete.assert_not_called()

    def test_build_and_package(self):
        resultado, _, paquete = self.run_main(["--paquete"])
        self.assertEqual(resultado, 0)
        paquete.assert_called_once_with(ce.LINUX, False)

    def test_a_failed_build_is_not_packaged(self):
        resultado, _, paquete = self.run_main(["--paquete"], codigo=1)
        self.assertEqual(resultado, 1)
        paquete.assert_not_called()

    def test_one_file_on_macos_is_refused_before_building(self):
        resultado, ejecutar, _ = self.run_main(["--un-archivo"],
                                               sistema=ce.MACOS)
        self.assertEqual(resultado, 2)
        ejecutar.assert_not_called()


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
