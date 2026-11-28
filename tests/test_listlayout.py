# -*- coding: utf-8 -*-
"""La geometría de la lista larga (`ui.listlayout`), sin pantalla.

La lista solo dibuja lo que se ve, así que todo depende de esta cuenta:
si `visible` se dejara una fila, aparecería un hueco al desplazar; si
`hit_test` se equivocara de parte, una casilla se marcaría al pulsar otra
cosa. Por eso `visible` se compara con la cuenta hecha a lo bruto (fila a
fila) en miles de casos al azar, y cada parte de una fila se comprueba
con sus coordenadas.
"""

import random
import unittest
from dataclasses import asdict
from typing import List

from gitpush_studio.ui import listlayout as ll
from gitpush_studio.ui.listlayout import (Badge, Header, Layout, Rect, Row,
                                          elide, hit_test, item_height,
                                          metrics, rounded_points,
                                          row_parts, wheel_steps)

BADGE = Badge("cambia", "#132339", "#388bfd")


def full_row(key: str = "a.txt", note: str = "") -> Row:
    """Una fila con todo: etiqueta, casilla, botón (y nota si se da)."""
    return Row(key=key, text=key, badge=BADGE, check_label="aplicar",
               checked=True, action_label="Ver cambios", note=note)


def measure(text: str) -> int:
    """Cada carácter, 7 píxeles."""
    return 7 * len(text)


class Measures(unittest.TestCase):

    def test_at_100_percent_the_measures_of_the_old_rows(self):
        m = metrics(1.0)
        for nombre, valor in ll.BASE_METRICS.items():
            self.assertEqual(getattr(m, nombre), valor, nombre)

    def test_everything_grows_with_the_scaling(self):
        m = metrics(1.5)
        self.assertEqual(m.row_height, 48)
        self.assertEqual(m.badge_width, 156)
        self.assertEqual(m.gap, 9)

    def test_an_unknown_scaling_counts_as_100_percent(self):
        self.assertEqual(metrics(0), metrics(1.0))
        self.assertEqual(metrics(-2), metrics(1.0))

    def test_tiny_scalings_never_give_zero(self):
        for nombre, valor in asdict(metrics(0.01)).items():
            self.assertGreaterEqual(valor, 1, nombre)

    def test_the_height_of_each_kind_of_item(self):
        m = metrics(1.0)
        self.assertEqual(item_height(Header("Cambian (2)"), m), 34)
        self.assertEqual(item_height(full_row(), m), 32 + 6)
        self.assertEqual(item_height(full_row(note="aviso"), m), 32 + 6 + 18)


class WhereEachItemStarts(unittest.TestCase):

    def setUp(self) -> None:
        self.m = metrics(1.0)
        self.items = [Header("Cambian"), full_row("a"), full_row("b", "x"),
                      Header("Nuevos"), full_row("c")]
        self.layout = Layout(self.items, self.m)

    def test_the_tops_add_up_the_heights(self):
        self.assertEqual(self.layout.tops, [0, 34, 72, 128, 162, 200])
        self.assertEqual(self.layout.total_height, 200)
        self.assertEqual(len(self.layout), 5)

    def test_which_item_is_at_each_height(self):
        for y, esperado in ((0, 0), (33.9, 0), (34, 1), (71, 1), (72, 2),
                            (199.5, 4)):
            with self.subTest(y=y):
                self.assertEqual(self.layout.index_at(y), esperado)
        for fuera in (-1, -0.1, 200, 5000):
            self.assertIsNone(self.layout.index_at(fuera))

    def test_an_empty_list(self):
        vacia = Layout([], self.m)
        self.assertEqual(vacia.total_height, 0)
        self.assertIsNone(vacia.index_at(0))
        self.assertEqual(list(vacia.visible(0, 500)), [])

    def test_what_touches_a_band(self):
        self.assertEqual(list(self.layout.visible(0, 34)), [0])
        self.assertEqual(list(self.layout.visible(0, 35)), [0, 1])
        self.assertEqual(list(self.layout.visible(70, 10)), [1, 2])
        self.assertEqual(list(self.layout.visible(190, 400)), [4])
        self.assertEqual(list(self.layout.visible(0, 0)), [])
        self.assertEqual(list(self.layout.visible(0, -5)), [])

    def test_overscan_adds_items_but_never_past_the_ends(self):
        self.assertEqual(list(self.layout.visible(72, 10, overscan=1)),
                         [1, 2, 3])
        self.assertEqual(list(self.layout.visible(0, 10, overscan=3)),
                         [0, 1, 2, 3])
        self.assertEqual(list(self.layout.visible(190, 10, overscan=3)),
                         [1, 2, 3, 4])

    def test_a_band_below_the_list_draws_the_last_ones_with_overscan(self):
        self.assertEqual(list(self.layout.visible(900, 100)), [])
        self.assertEqual(list(self.layout.visible(900, 100, overscan=2)),
                         [3, 4])

    def test_visible_agrees_with_counting_row_by_row(self):
        """Miles de listas y franjas al azar: lo que da la búsqueda
        binaria, contra mirar elemento a elemento si toca la franja."""
        azar = random.Random(20261127)
        for _ in range(3000):
            items: List[ll.Item] = []
            for _n in range(azar.randint(0, 40)):
                if azar.random() < 0.15:
                    items.append(Header("g"))
                else:
                    nota = "aviso" if azar.random() < 0.3 else ""
                    items.append(full_row("f", nota))
            layout = Layout(items, self.m)
            arriba = azar.uniform(-50, layout.total_height + 50)
            alto = azar.uniform(0, 600)
            bruto = [i for i in range(len(items))
                     if layout.tops[i] < arriba + alto
                     and layout.tops[i + 1] > arriba]
            if alto <= 0:
                bruto = []
            calculado = list(layout.visible(arriba, alto))
            self.assertEqual(calculado, bruto, (arriba, alto, len(items)))


class PartsOfARow(unittest.TestCase):

    def setUp(self) -> None:
        self.m = metrics(1.0)

    def test_everything_in_its_place(self):
        fila = full_row()
        partes = row_parts(fila, 100, 800, self.m, check_text_width=49)
        m = self.m
        self.assertEqual(partes.background, Rect(4, 103, 796, 135))
        self.assertEqual(partes.badge, Rect(12, 109, 116, 129))
        self.assertEqual(partes.action, Rect(684, 106, 788, 132))
        # La casilla y su texto, a la izquierda del botón.
        self.assertEqual(partes.check.x1, 684 - m.spacing)
        self.assertEqual(partes.box.x0, partes.check.x0)
        self.assertEqual(partes.box.x1 - partes.box.x0, m.box)
        self.assertEqual(partes.check_text_x, partes.box.x1 + m.box_gap)
        self.assertEqual(partes.check.x1 - partes.check_text_x, 49)
        # El texto, entre la etiqueta y la casilla.
        self.assertEqual(partes.text_x, 116 + m.spacing)
        self.assertEqual(partes.text_right, partes.check.x0 - m.spacing)
        self.assertEqual(partes.line_y, 119)

    def test_without_controls_the_text_reaches_the_right_edge(self):
        fila = Row(key="x", text="x")
        partes = row_parts(fila, 0, 800, self.m)
        self.assertIsNone(partes.badge)
        self.assertIsNone(partes.check)
        self.assertIsNone(partes.box)
        self.assertIsNone(partes.action)
        self.assertEqual(partes.text_x, 4 + 8)
        self.assertEqual(partes.text_right, 796 - 8)

    def test_a_note_makes_the_row_taller_and_goes_underneath(self):
        sin = row_parts(full_row(), 0, 800, self.m, 49)
        con = row_parts(full_row(note="aviso"), 0, 800, self.m, 49)
        self.assertEqual(con.background.y1 - sin.background.y1,
                         self.m.note_height)
        self.assertGreater(con.note_y, con.line_y)
        self.assertLess(con.note_y, con.background.y1)
        self.assertEqual(con.note_x, 4 + 8 + 2)
        self.assertEqual(con.note_right, 796 - 8)

    def test_a_list_too_narrow_never_gives_a_negative_width(self):
        partes = row_parts(full_row(), 0, 50, self.m, 49)
        self.assertGreaterEqual(partes.text_right, partes.text_x)
        self.assertGreater(partes.background.x1, partes.background.x0)

    def test_rects(self):
        caja = Rect(10, 20, 30, 60)
        self.assertTrue(caja.contains(10, 20))
        self.assertFalse(caja.contains(30, 20))
        self.assertFalse(caja.contains(10, 60))
        self.assertEqual(caja.center_x, 20)
        self.assertEqual(caja.center_y, 40)


class WhatIsUnderThePointer(unittest.TestCase):

    def setUp(self) -> None:
        self.m = metrics(1.0)
        self.items = [Header("Cambian"), full_row("a"),
                      Row(key="b", text="b", badge=BADGE,
                          check_label="borrar")]
        self.layout = Layout(self.items, self.m)

    def hit(self, x: float, y: float):
        return hit_test(self.layout, 800, x, y, lambda fila: 49)

    def parts(self, index: int):
        return row_parts(self.items[index], self.layout.top(index), 800,
                         self.m, 49)

    def test_each_part(self):
        partes = self.parts(1)
        self.assertEqual(self.hit(5, 5), ll.Hit(0, ll.PART_HEADER))
        self.assertEqual(self.hit(partes.box.center_x, partes.line_y),
                         ll.Hit(1, ll.PART_CHECK))
        self.assertEqual(self.hit(partes.check.x1 - 1, partes.line_y),
                         ll.Hit(1, ll.PART_CHECK))
        self.assertEqual(self.hit(partes.action.center_x, partes.line_y),
                         ll.Hit(1, ll.PART_ACTION))
        self.assertEqual(self.hit(partes.text_x + 5, partes.line_y),
                         ll.Hit(1, ll.PART_ROW))

    def test_the_gaps_and_the_margins_are_nothing(self):
        partes = self.parts(1)
        self.assertIsNone(self.hit(partes.background.x0 - 1,
                                   partes.line_y))
        self.assertIsNone(self.hit(500, self.layout.top(2)))
        self.assertIsNone(self.hit(500, -1))
        self.assertIsNone(self.hit(500, self.layout.total_height + 1))

    def test_a_row_without_a_button_has_no_button_to_hit(self):
        partes = self.parts(2)
        self.assertIsNone(partes.action)
        self.assertEqual(self.hit(790 - 30, partes.line_y),
                         ll.Hit(2, ll.PART_CHECK))


class ShapesAndTexts(unittest.TestCase):

    def test_a_rounded_rectangle_stays_inside_its_box(self):
        caja = Rect(10, 20, 110, 52)
        puntos = rounded_points(caja, 8)
        self.assertEqual(len(puntos), 40)
        xs, ys = puntos[0::2], puntos[1::2]
        self.assertEqual((min(xs), max(xs)), (10, 110))
        self.assertEqual((min(ys), max(ys)), (20, 52))
        # Cada lado recto empieza donde acaba la curva de la esquina.
        self.assertEqual(puntos[:4], [18, 20, 18, 20])

    def test_the_radius_never_exceeds_half_the_box(self):
        # Medio lado del lado más corto: aquí, la mitad de 4 de alto.
        puntos = rounded_points(Rect(0, 0, 10, 4), 50)
        self.assertEqual(puntos[:2], [2.0, 0])
        puntos = rounded_points(Rect(0, 0, 6, 40), 50)
        self.assertEqual(puntos[:2], [3.0, 0])
        self.assertEqual(rounded_points(Rect(0, 0, 10, 10), -3)[:2],
                         [0.0, 0])

    def test_what_fits_is_left_as_it_is(self):
        self.assertEqual(elide("index.html", 70, measure), "index.html")
        self.assertEqual(elide("", 10, measure), "")

    def test_a_path_keeps_its_end(self):
        texto = "js/modulos/muy/profundo/editor.js  (+5 −0)"
        recortado = elide(texto, 140, measure)
        self.assertTrue(recortado.startswith("…"))
        self.assertTrue(texto.endswith(recortado[1:]))
        self.assertLessEqual(measure(recortado), 140)
        # Con un carácter más ya no cabría: es lo más largo posible.
        self.assertGreater(measure("…" + texto[-len(recortado):]), 140)

    def test_a_note_keeps_its_beginning(self):
        texto = "tiene cambios tuyos sin publicar (quedan en la copia)"
        recortado = elide(texto, 100, measure, keep_end=False)
        self.assertTrue(recortado.endswith("…"))
        self.assertTrue(texto.startswith(recortado[:-1]))
        self.assertLessEqual(measure(recortado), 100)

    def test_no_room_at_all(self):
        self.assertEqual(elide("abc", 0, measure), "")
        self.assertEqual(elide("abc", -5, measure), "")
        self.assertEqual(elide("abcdef", 3, measure), "")
        self.assertEqual(elide("abcdef", 7, measure), "…")

    def test_few_measures_even_for_a_long_text(self):
        llamadas: List[str] = []

        def contar(texto: str) -> int:
            llamadas.append(texto)
            return 7 * len(texto)
        elide("x" * 5000, 700, contar)
        self.assertLessEqual(len(llamadas), 16)


class TheWheel(unittest.TestCase):

    def test_linux_buttons(self):
        self.assertEqual(wheel_steps(num=4), -ll.WHEEL_UNITS)
        self.assertEqual(wheel_steps(num=5), ll.WHEEL_UNITS)

    def test_windows_notches(self):
        self.assertEqual(wheel_steps(-120, platform="win32"), 3)
        self.assertEqual(wheel_steps(240, platform="win32"), -6)

    def test_a_touchpad_moves_at_least_one_step(self):
        self.assertEqual(wheel_steps(-10, platform="win32"), 1)
        self.assertEqual(wheel_steps(10, platform="win32"), -1)

    def test_macos_counts_lines(self):
        self.assertEqual(wheel_steps(2, platform="darwin"), -2)
        self.assertEqual(wheel_steps(-5, platform="darwin"), 5)
        self.assertEqual(wheel_steps(-120, platform="darwin"), 3)

    def test_nothing_moves_nothing(self):
        self.assertEqual(wheel_steps(0, 0), 0)


if __name__ == "__main__":
    unittest.main()
