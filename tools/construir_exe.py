# -*- coding: utf-8 -*-
"""Construye GitPush Studio como un programa que funciona sin tener Python
instalado: «GitPush Studio.exe» en Windows, «GitPush Studio.app» en macOS
y «GitPush Studio» en Linux.

Lo más fácil: doble clic en este archivo. Si falta PyInstaller o
customtkinter, lo dice y se ofrece a instalarlos (solo si contestas que
sí). Si tu Python tiene instalada alguna copia antigua de un módulo que
ya trae de serie (`typing`, `enum34` o `pathlib`), con la que PyInstaller
se niega a construir, lo explica y se ofrece a desinstalarla (también
solo si contestas que sí). Al terminar abre la carpeta con el programa
construido, señalado para abrirlo con doble clic. Y en Windows la ventana espera a que pulses
Enter antes de cerrarse, también si algo falla, para que se pueda leer
qué pasó (antes se cerraba sola sin dejar leer nada).

Desde una terminal:

    python tools/construir_exe.py              # la carpeta con el programa
    python tools/construir_exe.py --un-archivo # un único ejecutable
    python tools/construir_exe.py --paquete    # …y el archivo para subirlo

PyInstaller no traduce el código a instrucciones de la máquina: empaqueta
el intérprete de Python, el código del proyecto (ya en bytecode),
customtkinter y las carpetas de datos del paquete. Cada sistema construye
el suyo (desde Linux no sale un .exe de Windows).

Todo lo que genera se queda en dos carpetas del proyecto:

    dist/    lo construido (y, con --paquete, el archivo para subir)
    build/   el trabajo intermedio de PyInstaller y su receta («.spec»)

Las dos llevan un «.gitignore» que le dice a Git que no suba nada de
ellas: si no, al publicar el proyecto se subirían decenas de megas de
programa construido. Cada vez que construye, PyInstaller sustituye lo que
dejó la vez anterior («dist/GitPush Studio» y «build/GitPush Studio»): no
guardes nada tuyo ahí dentro. En el resto del proyecto no toca nada.

La carpeta arranca más rápido; el archivo único es más cómodo de mover,
pero cada vez que se abre se descomprime en una carpeta temporal (y
algunos antivirus lo miran con lupa). En macOS no hay archivo único: lo
que se abre es la aplicación «GitPush Studio.app».

Con `--paquete` deja además, en «dist/», el archivo que se adjunta a la
versión de GitHub:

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
import importlib.util
import ntpath
import os
import subprocess
import sys
import tarfile
import traceback
import zipfile
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from consola import preparar_salida  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
PAQUETE = RAIZ / "gitpush_studio"
# Lo construido y, con --paquete, el archivo para subir.
DIST = RAIZ / "dist"
# El trabajo intermedio de PyInstaller y la receta («.spec») que escribe.
TRABAJO = RAIZ / "build"
NOMBRE = "GitPush Studio"
# Carpetas de datos del paquete que el programa necesita (se buscan junto
# al código, con `Path(__file__)`).
DATOS = ("licencias", "informe", "assets")
# Lo que PyInstaller metería por su cuenta y el programa no usa. Con
# `pkg_resources` dentro, el binario hecho con el Python de algunas
# distribuciones de Linux (que lo traen sin sus dependencias) se cerraba
# nada más abrirse.
EXCLUIDOS = ("pkg_resources",)
# El «.gitignore» de «dist/» y de «build/». El asterisco abarca todo lo de
# la carpeta, también a él mismo: Git no sube nada de ahí.
IGNORAR_TODO = ("# Lo crea tools/construir_exe.py: todo lo de esta carpeta se\n"
                "# genera al construir el programa, y Git no lo sube.\n"
                "*\n")

WINDOWS = "windows"
MACOS = "macos"
LINUX = "linux"
# Cómo se llama cada sistema en los mensajes.
NOMBRES_SISTEMA = {WINDOWS: "Windows", MACOS: "macOS", LINUX: "Linux"}
# El icono de la aplicación en cada sistema (Linux no usa el del binario:
# allí el icono lo pone la ventana).
ICONOS = {WINDOWS: "gitpush.ico", MACOS: "gitpush.icns"}
# El archivo que se sube a la versión de GitHub.
PAQUETES = {WINDOWS: "GitPush-Studio-windows.zip",
            MACOS: "GitPush-Studio-macos.zip",
            LINUX: "GitPush-Studio-linux.tar.gz"}

# Lo que hace falta tener instalado para construir: (paquete de pip, el
# módulo con el que se importa).
REQUISITOS: Tuple[Tuple[str, str], ...] = (("pyinstaller", "PyInstaller"),
                                           ("customtkinter", "customtkinter"))
# Las respuestas que cuentan como «sí».
SI = ("s", "si", "sí", "y", "yes")
# Copias antiguas de módulos que hoy trae Python de serie (eran para
# Python 2 y para los primeros Python 3) que a veces quedan instaladas de
# algún proyecto viejo. Python usa siempre los suyos y no las toca, pero
# PyInstaller se niega a construir mientras estén: es su misma lista.
OBSOLETOS: Tuple[str, ...] = ("enum34", "typing", "pathlib")

# El lanzador de Python en Windows. Python mismo es todo lo que empieza
# por «python»: «python.exe», «pythonw.exe», «python3.12.exe»…
LANZADORES = ("py.exe", "pyw.exe")
# Hueco para los programas conectados a la consola: con doble clic son
# dos (el lanzador y Python); desde una terminal, unos pocos más.
MAX_EN_CONSOLA = 64
# El permiso que basta para leer el nombre de un programa en marcha
# (PROCESS_QUERY_LIMITED_INFORMATION).
SOLO_CONSULTAR = 0x1000
# Lo más larga que puede ser una ruta en Windows, en caracteres.
MAX_RUTA = 32768
PREGUNTA_ENTER = "\nPulsa Enter para cerrar esta ventana…"


# ------------------------------------------------------------------ #
#  La orden de PyInstaller y lo que deja                              #
# ------------------------------------------------------------------ #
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
            "--distpath", str(DIST),
            "--workpath", str(TRABAJO),
            "--specpath", str(TRABAJO),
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


def ejecutable(sistema: str, un_archivo: bool = False,
               dist: Path = DIST) -> Path:
    """Lo que se abre con doble clic: en macOS, la aplicación; si es un
    archivo único, él mismo; si es una carpeta, el programa de dentro."""
    construido = resultado(sistema, un_archivo, dist)
    if sistema == MACOS or un_archivo:
        return construido
    programa = f"{NOMBRE}.exe" if sistema == WINDOWS else NOMBRE
    return construido / programa


def next_steps(sistema: str, un_archivo: bool = False) -> List[str]:
    """Qué hacer con lo construido (se enseña debajo de su ruta)."""
    pasos = ["Ábrelo con doble clic."]
    if sistema == MACOS:
        return pasos
    if un_archivo:
        pasos.append("Es un único archivo: puedes moverlo donde quieras.")
        return pasos
    pasos.append(f"Para llevarlo a otro sitio, copia la carpeta «{NOMBRE}» "
                 "entera:")
    pasos.append("el programa solo, sin lo que tiene al lado, no arranca.")
    return pasos


def prepare_output_folders(carpetas: Sequence[Path] = (DIST, TRABAJO)
                           ) -> None:
    """Crea las carpetas donde PyInstaller deja lo construido y su
    trabajo, cada una con un «.gitignore» para que Git no suba nada de
    ellas (al publicar el proyecto, también con GitPush Studio, se
    subirían decenas de megas de programa construido).

    Un «.gitignore» que ya esté ahí no se toca, ni siquiera si es un
    enlace: se crea en exclusiva (modo «x»), que falla si ya existe algo
    con ese nombre en vez de escribir encima o seguir el enlace."""
    for carpeta in carpetas:
        carpeta.mkdir(parents=True, exist_ok=True)
        try:
            with open(carpeta / ".gitignore", "x", encoding="utf-8",
                      newline="\n") as ignorar:
                ignorar.write(IGNORAR_TODO)
        except FileExistsError:
            continue


def empaquetar(sistema: str, un_archivo: bool = False, dist: Path = DIST,
               destino: Path = DIST) -> Path:
    """Mete lo construido en el archivo que se sube a la versión de
    GitHub (ver la tabla del principio) y devuelve su ruta. Lanza
    FileNotFoundError si aún no se ha construido.

    Solo sustituye el archivo de ese mismo nombre si ya estaba (el de la
    vez anterior); nada más de `destino` se toca."""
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


# ------------------------------------------------------------------ #
#  Lo que hace falta antes de empezar                                 #
# ------------------------------------------------------------------ #
def missing_requirements() -> List[str]:
    """Los paquetes de pip que faltan para construir ([] si no falta
    ninguno). Solo mira si están: no los importa."""
    faltan: List[str] = []
    for paquete, modulo in REQUISITOS:
        if importlib.util.find_spec(modulo) is None:
            faltan.append(paquete)
    return faltan


def pip_command(packages: Sequence[str]) -> List[str]:
    """La orden que los instala con ESTE Python, el mismo que va a
    construir (con un «pip» suelto podrían ir a parar a otro)."""
    return [sys.executable, "-m", "pip", "install", *packages]


def shown(command: Sequence[str]) -> str:
    """Una orden tal como se escribiría en la terminal."""
    partes: List[str] = []
    for parte in command:
        partes.append(f'"{parte}"' if " " in parte else parte)
    return " ".join(partes)


def is_interactive() -> bool:
    """¿Hay alguien delante que pueda contestar? Una consola de verdad sí;
    el registro de GitHub o la salida enviada a un archivo, no."""
    entrada = sys.stdin
    if entrada is None:
        return False
    try:
        return bool(entrada.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def ask_yes(question: str, read: Callable[[str], str] = input) -> bool:
    """Pregunta sí o no. Solo «s», «si», «sí», «y» o «yes» son un sí;
    cualquier otra cosa, o cerrar la entrada, es un no."""
    try:
        respuesta = read(question)
    except (EOFError, KeyboardInterrupt):
        return False
    return respuesta.strip().lower() in SI


def ensure_requirements(read: Callable[[str], str] = input) -> bool:
    """Comprueba que están PyInstaller y customtkinter. Si falta alguno,
    lo dice y, si hay alguien delante, se ofrece a instalarlo: solo lo
    instala si contesta que sí. Devuelve True si ya se puede construir."""
    faltan = missing_requirements()
    if not faltan:
        return True
    instalar = pip_command(faltan)
    print(f"Para construir el programa falta: {', '.join(faltan)}.")
    if len(faltan) == 1:
        pregunta = "¿Lo instalo ahora? (s/n) "
    else:
        pregunta = "¿Los instalo ahora? (s/n) "
    if is_interactive() and ask_yes(pregunta, read):
        # Sin volver a mirar después: si pip lo deja en una carpeta que este
        # Python aún no tenía en su lista, aquí no se vería, pero PyInstaller
        # (que arranca de cero) sí lo encuentra.
        if subprocess.run(instalar).returncode == 0:
            return True
        print("✖ No se pudo instalar. Prueba tú en una terminal:")
    else:
        print("Se instala en una terminal con:")
    print(f"    {shown(instalar)}")
    print("y luego vuelve a construir.")
    return False


def obsolete_backports() -> List[str]:
    """Las copias antiguas de OBSOLETOS que tiene instaladas este Python
    ([] si ninguna). Solo mira si están: no las importa."""
    from importlib.metadata import PackageNotFoundError, distribution
    encontradas: List[str] = []
    for nombre in OBSOLETOS:
        try:
            distribution(nombre)
        except PackageNotFoundError:
            continue
        encontradas.append(nombre)
    return encontradas


def is_conda() -> bool:
    """¿Es un Python de conda (Anaconda, Miniconda)? Allí los paquetes se
    quitan con conda, no con pip."""
    for prefijo in (sys.prefix, sys.base_prefix):
        if os.path.isdir(os.path.join(prefijo, "conda-meta")):
            return True
    return False


def uninstall_command(packages: Sequence[str]) -> List[str]:
    """La orden que los desinstala de ESTE Python, sin volver a preguntar
    (cuando la ejecuta este archivo, ya ha preguntado él)."""
    if is_conda():
        return ["conda", "remove", "--yes", *packages]
    return [sys.executable, "-m", "pip", "uninstall", "--yes", *packages]


def ensure_no_obsolete(read: Callable[[str], str] = input) -> bool:
    """Comprueba que no hay copias antiguas de OBSOLETOS. Si hay alguna,
    explica por qué estorba y, si hay alguien delante, se ofrece a
    desinstalarla: solo lo hace si contesta que sí. En conda solo dice la
    orden (conda puede no estar a mano desde aquí). Devuelve True si ya se
    puede construir."""
    obsoletos = obsolete_backports()
    if not obsoletos:
        return True
    nombres = ", ".join(f"«{nombre}»" for nombre in obsoletos)
    if len(obsoletos) == 1:
        print(f"Este Python tiene instalado {nombres}, una copia antigua "
              "de un módulo que Python ya trae de serie.")
        pregunta = "¿Lo desinstalo ahora? (s/n) "
    else:
        print(f"Este Python tiene instalados {nombres}, copias antiguas de "
              "módulos que Python ya trae de serie.")
        pregunta = "¿Los desinstalo ahora? (s/n) "
    print("Python usa siempre los suyos, así que eso no lo usa nada; pero "
          "PyInstaller no construye mientras esté instalado.")
    quitar = uninstall_command(obsoletos)
    if not is_conda() and is_interactive() and ask_yes(pregunta, read):
        if subprocess.run(quitar).returncode == 0:
            return True
        print("✖ No se pudo desinstalar. Prueba tú en una terminal:")
    else:
        print("Se desinstala en una terminal con:")
    print(f"    {shown(quitar)}")
    print("y luego vuelve a construir.")
    return False


# ------------------------------------------------------------------ #
#  La consola                                                         #
# ------------------------------------------------------------------ #
def console_programs() -> Optional[List[str]]:
    """Los nombres, en minúsculas, de los programas conectados a esta
    consola de Windows («py.exe», «python.exe», «cmd.exe»…); None si no se
    pueden saber (no hay consola, o Windows no deja mirarlo)."""
    import ctypes
    from ctypes import wintypes

    # Una copia propia de kernel32: los tipos que se declaran aquí no
    # cambian los de `ctypes.windll.kernel32`, que puede usar otro código.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetConsoleProcessList.argtypes = (
        ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
    kernel32.GetConsoleProcessList.restype = wintypes.DWORD
    kernel32.OpenProcess.argtypes = (
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD))
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    identificadores = (wintypes.DWORD * MAX_EN_CONSOLA)()
    cuantos = kernel32.GetConsoleProcessList(identificadores, MAX_EN_CONSOLA)
    # 0: no hay consola. Más de los que caben: entonces no rellena nada.
    if cuantos == 0 or cuantos > MAX_EN_CONSOLA:
        return None
    nombres: List[str] = []
    for identificador in identificadores[:cuantos]:
        nombre = _program_name(kernel32, identificador)
        if nombre is None:
            return None
        nombres.append(nombre)
    return nombres


def _program_name(kernel32: Any, identificador: int) -> Optional[str]:
    """El nombre del programa en marcha con ese identificador («py.exe»);
    None si Windows no deja mirarlo."""
    import ctypes
    from ctypes import wintypes

    manejador = kernel32.OpenProcess(SOLO_CONSULTAR, False, identificador)
    if not manejador:
        return None
    try:
        tamano = wintypes.DWORD(MAX_RUTA)
        ruta = ctypes.create_unicode_buffer(MAX_RUTA)
        if not kernel32.QueryFullProcessImageNameW(manejador, 0, ruta,
                                                   ctypes.byref(tamano)):
            return None
        return ntpath.basename(ruta.value).lower()
    finally:
        kernel32.CloseHandle(manejador)


def is_python(program: str) -> bool:
    """¿Es Python o su lanzador («py.exe», «python.exe»,
    «python3.12.exe»…)?"""
    return program in LANZADORES or program.startswith("python")


def opened_with_double_click(
        programs: Callable[[], Optional[List[str]]] = console_programs,
        system: Optional[str] = None) -> bool:
    """¿Se abrió con doble clic en Windows?

    Entonces la consola es solo de Python (y del lanzador «py») y se
    cierra en cuanto termina. Desde una terminal también está ella (cmd,
    PowerShell…), que se queda abierta: ahí no hace falta esperar. Sin
    nadie delante (GitHub) nunca. Y ante la duda, sí: peor es que la
    ventana se cierre sin poder leerse."""
    if (system or sistema_actual()) != WINDOWS:
        return False
    if not is_interactive():
        return False
    try:
        nombres = programs()
    except Exception:                                       # noqa: BLE001
        nombres = None
    if not nombres:
        return True
    return all(is_python(nombre) for nombre in nombres)


def wait_for_enter(read: Callable[[str], str] = input) -> None:
    """Espera a que se pulse Enter (o se cierre la entrada)."""
    try:
        read(PREGUNTA_ENTER)
    except (EOFError, KeyboardInterrupt):
        return


def reveal(path: Path) -> bool:
    """Abre la carpeta del programa construido con él señalado, para
    abrirlo con doble clic sin buscarlo. Si no se puede, no pasa nada: su
    ruta ya está escrita en la ventana. Devuelve si se pudo."""
    if str(RAIZ) not in sys.path:
        sys.path.insert(0, str(RAIZ))
    try:
        from gitpush_studio.core.desktop import reveal_in_folder
        return bool(reveal_in_folder(path))
    except Exception:                                       # noqa: BLE001
        return False


# ------------------------------------------------------------------ #
#  Construir                                                          #
# ------------------------------------------------------------------ #
def read_options(argv: Optional[List[str]]) -> argparse.Namespace:
    """Las opciones de la línea de órdenes (las de `sys.argv` si no se
    dan). Con --help o una opción que no existe, argparse escribe por qué
    y lanza SystemExit."""
    lector = argparse.ArgumentParser(
        prog="construir_exe.py",
        description="GitPush Studio como programa que no necesita Python.")
    lector.add_argument("--un-archivo", action="store_true",
                        help="un único ejecutable en vez de una carpeta "
                             "(no en macOS)")
    lector.add_argument("--paquete", action="store_true",
                        help="además, el archivo para subir a la versión de "
                             "GitHub")
    return lector.parse_args(sys.argv[1:] if argv is None else argv)


def build(argv: Optional[List[str]], double_click: bool = False,
          read: Callable[[str], str] = input) -> int:
    """Lee las opciones, comprueba lo que hace falta, construye y, si se
    pidió, empaqueta. Con doble clic, además, abre la carpeta del
    programa. Devuelve el código de salida."""
    opciones = read_options(argv)
    sistema = sistema_actual()
    try:
        args = orden(opciones.un_archivo, sistema)
    except ValueError as error:
        print(f"✖ {error}")
        return 2
    if not ensure_requirements(read):
        return 1
    if not ensure_no_obsolete(read):
        return 1
    prepare_output_folders()
    print(f"Construyendo {NOMBRE} para {NOMBRES_SISTEMA[sistema]}: tarda un "
          "par de minutos.")
    print("$ " + shown(args))
    codigo = subprocess.run(args, cwd=str(RAIZ)).returncode
    if codigo != 0:
        print(f"✖ PyInstaller terminó con un error (código {codigo}): lo "
              "que falló está justo encima.")
        return codigo
    programa = ejecutable(sistema, opciones.un_archivo)
    print(f"\n✔ Programa construido: {programa}")
    for paso in next_steps(sistema, opciones.un_archivo):
        print(f"  {paso}")
    if opciones.paquete:
        archivo = empaquetar(sistema, opciones.un_archivo)
        print(f"✔ Listo para subir: {archivo}")
    if double_click:
        reveal(programa)
    return 0


def exit_code(salida: SystemExit) -> int:
    """El código con el que termina un SystemExit: sin código, 0; con un
    número, ese; con un texto, se escribe y es 1."""
    codigo = salida.code
    if codigo is None:
        return 0
    if isinstance(codigo, int):
        return codigo
    print(codigo, file=sys.stderr)
    return 1


def main(argv: Optional[List[str]] = None,
         read: Callable[[str], str] = input) -> int:
    """Construye y, si se abrió con doble clic, espera a que se lea el
    resultado antes de que la ventana se cierre. También tras un error,
    una opción que no existe o Ctrl+C: es justo cuando más falta hace
    leer lo que pasó."""
    doble_clic = opened_with_double_click()
    try:
        codigo = build(argv, doble_clic, read)
    except SystemExit as salida:
        # argparse sale así con --help o con una opción que no existe (y
        # ya ha escrito por qué).
        codigo = exit_code(salida)
    except KeyboardInterrupt:
        print("\nDetenido.")
        codigo = 130
    except Exception as error:                              # noqa: BLE001
        traceback.print_exc()
        print(f"✖ Error inesperado: {type(error).__name__}: {error}")
        codigo = 1
    if doble_clic:
        wait_for_enter(read)
    return codigo


if __name__ == "__main__":
    # Que un «✔» no tumbe la construcción cuando la salida va a un registro
    # que no lo admite (como el de GitHub en Windows, en cp1252): sale «?».
    preparar_salida()
    sys.exit(main())
