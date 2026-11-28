# -*- coding: utf-8 -*-
"""Una lista larga de archivos que no congela la ventana.

Antes, cada fila de «Aplicar zip» eran cinco widgets de customtkinter
(el marco redondeado, la etiqueta, el texto, la casilla y el botón), y
cada uno es un lienzo de Tk con sus formas dibujadas: con 300 filas, la
ventana se quedaba parada unos 4 segundos al revisar, y más de 300 no se
podían ni enseñar.

Aquí toda la lista es UN lienzo, y solo se dibujan las filas que se ven
(y unas pocas más por arriba y por abajo). Al desplazar, se borran las
que salen y se dibujan las que entran. La geometría (qué fila hay en
cada altura, dónde va cada parte) está en `ui.listlayout`, sin Tk.

Cada fila tiene una etiqueta de color, su texto (la ruta, recortada por
el principio si no cabe), una casilla opcional, un botón opcional y una
nota opcional debajo; entre ellas, títulos de grupo. Las casillas se
leen y se marcan con `mark(clave)`, que se usa como una variable de Tk
(`get`/`set`).
"""

import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import customtkinter as ctk

from .listlayout import (PART_ACTION, PART_CHECK, Header, Hit, Item, Layout,
                         Metrics, Row, elide, hit_test, metrics,
                         rounded_points, row_parts, wheel_steps)
from .theme import AMBER, BG, BLUE_D, BORDER, MUTED, PANEL, PANEL2, TEXT

# Elementos que se dibujan de más por arriba y por abajo de lo que se ve.
OVERSCAN = 4
# El alto máximo de la lista si quien la usa no dice otro (sin escalar).
DEFAULT_MAX_HEIGHT = 420
# Por debajo de esto no se encoge el máximo (sin escalar).
MIN_HEIGHT = 140
# El alto que pide la barra de desplazamiento (sin escalar): menos que el
# mínimo de la lista, para que sea ella la que decide.
SCROLLBAR_HEIGHT = 40
# El puntero sobre lo que se puede pulsar.
HAND_CURSOR = "pointinghand" if sys.platform == "darwin" else "hand2"

FontSpec = Tuple[str, int, str]


def widget_scaling(widget: object) -> float:
    """El escalado con el que customtkinter agranda los widgets (1.25 con
    el 125 % de Windows…); 1.0 si no se puede saber."""
    try:
        valor = float(ctk.ScalingTracker.get_widget_scaling(widget))
    except Exception:                                       # noqa: BLE001
        return 1.0
    return valor if valor > 0 else 1.0


def theme_color(widget: str, key: str, fallback: str) -> str:
    """Un color del tema de customtkinter (el del modo oscuro o el del
    claro, según el que esté puesto): así la casilla se ve igual que las
    de verdad. `fallback` si no se puede saber."""
    try:
        valor = ctk.ThemeManager.theme[widget][key]
        if isinstance(valor, (list, tuple)):
            oscuro = ctk.get_appearance_mode() == "Dark"
            valor = valor[1 if oscuro else 0]
    except Exception:                                       # noqa: BLE001
        return fallback
    return str(valor)


def region_height(region: object) -> float:
    """El alto de un `scrollregion` de Tk, venga como texto («0 0 860
    900») o como tupla; 0 si no hay."""
    partes = region.split() if isinstance(region, str) else region
    try:
        valores = [float(parte) for parte in partes]        # type: ignore
    except (TypeError, ValueError):
        return 0.0
    if len(valores) != 4:
        return 0.0
    return valores[3] - valores[1]


def scaled_font(font: object, scaling: float) -> FontSpec:
    """La fuente de customtkinter a su tamaño en pantalla, para el lienzo
    (que no escala nada por su cuenta)."""
    crear = getattr(font, "create_scaled_tuple", None)
    if crear is not None:
        return tuple(crear(scaling))                        # type: ignore
    return ("TkDefaultFont", -round(11 * scaling), "normal")


class Mark:
    """La casilla de una fila, con la forma de una variable de Tk: `get`
    dice si está marcada y `set` la marca o la desmarca (y la redibuja si
    se ve). Como con Tk, `set` no avisa a `on_toggle`: eso solo pasa al
    pulsarla."""

    def __init__(self, owner: "FileList", row: Row) -> None:
        self._owner = owner
        self._row = row

    def get(self) -> bool:
        return self._row.checked

    def set(self, value: bool) -> None:
        self._owner.set_checked(self._row, bool(value))


class FileList:
    """La lista: un lienzo con su barra de desplazamiento, dentro de un
    marco transparente (`frame`) que se coloca con `pack` o `grid`.

    Tiene el marco en vez de ser un marco a propósito: así sus nombres
    internos no pueden chocar con los de customtkinter (que también usa
    `_draw`, `_height`…), ni hoy ni en sus versiones futuras.

    `on_toggle(fila)` se llama al pulsar una casilla (ya cambiada);
    `on_action(fila)`, al pulsar el botón de una fila. `outer` es lo que
    desplaza la ventana, si la lista está dentro de algo desplazable
    (cualquier cosa con `yview()`): con él, la rueda primero termina de
    enseñar la lista entera y luego mueve sus filas (ver `_on_wheel`)."""

    def __init__(self, master: object, fonts: object,
                 on_toggle: Optional[Callable[[Row], None]] = None,
                 on_action: Optional[Callable[[Row], None]] = None,
                 max_height: int = DEFAULT_MAX_HEIGHT,
                 outer: Optional[object] = None) -> None:
        self.frame = ctk.CTkFrame(master, fg_color="transparent")
        self._fonts = fonts
        self._on_toggle = on_toggle
        self._on_action = on_action
        self._outer = outer
        self._items: List[Item] = []
        self._key_index: Dict[str, int] = {}
        self._scaling = widget_scaling(self.frame)
        self._metrics: Metrics = metrics(self._scaling)
        self._layout = Layout([], self._metrics)
        self._max_height = round(max_height * self._scaling)
        self._height = 1
        self._width = 0
        self._unit = 1
        self._drawn: Set[int] = set()
        self._hover: Optional[Hit] = None
        # Medidas de texto ya hechas: (fuente, texto) → píxeles.
        self._measured: Dict[Tuple[str, str], int] = {}
        self._background = self._resolved_background()
        self._box_on = theme_color("CTkCheckBox", "fg_color", BLUE_D)
        self._box_hover = theme_color("CTkCheckBox", "hover_color", BLUE_D)
        self._box_border = theme_color("CTkCheckBox", "border_color", MUTED)
        self._checkmark = theme_color("CTkCheckBox", "checkmark_color",
                                      TEXT)
        self._make_fonts()

        self.frame.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self.frame, height=1, highlightthickness=0,
                                bd=0, bg=self._background)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        # Con poco alto pedido: la barra se estira a lo que mida la lista
        # (con los 200 que pide por defecto, la lista nunca bajaría de ahí).
        self.scrollbar = ctk.CTkScrollbar(self.frame,
                                          command=self.canvas.yview,
                                          height=SCROLLBAR_HEIGHT,
                                          button_color=BORDER,
                                          button_hover_color=MUTED)
        self._scrollbar_shown = False
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        for secuencia in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(secuencia, self._on_wheel)

    # ================================================================ #
    #  Colocarla                                                        #
    # ================================================================ #
    def pack(self, **kw: object) -> None:
        self.frame.pack(**kw)

    def grid(self, **kw: object) -> None:
        self.frame.grid(**kw)

    def winfo_y(self) -> int:
        return int(self.frame.winfo_y())

    def destroy(self) -> None:
        self.frame.destroy()

    # ================================================================ #
    #  Lo que se enseña                                                 #
    # ================================================================ #
    def show(self, items: Sequence[Item]) -> None:
        """Enseña estos elementos (sustituye los de antes) desde arriba."""
        self._items = list(items)
        self._key_index = {}
        for indice, item in enumerate(self._items):
            if isinstance(item, Row):
                self._key_index[item.key] = indice
        self._hover = None
        self._relayout()
        self.canvas.yview_moveto(0)
        self._redraw_all()

    def clear(self) -> None:
        self.show([])

    def rows(self) -> List[Row]:
        return [item for item in self._items if isinstance(item, Row)]

    def mark(self, key: str) -> Mark:
        """La casilla de la fila `key` (KeyError si no hay esa fila)."""
        return Mark(self, self._items[self._key_index[key]])

    def set_checked(self, row: Row, value: bool) -> None:
        row.checked = value
        indice = self._key_index.get(row.key)
        if indice is not None and self._items[indice] is row:
            self._redraw(indice)

    def texts(self) -> List[str]:
        """Todo el texto de la lista, se vea ahora o no (para leerla en
        las pruebas, o para buscar en ella)."""
        textos: List[str] = []
        for item in self._items:
            if isinstance(item, Header):
                textos.append(item.title)
                continue
            if item.badge is not None:
                textos.append(item.badge.text)
            textos.extend(texto for texto in (item.text, item.check_label,
                                              item.action_label, item.note)
                          if texto)
        return textos

    def drawn(self) -> List[int]:
        """Los elementos que hay dibujados ahora mismo en el lienzo."""
        return sorted(self._drawn)

    def set_max_height(self, height: int) -> None:
        """El alto máximo, en píxeles de pantalla (nunca menos que
        MIN_HEIGHT): lo que no quepa se desplaza dentro de la lista."""
        minimo = round(MIN_HEIGHT * self._scaling)
        nuevo = max(minimo, int(height))
        if nuevo == self._max_height:
            return
        self._max_height = nuevo
        self._apply_height()
        self._refresh()

    # ================================================================ #
    #  Medidas                                                          #
    # ================================================================ #
    def _resolved_background(self) -> str:
        """El color que hay detrás (el de la ventana): el marco es
        transparente y el lienzo tiene que ser del mismo color."""
        try:
            return str(tk.Frame.cget(self.frame, "bg"))
        except Exception:                                   # noqa: BLE001
            return BG

    def _make_fonts(self) -> None:
        self._small: FontSpec = scaled_font(self._fonts.small, self._scaling)
        self._mono: FontSpec = scaled_font(self._fonts.mono_s, self._scaling)
        self._measurers = {
            "small": tkfont.Font(root=self.frame, font=self._small),
            "mono": tkfont.Font(root=self.frame, font=self._mono)}
        self._measured.clear()

    def _measure(self, which: str, text: str) -> int:
        clave = (which, text)
        ancho = self._measured.get(clave)
        if ancho is None:
            ancho = int(self._measurers[which].measure(text))
            self._measured[clave] = ancho
        return ancho

    def _check_width(self, row: Row) -> int:
        return self._measure("small", row.check_label) if row.has_check \
            else 0

    def _relayout(self) -> None:
        """Vuelve a medir: escalado, posiciones y alto."""
        escala = widget_scaling(self.frame)
        if escala != self._scaling:
            self._max_height = round(self._max_height / self._scaling
                                     * escala)
            self._scaling = escala
            self._make_fonts()
        self._metrics = metrics(self._scaling)
        self._layout = Layout(self._items, self._metrics)
        m = self._metrics
        # Un paso de la rueda: media fila.
        self._unit = max(1, (m.row_height + m.gap) // 2)
        self.canvas.configure(yscrollincrement=self._unit)
        self._apply_height()

    def _apply_height(self) -> None:
        total = self._layout.total_height
        self._height = max(1, min(total, self._max_height))
        self.canvas.configure(height=self._height,
                              scrollregion=(0, 0, max(1, self._width),
                                            total))
        self._show_scrollbar(total > self._height)

    def _show_scrollbar(self, visible: bool) -> None:
        if visible == self._scrollbar_shown:
            return
        self._scrollbar_shown = visible
        if visible:
            self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        else:
            self.scrollbar.grid_remove()

    def _scrolls(self) -> bool:
        """¿Hay más filas de las que caben?"""
        return self._layout.total_height > self._height

    # ================================================================ #
    #  Dibujar solo lo que se ve                                        #
    # ================================================================ #
    def _scrolled(self, first: str, last: str) -> None:
        """Tk avisa de cada desplazamiento (rueda, barra, teclado)."""
        self.scrollbar.set(first, last)
        self._refresh()

    def _refresh(self) -> None:
        """Borra lo que ya no se ve y dibuja lo que entra en la vista."""
        if self._width <= 1:
            return
        arriba = float(self.canvas.canvasy(0))
        alto = max(int(self.canvas.winfo_height()), self._height)
        quedan = set(self._layout.visible(arriba, alto, OVERSCAN))
        for indice in self._drawn - quedan:
            self.canvas.delete(self._tag(indice))
        for indice in sorted(quedan - self._drawn):
            self._draw(indice)
        self._drawn = quedan

    def _redraw_all(self) -> None:
        self.canvas.delete("all")
        self._drawn = set()
        self._refresh()

    def _redraw(self, index: int) -> None:
        if index in self._drawn:
            self.canvas.delete(self._tag(index))
            self._draw(index)

    @staticmethod
    def _tag(index: int) -> str:
        return f"i{index}"

    def _draw(self, index: int) -> None:
        item = self._items[index]
        if isinstance(item, Header):
            self._draw_header(index, item)
        else:
            self._draw_row(index, item)

    def _draw_header(self, index: int, header: Header) -> None:
        m = self._metrics
        y = self._layout.top(index) + m.header_height - m.gap - \
            m.badge_height / 2
        self.canvas.create_text(m.pad_x + 2, y, text=header.title,
                                anchor="w", fill=TEXT, font=self._small,
                                tags=(self._tag(index),))

    def _draw_row(self, index: int, row: Row) -> None:
        m = self._metrics
        lienzo = self.canvas
        etiqueta = self._tag(index)
        partes = row_parts(row, self._layout.top(index), self._width, m,
                           self._check_width(row))
        lienzo.create_polygon(rounded_points(partes.background, m.radius),
                              smooth=True, fill=PANEL, outline=PANEL,
                              tags=(etiqueta,))
        if partes.badge is not None and row.badge is not None:
            lienzo.create_polygon(rounded_points(partes.badge, m.radius),
                                  smooth=True, fill=row.badge.background,
                                  outline=row.badge.background,
                                  tags=(etiqueta,))
            lienzo.create_text(partes.badge.center_x, partes.badge.center_y,
                               text=row.badge.text, fill=row.badge.color,
                               font=self._small, tags=(etiqueta,))
        texto = elide(row.text, partes.text_right - partes.text_x,
                      lambda t: self._measure("mono", t), keep_end=True)
        lienzo.create_text(partes.text_x, partes.line_y, text=texto,
                           anchor="w", fill=TEXT, font=self._mono,
                           tags=(etiqueta,))
        if partes.box is not None:
            self._draw_check(index, row, partes.box, partes.check_text_x,
                             partes.line_y)
        if partes.action is not None:
            encima = self._hover == Hit(index, PART_ACTION)
            lienzo.create_polygon(rounded_points(partes.action, m.radius),
                                  smooth=True,
                                  fill=PANEL2 if encima else PANEL,
                                  outline=BORDER,
                                  tags=(etiqueta, f"{etiqueta}:action"))
            lienzo.create_text(partes.action.center_x,
                               partes.action.center_y,
                               text=row.action_label, fill=MUTED,
                               font=self._small, tags=(etiqueta,))
        if row.note:
            nota = elide(row.note, partes.note_right - partes.note_x,
                         lambda t: self._measure("small", t),
                         keep_end=False)
            lienzo.create_text(partes.note_x, partes.note_y, text=nota,
                               anchor="w", fill=row.note_color or AMBER,
                               font=self._small, tags=(etiqueta,))

    def _draw_check(self, index: int, row: Row, box: Tuple[int, int, int, int],
                    text_x: int, line_y: float) -> None:
        """La casilla como la de customtkinter: el borde gris sin marcar;
        rellena del color del tema y con la marca, marcada."""
        lienzo = self.canvas
        etiqueta = self._tag(index)
        encima = self._hover == Hit(index, PART_CHECK)
        grosor = max(1, round(2 * self._scaling))
        if row.checked:
            relleno = self._box_hover if encima else self._box_on
            borde = relleno
        else:
            relleno = self._box_hover if encima else ""
            borde = self._box_hover if encima else self._box_border
        lienzo.create_polygon(rounded_points(box, 4 * self._scaling),
                              smooth=True, fill=relleno, outline=borde,
                              width=grosor,
                              tags=(etiqueta, f"{etiqueta}:box"))
        if row.checked:
            x0, y0, x1, _y1 = box
            lado = x1 - x0
            lienzo.create_line(x0 + lado * 0.24, y0 + lado * 0.52,
                               x0 + lado * 0.43, y0 + lado * 0.71,
                               x0 + lado * 0.77, y0 + lado * 0.30,
                               fill=self._checkmark, width=grosor,
                               capstyle="round", joinstyle="round",
                               tags=(etiqueta,))
        lienzo.create_text(text_x, line_y, text=row.check_label, anchor="w",
                           fill=MUTED, font=self._small, tags=(etiqueta,))

    # ================================================================ #
    #  Ratón                                                            #
    # ================================================================ #
    def _hit_at(self, event: object) -> Optional[Hit]:
        x = float(self.canvas.canvasx(getattr(event, "x", 0)))
        y = float(self.canvas.canvasy(getattr(event, "y", 0)))
        return hit_test(self._layout, self._width, x, y, self._check_width)

    def _on_click(self, event: object) -> None:
        golpe = self._hit_at(event)
        if golpe is None:
            return
        fila = self._items[golpe.index]
        if not isinstance(fila, Row):
            return
        if golpe.part == PART_CHECK:
            fila.checked = not fila.checked
            self._redraw(golpe.index)
            if self._on_toggle is not None:
                self._on_toggle(fila)
        elif golpe.part == PART_ACTION and self._on_action is not None:
            self._on_action(fila)

    def _on_motion(self, event: object) -> None:
        golpe = self._hit_at(event)
        if golpe is not None and golpe.part not in (PART_CHECK, PART_ACTION):
            golpe = None
        self._set_hover(golpe)

    def _on_leave(self, _event: object = None) -> None:
        self._set_hover(None)

    def _set_hover(self, hover: Optional[Hit]) -> None:
        if hover == self._hover:
            return
        anterior = self._hover
        self._hover = hover
        for golpe in (anterior, hover):
            if golpe is not None:
                self._redraw(golpe.index)
        self.canvas.configure(cursor=HAND_CURSOR if hover else "")

    def _on_wheel(self, event: object) -> Optional[str]:
        """La rueda sobre la lista.

        Hacia abajo, primero se desplaza la ventana hasta que la lista se
        ve entera, y luego sus filas; hacia arriba, primero las filas
        hasta la primera, y luego la ventana. Así nunca se mueven filas
        medio tapadas. Las dos cosas las hace la lista (no le deja la
        ventana a customtkinter, que en Linux no atiende la rueda): por eso
        devuelve "break". Solo si todas las filas caben devuelve None, y la
        ventana se desplaza como en el resto del diálogo."""
        if not self._scrolls():
            return None
        numero = getattr(event, "num", 0)
        pasos = wheel_steps(int(getattr(event, "delta", 0) or 0),
                            numero if isinstance(numero, int) else 0)
        if pasos == 0:
            return "break"
        primero, ultimo = (float(v) for v in self.canvas.yview())
        if pasos > 0:
            if self._outer_has_room(down=True):
                self._scroll_outer(pasos * self._unit)
            elif ultimo < 1.0:
                self.canvas.yview_scroll(pasos, "units")
        else:
            if primero > 0.0:
                self.canvas.yview_scroll(pasos, "units")
            elif self._outer_has_room(down=False):
                self._scroll_outer(pasos * self._unit)
        return "break"

    def _outer_has_room(self, down: bool) -> bool:
        """¿Puede desplazarse la ventana en ese sentido?"""
        if self._outer is None:
            return False
        try:
            primero, ultimo = self._outer.yview()           # type: ignore
        except Exception:                                   # noqa: BLE001
            return False
        return float(ultimo) < 1.0 if down else float(primero) > 0.0

    def _scroll_outer(self, pixels: int) -> None:
        """Desplaza la ventana `pixels` píxeles (lo mismo que avanzaría la
        lista): con `yview_moveto` sobre su alto total, sin depender de
        cuánto mida su «paso»."""
        exterior = self._outer
        try:
            primero, _ultimo = exterior.yview()             # type: ignore
            total = region_height(exterior.cget("scrollregion"))  # type: ignore
            if total > 0:
                exterior.yview_moveto(float(primero) + pixels / total)  # type: ignore
            else:
                exterior.yview_scroll(1 if pixels > 0 else -1,  # type: ignore
                                      "units")
        except Exception:                                   # noqa: BLE001
            return

    def _on_configure(self, event: object) -> None:
        """Cambió el tamaño (o el escalado, al pasar a otra pantalla)."""
        ancho = int(getattr(event, "width", 0) or 0)
        escala = widget_scaling(self.frame)
        if escala != self._scaling:
            self._width = ancho
            self._relayout()
            self._redraw_all()
            return
        if ancho != self._width:
            self._width = ancho
            self._apply_height()
            self._redraw_all()
            return
        self._refresh()
