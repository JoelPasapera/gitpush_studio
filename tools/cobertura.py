# -*- coding: utf-8 -*-
"""Qué líneas del programa ejecutan las pruebas, y cuáles no.

    python tools/cobertura.py                      # resumen por partes
    python tools/cobertura.py --zonas              # exige las zonas delicadas
    python tools/cobertura.py --json informe.json  # el detalle, a un archivo
    python tools/cobertura.py --marcas             # lo marcado «sin cubrir»
    python tools/cobertura.py tests.test_backups   # solo con esas pruebas

Una prueba que no ejecuta una línea no puede defenderla: si esa línea se
rompe, nadie se entera. Esta herramienta ejecuta la suite apuntando cada
línea del paquete por la que pasa y enseña lo que queda sin pisar.

ZONAS DELICADAS (`tools/zonas_delicadas.json`): las funciones que borran,
sobrescriben o deciden qué se publica. Con `--zonas` se exige que las
pruebas ejecuten TODAS sus líneas; si falta una, sale con código 1 y dice
cuál. Lo que de verdad no se puede ejecutar en una prueba (solo ocurre en
Windows, o ante un fallo del disco que no se sabe provocar) se marca en
el propio código, con el motivo a la vista de quien lo lea:

    except PermissionError:      # sin cubrir: solo en Windows (…)

La marca vale para su línea y, si la línea abre un bloque (acaba en
«:»), para todo el bloque. `--marcas` las lista todas: son una deuda
declarada, no un permiso.

No instala nada: usa `sys.monitoring` (Python 3.12 o posterior), que
apunta cada línea una sola vez y casi no frena las pruebas. En versiones
anteriores recurre a `sys.settrace`, que da lo mismo más despacio.
"""

import argparse
import ast
import dis
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import (Callable, Dict, Iterable, List, Optional, Sequence, Set,
                    Tuple)

sys.path.insert(0, str(Path(__file__).resolve().parent))

from consola import preparar_salida  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
PAQUETE = RAIZ / "gitpush_studio"
ZONAS = Path(__file__).resolve().parent / "zonas_delicadas.json"
# La marca de lo que no se puede ejecutar en las pruebas (con su motivo).
MARCA = "# sin cubrir:"
# El módulo entero es zona delicada.
TODO = "*"
# Índice de «ninguna prueba»: lo que se ejecuta al cargar los módulos.
AL_CARGAR = -1

Linea = Tuple[str, int]            # (archivo relativo al paquete, número)


# ------------------------------------------------------------------ #
#  Apuntar lo que se ejecuta                                          #
# ------------------------------------------------------------------ #
class Registro:
    """Las líneas del paquete por las que pasó la ejecución.

    Con `por_prueba`, además, qué prueba pasó por cada una (solo de los
    archivos que acepta `interesa`: guardarlo de todo ocuparía mucho).
    """

    def __init__(self, por_prueba: bool = False,
                 interesa: Optional[Callable[[str], bool]] = None) -> None:
        self.vistas: Set[Linea] = set()
        self.por_prueba = por_prueba
        self.interesa = interesa or (lambda _archivo: True)
        self.de_prueba: Dict[Linea, Set[int]] = {}
        self.pruebas: List[str] = []           # el nombre de cada prueba
        self.duraciones: List[float] = []      # lo que tardó cada una
        self.actual = AL_CARGAR
        self._inicio = 0.0
        self._prefijo = str(PAQUETE) + os.sep
        self._relativos: Dict[str, Optional[str]] = {}
        # Lo que hay que llamar para que las líneas ya apuntadas vuelvan a
        # avisar (lo pone el vigilante; solo hace falta por prueba).
        self.reiniciar: Callable[[], None] = lambda: None

    def relativo(self, archivo: str) -> Optional[str]:
        """La ruta dentro del paquete («core/git.py»), o None si el
        archivo no es del paquete."""
        if archivo not in self._relativos:
            absoluto = os.path.abspath(archivo)
            dentro = absoluto.startswith(self._prefijo)
            self._relativos[archivo] = Path(absoluto).relative_to(
                PAQUETE).as_posix() if dentro else None
        return self._relativos[archivo]

    def anotar(self, archivo: str, numero: int) -> None:
        """Una línea ejecutada."""
        relativo = self.relativo(archivo)
        if relativo is None:
            return
        linea = (relativo, numero)
        self.vistas.add(linea)
        if self.por_prueba and self.interesa(relativo):
            self.de_prueba.setdefault(linea, set()).add(self.actual)

    def empezar(self, nombre: str) -> None:
        """Empieza una prueba: lo que se ejecute desde ahora es suyo."""
        self.pruebas.append(nombre)
        self.actual = len(self.pruebas) - 1
        self._inicio = time.perf_counter()
        if self.por_prueba:
            self.reiniciar()

    def terminar(self) -> None:
        """Termina la prueba en curso."""
        self.duraciones.append(time.perf_counter() - self._inicio)
        self.actual = AL_CARGAR


def _vigilar_con_monitoring(registro: Registro) -> Callable[[], None]:
    """Apunta con `sys.monitoring`; devuelve cómo dejar de vigilar."""
    monitor = sys.monitoring                     # type: ignore[attr-defined]
    herramienta = monitor.COVERAGE_ID
    monitor.use_tool_id(herramienta, "gitpush-cobertura")

    def linea(code: object, numero: int) -> object:
        registro.anotar(code.co_filename, numero)   # type: ignore[attr-defined]
        # Esa línea ya está apuntada: que no vuelva a avisar (hasta que
        # empiece otra prueba, si se apunta por prueba).
        return monitor.DISABLE

    monitor.register_callback(herramienta, monitor.events.LINE, linea)
    monitor.set_events(herramienta, monitor.events.LINE)
    registro.reiniciar = monitor.restart_events

    def parar() -> None:
        monitor.set_events(herramienta, 0)
        monitor.register_callback(herramienta, monitor.events.LINE, None)
        monitor.free_tool_id(herramienta)

    return parar


def _vigilar_con_settrace(registro: Registro) -> Callable[[], None]:
    """Apunta con `sys.settrace` (cualquier versión de Python, más
    despacio); devuelve cómo dejar de vigilar."""

    def en_funcion(frame: object, evento: str, _dato: object) -> object:
        if evento == "line":
            registro.anotar(frame.f_code.co_filename,   # type: ignore[attr-defined]
                            frame.f_lineno)             # type: ignore[attr-defined]
        return en_funcion

    def al_entrar(frame: object, evento: str, _dato: object) -> object:
        if evento != "call":
            return None
        archivo = frame.f_code.co_filename           # type: ignore[attr-defined]
        return en_funcion if registro.relativo(archivo) is not None else None

    sys.settrace(al_entrar)
    threading.settrace(al_entrar)

    def parar() -> None:
        sys.settrace(None)
        threading.settrace(None)                     # type: ignore[arg-type]

    return parar


def vigilar(registro: Registro, traza: bool = False) -> Callable[[], None]:
    """Empieza a apuntar en `registro`; devuelve cómo parar. `traza`
    fuerza `sys.settrace` aunque haya `sys.monitoring`."""
    if hasattr(sys, "monitoring") and not traza:
        return _vigilar_con_monitoring(registro)
    return _vigilar_con_settrace(registro)


# ------------------------------------------------------------------ #
#  Ejecutar las pruebas                                               #
# ------------------------------------------------------------------ #
def _resultado_para(registro: Registro) -> type:
    """Una clase de resultados que avisa al registro de cada prueba."""

    class Resultado(unittest.TextTestResult):

        def startTest(self, test: unittest.TestCase) -> None:   # noqa: N802
            super().startTest(test)
            registro.empezar(test.id())

        def stopTest(self, test: unittest.TestCase) -> None:    # noqa: N802
            registro.terminar()
            super().stopTest(test)

    return Resultado


def ejecutar_pruebas(registro: Registro, nombres: Sequence[str] = (),
                     traza: bool = False, verbosidad: int = 0
                     ) -> unittest.TestResult:
    """Ejecuta la suite (o las pruebas de `nombres`) apuntando en
    `registro` lo que pisa. Hay que llamarla ANTES de importar el
    paquete: las líneas que se ejecutan al cargar cada módulo (sus `def`,
    sus constantes) también cuentan."""
    if str(RAIZ) not in sys.path:
        sys.path.insert(0, str(RAIZ))
    os.chdir(str(RAIZ))
    # Las pruebas se ejecutan en ESTE proceso: si alguna dejara cambiada
    # la salida estándar o la carpeta actual, el informe se perdería.
    salidas = (sys.stdout, sys.stderr)
    descriptores = _guardar_descriptores()
    parar = vigilar(registro, traza)
    try:
        cargador = unittest.defaultTestLoader
        if nombres:
            suite = cargador.loadTestsFromNames(list(nombres))
        else:
            suite = cargador.discover(str(RAIZ / "tests"),
                                      top_level_dir=str(RAIZ))
        ejecutor = unittest.TextTestRunner(
            verbosity=verbosidad, resultclass=_resultado_para(registro))
        return ejecutor.run(suite)
    finally:
        parar()
        sys.stdout, sys.stderr = salidas
        _restaurar_descriptores(descriptores)
        os.chdir(str(RAIZ))


def _guardar_descriptores() -> List[Tuple[int, int]]:
    """Copias de los descriptores de la salida estándar y la de errores:
    [(descriptor, su copia)]."""
    copias: List[Tuple[int, int]] = []
    for descriptor in (1, 2):
        try:
            copias.append((descriptor, os.dup(descriptor)))
        except OSError:
            continue
    return copias


def _restaurar_descriptores(copias: List[Tuple[int, int]]) -> None:
    """Deja la salida estándar y la de errores como estaban."""
    for descriptor, copia in copias:
        try:
            os.dup2(copia, descriptor)
        except OSError:
            pass
        finally:
            os.close(copia)


# ------------------------------------------------------------------ #
#  Qué líneas hay, y cuáles están marcadas                            #
# ------------------------------------------------------------------ #
def lineas_ejecutables(ruta: Path) -> Set[int]:
    """Las líneas de un archivo que tienen algo que ejecutar (las de
    todas sus funciones y clases)."""
    lineas: Set[int] = set()
    pendientes = [compile(ruta.read_text(encoding="utf-8"), str(ruta),
                          "exec")]
    while pendientes:
        codigo = pendientes.pop()
        for _posicion, numero in dis.findlinestarts(codigo):
            if numero:
                lineas.add(numero)
        pendientes.extend(constante for constante in codigo.co_consts
                          if hasattr(constante, "co_code"))
    return lineas


def _sangria(linea: str) -> int:
    return len(linea) - len(linea.lstrip(" \t"))


def lineas_marcadas(fuente: str) -> Dict[int, str]:
    """Línea → motivo de lo marcado «sin cubrir». La marca de una línea
    que abre un bloque vale para el bloque entero."""
    lineas = fuente.splitlines()
    marcadas: Dict[int, str] = {}
    for indice, linea in enumerate(lineas):
        posicion = linea.find(MARCA)
        if posicion < 0:
            continue
        motivo = linea[posicion + len(MARCA):].strip()
        marcadas[indice + 1] = motivo
        codigo = linea[:posicion].rstrip()
        if not codigo.endswith(":"):
            continue
        # El bloque: lo que sigue con más sangría que su cabecera.
        base = _sangria(linea)
        for siguiente in range(indice + 1, len(lineas)):
            texto = lineas[siguiente]
            if texto.strip() and _sangria(texto) <= base:
                break
            marcadas.setdefault(siguiente + 1, motivo)
    return marcadas


def rangos_de_funciones(fuente: str) -> Dict[str, Tuple[int, int]]:
    """Nombre calificado («función», «Clase.método») → (primera línea,
    última) de cada función de primer nivel o método."""
    rangos: Dict[str, Tuple[int, int]] = {}

    def recorrer(nodos: Iterable[ast.stmt], prefijo: str) -> None:
        for nodo in nodos:
            if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
                primera = min([nodo.lineno] + [d.lineno for d in
                                               nodo.decorator_list])
                rangos[prefijo + nodo.name] = (primera,
                                               nodo.end_lineno or nodo.lineno)
            elif isinstance(nodo, ast.ClassDef):
                recorrer(nodo.body, prefijo + nodo.name + ".")

    recorrer(ast.parse(fuente).body, "")
    return rangos


# ------------------------------------------------------------------ #
#  El informe                                                         #
# ------------------------------------------------------------------ #
class Modulo:
    """Lo que se sabe de un archivo del paquete tras ejecutar las
    pruebas."""

    def __init__(self, relativo: str, vistas: Set[Linea]) -> None:
        self.relativo = relativo
        ruta = PAQUETE / relativo
        self.fuente = ruta.read_text(encoding="utf-8")
        self.ejecutables = lineas_ejecutables(ruta)
        self.cubiertas = {numero for (archivo, numero) in vistas
                          if archivo == relativo} & self.ejecutables
        self.marcadas = lineas_marcadas(self.fuente)

    @property
    def sin_cubrir(self) -> List[int]:
        return sorted(self.ejecutables - self.cubiertas)

    def faltan_en(self, primera: int, ultima: int) -> List[int]:
        """Lo que falta por ejecutar en ese tramo, sin lo marcado."""
        return [numero for numero in self.sin_cubrir
                if primera <= numero <= ultima
                and numero not in self.marcadas]

    def texto(self, numero: int) -> str:
        return self.fuente.splitlines()[numero - 1].strip()


def modulos(vistas: Set[Linea]) -> Dict[str, Modulo]:
    """Cada archivo del paquete con su cobertura."""
    return {ruta.relative_to(PAQUETE).as_posix():
            Modulo(ruta.relative_to(PAQUETE).as_posix(), vistas)
            for ruta in sorted(PAQUETE.rglob("*.py"))}


def _porcentaje(cubiertas: int, total: int) -> str:
    return f"{100.0 * cubiertas / max(1, total):5.1f} %"


def resumen(informe: Dict[str, Modulo]) -> List[str]:
    """Las líneas del resumen: por partes y los módulos menos cubiertos."""
    partes = (("todo", ""), ("núcleo", "core/"), ("interfaz", "ui/"),
              ("línea de órdenes", "cli.py"))
    salida: List[str] = []
    for nombre, prefijo in partes:
        elegidos = [m for m in informe.values()
                    if m.relativo.startswith(prefijo)]
        total = sum(len(m.ejecutables) for m in elegidos)
        cubiertas = sum(len(m.cubiertas) for m in elegidos)
        salida.append(f"{nombre:<17} {_porcentaje(cubiertas, total)}  "
                      f"({cubiertas} de {total} líneas)")
    salida.append("")
    salida.append("Con más líneas sin ejecutar:")
    peores = sorted(informe.values(), key=lambda m: -len(m.sin_cubrir))
    for modulo in peores[:15]:
        if not modulo.sin_cubrir:
            break
        salida.append(f"  {len(modulo.sin_cubrir):4d} sin ejecutar "
                      f"({_porcentaje(len(modulo.cubiertas), len(modulo.ejecutables))})"
                      f"  {modulo.relativo}")
    return salida


def cargar_zonas(ruta: Path = ZONAS) -> Dict[str, List[str]]:
    """{archivo (relativo a la raíz del proyecto): [funciones]} de las
    zonas delicadas."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict):
        raise SystemExit(f"{ruta}: se esperaba un objeto archivo → funciones")
    zonas: Dict[str, List[str]] = {}
    for archivo, funciones in datos.items():
        if archivo.startswith("_"):
            continue                       # comentarios del propio archivo
        if not isinstance(funciones, list) \
                or not all(isinstance(f, str) for f in funciones):
            raise SystemExit(f"{ruta}: «{archivo}» tiene que llevar una "
                             "lista de nombres de función")
        zonas[archivo] = funciones
    return zonas


def tramos_de_zona(archivo: str, funciones: Sequence[str]
                   ) -> Dict[str, Tuple[int, int]]:
    """Función → (primera línea, última) de una zona; con «*», el archivo
    entero. SystemExit si una función ya no existe (la lista de zonas se
    quedó vieja)."""
    fuente = (RAIZ / archivo).read_text(encoding="utf-8")
    if TODO in funciones:
        return {TODO: (1, len(fuente.splitlines()))}
    rangos = rangos_de_funciones(fuente)
    tramos: Dict[str, Tuple[int, int]] = {}
    for funcion in funciones:
        if funcion not in rangos:
            raise SystemExit(f"Zonas delicadas: «{funcion}» ya no existe en "
                             f"{archivo}. Actualiza {ZONAS.name}.")
        tramos[funcion] = rangos[funcion]
    return tramos


def faltas_en_zonas(informe: Dict[str, Modulo],
                    zonas: Dict[str, List[str]]) -> List[str]:
    """Lo que las pruebas no ejecutan dentro de las zonas delicadas
    (vacío si las ejecutan enteras)."""
    faltas: List[str] = []
    prefijo = PAQUETE.name + "/"
    for archivo, funciones in sorted(zonas.items()):
        relativo = archivo[len(prefijo):] if archivo.startswith(prefijo) \
            else archivo
        modulo = informe.get(relativo)
        if modulo is None:
            raise SystemExit(f"Zonas delicadas: no existe {archivo}.")
        for funcion, (primera, ultima) in sorted(
                tramos_de_zona(archivo, funciones).items()):
            for numero in modulo.faltan_en(primera, ultima):
                faltas.append(f"{archivo}:{numero} ({funcion}): "
                              f"{modulo.texto(numero)}")
    return faltas


def marcas(informe: Dict[str, Modulo]) -> List[str]:
    """Cada línea marcada «sin cubrir» que de verdad no se ejecutó, con
    su motivo (y las que sí se ejecutan: la marca sobra)."""
    salida: List[str] = []
    for modulo in informe.values():
        for numero, motivo in sorted(modulo.marcadas.items()):
            if numero not in modulo.ejecutables:
                continue
            sobra = " [SE EJECUTA: la marca sobra]" \
                if numero in modulo.cubiertas else ""
            salida.append(f"gitpush_studio/{modulo.relativo}:{numero}: "
                          f"{motivo or '(sin motivo)'}{sobra}")
    return salida


def a_json(informe: Dict[str, Modulo]) -> Dict[str, object]:
    return {modulo.relativo: {"lineas": len(modulo.ejecutables),
                              "cubiertas": len(modulo.cubiertas),
                              "sin_cubrir": modulo.sin_cubrir}
            for modulo in informe.values()}


# ------------------------------------------------------------------ #
#  La orden                                                           #
# ------------------------------------------------------------------ #
def main(argv: Optional[Sequence[str]] = None) -> int:
    preparar_salida()
    analizador = argparse.ArgumentParser(
        description=(__doc__ or "").splitlines()[0])
    analizador.add_argument("pruebas", nargs="*",
                            help="solo estas pruebas (por defecto, todas)")
    analizador.add_argument("--zonas", nargs="?", const=str(ZONAS),
                            metavar="ARCHIVO",
                            help="exigir que las zonas delicadas se "
                                 "ejecuten enteras")
    analizador.add_argument("--json", metavar="ARCHIVO",
                            help="guardar el detalle en un archivo")
    analizador.add_argument("--marcas", action="store_true",
                            help="listar lo marcado «sin cubrir»")
    analizador.add_argument("--traza", action="store_true",
                            help="usar sys.settrace aunque haya "
                                 "sys.monitoring")
    opciones = analizador.parse_args(argv)

    registro = Registro()
    resultado = ejecutar_pruebas(registro, opciones.pruebas, opciones.traza)
    informe = modulos(registro.vistas)
    print()
    for linea in resumen(informe):
        print(linea)
    if opciones.json:
        Path(opciones.json).write_text(json.dumps(a_json(informe)),
                                       encoding="utf-8")
    if opciones.marcas:
        print("\nMarcado «sin cubrir»:")
        for linea in marcas(informe) or ["  (nada)"]:
            print("  " + linea)
    codigo = 0 if resultado.wasSuccessful() else 1
    if opciones.zonas:
        faltas = faltas_en_zonas(informe, cargar_zonas(Path(opciones.zonas)))
        if faltas:
            print(f"\n✖ Zonas delicadas: {len(faltas)} línea(s) que ninguna "
                  "prueba ejecuta:")
            for falta in faltas:
                print("  " + falta)
            codigo = 1
        else:
            print("\n✔ Zonas delicadas: las pruebas las ejecutan enteras.")
    return codigo


if __name__ == "__main__":
    sys.exit(main())
