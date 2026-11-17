# -*- coding: utf-8 -*-
"""Copias del proyecto para romperlo sin tocar el de verdad.

Las pruebas de mutación cambian el código a propósito y ejecutan las
pruebas contra el código roto. Hacerlo sobre el proyecto real tiene dos
problemas: si el proceso muere a mitad, queda un archivo roto en tu
carpeta; y no se pueden probar dos mutaciones a la vez.

Aquí cada trabajador tiene su `Copia`: el proyecto entero en una carpeta
temporal, con su propia carpeta personal (la configuración de la
aplicación y la de git no se comparten con nadie). La mutación se escribe
en la copia, las pruebas se ejecutan en la copia y, al terminar, el
archivo vuelve a su contenido original EN la copia. El proyecto de
verdad solo se lee.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

RAIZ = Path(__file__).resolve().parent.parent
# Lo que se copia: las carpetas con código y los archivos sueltos de la
# raíz. Lo demás que haya junto al proyecto (entornos virtuales, la
# carpeta .git, lo que construyó PyInstaller…) no hace falta.
CARPETAS = ("gitpush_studio", "tests", "tools")
# Dentro de esas carpetas, lo que tampoco (las cachés además estorban:
# con el mismo tamaño y la misma fecha Python reutilizaría el .pyc viejo).
NO_COPIAR = ("__pycache__", "*.pyc")
# Cuántas pruebas se pasan como mucho a un solo proceso: la línea de
# órdenes tiene un límite (en Windows, unos 32 000 caracteres).
PRUEBAS_POR_PROCESO = 150
# Variables que dicen dónde está la carpeta personal en cada sistema.
VARIABLES_DE_CASA = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                     "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")

DETECTADA_POR_FALLO = "fallan las pruebas"
DETECTADA_POR_CUELGUE = "las pruebas no terminan"


@dataclass
class Veredicto:
    """Qué pasó al ejecutar las pruebas contra una mutación."""
    detectada: bool
    motivo: str = ""               # por qué se da por detectada
    salida: str = ""               # el final de lo que dijeron las pruebas


class Copia:
    """El proyecto, copiado a una carpeta temporal para un trabajador."""

    def __init__(self, raiz: Path = RAIZ,
                 carpetas: Sequence[str] = CARPETAS) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="gitpush-mutaciones-"))
        self.proyecto = self.base / "proyecto"
        self.casa = self.base / "casa"
        self.casa.mkdir()
        self.proyecto.mkdir()
        for nombre in carpetas:
            if (raiz / nombre).is_dir():
                shutil.copytree(str(raiz / nombre),
                                str(self.proyecto / nombre),
                                ignore=shutil.ignore_patterns(*NO_COPIAR))
        for entrada in sorted(raiz.iterdir()):
            if entrada.is_file() and not entrada.name.startswith("."):
                shutil.copy2(str(entrada), str(self.proyecto / entrada.name))
        # Archivo (relativo) → su contenido original, mientras está mutado.
        self._originales: Dict[str, bytes] = {}

    # ---- el archivo mutado -------------------------------------------------
    def leer(self, relativo: str) -> bytes:
        """El contenido ORIGINAL de un archivo de la copia."""
        if relativo in self._originales:
            return self._originales[relativo]
        return (self.proyecto / relativo).read_bytes()

    def mutar(self, relativo: str, datos: bytes) -> None:
        """Deja `datos` como contenido del archivo (hasta `restaurar`)."""
        ruta = self.proyecto / relativo
        if relativo not in self._originales:
            self._originales[relativo] = ruta.read_bytes()
        ruta.write_bytes(datos)

    def restaurar(self) -> None:
        """Devuelve a su contenido original todo lo mutado."""
        for relativo, original in list(self._originales.items()):
            (self.proyecto / relativo).write_bytes(original)
            del self._originales[relativo]

    # ---- las pruebas -------------------------------------------------------
    def entorno(self) -> Dict[str, str]:
        """El entorno de las pruebas: sin cachés de bytecode y con la
        carpeta personal de esta copia."""
        entorno = dict(os.environ)
        entorno["PYTHONDONTWRITEBYTECODE"] = "1"
        for variable in VARIABLES_DE_CASA:
            entorno[variable] = str(self.casa)
        return entorno

    def probar(self, argumentos: Sequence[str], segundos: float) -> Veredicto:
        """Ejecuta `python -m unittest <argumentos>` en la copia. La
        mutación está detectada si las pruebas fallan o no terminan a
        tiempo (colgarse también es que algo se rompió)."""
        orden = [sys.executable, "-m", "unittest", *argumentos]
        proceso = subprocess.Popen(
            orden, cwd=str(self.proyecto), env=self.entorno(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, **_grupo_propio())
        try:
            salida, _ = proceso.communicate(timeout=segundos)
        except subprocess.TimeoutExpired:
            _matar_con_sus_hijos(proceso)
            proceso.communicate()
            return Veredicto(True, DETECTADA_POR_CUELGUE)
        texto = salida.decode("utf-8", "replace")[-2000:]
        if proceso.returncode != 0:
            return Veredicto(True, DETECTADA_POR_FALLO, texto)
        return Veredicto(False, "", texto)

    def probar_lista(self, pruebas: Sequence[str], segundos: float
                     ) -> Veredicto:
        """Ejecuta una lista de pruebas (por su nombre completo), parando
        en el primer fallo. Las listas largas se reparten en varios
        procesos para no pasarse del límite de la línea de órdenes."""
        ultimo = Veredicto(False)
        for inicio in range(0, len(pruebas), PRUEBAS_POR_PROCESO):
            lote = list(pruebas[inicio:inicio + PRUEBAS_POR_PROCESO])
            ultimo = self.probar(["-f", *lote], segundos)
            if ultimo.detectada:
                return ultimo
        return ultimo

    def cerrar(self) -> None:
        """Borra la copia."""
        shutil.rmtree(str(self.base), ignore_errors=True)


def _grupo_propio() -> Dict[str, object]:
    """Argumentos para que el proceso de las pruebas tenga su propio
    grupo: así, si se cuelga, se le puede matar con los `git` que haya
    lanzado."""
    if os.name == "posix":
        return {"start_new_session": True}
    return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP",
                                     0)}


def _matar_con_sus_hijos(proceso: "subprocess.Popen[bytes]") -> None:
    """Mata el proceso de las pruebas y lo que haya lanzado."""
    if os.name == "posix":
        try:
            os.killpg(proceso.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        proceso.kill()
    except OSError:
        pass


def repartir(trabajos: Sequence[object], copias: int
             ) -> List[List[object]]:
    """Reparte `trabajos` en `copias` montones, uno a uno (el primero al
    primer montón, el segundo al segundo…), para que todos acaben más o
    menos a la vez."""
    montones: List[List[object]] = [[] for _ in range(max(1, copias))]
    for indice, trabajo in enumerate(trabajos):
        montones[indice % len(montones)].append(trabajo)
    return montones


def procesadores(pedidos: Optional[int]) -> int:
    """Cuántos trabajadores usar: los pedidos o, si no se dijo, uno por
    procesador."""
    if pedidos and pedidos > 0:
        return pedidos
    return max(1, os.cpu_count() or 1)
