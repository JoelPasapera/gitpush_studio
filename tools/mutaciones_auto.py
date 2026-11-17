# -*- coding: utf-8 -*-
"""Mutaciones automáticas de las zonas delicadas.

    python tools/mutaciones_auto.py                       # todas las zonas
    python tools/mutaciones_auto.py --solo core/sync.py   # un archivo
    python tools/mutaciones_auto.py --solo core/git.py:update_clone
    python tools/mutaciones_auto.py --listar              # solo enseñarlas
    python tools/mutaciones_auto.py --trabajos 4 --json informe.json
    python tools/mutaciones_auto.py --revisar-aceptadas   # ¿siguen dando igual?

`mutaciones.py` rompe lo que alguien pensó que había que romper. Aquí no
se le pide a nadie que se acuerde: se recorre el código de las zonas
delicadas (`zonas_delicadas.json`: lo que borra o sobrescribe archivos, y
lo que decide qué se publica) y se rompe TODO lo que se puede romper de
forma mecánica, una cosa cada vez:

    condición         `if x:` pasa a `if not (x):` (también while, el
                      «a si b si no c» y los filtros de las listas)
    y ↔ o             `a and b` pasa a `a or b`, y al revés
    sin «not»         `not x` pasa a `x`
    comparación       `==` ↔ `!=`, `<` ↔ `>=`, `>` ↔ `<=`, `in` ↔ `not in`,
                      `is` ↔ `is not` (las que no son ya una condición)
    constante         `True` ↔ `False`
    sin la orden      una llamada suelta (`guardia.verify()`), un `raise`,
                      un `continue`, un `break` o un `return` a mitad de
                      función pasan a `pass`
    sin capturar      el cuerpo de un `except` pasa a `raise`

Lo que solo cambia lo que se ENSEÑA no se rompe: las llamadas que
informan (`say`, `log`, `on_progress`…) y lo que llevan dentro, el
argumento `echo=` y las condiciones de las que solo depende si se dice
algo o no.

Con cada rotura se ejecutan SOLO las pruebas que pasan por esa línea (se
sabe por un mapa «línea → pruebas» que se calcula una vez ejecutando la
suite entera), empezando por las más concretas (las que pasan por menos
código) y parando en el primer fallo. Si ninguna falla, la rotura
«sobrevive»: ese trozo de código se puede estropear sin que ninguna
prueba se entere.

Por una línea muy usada pasan cientos de pruebas, y ejecutarlas todas
con cada superviviente llevaría horas. Por eso se prueban, como mucho,
40 (`--tope`), y no las 40 primeras sin más: las pruebas de una misma
clase suelen mirar lo mismo, así que se coge una de cada clase de
pruebas antes que dos de la misma (40 maneras distintas de mirar esa
línea). Una rotura que sobrevive a esas se da por superviviente aunque
alguna de las demás pudiera notarla: el error, si lo hay, es siempre
hacia el lado exigente. Con `--tope 0` se ejecutan todas: es lo que hay
que hacer, con el mismo `--diario`, antes de dar un número por bueno
(solo se repiten las que sobrevivían).

Hay código por el que ninguna prueba «pasa»: lo que solo se ejecuta al
cargar el módulo. Para la línea de un `def` (un valor por defecto) se
usan las pruebas que pasan por el cuerpo de esa función. Para el cuerpo
de una clase (los valores por defecto de una clase de datos), las
pruebas que NOMBRAN esa clase en su código, y después las demás del
archivo.

Una pasada entera tarda (más de una hora). `--diario ARCHIVO` apunta
cada resultado según sale; si se corta, al repetir la orden se sigue
donde se quedó. Lo ya detectado no se vuelve a probar mientras su
archivo no cambie; lo que sobrevivía se prueba siempre de nuevo (para
eso se añaden pruebas).

No todo superviviente es una prueba que falta: a veces el código roto
hace exactamente lo mismo (quitar un atajo que solo ahorra tiempo). Esos
se apuntan, CON SU MOTIVO, en `mutaciones_aceptadas.json`, y dejan de
contar. Lo que no esté ahí, cuenta. `--revisar-aceptadas` comprueba que
esa lista dice la verdad: ejecuta contra cada aceptada todas las pruebas
que pasan por ella, y la que alguna detecta sobra en la lista.

Tu proyecto no se toca: cada trabajador rompe y prueba una copia en una
carpeta temporal (ver `copias.py`).

Sale con código 1 si queda algún superviviente sin aceptar.
"""

import argparse
import ast
import hashlib
import json
import queue
import random
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Callable, Dict, Iterable, List, Optional, Sequence, Set,
                    Tuple)

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cobertura  # noqa: E402
from consola import preparar_salida  # noqa: E402
from copias import RAIZ, Copia, procesadores  # noqa: E402

AQUI = Path(__file__).resolve().parent
ACEPTADAS = AQUI / "mutaciones_aceptadas.json"
# El mapa «línea → pruebas» se guarda fuera del proyecto: es un dato de
# trabajo que se rehace solo, no algo que publicar.
MAPA = Path(tempfile.gettempdir()) / "gitpush-mutaciones-mapa.json"
PAQUETE = "gitpush_studio"

CONDICION = "condición"
Y_O = "y ↔ o"
SIN_NOT = "sin «not»"
COMPARACION = "comparación"
CONSTANTE = "constante"
SIN_ORDEN = "sin la orden"
SIN_CAPTURAR = "sin capturar"

# Cada operador de comparación y su contrario.
CONTRARIO: Dict[type, str] = {
    ast.Eq: "!=", ast.NotEq: "==", ast.Lt: ">=", ast.GtE: "<",
    ast.Gt: "<=", ast.LtE: ">", ast.Is: "is not", ast.IsNot: "is",
    ast.In: "not in", ast.NotIn: "in",
}
# Llamadas que solo informan: quitarlas no cambia lo que se hace.
SOLO_INFORMAN = ("say", "log", "status", "on_event", "on_retry", "on_line",
                 "on_bytes", "on_progress", "progress")
# Argumentos con nombre que solo cambian lo que se enseña.
SOLO_ENSENAN = ("echo",)
# Segundos mínimos y de margen para dar por colgadas unas pruebas.
ESPERA_MINIMA = 60.0
MARGEN = 5.0
# Cuántas pruebas se ejecutan, como mucho, contra cada rotura.
TOPE = 40


# archivo, función, operador, original, cambiado, ocurrencia
Clave = Tuple[str, str, str, str, str, int]


@dataclass
class Mutante:
    """Una rotura concreta de un archivo."""
    archivo: str                 # relativo a la raíz del proyecto
    funcion: str                 # «función» o «Clase.método» ("" fuera)
    operador: str
    linea: int                   # primera línea de lo que cambia
    ultima: int                  # última línea de lo que cambia
    inicio: int                  # posición (en bytes) donde empieza
    fin: int                     # posición (en bytes) donde acaba
    original: str                # el código que se quita
    cambiado: str                # el que se pone en su lugar
    # De qué línea a qué línea va la función que lo contiene (0 si no
    # está dentro de ninguna): ver `_pruebas_para`.
    funcion_desde: int = 0
    funcion_hasta: int = 0
    # Cuál es entre las roturas IGUALES de su misma función (0 la
    # primera): dos «False → True» seguidos no son la misma rotura.
    ocurrencia: int = 0
    # Lo que se sabe después de probarla:
    detectada: Optional[bool] = None
    motivo: str = ""
    pruebas: int = 0             # cuántas pruebas pasan por ahí
    aceptada: str = ""           # el motivo, si está aceptada

    def clave(self) -> Clave:
        """Lo que la identifica aunque el código de alrededor se mueva."""
        return (self.archivo, self.funcion, self.operador,
                _en_una_linea(self.original), _en_una_linea(self.cambiado),
                self.ocurrencia)

    def descripcion(self) -> str:
        donde = f"{self.archivo}:{self.linea}"
        if self.funcion:
            donde += f" ({self.funcion})"
        return (f"{donde} [{self.operador}] {_en_una_linea(self.original)}"
                f"  →  {_en_una_linea(self.cambiado)}")


def _en_una_linea(texto: str, tope: int = 110) -> str:
    """El texto sin saltos de línea ni espacios repetidos, recortado."""
    plano = " ".join(texto.split())
    if len(plano) > tope:
        plano = plano[:tope - 1] + "…"
    return plano


# ------------------------------------------------------------------ #
#  Generar las roturas                                                #
# ------------------------------------------------------------------ #
class Generador(ast.NodeVisitor):
    """Recorre un archivo y apunta todas sus roturas posibles dentro de
    los tramos de línea pedidos."""

    def __init__(self, archivo: str, fuente: str,
                 tramos: Sequence[Tuple[int, int]],
                 excluidas: Set[int]) -> None:
        self.archivo = archivo
        self.datos = fuente.encode("utf-8")
        self.tramos = list(tramos)
        self.excluidas = excluidas
        self.mutantes: List[Mutante] = []
        self._inicios = self._inicios_de_linea()
        self._funciones: List[str] = []
        # (primera, última) línea de cada función en la que se está.
        self._tramos_de_funcion: List[Tuple[int, int]] = []
        # Nodos que ya son la condición de algo: su comparación entera no
        # se vuelve del revés otra vez (sería la misma rotura).
        self._condiciones: Set[int] = set()

    # ---- posiciones --------------------------------------------------------
    def _inicios_de_linea(self) -> List[int]:
        inicios = [0]
        for indice, byte in enumerate(self.datos):
            if byte == 0x0A:
                inicios.append(indice + 1)
        return inicios

    def _posicion(self, linea: int, columna: int) -> int:
        return self._inicios[linea - 1] + columna

    def _extremos(self, nodo: ast.AST) -> Tuple[int, int]:
        inicio = self._posicion(nodo.lineno, nodo.col_offset)
        fin = self._posicion(nodo.end_lineno or nodo.lineno,
                             nodo.end_col_offset or 0)
        return inicio, fin

    def _texto(self, nodo: ast.AST) -> str:
        inicio, fin = self._extremos(nodo)
        return self.datos[inicio:fin].decode("utf-8")

    def _dentro(self, linea: int) -> bool:
        if linea in self.excluidas:
            return False
        return any(primera <= linea <= ultima
                   for primera, ultima in self.tramos)

    # ---- apuntar -----------------------------------------------------------
    def _apuntar(self, operador: str, inicio: int, fin: int, cambiado: str,
                 linea: int, ultima: int) -> None:
        if not self._dentro(linea):
            return
        original = self.datos[inicio:fin].decode("utf-8")
        if original == cambiado:
            return
        desde, hasta = (self._tramos_de_funcion[-1]
                        if self._tramos_de_funcion else (0, 0))
        self.mutantes.append(Mutante(
            archivo=self.archivo, funcion=".".join(self._funciones),
            operador=operador, linea=linea, ultima=ultima, inicio=inicio,
            fin=fin, original=original, cambiado=cambiado,
            funcion_desde=desde, funcion_hasta=hasta))

    def _apuntar_nodo(self, operador: str, nodo: ast.AST,
                      cambiado: str) -> None:
        inicio, fin = self._extremos(nodo)
        self._apuntar(operador, inicio, fin, cambiado, nodo.lineno,
                      nodo.end_lineno or nodo.lineno)

    # ---- por dónde se pasa -------------------------------------------------
    def _en_clase(self, nodo: ast.ClassDef) -> None:
        self._funciones.append(nodo.name)
        self.generic_visit(nodo)
        self._funciones.pop()

    def _en_funcion(self, nodo: ast.AST, nombre: str) -> None:
        tramo = (getattr(nodo, "lineno", 0),
                 getattr(nodo, "end_lineno", 0) or 0)
        self._funciones.append(nombre)
        self._tramos_de_funcion.append(tramo)
        self._ordenes_de(nodo)
        self.generic_visit(nodo)
        self._tramos_de_funcion.pop()
        self._funciones.pop()

    def visit_ClassDef(self, nodo: ast.ClassDef) -> None:
        self._en_clase(nodo)

    def visit_FunctionDef(self, nodo: ast.FunctionDef) -> None:
        self._en_funcion(nodo, nodo.name)

    def visit_AsyncFunctionDef(self, nodo: ast.AsyncFunctionDef) -> None:
        self._en_funcion(nodo, nodo.name)

    # ---- condiciones -------------------------------------------------------
    def _condicion(self, prueba: ast.expr) -> None:
        self._condiciones.add(id(prueba))
        if isinstance(prueba, ast.UnaryOp) and isinstance(prueba.op, ast.Not):
            return                         # ya la rompe «sin not»
        self._apuntar_nodo(CONDICION, prueba,
                           f"not ({self._texto(prueba)})")

    def visit_If(self, nodo: ast.If) -> None:
        if _solo_informa(nodo.body) and _solo_informa(nodo.orelse):
            # Lo único que cambia con la condición es lo que se enseña:
            # ni ella ni lo de dentro se rompen (como las llamadas que
            # solo informan, que tampoco se quitan).
            self._condiciones.add(id(nodo.test))
            return
        self._condicion(nodo.test)
        self.generic_visit(nodo)

    def visit_While(self, nodo: ast.While) -> None:
        self._condicion(nodo.test)
        self.generic_visit(nodo)

    def visit_IfExp(self, nodo: ast.IfExp) -> None:
        self._condicion(nodo.test)
        self.generic_visit(nodo)

    def visit_comprehension(self, nodo: ast.comprehension) -> None:
        for filtro in nodo.ifs:
            self._condicion(filtro)
        self.generic_visit(nodo)

    # ---- expresiones -------------------------------------------------------
    def visit_BoolOp(self, nodo: ast.BoolOp) -> None:
        otro = " or " if isinstance(nodo.op, ast.And) else " and "
        partes = [f"({self._texto(valor)})" for valor in nodo.values]
        self._apuntar_nodo(Y_O, nodo, otro.join(partes))
        self.generic_visit(nodo)

    def visit_UnaryOp(self, nodo: ast.UnaryOp) -> None:
        if isinstance(nodo.op, ast.Not):
            self._apuntar_nodo(SIN_NOT, nodo,
                               f"({self._texto(nodo.operand)})")
        self.generic_visit(nodo)

    def visit_Compare(self, nodo: ast.Compare) -> None:
        simple = len(nodo.ops) == 1
        if simple and id(nodo) not in self._condiciones \
                and type(nodo.ops[0]) in CONTRARIO:
            izquierda = self._texto(nodo.left)
            derecha = self._texto(nodo.comparators[0])
            self._apuntar_nodo(
                COMPARACION, nodo,
                f"({izquierda}) {CONTRARIO[type(nodo.ops[0])]} ({derecha})")
        self.generic_visit(nodo)

    def visit_Constant(self, nodo: ast.Constant) -> None:
        if nodo.value is True:
            self._apuntar_nodo(CONSTANTE, nodo, "False")
        elif nodo.value is False:
            self._apuntar_nodo(CONSTANTE, nodo, "True")

    def visit_keyword(self, nodo: ast.keyword) -> None:
        if nodo.arg in SOLO_ENSENAN:
            return
        self.generic_visit(nodo)

    def visit_Call(self, nodo: ast.Call) -> None:
        # Dentro de una llamada que solo informa no hay nada que cambie
        # lo que se HACE: sus condiciones («ok» si salió bien, «warn» si
        # no) y sus comparaciones solo cambian lo que se enseña.
        if _nombre_llamado(nodo) in SOLO_INFORMAN:
            return
        self.generic_visit(nodo)

    # ---- órdenes -----------------------------------------------------------
    def _ordenes_de(self, funcion: ast.AST) -> None:
        """Las órdenes de una función que se pueden quitar. El `return`
        final no cuenta: quitarlo es lo mismo que dejarlo."""
        cuerpo = getattr(funcion, "body", [])
        ultimo = cuerpo[-1] if cuerpo else None
        for nodo in _sin_entrar_en_otras(funcion):
            if isinstance(nodo, ast.Return) and nodo is ultimo:
                continue
            if self._se_puede_quitar(nodo):
                self._apuntar_nodo(SIN_ORDEN, nodo, "pass")

    def _se_puede_quitar(self, nodo: ast.AST) -> bool:
        if isinstance(nodo, (ast.Raise, ast.Continue, ast.Break, ast.Return)):
            return True
        if isinstance(nodo, ast.Expr) and isinstance(nodo.value, ast.Call):
            return _nombre_llamado(nodo.value) not in SOLO_INFORMAN
        return False

    def visit_ExceptHandler(self, nodo: ast.ExceptHandler) -> None:
        primero, ultimo = nodo.body[0], nodo.body[-1]
        solo_relanza = len(nodo.body) == 1 and isinstance(primero, ast.Raise) \
            and primero.exc is None
        if not solo_relanza:
            inicio, _ = self._extremos(primero)
            _, fin = self._extremos(ultimo)
            self._apuntar(SIN_CAPTURAR, inicio, fin, "raise", primero.lineno,
                          ultimo.end_lineno or ultimo.lineno)
        self.generic_visit(nodo)


def _sin_entrar_en_otras(funcion: ast.AST) -> Iterable[ast.AST]:
    """Todo lo que hay dentro de una función, sin entrar en las funciones
    o clases definidas dentro de ella (esas tienen su propio turno)."""
    pendientes = list(ast.iter_child_nodes(funcion))
    while pendientes:
        nodo = pendientes.pop()
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef, ast.Lambda)):
            continue
        yield nodo
        pendientes.extend(ast.iter_child_nodes(nodo))


def _solo_informa(ordenes: Sequence[ast.stmt]) -> bool:
    """¿Son todas estas órdenes llamadas que solo informan? (Una lista
    vacía también: un `else` que no existe no hace nada.)"""
    for orden in ordenes:
        if not (isinstance(orden, ast.Expr)
                and isinstance(orden.value, ast.Call)
                and _nombre_llamado(orden.value) in SOLO_INFORMAN):
            return False
    return True


def _nombre_llamado(llamada: ast.Call) -> str:
    """El último nombre de lo que se llama: «log» en `ctx.log(...)`."""
    funcion = llamada.func
    if isinstance(funcion, ast.Attribute):
        return funcion.attr
    if isinstance(funcion, ast.Name):
        return funcion.id
    return ""


def aplicar(datos: bytes, mutante: Mutante) -> bytes:
    """El archivo con la rotura puesta."""
    return (datos[:mutante.inicio] + mutante.cambiado.encode("utf-8")
            + datos[mutante.fin:])


def _compila(datos: bytes, archivo: str) -> bool:
    try:
        compile(datos, archivo, "exec")
    except (SyntaxError, ValueError):
        return False
    return True


def mutantes_de(archivo: str, funciones: Sequence[str]) -> List[Mutante]:
    """Todas las roturas de un archivo dentro de sus zonas."""
    fuente = (RAIZ / archivo).read_text(encoding="utf-8")
    tramos = cobertura.tramos_de_zona(archivo, funciones)
    excluidas = set(cobertura.lineas_marcadas(fuente))
    generador = Generador(archivo, fuente, list(tramos.values()), excluidas)
    arbol = ast.parse(fuente)
    # Las órdenes sueltas del propio módulo no se tocan: se ejecutan al
    # importarlo y romperlas rompe todas las pruebas a la vez.
    generador.visit(arbol)
    datos = fuente.encode("utf-8")
    vistos: Set[Tuple[int, int, str]] = set()
    buenos: List[Mutante] = []
    for mutante in generador.mutantes:
        huella = (mutante.inicio, mutante.fin, mutante.cambiado)
        if huella in vistos:
            continue
        vistos.add(huella)
        if _compila(aplicar(datos, mutante), archivo):
            buenos.append(mutante)
    buenos.sort(key=lambda m: (m.linea, m.inicio, m.operador))
    numerar(buenos)
    return buenos


def numerar(mutantes: Sequence[Mutante]) -> None:
    """Pone a cada rotura su número entre las iguales de su función, en
    el orden en que aparecen."""
    vistas: Dict[Clave, int] = {}
    for mutante in mutantes:
        mutante.ocurrencia = 0
        base = mutante.clave()
        mutante.ocurrencia = vistas.get(base, 0)
        vistas[base] = mutante.ocurrencia + 1


def zonas_pedidas(solo: Sequence[str]) -> Dict[str, List[str]]:
    """Las zonas que hay que romper: todas, o las de `--solo`
    («core/sync.py», «core/git.py:update_clone»)."""
    zonas = cobertura.cargar_zonas()
    if not solo:
        return zonas
    pedidas: Dict[str, List[str]] = {}
    for texto in solo:
        ruta, _, funcion = texto.partition(":")
        archivo = ruta if ruta.startswith(PAQUETE + "/") \
            else f"{PAQUETE}/{ruta}"
        if archivo not in zonas:
            raise SystemExit(f"«{ruta}» no está entre las zonas delicadas "
                             f"({cobertura.ZONAS.name}).")
        if funcion:
            pedidas.setdefault(archivo, []).append(funcion)
        else:
            pedidas[archivo] = list(zonas[archivo])
    return pedidas


# ------------------------------------------------------------------ #
#  El mapa «línea → pruebas»                                          #
# ------------------------------------------------------------------ #
def repartir(ordenadas: Sequence[int],
             grupo_de: Callable[[int], str]) -> List[int]:
    """Las mismas, pero una de cada grupo antes que dos del mismo.

    Dentro de cada grupo se respeta el orden en que venían, y los grupos
    salen por el orden de su primera: primero la mejor de cada grupo,
    luego la segunda de cada uno, y así hasta acabarlas.
    """
    colas: Dict[str, List[int]] = {}
    for indice in ordenadas:
        colas.setdefault(grupo_de(indice), []).append(indice)
    repartidas: List[int] = []
    ronda = 0
    while len(repartidas) < len(ordenadas):
        for cola in colas.values():
            if ronda < len(cola):
                repartidas.append(cola[ronda])
        ronda += 1
    return repartidas


def clase_de_la_prueba(nombre: str) -> str:
    """«tests.modulo.Clase.prueba» → «tests.modulo.Clase»."""
    return nombre.rsplit(".", 1)[0]


@dataclass
class Mapa:
    """Qué pruebas pasan por cada línea, y cuánto tarda cada una."""
    pruebas: List[str] = field(default_factory=list)
    duraciones: List[float] = field(default_factory=list)
    # «core/sync.py» → {línea → índices de pruebas}
    lineas: Dict[str, Dict[int, List[int]]] = field(default_factory=dict)

    # Por cuántas líneas pasa cada prueba (se calcula al pedirlo).
    _alcance: Dict[int, int] = field(default_factory=dict, compare=False)

    def alcance(self, prueba: int) -> int:
        """Por cuántas líneas de las zonas pasa una prueba. Cuantas
        menos, más concreta: es más fácil que mire justo eso."""
        if not self._alcance:
            for por_linea in self.lineas.values():
                for indices in por_linea.values():
                    for indice in indices:
                        self._alcance[indice] = \
                            self._alcance.get(indice, 0) + 1
        return self._alcance.get(prueba, 0)

    def _ordenadas(self, encontradas: Set[int]) -> List[int]:
        """De la más concreta a la más general (a igualdad, la más
        rápida primero), sin repetir clase de pruebas mientras quede
        alguna por empezar.

        Por una línea del camino de «publicar» pasan cientos de pruebas,
        casi todas con el mismo alcance: las 40 «más concretas» eran las
        de tres o cuatro clases, que miran lo mismo. Repartidas, las
        primeras son tantas maneras distintas de mirar esa línea como
        clases de pruebas pasan por ella.
        """
        concretas = sorted(encontradas, key=lambda i: (self.alcance(i),
                                                       self.duraciones[i], i))
        return repartir(concretas,
                        lambda i: clase_de_la_prueba(self.pruebas[i]))

    def indices_de(self, nombres: Iterable[str]) -> List[int]:
        """Los índices de las pruebas con esos nombres (las que el mapa
        no conoce se saltan), en el orden de siempre."""
        buscadas = set(nombres)
        encontradas = {indice for indice, nombre in enumerate(self.pruebas)
                       if nombre in buscadas}
        return self._ordenadas(encontradas)

    def de(self, archivo: str, primera: int, ultima: int) -> List[int]:
        """Las pruebas que pasan por alguna línea del tramo, de la más
        concreta a la más general."""
        relativo = archivo[len(PAQUETE) + 1:]
        del_archivo = self.lineas.get(relativo, {})
        encontradas: Set[int] = set()
        for linea in range(primera, ultima + 1):
            encontradas.update(del_archivo.get(linea, ()))
        return self._ordenadas(encontradas)

    def del_archivo(self, archivo: str) -> List[int]:
        """Todas las pruebas que pasan por el archivo."""
        relativo = archivo[len(PAQUETE) + 1:]
        encontradas: Set[int] = set()
        for indices in self.lineas.get(relativo, {}).values():
            encontradas.update(indices)
        return self._ordenadas(encontradas)


def huella_del_codigo() -> str:
    """Cambia si cambia cualquier archivo del paquete o de las pruebas:
    el mapa guardado solo vale para el código con el que se hizo."""
    resumen = hashlib.sha256()
    for carpeta in (PAQUETE, "tests"):
        for ruta in sorted((RAIZ / carpeta).rglob("*.py")):
            resumen.update(ruta.relative_to(RAIZ).as_posix().encode("utf-8"))
            resumen.update(ruta.read_bytes())
    return resumen.hexdigest()


def cargar_mapa(ruta: Path, huella: str) -> Optional[Mapa]:
    """El mapa guardado, si es del código de ahora."""
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(datos, dict) or datos.get("huella") != huella:
        return None
    lineas = {archivo: {int(linea): indices
                        for linea, indices in por_linea.items()}
              for archivo, por_linea in datos["lineas"].items()}
    return Mapa(datos["pruebas"], datos["duraciones"], lineas)


def guardar_mapa(ruta: Path, mapa: Mapa, huella: str) -> None:
    datos = {"huella": huella, "pruebas": mapa.pruebas,
             "duraciones": mapa.duraciones,
             "lineas": {archivo: {str(linea): indices
                                  for linea, indices in por_linea.items()}
                        for archivo, por_linea in mapa.lineas.items()}}
    ruta.write_text(json.dumps(datos), encoding="utf-8")


def hacer_mapa(archivos: Iterable[str]) -> Mapa:
    """Ejecuta la suite entera apuntando qué prueba pasa por cada línea
    de `archivos`. Tiene que hacerse antes de importar el paquete."""
    interesan = {archivo[len(PAQUETE) + 1:] for archivo in archivos}
    registro = cobertura.Registro(por_prueba=True,
                                  interesa=lambda relativo:
                                  relativo in interesan)
    resultado = cobertura.ejecutar_pruebas(registro)
    if not resultado.wasSuccessful():
        raise SystemExit("Las pruebas fallan SIN romper nada: arréglalas "
                         "antes de medir qué detectan.")
    mapa = Mapa(list(registro.pruebas), list(registro.duraciones))
    for (relativo, linea), indices in registro.de_prueba.items():
        reales = sorted(i for i in indices if i != cobertura.AL_CARGAR)
        if reales:
            mapa.lineas.setdefault(relativo, {})[linea] = reales
    return mapa


# ------------------------------------------------------------------ #
#  Aceptadas                                                          #
# ------------------------------------------------------------------ #
def cargar_aceptadas(ruta: Path) -> Dict[Clave, str]:
    """Clave de la rotura → motivo por el que da igual que sobreviva.
    «ocurrencia» dice cuál es entre las iguales de su función (0, la
    primera, si no se pone)."""
    if not ruta.is_file():
        return {}
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    aceptadas: Dict[Clave, str] = {}
    for entrada in datos:
        if not entrada.get("motivo", "").strip():
            raise SystemExit(f"{ruta.name}: una rotura aceptada no dice por "
                             f"qué: {entrada}")
        clave = (entrada["archivo"], entrada["funcion"], entrada["operador"],
                 entrada["original"], entrada["cambiado"],
                 int(entrada.get("ocurrencia", 0)))
        aceptadas[clave] = entrada["motivo"]
    return aceptadas


# ------------------------------------------------------------------ #
#  El diario: para seguir donde se quedó                              #
# ------------------------------------------------------------------ #
def huella_de(archivo: str) -> str:
    """Cambia si cambia el archivo: lo detectado en él solo vale mientras
    siga igual."""
    return hashlib.sha256((RAIZ / archivo).read_bytes()).hexdigest()[:16]


def leer_diario(ruta: Path) -> Dict[Clave, Dict[str, object]]:
    """Lo apuntado en una pasada anterior: clave → su línea del diario.
    Una línea a medias (el corte la pilló escribiendo) se ignora."""
    apuntado: Dict[Clave, Dict[str, object]] = {}
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
    except OSError:
        return apuntado
    for linea in lineas:
        try:
            entrada = json.loads(linea)
            clave = (entrada["archivo"], entrada["funcion"],
                     entrada["operador"], entrada["original"],
                     entrada["cambiado"], int(entrada["ocurrencia"]))
        except (ValueError, KeyError, TypeError):
            continue
        apuntado[clave] = entrada
    return apuntado


def ya_detectadas(mutantes: Sequence[Mutante], ruta: Path) -> int:
    """Marca como detectadas las roturas que el diario ya vio detectar en
    un archivo que no ha cambiado. Devuelve cuántas."""
    apuntado = leer_diario(ruta)
    huellas: Dict[str, str] = {}
    recuperadas = 0
    for mutante in mutantes:
        entrada = apuntado.get(mutante.clave())
        if not entrada or entrada.get("detectada") is not True:
            continue
        if mutante.archivo not in huellas:
            huellas[mutante.archivo] = huella_de(mutante.archivo)
        if entrada.get("huella") != huellas[mutante.archivo]:
            continue
        mutante.detectada = True
        mutante.motivo = str(entrada.get("motivo", ""))
        mutante.pruebas = int(entrada.get("pruebas", 0))
        recuperadas += 1
    return recuperadas


def apuntar_en_diario(ruta: Path, mutante: Mutante, huella: str) -> None:
    """Añade al diario el resultado de una rotura (una línea de JSON)."""
    entrada = {"archivo": mutante.archivo, "funcion": mutante.funcion,
               "operador": mutante.operador,
               "original": _en_una_linea(mutante.original),
               "cambiado": _en_una_linea(mutante.cambiado),
               "ocurrencia": mutante.ocurrencia, "linea": mutante.linea,
               "detectada": mutante.detectada, "motivo": mutante.motivo,
               "pruebas": mutante.pruebas, "huella": huella}
    with open(ruta, "a", encoding="utf-8") as diario:
        diario.write(json.dumps(entrada, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ #
#  Probar                                                             #
# ------------------------------------------------------------------ #
def _nombra(nodo: ast.AST, nombre: str) -> bool:
    """¿Aparece `nombre` (suelto o como atributo) en ese trozo de código?"""
    for dentro in ast.walk(nodo):
        if isinstance(dentro, ast.Name) and dentro.id == nombre:
            return True
        if isinstance(dentro, ast.Attribute) and dentro.attr == nombre:
            return True
    return False


def pruebas_que_nombran(nombre: str,
                        carpeta: Optional[Path] = None) -> List[str]:
    """Las pruebas («tests.modulo.Clase.prueba») en cuyo código aparece
    `nombre`. Se mira el código de las pruebas, sin ejecutarlo."""
    carpeta = carpeta or RAIZ / "tests"
    encontradas: List[str] = []
    for ruta in sorted(carpeta.glob("test_*.py")):
        try:
            arbol = ast.parse(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError, SyntaxError):
            continue
        for clase in arbol.body:
            if not isinstance(clase, ast.ClassDef):
                continue
            for metodo in clase.body:
                es_prueba = (isinstance(metodo, (ast.FunctionDef,
                                                 ast.AsyncFunctionDef))
                             and metodo.name.startswith("test"))
                if es_prueba and _nombra(metodo, nombre):
                    encontradas.append(f"{carpeta.name}.{ruta.stem}."
                                       f"{clase.name}.{metodo.name}")
    return encontradas


# Nombre de una clase → las pruebas que la nombran (leer todas las
# pruebas cuesta; se hace una vez por clase).
_LA_NOMBRAN: Dict[str, List[str]] = {}


def _pruebas_para(mapa: Mapa, mutante: Mutante) -> List[int]:
    """Las pruebas que pueden notar la rotura: las que pasan por lo que
    cambia.

    Por la línea de un `def` (un valor por defecto, por ejemplo) solo se
    pasa al cargar el módulo, no al llamar a la función: ninguna prueba
    «pasa por ahí». Entonces valen las que pasan por el cuerpo de esa
    función y, si no está en ninguna, todas las del archivo.

    Con el cuerpo de una clase pasa lo mismo y no hay cuerpo de función
    al que acudir: quien construye una clase de datos y mira sus valores
    por defecto no pasa por ninguna línea del archivo (el constructor lo
    escribe Python). Ahí van primero las pruebas que nombran esa clase.
    """
    indices = mapa.de(mutante.archivo, mutante.linea, mutante.ultima)
    if indices:
        return indices
    if mutante.funcion_hasta:
        indices = mapa.de(mutante.archivo, mutante.funcion_desde,
                          mutante.funcion_hasta)
        if indices:
            return indices
    del_archivo = mapa.del_archivo(mutante.archivo)
    en_el_cuerpo_de_una_clase = bool(mutante.funcion) and \
        not mutante.funcion_hasta
    if not en_el_cuerpo_de_una_clase:
        return del_archivo
    clase = mutante.funcion.rsplit(".", 1)[-1]
    if clase not in _LA_NOMBRAN:
        _LA_NOMBRAN[clase] = pruebas_que_nombran(clase)
    la_nombran = mapa.indices_de(_LA_NOMBRAN[clase])
    ya_puestas = set(la_nombran)
    return la_nombran + [i for i in del_archivo if i not in ya_puestas]


def probar(copia: Copia, mapa: Mapa, mutante: Mutante, tope: int) -> None:
    """Rompe, prueba y restaura. Deja el veredicto en el mutante."""
    indices = _pruebas_para(mapa, mutante)
    mutante.pruebas = len(indices)
    if tope:
        indices = indices[:tope]
    if not indices:
        mutante.detectada = False
        mutante.motivo = "ninguna prueba pasa por ahí"
        return
    nombres = [mapa.pruebas[i] for i in indices]
    esperado = sum(mapa.duraciones[i] for i in indices)
    copia.mutar(mutante.archivo,
                aplicar(copia.leer(mutante.archivo), mutante))
    try:
        veredicto = copia.probar_lista(nombres,
                                       ESPERA_MINIMA + MARGEN * esperado)
    finally:
        copia.restaurar()
    mutante.detectada = veredicto.detectada
    mutante.motivo = veredicto.motivo


def _trabajar(pendientes: "queue.Queue[Mutante]",
              hechos: "queue.Queue[Mutante]", mapa: Mapa, tope: int) -> None:
    copia = Copia()
    try:
        while True:
            try:
                mutante = pendientes.get_nowait()
            except queue.Empty:
                return
            probar(copia, mapa, mutante, tope)
            hechos.put(mutante)
    finally:
        copia.cerrar()


def probar_todos(mutantes: Sequence[Mutante], mapa: Mapa, trabajos: int,
                 tope: int, avisar: Callable[[int, int, int], None],
                 al_terminar: Callable[[Mutante], None] = lambda m: None
                 ) -> None:
    """Prueba todas las roturas con `trabajos` copias a la vez. Con cada
    una que termina se llama a `al_terminar` (para apuntarla)."""
    pendientes: "queue.Queue[Mutante]" = queue.Queue()
    for mutante in mutantes:
        pendientes.put(mutante)
    hechos: "queue.Queue[Mutante]" = queue.Queue()
    hilos = [threading.Thread(target=_trabajar, daemon=True,
                              args=(pendientes, hechos, mapa, tope))
             for _ in range(min(trabajos, max(1, len(mutantes))))]
    for hilo in hilos:
        hilo.start()
    vivos = 0
    for numero in range(1, len(mutantes) + 1):
        mutante = hechos.get()
        al_terminar(mutante)
        if not mutante.detectada:
            vivos += 1
        avisar(numero, len(mutantes), vivos)
    for hilo in hilos:
        hilo.join()


# ------------------------------------------------------------------ #
#  Informe                                                            #
# ------------------------------------------------------------------ #
def informe(mutantes: Sequence[Mutante]) -> List[str]:
    """El resumen por archivo y la lista de supervivientes."""
    lineas: List[str] = []
    por_archivo: Dict[str, List[Mutante]] = {}
    for mutante in mutantes:
        por_archivo.setdefault(mutante.archivo, []).append(mutante)
    for archivo in sorted(por_archivo):
        suyos = por_archivo[archivo]
        detectadas = sum(1 for m in suyos if m.detectada)
        aceptadas = sum(1 for m in suyos if not m.detectada and m.aceptada)
        vivas = len(suyos) - detectadas - aceptadas
        lineas.append(f"  {archivo}: {detectadas} de {len(suyos)} detectadas"
                      + (f", {aceptadas} aceptadas" if aceptadas else "")
                      + (f", {vivas} SOBREVIVEN" if vivas else ""))
    vivas_todas = [m for m in mutantes if not m.detectada and not m.aceptada]
    if vivas_todas:
        lineas.append("")
        lineas.append(f"Sobreviven {len(vivas_todas)}:")
        for mutante in vivas_todas:
            lineas.append("  " + mutante.descripcion())
    return lineas


def revisar_aceptadas(mutantes: Sequence[Mutante],
                      aceptadas: Dict[Clave, str], mapa: Mapa,
                      trabajos: int) -> int:
    """Comprueba que la lista de aceptadas dice la verdad.

    Una rotura se acepta porque el código roto hace exactamente lo mismo.
    Si eso es cierto, ninguna prueba puede notarla: aquí se ejecutan
    contra cada una TODAS las que pasan por ahí. La que alguna detecta no
    daba igual, y su aceptación sobra. También sobran las entradas que ya
    no corresponden a ninguna rotura (el código cambió).

    Devuelve 1 si sobra alguna, 0 si la lista está bien.
    """
    dadas_por_buenas = [m for m in mutantes if m.aceptada]
    print(f"{len(dadas_por_buenas)} roturas aceptadas que comprobar con "
          "todas las pruebas que pasan por ellas.", flush=True)

    def avisar(numero: int, total: int, vivas: int) -> None:
        if numero % 10 == 0 or numero == total:
            print(f"  {numero}/{total} comprobadas, {numero - vivas} "
                  "detectadas", flush=True)

    probar_todos(dadas_por_buenas, mapa, trabajos, 0, avisar)
    detectadas = [m for m in dadas_por_buenas if m.detectada]
    presentes = {m.clave() for m in mutantes}
    huerfanas = sorted(clave for clave in aceptadas if clave not in presentes)
    if detectadas:
        print(f"\nHay pruebas que detectan {len(detectadas)} rotura(s) "
              "aceptadas. No dan igual: quítalas de la lista.")
        for mutante in detectadas:
            print(f"  {mutante.descripcion()}  ({mutante.motivo})")
    if huerfanas:
        print(f"\n{len(huerfanas)} entrada(s) de la lista ya no "
              "corresponden a ninguna rotura (el código cambió):")
        for archivo, funcion, operador, original, cambiado, _ in huerfanas:
            print(f"  {archivo} ({funcion}) [{operador}] {original}  →  "
                  f"{cambiado}")
    if not detectadas and not huerfanas:
        print(f"\nLas {len(dadas_por_buenas)} aceptadas siguen dando igual "
              "para todas las pruebas que pasan por ellas.")
    return 1 if detectadas or huerfanas else 0


def a_json(mutantes: Sequence[Mutante]) -> List[Dict[str, object]]:
    return [{"archivo": m.archivo, "funcion": m.funcion,
             "operador": m.operador, "linea": m.linea,
             "original": _en_una_linea(m.original),
             "cambiado": _en_una_linea(m.cambiado),
             "ocurrencia": m.ocurrencia,
             "detectada": m.detectada, "motivo": m.motivo,
             "pruebas": m.pruebas, "aceptada": m.aceptada}
            for m in mutantes]


def main(argv: Optional[Sequence[str]] = None) -> int:
    preparar_salida()
    analizador = argparse.ArgumentParser(
        description=(__doc__ or "").splitlines()[0])
    analizador.add_argument("--solo", action="append", default=[],
                            metavar="ARCHIVO[:FUNCIÓN]",
                            help="romper solo esto (se puede repetir)")
    analizador.add_argument("--listar", action="store_true",
                            help="enseñar las roturas sin probarlas")
    analizador.add_argument("--trabajos", type=int, default=0,
                            help="copias a la vez (por defecto, una por "
                                 "procesador)")
    analizador.add_argument("--muestra", type=int, default=0,
                            help="probar solo N roturas elegidas al azar")
    analizador.add_argument("--semilla", type=int, default=1,
                            help="para repetir la misma muestra")
    analizador.add_argument("--tope", type=int, default=TOPE,
                            help="como mucho N pruebas por rotura (las más "
                                 "concretas, una de cada clase de pruebas "
                                 f"antes que dos de la misma; por defecto "
                                 f"{TOPE}); 0 = todas las que pasan por ahí")
    analizador.add_argument("--diario", metavar="ARCHIVO",
                            help="apuntar cada resultado según sale y, si "
                                 "ya existe, seguir donde se quedó")
    analizador.add_argument("--json", metavar="ARCHIVO",
                            help="guardar el resultado de cada rotura")
    analizador.add_argument("--mapa", default=str(MAPA), metavar="ARCHIVO",
                            help="dónde guardar el mapa «línea → pruebas»")
    analizador.add_argument("--aceptadas", default=str(ACEPTADAS),
                            metavar="ARCHIVO")
    analizador.add_argument("--revisar-aceptadas", action="store_true",
                            help="probar las roturas ACEPTADAS con todas "
                                 "las pruebas que pasan por ahí: la que "
                                 "alguna detecta no daba igual, y sobra "
                                 "en la lista")
    opciones = analizador.parse_args(argv)

    zonas = zonas_pedidas(opciones.solo)
    mutantes: List[Mutante] = []
    for archivo, funciones in sorted(zonas.items()):
        mutantes.extend(mutantes_de(archivo, funciones))
    aceptadas = cargar_aceptadas(Path(opciones.aceptadas))
    for mutante in mutantes:
        mutante.aceptada = aceptadas.get(mutante.clave(), "")
    if opciones.listar:
        for mutante in mutantes:
            print(mutante.descripcion())
        print(f"\n{len(mutantes)} roturas en {len(zonas)} archivo(s)")
        return 0
    candidatas = [m for m in mutantes if not m.aceptada]
    if opciones.muestra and opciones.muestra < len(candidatas):
        candidatas = random.Random(opciones.semilla).sample(candidatas,
                                                            opciones.muestra)
    recuperadas = 0
    if opciones.diario:
        recuperadas = ya_detectadas(candidatas, Path(opciones.diario))
    a_probar = [m for m in candidatas if m.detectada is None]

    inicio = time.time()
    huella = huella_del_codigo()
    mapa = cargar_mapa(Path(opciones.mapa), huella)
    if mapa is None:
        print("Calculando qué pruebas pasan por cada línea (una vez por "
              "versión del código)…", flush=True)
        mapa = hacer_mapa(cobertura.cargar_zonas())
        guardar_mapa(Path(opciones.mapa), mapa, huella)
    if opciones.revisar_aceptadas:
        return revisar_aceptadas(mutantes, aceptadas, mapa,
                                 procesadores(opciones.trabajos))
    print(f"{len(a_probar)} roturas que probar ({len(mutantes)} en total, "
          f"{len(mutantes) - len([m for m in mutantes if not m.aceptada])} "
          f"aceptadas, {recuperadas} ya detectadas según el diario).",
          flush=True)
    huellas = {archivo: huella_de(archivo) for archivo in zonas}

    def al_terminar(mutante: Mutante) -> None:
        if opciones.diario:
            apuntar_en_diario(Path(opciones.diario), mutante,
                              huellas[mutante.archivo])

    def avisar(numero: int, total: int, vivos: int) -> None:
        if numero % 25 == 0 or numero == total:
            minutos = (time.time() - inicio) / 60
            print(f"  {numero}/{total} probadas, {vivos} sobreviven "
                  f"({minutos:.1f} min)", flush=True)

    probar_todos(a_probar, mapa, procesadores(opciones.trabajos),
                 opciones.tope, avisar, al_terminar)
    if opciones.json:
        Path(opciones.json).write_text(
            json.dumps(a_json(candidatas), ensure_ascii=False, indent=1),
            encoding="utf-8")
    probadas = [m for m in mutantes if m.detectada is not None or m.aceptada]
    print()
    for linea in informe(probadas):
        print(linea)
    vivas = [m for m in candidatas if not m.detectada]
    detectadas = len(candidatas) - len(vivas)
    print(f"\n{detectadas} de {len(candidatas)} detectadas "
          f"({len(a_probar)} probadas ahora, en "
          f"{(time.time() - inicio) / 60:.1f} min).")
    if vivas and opciones.tope:
        print(f"Las que sobreviven lo hacen a {opciones.tope} pruebas de "
              "las que pasan por ahí, elegidas entre clases de pruebas "
              "distintas (--tope 0 las ejecuta todas).")
    return 1 if vivas else 0


if __name__ == "__main__":
    sys.exit(main())
