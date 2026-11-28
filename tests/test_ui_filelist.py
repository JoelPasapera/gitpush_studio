# -*- coding: utf-8 -*-
"""La lista larga (`ui.filelist`) sin pantalla, con un lienzo que apunta
lo que se dibuja.

Lo que se protege:

  · solo se dibuja lo que se ve: con 10.000 filas, unas pocas decenas de
    elementos en el lienzo, y al desplazar entran las nuevas y se borran
    las que salen;
  · pulsar la casilla marca ESA fila (y solo la casilla y su texto lo
    hacen), el botón llama a su acción, y marcar desde el código no avisa
    (como una variable de Tk);
  · la rueda: primero termina de enseñar la lista desplazando la ventana,
    luego mueve las filas, y al subir al revés;
  · el alto: nunca más del que hace falta ni del máximo, y la barra solo
    si hay más filas de las que caben.
"""

import time
import unittest
from typing import List, Optional, Tuple
from unittest import mock

import tests.tkstub as tkstub

tkstub.install()

import customtkinter as ctk                                       # noqa: E402

from gitpush_studio.ui import filelist as fl_mod                 # noqa: E402
from gitpush_studio.ui.filelist import (FileList, region_height,  # noqa: E402
                                        scaled_font, theme_color,
                                        widget_scaling)
from gitpush_studio.ui.listlayout import (Badge, Header, Row,    # noqa: E402
                                          metrics, row_parts)
from gitpush_studio.ui.theme import AMBER, PANEL, PANEL2, RED    # noqa: E402

BADGE = Badge("cambia", "#132339", "#388bfd")
WIDTH = 760


class Fonts:
    """Las dos fuentes que usa la lista."""

    def __init__(self) -> None:
        self.small = ctk.CTkFont(size=11)
        self.mono_s = ctk.CTkFont(family="Mono", size=11)


def file_row(numero: int, note: str = "") -> Row:
    return Row(key=f"carpeta/archivo{numero:05d}.js",
               text=f"carpeta/archivo{numero:05d}.js  (+1 −0)", badge=BADGE,
               check_label="aplicar", checked=True,
               action_label="Ver cambios", note=note)


def point_of(lista: FileList, key: str, part: str) -> Tuple[float, float]:
    """Dónde pulsar la parte `part` («box», «check», «action» o
    «background») de la fila `key`, en coordenadas del lienzo como las da
    Tk (sin contar lo desplazado)."""
    indice = lista._key_index[key]
    fila = lista._items[indice]
    partes = row_parts(fila, lista._layout.top(indice), lista._width,
                       lista._metrics, lista._check_width(fila))
    if part == "check":
        x = partes.check.x1 - 2
    elif part == "background":
        x = partes.text_x + 3
    elif part == "box":
        x = partes.box.center_x
    else:
        x = partes.action.center_x
    return x, partes.line_y - lista.canvas.canvasy(0)


def click(lista: FileList, key: str, part: str) -> None:
    """Pulsa esa parte de esa fila, como lo haría el ratón."""
    x, y = point_of(lista, key, part)
    lista.canvas.event("<Button-1>", x=x, y=y)


class FileListCase(unittest.TestCase):

    def setUp(self) -> None:
        self.root = ctk.CTk()
        self.toggled: List[Row] = []
        self.actions: List[Row] = []

    def make(self, items, width: int = WIDTH, **kw) -> FileList:
        lista = FileList(self.root, Fonts(), on_toggle=self.toggled.append,
                         on_action=self.actions.append, **kw)
        lista.show(items)
        if width:
            lista.canvas.event("<Configure>", width=width)
        return lista

    def rows(self, cuantas: int) -> List[Row]:
        return [file_row(n) for n in range(cuantas)]

    def point(self, lista: FileList, key: str, part: str):
        return point_of(lista, key, part)

    def click(self, lista: FileList, key: str, part: str) -> None:
        click(lista, key, part)

    def box_fill(self, lista: FileList, key: str) -> Optional[str]:
        indice = lista._key_index[key]
        return lista.canvas.itemcget(f"i{indice}:box", "fill")


class OnlyWhatIsSeen(FileListCase):

    def test_nothing_is_drawn_until_the_width_is_known(self):
        lista = self.make(self.rows(20), width=0)
        self.assertEqual(lista.drawn(), [])
        self.assertEqual(lista.canvas.items, {})
        lista.canvas.event("<Configure>", width=WIDTH)
        self.assertTrue(lista.drawn())

    def test_ten_thousand_rows_and_only_a_few_drawn(self):
        inicio = time.perf_counter()
        lista = self.make(self.rows(10000))
        tarda = time.perf_counter() - inicio
        self.assertLess(tarda, 2.0)
        self.assertLessEqual(len(lista.drawn()), 30)
        self.assertLess(len(lista.canvas.items), 400)
        textos = " ".join(lista.canvas.texts())
        self.assertIn("archivo00000.js", textos)
        self.assertNotIn("archivo09999.js", textos)
        self.assertEqual(len(lista.rows()), 10000)

    def test_scrolling_draws_what_comes_in_and_removes_what_goes(self):
        lista = self.make(self.rows(500))
        antes = len(lista.canvas.items)
        lista.canvas.yview_moveto(1.0)
        self.assertIn(499, lista.drawn())
        self.assertNotIn(0, lista.drawn())
        textos = " ".join(lista.canvas.texts())
        self.assertIn("archivo00499.js", textos)
        self.assertNotIn("archivo00000.js", textos)
        self.assertLessEqual(len(lista.canvas.items), antes + 20)
        lista.canvas.yview_moveto(0.5)
        self.assertIn(250, lista.drawn())

    def test_showing_other_items_starts_again_from_the_top(self):
        lista = self.make(self.rows(500))
        lista.canvas.yview_moveto(1.0)
        lista.show(self.rows(3))
        self.assertEqual(lista.drawn(), [0, 1, 2])
        self.assertEqual(lista.canvas.canvasy(0), 0.0)
        lista.clear()
        self.assertEqual(lista.drawn(), [])
        self.assertEqual(lista.canvas.items, {})
        self.assertEqual(lista.rows(), [])

    def test_headers_rows_and_notes_are_drawn(self):
        items = [Header("Cambian  (1)"), file_row(1, note="un aviso"),
                 Header("Nuevos  (1)"),
                 Row(key="n.js", text="n.js", note="otro",
                     note_color=RED)]
        lista = self.make(items)
        textos = lista.canvas.texts()
        for texto in ("Cambian  (1)", "Nuevos  (1)", "cambia", "aplicar",
                      "Ver cambios", "un aviso", "otro"):
            self.assertIn(texto, textos)
        colores = {i["options"]["text"]: i["options"].get("fill")
                   for i in lista.canvas.items.values()
                   if i["kind"] == "text"}
        self.assertEqual(colores["un aviso"], AMBER)
        self.assertEqual(colores["otro"], RED)

    def test_long_texts_are_cut_where_it_matters(self):
        larga = Row(key="k", text="a/" * 80 + "fin.js  (+1 −0)",
                    check_label="aplicar", action_label="Ver cambios",
                    note="una nota " * 30 + "final")
        lista = self.make([larga], width=420)
        textos = lista.canvas.texts()
        ruta = next(t for t in textos if t.endswith("fin.js  (+1 −0)"))
        self.assertTrue(ruta.startswith("…"))
        nota = next(t for t in textos if t.startswith("una nota"))
        self.assertTrue(nota.endswith("…"))
        self.assertNotIn("final", nota)

    def test_all_the_text_whether_seen_or_not(self):
        items = [Header("Grupo"), file_row(1, note="aviso"),
                 Row(key="sin.js", text="sin.js")]
        lista = self.make(items + self.rows(300))
        textos = lista.texts()
        for texto in ("Grupo", "cambia", "carpeta/archivo00001.js  (+1 −0)",
                      "aplicar", "Ver cambios", "aviso", "sin.js",
                      "carpeta/archivo00299.js  (+1 −0)"):
            self.assertIn(texto, textos)


class Clicking(FileListCase):

    def setUp(self) -> None:
        super().setUp()
        self.items = [Header("Cambian"), file_row(1), file_row(2),
                      Row(key="b.txt", text="b.txt", badge=BADGE,
                          check_label="borrar")]
        self.lista = self.make(self.items)

    def test_the_box_toggles_its_row_and_says_so(self):
        clave = "carpeta/archivo00002.js"
        self.click(self.lista, clave, "box")
        self.assertFalse(self.items[2].checked)
        self.assertTrue(self.items[1].checked)
        self.assertEqual(self.toggled, [self.items[2]])
        self.assertEqual(self.box_fill(self.lista, clave), "")
        self.click(self.lista, clave, "box")
        self.assertTrue(self.items[2].checked)
        self.assertEqual(self.box_fill(self.lista, clave),
                         self.lista._box_on)

    def test_the_text_of_the_box_toggles_it_too(self):
        self.click(self.lista, "b.txt", "check")
        self.assertTrue(self.items[3].checked)
        self.assertEqual(self.toggled, [self.items[3]])

    def test_the_rest_of_the_row_does_nothing(self):
        self.click(self.lista, "b.txt", "background")
        self.assertFalse(self.items[3].checked)
        self.assertEqual(self.toggled, [])
        self.assertEqual(self.actions, [])

    def test_the_button_calls_its_action(self):
        self.click(self.lista, "carpeta/archivo00001.js", "action")
        self.assertEqual(self.actions, [self.items[1]])
        self.assertTrue(self.items[1].checked)
        self.assertEqual(self.toggled, [])

    def test_a_header_or_a_gap_does_nothing(self):
        self.lista.canvas.event("<Button-1>", x=10, y=5)
        self.lista.canvas.event("<Button-1>", x=2, y=50)
        self.lista.canvas.event("<Button-1>", x=10, y=5000)
        self.assertEqual(self.toggled, [])
        self.assertEqual(self.actions, [])

    def test_a_list_without_callbacks_can_be_clicked(self):
        lista = FileList(self.root, Fonts())
        lista.show([file_row(1)])
        lista.canvas.event("<Configure>", width=WIDTH)
        self.click(lista, "carpeta/archivo00001.js", "box")
        self.click(lista, "carpeta/archivo00001.js", "action")
        self.assertFalse(lista.rows()[0].checked)


class Marks(FileListCase):

    def test_get_and_set_like_a_tk_variable_without_calling_back(self):
        items = [file_row(1), Row(key="b", text="b", check_label="borrar")]
        lista = self.make(items)
        marca = lista.mark("b")
        self.assertFalse(marca.get())
        marca.set(True)
        self.assertTrue(marca.get())
        self.assertTrue(items[1].checked)
        self.assertEqual(self.box_fill(lista, "b"), lista._box_on)
        self.assertEqual(self.toggled, [])
        marca.set(0)
        self.assertIs(items[1].checked, False)

    def test_rows_that_are_not_drawn_can_be_marked_too(self):
        lista = self.make(self.rows(2000))
        ultima = lista.mark("carpeta/archivo01999.js")
        ultima.set(False)
        self.assertFalse(lista.rows()[-1].checked)
        self.assertNotIn(1999, lista.drawn())
        lista.canvas.yview_moveto(1.0)
        self.assertEqual(self.box_fill(lista, "carpeta/archivo01999.js"),
                         "")

    def test_a_mark_of_a_previous_list_does_not_touch_the_new_one(self):
        lista = self.make(self.rows(3))
        vieja = lista.mark("carpeta/archivo00001.js")
        nuevas = self.rows(3)
        lista.show(nuevas)
        vieja.set(False)
        self.assertTrue(all(fila.checked for fila in nuevas))

    def test_an_unknown_row_has_no_mark(self):
        lista = self.make(self.rows(3))
        with self.assertRaises(KeyError):
            lista.mark("no-existe.js")


class Hover(FileListCase):

    def test_over_the_button_and_the_box(self):
        lista = self.make([file_row(1)])
        clave = "carpeta/archivo00001.js"
        x, y = self.point(lista, clave, "action")
        lista.canvas.event("<Motion>", x=x, y=y)
        self.assertEqual(lista.canvas.cget("cursor"), fl_mod.HAND_CURSOR)
        self.assertEqual(lista.canvas.itemcget("i0:action", "fill"), PANEL2)
        x, y = self.point(lista, clave, "box")
        lista.canvas.event("<Motion>", x=x, y=y)
        self.assertEqual(lista.canvas.itemcget("i0:action", "fill"), PANEL)
        self.assertEqual(self.box_fill(lista, clave), lista._box_hover)
        x, y = self.point(lista, clave, "background")
        lista.canvas.event("<Motion>", x=x, y=y)
        self.assertEqual(lista.canvas.cget("cursor"), "")
        lista.canvas.event("<Motion>", x=x, y=y)
        lista.canvas.event("<Leave>")
        self.assertEqual(lista.canvas.cget("cursor"), "")


class TheWheel(FileListCase):

    def outer(self, alto_contenido: int, alto_visible: int) -> tkstub.Canvas:
        """Lo que desplaza la ventana, como el cuerpo de un diálogo."""
        exterior = tkstub.Canvas(None, height=alto_visible)
        exterior.configure(scrollregion=(0, 0, 800, alto_contenido))
        return exterior

    def wheel(self, lista: FileList, delta: int):
        return lista.canvas.event("<MouseWheel>", delta=delta, x=10, y=10)

    def test_the_rows_move_and_the_window_does_not(self):
        lista = self.make(self.rows(200))
        self.assertEqual(self.wheel(lista, -120), "break")
        self.assertGreater(lista.canvas.canvasy(0), 0)
        self.assertEqual(self.wheel(lista, 120), "break")
        self.assertEqual(lista.canvas.canvasy(0), 0)

    def test_linux_buttons_move_it_too(self):
        lista = self.make(self.rows(200))
        self.assertEqual(lista.canvas.event("<Button-5>", num=5), "break")
        self.assertGreater(lista.canvas.canvasy(0), 0)
        self.assertEqual(lista.canvas.event("<Button-4>", num=4), "break")
        self.assertEqual(lista.canvas.canvasy(0), 0)

    def test_if_everything_fits_the_window_scrolls_as_always(self):
        lista = self.make(self.rows(3))
        self.assertIsNone(self.wheel(lista, -120))

    def test_a_still_wheel_does_nothing(self):
        lista = self.make(self.rows(200))
        self.assertEqual(self.wheel(lista, 0), "break")
        self.assertEqual(lista.canvas.canvasy(0), 0)

    def test_down_first_the_window_then_the_rows_and_up_the_other_way(self):
        exterior = self.outer(1400, 600)
        lista = self.make(self.rows(200), outer=exterior)
        # Abajo: primero la ventana, hasta el fondo; la lista no se mueve.
        for _ in range(40):
            self.wheel(lista, -120)
            if exterior.yview()[1] >= 1.0:
                break
            self.assertEqual(lista.canvas.canvasy(0), 0)
        self.assertEqual(exterior.yview()[1], 1.0)
        self.assertEqual(lista.canvas.canvasy(0), 0)
        # Con la ventana al fondo, ya bajan las filas.
        self.wheel(lista, -120)
        self.assertGreater(lista.canvas.canvasy(0), 0)
        fondo = exterior.yview()
        # Arriba: primero las filas hasta la primera; la ventana, quieta.
        while lista.canvas.canvasy(0) > 0:
            self.wheel(lista, 120)
            self.assertEqual(exterior.yview(), fondo)
        # Y luego la ventana, hasta arriba del todo.
        for _ in range(40):
            self.wheel(lista, 120)
        self.assertEqual(exterior.yview()[0], 0.0)

    def test_the_window_moves_the_same_as_the_rows_would(self):
        exterior = self.outer(1400, 600)
        lista = self.make(self.rows(200), outer=exterior)
        self.wheel(lista, -120)
        paso = lista._unit * 3
        self.assertAlmostEqual(exterior.canvasy(0), paso)

    def test_a_window_that_cannot_say_where_it_is_is_left_alone(self):
        class Rota:
            def yview(self, *a):
                raise RuntimeError("sin vista")

        lista = self.make(self.rows(200), outer=Rota())
        self.assertEqual(self.wheel(lista, -120), "break")
        self.assertGreater(lista.canvas.canvasy(0), 0)

    def test_a_window_without_a_size_is_moved_a_step(self):
        class SinRegion:
            def __init__(self) -> None:
                self.pasos: List[int] = []

            def yview(self, *a):
                return (0.0, 0.5)

            def cget(self, nombre: str) -> str:
                return ""

            def yview_scroll(self, numero: int, que: str) -> None:
                self.pasos.append(numero)

        exterior = SinRegion()
        lista = self.make(self.rows(200), outer=exterior)
        self.wheel(lista, -120)
        self.assertEqual(exterior.pasos, [1])

    def test_a_window_that_fails_to_move_is_not_an_error(self):
        class NoSeMueve:
            def yview(self, *a):
                return (0.0, 0.5)

            def cget(self, nombre: str) -> str:
                return "0 0 800 1400"

            def yview_moveto(self, fraccion: float) -> None:
                raise RuntimeError("no")

        lista = self.make(self.rows(200), outer=NoSeMueve())
        self.assertEqual(self.wheel(lista, -120), "break")


class Height(FileListCase):

    def test_never_taller_than_needed(self):
        lista = self.make(self.rows(3))
        m = metrics(1.0)
        self.assertEqual(lista.canvas.winfo_height(),
                         3 * (m.row_height + m.gap))
        self.assertFalse(lista._scrollbar_shown)

    def test_never_taller_than_the_maximum_and_then_a_scrollbar(self):
        lista = self.make(self.rows(300), max_height=300)
        self.assertEqual(lista.canvas.winfo_height(), 300)
        self.assertTrue(lista._scrollbar_shown)
        lista.show(self.rows(2))
        self.assertFalse(lista._scrollbar_shown)

    def test_the_maximum_can_change_but_not_below_the_minimum(self):
        lista = self.make(self.rows(300))
        lista.set_max_height(500)
        self.assertEqual(lista.canvas.winfo_height(), 500)
        lista.set_max_height(500)
        lista.set_max_height(10)
        self.assertEqual(lista.canvas.winfo_height(), fl_mod.MIN_HEIGHT)
        self.assertLessEqual(len(lista.drawn()), 15)

    def test_an_empty_list_takes_no_room(self):
        lista = self.make([])
        self.assertEqual(lista.canvas.winfo_height(), 1)


class Measures(FileListCase):

    def test_without_customtkinter_details_the_safe_defaults(self):
        self.assertEqual(widget_scaling(object()), 1.0)
        self.assertEqual(theme_color("CTkCheckBox", "fg_color", "#123456"),
                         "#123456")
        self.assertEqual(scaled_font(object(), 2.0),
                         ("TkDefaultFont", -22, "normal"))
        self.assertEqual(scaled_font(ctk.CTkFont(size=10), 1.5),
                         ("Stub", -15, "normal"))

    def test_scrollregion_as_tk_gives_it(self):
        self.assertEqual(region_height("0 0 860 900"), 900)
        self.assertEqual(region_height((0, 10, 800, 410)), 400)
        self.assertEqual(region_height(""), 0)
        self.assertEqual(region_height("0 0 abc"), 0)
        self.assertEqual(region_height(None), 0)
        self.assertEqual(region_height("1 2 3"), 0)

    def test_the_theme_colours_of_customtkinter_when_there_are(self):
        class Tema:
            theme = {"CTkCheckBox": {"fg_color": ["#claro", "#oscuro"],
                                     "border_color": "#unico"}}

        with mock.patch.object(ctk, "ThemeManager", Tema,
                                        create=True), \
                mock.patch.object(ctk, "get_appearance_mode",
                                           lambda: "Dark", create=True):
            self.assertEqual(theme_color("CTkCheckBox", "fg_color", "x"),
                             "#oscuro")
            self.assertEqual(theme_color("CTkCheckBox", "border_color", "x"),
                             "#unico")
        with mock.patch.object(ctk, "ThemeManager", Tema,
                                        create=True), \
                mock.patch.object(ctk, "get_appearance_mode",
                                           lambda: "Light", create=True):
            self.assertEqual(theme_color("CTkCheckBox", "fg_color", "x"),
                             "#claro")

    def test_a_new_scaling_measures_everything_again(self):
        lista = self.make(self.rows(300))
        alto = lista._max_height
        with mock.patch.object(fl_mod, "widget_scaling",
                                        lambda widget: 2.0):
            lista.canvas.event("<Configure>", width=WIDTH)
        self.assertEqual(lista._metrics.row_height, 64)
        self.assertEqual(lista._max_height, alto * 2)
        self.assertTrue(lista.drawn())

    def test_a_scaling_from_customtkinter(self):
        class Escalas:
            @staticmethod
            def get_widget_scaling(widget):
                return 1.25

        with mock.patch.object(ctk, "ScalingTracker", Escalas,
                                        create=True):
            self.assertEqual(widget_scaling(object()), 1.25)
        Escalas.get_widget_scaling = staticmethod(lambda widget: 0)
        with mock.patch.object(ctk, "ScalingTracker", Escalas,
                                        create=True):
            self.assertEqual(widget_scaling(object()), 1.0)

    def test_the_same_height_again_redraws_only_what_moved(self):
        lista = self.make(self.rows(300))
        antes = lista.drawn()
        lista.canvas.event("<Configure>", width=WIDTH)
        self.assertEqual(lista.drawn(), antes)


class Placing(FileListCase):

    def test_it_is_placed_through_its_frame(self):
        lista = FileList(self.root, Fonts())
        lista.pack(fill="x")
        lista.grid(row=0)
        self.assertEqual(lista.winfo_y(), 800)
        self.assertIn(lista.frame, self.root.winfo_children())
        lista.destroy()
        self.assertNotIn(lista.frame, self.root.winfo_children())


if __name__ == "__main__":
    unittest.main()
