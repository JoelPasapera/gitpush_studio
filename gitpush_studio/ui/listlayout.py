# -*- coding: utf-8 -*-
"""La geometría de una lista larga de archivos, sin Tk.

Qué alto tiene cada elemento, cuáles caen dentro de lo que se ve, dónde
va cada parte de una fila, qué hay bajo el ratón y cómo se recorta un
texto que no cabe. `ui.filelist` lo dibuja en un lienzo y solo pinta los
elementos que se ven: con 30 filas o con 30.000 tarda lo mismo en
aparecer.

La pieza central es `Layout`: guarda la suma acumulada de los altos
(`tops[i]` es la «y» donde empieza el elemento i, y `tops[-1]` el alto
total). Con ella, saber qué elementos caen en una franja de la pantalla
es una búsqueda binaria (log n) en vez de un recorrido de toda la lista.

Aquí no se importa tkinter: todo se prueba sin pantalla.
"""

import sys
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, fields
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Union

# Lo que hay bajo el ratón en una fila.
PART_HEADER = "header"     # el título de un grupo
PART_ROW = "row"           # la fila, fuera de sus controles
PART_CHECK = "check"       # la casilla (o su texto)
PART_ACTION = "action"     # el botón

ELLIPSIS = "…"
# Pasos que avanza la lista por cada «clic» de la rueda del ratón.
WHEEL_UNITS = 3
# Lo que mide un «clic» de la rueda en Windows (y en Tk 9 en Linux).
WHEEL_NOTCH = 120


# ------------------------------------------------------------------ #
#  Los elementos                                                      #
# ------------------------------------------------------------------ #
class Badge(NamedTuple):
    """La etiqueta de color del principio de una fila («cambia»…)."""
    text: str
    background: str
    color: str


@dataclass
class Header:
    """El título de un grupo de filas («Cambian (27)»)."""
    title: str


@dataclass
class Row:
    """Una fila: su etiqueta, su texto y lo que se puede pulsar."""
    key: str                         # la identifica (la ruta del archivo)
    text: str                        # la ruta y su detalle
    badge: Optional[Badge] = None
    check_label: str = ""            # sin texto, la fila no tiene casilla
    checked: bool = False
    action_label: str = ""           # sin texto, la fila no tiene botón
    note: str = ""                   # una segunda línea (avisos)
    note_color: str = ""

    @property
    def has_check(self) -> bool:
        return bool(self.check_label)

    @property
    def has_action(self) -> bool:
        return bool(self.action_label)


Item = Union[Header, Row]


# ------------------------------------------------------------------ #
#  Las medidas                                                        #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class Metrics:
    """Las medidas de la lista en píxeles de pantalla (ya escaladas):
    las mismas que tenían las filas hechas con widgets de customtkinter,
    para que se vea igual."""
    row_height: int        # la línea principal de una fila
    note_height: int       # lo que añade la nota de debajo
    gap: int               # el hueco entre una fila y la siguiente
    header_height: int     # el título de un grupo
    pad_x: int             # el margen a cada lado de las filas
    inner_x: int           # el margen dentro de la fila
    badge_width: int
    badge_height: int
    box: int               # el lado de la casilla
    box_gap: int           # entre la casilla y su texto
    action_width: int      # el botón
    action_height: int
    spacing: int           # entre la etiqueta, el texto y los controles
    radius: int            # las esquinas de la fila


# Las medidas sin escalar (al 100 %).
BASE_METRICS: Dict[str, int] = dict(
    row_height=32, note_height=18, gap=6, header_height=34, pad_x=4,
    inner_x=8, badge_width=104, badge_height=20, box=18, box_gap=6,
    action_width=104, action_height=26, spacing=8, radius=8)


def metrics(scaling: float = 1.0) -> Metrics:
    """Las medidas para un escalado (1.25 con el 125 % de Windows…)."""
    escala = scaling if scaling > 0 else 1.0
    valores: Dict[str, int] = {}
    for campo in fields(Metrics):
        valores[campo.name] = max(1, round(BASE_METRICS[campo.name] * escala))
    return Metrics(**valores)


def item_height(item: Item, m: Metrics) -> int:
    """El alto que ocupa un elemento, con su hueco hasta el siguiente."""
    if isinstance(item, Header):
        return m.header_height
    alto = m.row_height + m.gap
    if item.note:
        alto += m.note_height
    return alto


# ------------------------------------------------------------------ #
#  Dónde empieza cada elemento                                        #
# ------------------------------------------------------------------ #
class Layout:
    """La posición vertical de cada elemento de la lista.

    `tops` tiene un valor más que elementos: `tops[i]` es donde empieza el
    elemento i y `tops[i + 1]` donde acaba (con su hueco); el último es el
    alto total. Como crece siempre, se busca en él con `bisect`."""

    def __init__(self, items: Sequence[Item], m: Metrics) -> None:
        self.items: List[Item] = list(items)
        self.metrics = m
        tops = [0]
        for item in self.items:
            tops.append(tops[-1] + item_height(item, m))
        self.tops: List[int] = tops

    def __len__(self) -> int:
        return len(self.items)

    @property
    def total_height(self) -> int:
        return self.tops[-1]

    def top(self, index: int) -> int:
        return self.tops[index]

    def index_at(self, y: float) -> Optional[int]:
        """El elemento que ocupa la altura `y` (None: fuera de la lista)."""
        if not self.items or y < 0 or y >= self.total_height:
            return None
        return bisect_right(self.tops, y) - 1

    def visible(self, top: float, height: float, overscan: int = 0) -> range:
        """Los elementos que tocan la franja [top, top + height), más
        `overscan` por arriba y por abajo (para que al desplazar poco no
        aparezcan huecos mientras se dibujan)."""
        if not self.items or height <= 0:
            return range(0)
        primero = max(0, bisect_right(self.tops, top) - 1)
        # El primero que empieza ya por debajo de la franja (excluido).
        ultimo = bisect_left(self.tops, top + height)
        primero = max(0, primero - overscan)
        ultimo = min(len(self.items), max(ultimo, primero) + overscan)
        return range(primero, ultimo)


# ------------------------------------------------------------------ #
#  Las partes de una fila                                             #
# ------------------------------------------------------------------ #
class Rect(NamedTuple):
    """Un rectángulo [x0, x1) × [y0, y1)."""
    x0: int
    y0: int
    x1: int
    y1: int

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2


class RowParts(NamedTuple):
    """Dónde va cada cosa de una fila, en coordenadas de la lista."""
    background: Rect
    badge: Optional[Rect]
    text_x: int                 # donde empieza el texto
    text_right: int             # hasta donde puede llegar
    line_y: float               # el centro de la línea principal
    check: Optional[Rect]       # lo que se pulsa: la casilla y su texto
    box: Optional[Rect]         # solo la casilla
    check_text_x: int
    action: Optional[Rect]
    note_x: int
    note_right: int
    note_y: float               # el centro de la nota


def row_parts(row: Row, top: int, width: int, m: Metrics,
              check_text_width: int = 0) -> RowParts:
    """Coloca las partes de `row`, que empieza en `top`, en una lista de
    ancho `width`. Igual que las filas de antes: la etiqueta a la
    izquierda, el botón a la derecha, la casilla a su izquierda y el
    texto en lo que queda en medio."""
    y0 = top + m.gap // 2
    alto = m.row_height + (m.note_height if row.note else 0)
    x0 = m.pad_x
    x1 = max(x0 + 1, width - m.pad_x)
    fondo = Rect(x0, y0, x1, y0 + alto)
    linea = y0 + m.row_height / 2
    izquierda = x0 + m.inner_x
    derecha = x1 - m.inner_x

    etiqueta: Optional[Rect] = None
    if row.badge is not None:
        arriba = round(linea - m.badge_height / 2)
        etiqueta = Rect(izquierda, arriba, izquierda + m.badge_width,
                        arriba + m.badge_height)
        izquierda = etiqueta.x1 + m.spacing

    boton: Optional[Rect] = None
    if row.has_action:
        arriba = round(linea - m.action_height / 2)
        boton = Rect(derecha - m.action_width, arriba, derecha,
                     arriba + m.action_height)
        derecha = boton.x0 - m.spacing

    pulsable: Optional[Rect] = None
    casilla: Optional[Rect] = None
    texto_casilla = 0
    if row.has_check:
        inicio = derecha - (m.box + m.box_gap + check_text_width)
        arriba = round(linea - m.box / 2)
        casilla = Rect(inicio, arriba, inicio + m.box, arriba + m.box)
        # Se pulsa en toda la altura de la línea, como una casilla de Tk.
        pulsable = Rect(inicio, y0, derecha, y0 + m.row_height)
        texto_casilla = casilla.x1 + m.box_gap
        derecha = inicio - m.spacing

    nota_y = y0 + m.row_height + m.note_height / 2 - m.gap / 2
    return RowParts(background=fondo, badge=etiqueta, text_x=izquierda,
                    text_right=max(izquierda, derecha), line_y=linea,
                    check=pulsable, box=casilla, check_text_x=texto_casilla,
                    action=boton, note_x=x0 + m.inner_x + 2,
                    note_right=x1 - m.inner_x, note_y=nota_y)


class Hit(NamedTuple):
    """Qué hay bajo el ratón: el elemento y la parte."""
    index: int
    part: str


def hit_test(layout: Layout, width: int, x: float, y: float,
             check_text_width: Callable[[Row], int]) -> Optional[Hit]:
    """Lo que hay en (x, y), en coordenadas de la lista; None en los
    huecos entre filas o fuera de ellas."""
    indice = layout.index_at(y)
    if indice is None:
        return None
    item = layout.items[indice]
    if isinstance(item, Header):
        return Hit(indice, PART_HEADER)
    partes = row_parts(item, layout.top(indice), width, layout.metrics,
                       check_text_width(item))
    if not partes.background.contains(x, y):
        return None
    if partes.action is not None and partes.action.contains(x, y):
        return Hit(indice, PART_ACTION)
    if partes.check is not None and partes.check.contains(x, y):
        return Hit(indice, PART_CHECK)
    return Hit(indice, PART_ROW)


# ------------------------------------------------------------------ #
#  Formas y textos                                                    #
# ------------------------------------------------------------------ #
def rounded_points(rect: Rect, radius: float) -> List[float]:
    """Los vértices de un rectángulo de esquinas redondeadas, para un
    polígono de Tk con `smooth=True`.

    Tk traza el polígono suave como una curva que pasa cerca de cada
    vértice: con cada extremo de los lados repetido, los lados salen
    rectos, y la esquina de verdad hace de punto de control de la curva
    que la redondea."""
    x0, y0, x1, y1 = rect
    r = max(0.0, min(float(radius), (x1 - x0) / 2, (y1 - y0) / 2))
    return [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0,
            x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r,
            x1, y1 - r, x1, y1, x1 - r, y1, x1 - r, y1,
            x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r,
            x0, y1 - r, x0, y0 + r, x0, y0 + r, x0, y0]


def elide(text: str, max_width: float, measure: Callable[[str], float],
          keep_end: bool = True) -> str:
    """`text` recortado con «…» para que mida como mucho `max_width`.

    Con `keep_end` se queda el final (en una ruta importa más el nombre
    del archivo que las primeras carpetas); si no, el principio. Busca
    por bisección cuántos caracteres caben: unas pocas medidas, no una
    por carácter."""
    if max_width <= 0:
        return ""
    if measure(text) <= max_width:
        return text
    cabe, sobra = 0, len(text)
    while cabe < sobra:
        mitad = (cabe + sobra + 1) // 2
        if measure(_cut(text, mitad, keep_end)) <= max_width:
            cabe = mitad
        else:
            sobra = mitad - 1
    if cabe == 0 and measure(ELLIPSIS) > max_width:
        return ""
    return _cut(text, cabe, keep_end)


def _cut(text: str, keep: int, keep_end: bool) -> str:
    """`keep` caracteres de `text` (del final o del principio) con «…»."""
    if keep_end:
        return ELLIPSIS + text[len(text) - keep:]
    return text[:keep] + ELLIPSIS


def wheel_steps(delta: int = 0, num: int = 0,
                platform: str = sys.platform) -> int:
    """Cuántos pasos desplazar por un evento de la rueda (negativo:
    hacia arriba).

    Cada sistema lo cuenta a su manera: en Linux con X11 llegan los
    botones 4 (arriba) y 5 (abajo); en Windows, `delta` en múltiplos de
    120 por clic (o fracciones, con un panel táctil); en macOS, `delta`
    en líneas, positivo hacia arriba."""
    if num == 4:
        return -WHEEL_UNITS
    if num == 5:
        return WHEEL_UNITS
    if not delta:
        return 0
    if platform == "darwin" and abs(delta) < WHEEL_NOTCH:
        return -delta
    pasos = round(-delta / WHEEL_NOTCH * WHEEL_UNITS)
    if pasos == 0:
        return -1 if delta > 0 else 1
    return pasos
