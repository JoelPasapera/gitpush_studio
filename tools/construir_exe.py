# -*- coding: utf-8 -*-
"""Construye GitPush Studio como un programa que funciona sin tener Python
instalado: «GitPush Studio.exe» en Windows, «GitPush Studio.app» en macOS
y «GitPush Studio» en Linux.

    pip install customtkinter pyinstaller
    python tools/construir_exe.py              # la carpeta con el programa
    python tools/construir_exe.py --un-archivo # un único ejecutable
    python tools/construir_exe.py --paquete    # …y el archivo para subirlo

PyInstaller no traduce el código a instrucciones de la máquina: empaqueta
el intérprete de Python, el código del proyecto (ya en bytecode),
customtkinter y las carpetas de datos del paquete. Cada sistema construye
el suyo (desde Linux no sale un .exe de Windows), y queda en «dist/».

La carpeta arranca más rápido; el archivo único es más cómodo de mover,
pero cada vez que se abre se descomprime en una carpeta temporal (y
algunos antivirus lo miran con lupa). En macOS no hay archivo único: lo
que se abre es la aplicación «GitPush Studio.app».

Con `--paquete` deja además, junto al proyecto, el archivo que se adjunta
a la versión de GitHub:

    Windows  GitPush-Studio-windows.zip    la carpeta «GitPush Studio»
    macOS    GitPush-Studio-macos.zip      «GitPush Studio.app», hecho con
                                           `ditto`, que conserva los enlaces
                                           de dentro de la aplicación (un
                                           zip corriente la rompe)
    Linux    GitPush-Studio-linux.tar.gz   la carpeta, con sus permisos de
                                           ejecución

Git sigue siendo necesario en el equipo (https://git-scm.com): la app lo
usa para todo lo que tiene que ver con repositorios.

El flujo `.github/workflows/binarios.yml` hace esto mismo en GitHub, en
los tres sistemas, cada vez que publicas una etiqueta «v…», y adjunta los
tres archivos a esa versión (solo si antes pasan las pruebas en cada uno).
"""

import argparse
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import List, Optional

RAIZ = Path(__file__).resolve().parent.parent
PAQUETE = RAIZ / "gitpush_studio"
DIST = RAIZ / "dist"
NOMBRE = "GitPush Studio"
# Carpetas de datos del paquete que el programa necesita (se buscan junto
# al código, con `Path(__file__)`).
DATOS = ("licencias", "informe", "assets")
# Lo que PyInstaller metería por su cuenta y el programa no usa. Con
# `pkg_resources` dentro, el binario hecho con el Python de algunas
# distribuciones de Linux (que lo traen sin sus dependencias) se cerraba
# nada más abrirse.
EXCLUIDOS = ("pkg_resources",)

WINDOWS = "windows"
MACOS = "macos"
LINUX = "linux"
# El icono de la aplicación en cada sistema (Linux no usa el del binario:
# allí el icono lo pone la ventana).
ICONOS = {WINDOWS: "gitpush.ico", MACOS: "gitpush.icns"}
# El archivo que se sube a la versión de GitHub.
PAQUETES = {WINDOWS: "GitPush-Studio-windows.zip",
            MACOS: "GitPush-Studio-macos.zip",
            LINUX: "GitPush-Studio-linux.tar.gz"}


def sistema_actual() -> str:
    """«windows», «macos» o «linux» (cualquier otro Unix cuenta como
    Linux)."""
    if sys.platform.startswith("win"):
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX


def orden(un_archivo: bool = False, sistema: Optional[str] = None
          ) -> List[str]:
    """La orden de PyInstaller para `sistema` (el de este equipo si no se
    dice). Lanza ValueError si se pide un archivo único en macOS."""
    sistema = sistema or sistema_actual()
    if un_archivo and sistema == MACOS:
        raise ValueError("En macOS no hay archivo único: lo que se abre es "
                         f"«{NOMBRE}.app». Construye sin --un-archivo.")
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--windowed", "--name", NOMBRE,
            "--collect-data", "customtkinter"]
    for modulo in EXCLUIDOS:
        args += ["--exclude-module", modulo]
    icono = ICONOS.get(sistema)
    if icono:
        args += ["--icon", str(PAQUETE / "assets" / icono)]
    for carpeta in DATOS:
        origen = PAQUETE / carpeta
        if origen.is_dir():
            args += ["--add-data",
                     f"{origen}{os.pathsep}gitpush_studio/{carpeta}"]
    if un_archivo:
        args.append("--onefile")
    args.append(str(RAIZ / "GitPushStudio.pyw"))
    return args


def resultado(sistema: str, un_archivo: bool = False,
              dist: Path = DIST) -> Path:
    """Dónde deja PyInstaller lo construido."""
    if sistema == MACOS:
        return dist / f"{NOMBRE}.app"
    if un_archivo:
        return dist / (f"{NOMBRE}.exe" if sistema == WINDOWS else NOMBRE)
    return dist / NOMBRE


def empaquetar(sistema: str, un_archivo: bool = False, dist: Path = DIST,
               destino: Path = RAIZ) -> Path:
    """Mete lo construido en el archivo que se sube a la versión de
    GitHub (ver la tabla del principio) y devuelve su ruta. Lanza
    FileNotFoundError si aún no se ha construido."""
    origen = resultado(sistema, un_archivo, dist)
    if not origen.exists():
        raise FileNotFoundError(f"No encuentro «{origen}»: construye "
                                "primero (sin --paquete, o con él).")
    archivo = Path(destino) / PAQUETES[sistema]
    if archivo.exists():
        archivo.unlink()
    if sistema == MACOS:
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc",
                        "--keepParent", str(origen), str(archivo)],
                       check=True)
    elif sistema == LINUX:
        with tarfile.open(str(archivo), "w:gz") as tar:
            tar.add(str(origen), arcname=origen.name)
    else:
        _zip_folder(origen, archivo)
    return archivo


def _zip_folder(origen: Path, archivo: Path) -> None:
    """Un zip con `origen` dentro (la carpeta entera, o el archivo)."""
    with zipfile.ZipFile(str(archivo), "w", zipfile.ZIP_DEFLATED) as zipeado:
        if origen.is_file():
            zipeado.write(str(origen), origen.name)
            return
        for carpeta, subcarpetas, archivos in os.walk(str(origen)):
            subcarpetas.sort()
            for nombre in sorted(archivos):
                ruta = Path(carpeta) / nombre
                zipeado.write(str(ruta),
                              ruta.relative_to(origen.parent).as_posix())


def main(argv: Optional[List[str]] = None) -> int:
    lector = argparse.ArgumentParser(
        prog="construir_exe.py",
        description="GitPush Studio como programa que no necesita Python.")
    lector.add_argument("--un-archivo", action="store_true",
                        help="un único ejecutable en vez de una carpeta "
                             "(no en macOS)")
    lector.add_argument("--paquete", action="store_true",
                        help="además, el archivo para subir a la versión de "
                             "GitHub")
    opciones = lector.parse_args(sys.argv[1:] if argv is None else argv)
    sistema = sistema_actual()
    try:
        args = orden(opciones.un_archivo, sistema)
    except ValueError as error:
        print(f"✖ {error}")
        return 2
    print("$ " + " ".join(f'"{a}"' if " " in a else a for a in args))
    codigo = subprocess.run(args, cwd=str(RAIZ)).returncode
    if codigo != 0 or not opciones.paquete:
        return codigo
    archivo = empaquetar(sistema, opciones.un_archivo)
    print(f"✔ Listo para subir: {archivo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
