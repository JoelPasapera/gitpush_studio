# -*- coding: utf-8 -*-
"""Aplicar un TXT: los bordes que ninguna prueba ejecutaba.

`test_apply_txt` defiende las reglas con los casos de cada día. Aquí
están los caminos raros del mismo código, que es el que ESCRIBE en tu
carpeta a partir de un texto que no has escrito tú:

  · lo que no se puede mirar o leer no se toca (y se dice por qué);
  · la segunda barrera: si un enlace no se reconociera como enlace, la
    ruta real sigue teniendo que caer dentro de la carpeta;
  · entre revisar y escribir puede cambiar algo en el último instante:
    un archivo que aparece, una carpeta que pasa a ser un enlace, un
    archivo editado… Ese archivo falla, con su motivo, y no se pisa;
  · la copia previa tiene que salir idéntica o no se escribe nada;
  · los avisos (resumen de la IA, medio archivo cambiado, texto suelto).
"""

import os
import shutil
import unittest
from pathlib import Path
from typing import List
from unittest import mock

from tests.test_apply_txt import (ApplyTestCase, fenced, fingerprint, module)

from gitpush_studio.core import apply_txt
from gitpush_studio.core.apply_txt import (STATUS_MODIFIED, STATUS_NEW,
                                           STATUS_REJECTED, ApplyResult,
                                           describe, plan_apply,
                                           split_safe_path)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.pack import consolidate_many, consolidate_project
from gitpush_studio.core.txtformat import DASH_LINE, EQUALS_LINE, parse_txt

LINKS = os.name == "posix" and hasattr(os, "symlink")


def failing_lstat(name: str, error: OSError) -> "mock._patch":
    """`os.lstat` de algo llamado `name` lanza `error`."""
    real = os.lstat

    def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
        if os.path.basename(os.fspath(ruta)) == name:
            raise error
        return real(ruta, *a, **kw)
    return mock.patch.object(os, "lstat", lstat)


# ------------------------------------------------------------------ #
#  Rutas                                                              #
# ------------------------------------------------------------------ #
class PathEdges(ApplyTestCase):

    def test_a_path_made_of_nothing_is_empty(self):
        for ruta in ("", "   ", ".", "./.", "././"):
            with self.subTest(ruta=ruta):
                self.assertEqual(split_safe_path(ruta),
                                 ([], "la ruta está vacía"))

    def test_a_folder_that_cannot_be_listed_never_gets_a_file_replaced(self):
        existente = self.put("sub/a.txt", b"lo que ya estaba\n")
        real = os.listdir

        def listdir(ruta: str) -> List[str]:
            if os.path.basename(os.fspath(ruta)) == "sub":
                raise PermissionError(13, "Permiso denegado")
            return real(ruta)
        with mock.patch.object(os, "listdir", listdir):
            plan = self.plan(fenced("sub/a.txt", "pisado"))
        # Sin poder mirar dentro, parece nuevo… pero crear «solo si no
        # existe» no pisa lo que sí había.
        self.assertEqual(self.change(plan, "sub/a.txt").status, STATUS_NEW)
        with mock.patch.object(apply_txt, "_verify_unchanged",
                               lambda plan, chosen: None):
            resultado = self.apply(plan)
        self.assertEqual(resultado.created, [])
        self.assertEqual(resultado.failed, [(
            "sub/a.txt", "apareció un archivo con ese nombre mientras tanto")])
        self.assertFalse(resultado.ok)
        self.assertEqual(existente.read_bytes(), b"lo que ya estaba\n")

    def test_a_file_that_vanishes_while_looking_is_planned_as_new(self):
        self.put("a.txt", b"estaba\n")
        with failing_lstat("a.txt", FileNotFoundError(2, "ya no está")):
            plan = self.plan(fenced("a.txt", "nuevo"))
        item = self.change(plan, "a.txt")
        self.assertEqual(item.status, STATUS_NEW)
        # …y como en realidad sigue ahí, al aplicar no se pisa.
        with self.assertRaises(StepError):
            self.apply(plan)
        self.assertEqual((self.project / "a.txt").read_bytes(), b"estaba\n")

    def test_a_file_that_cannot_be_looked_at_is_rejected(self):
        self.put("a.txt", b"estaba\n")
        with failing_lstat("a.txt", PermissionError(13, "Permiso denegado")):
            plan = self.plan(fenced("a.txt", "nuevo"))
        item = self.change(plan, "a.txt")
        self.assertEqual(item.status, STATUS_REJECTED)
        self.assertEqual(item.reason, "no pude mirarlo (Permiso denegado)")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "tuberías con nombre")
    def test_something_that_is_not_a_file_is_rejected_without_opening_it(self):
        os.mkfifo(self.project / "tuberia")
        plan = self.plan(fenced("tuberia", "contenido"))
        item = self.change(plan, "tuberia")
        self.assertEqual(item.status, STATUS_REJECTED)
        self.assertEqual(item.reason, "no es un archivo normal")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_link_is_refused_even_if_it_is_not_recognised_as_one(self):
        fuera = self.tmp / "fuera"
        fuera.mkdir()
        (fuera / "a.txt").write_bytes(b"de fuera\n")
        os.symlink(str(fuera), str(self.project / "sub"))
        antes = fingerprint(self.tmp)
        with mock.patch.object(apply_txt, "_is_link", lambda info: False):
            plan = self.plan(fenced("sub/a.txt", "pisado")
                             + fenced("sub/nuevo.txt", "colado"))
            for ruta in ("sub/a.txt", "sub/nuevo.txt"):
                item = self.change(plan, ruta)
                self.assertEqual(item.status, STATUS_REJECTED, ruta)
                self.assertEqual(item.reason,
                                 "«sub» es un archivo, no una carpeta")
            self.apply(plan, ["sub/a.txt", "sub/nuevo.txt"])
        self.assertEqual(fingerprint(self.tmp), antes)

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_folder_that_leads_elsewhere_fails_the_real_place_check(self):
        # Algo que el sistema enseña como una carpeta corriente pero lleva
        # a otro sitio (una unión de Windows de un tipo desconocido, un
        # punto de montaje…). Se simula haciendo que, para este módulo,
        # mirar el enlace devuelva los datos de la carpeta a la que
        # apunta. Las barreras anteriores no ven nada raro: tiene que
        # bastar la última, que resuelve la ruta real.
        fuera = self.tmp / "fuera"
        fuera.mkdir()
        (fuera / "a.txt").write_bytes(b"de fuera\n")
        enlace = self.project / "sub"
        os.symlink(str(fuera), str(enlace))
        antes = fingerprint(self.tmp)

        class OsQueNoVeElEnlace:
            """`os` tal cual, salvo que el enlace parece una carpeta."""

            def __getattr__(self, nombre: str) -> object:
                return getattr(os, nombre)

            def lstat(self, ruta: str, *a: object,
                      **kw: object) -> os.stat_result:
                if os.fspath(ruta) == str(enlace):
                    return os.stat(ruta)
                return os.lstat(ruta, *a, **kw)
        with mock.patch.object(apply_txt, "os", OsQueNoVeElEnlace()):
            plan = self.plan(fenced("sub/a.txt", "pisado")
                             + fenced("sub/nuevo.txt", "colado"))
            for ruta in ("sub/a.txt", "sub/nuevo.txt"):
                item = self.change(plan, ruta)
                self.assertEqual(item.status, STATUS_REJECTED, ruta)
                self.assertEqual(item.reason,
                                 "se saldría de la carpeta del proyecto")
            self.apply(plan, ["sub/a.txt", "sub/nuevo.txt"])
        self.assertEqual(fingerprint(self.tmp), antes)


# ------------------------------------------------------------------ #
#  Leer el original                                                   #
# ------------------------------------------------------------------ #
class ReadingTheOriginal(ApplyTestCase):

    def assert_rejected(self, text: str, path: str, reason: str) -> None:
        antes = fingerprint(self.project)
        plan = self.plan(text)
        item = self.change(plan, path)
        self.assertEqual(item.status, STATUS_REJECTED)
        self.assertIn(reason, item.reason)
        self.apply(plan, [path])
        self.assertEqual(fingerprint(self.project), antes)

    def test_a_file_that_cannot_be_opened_is_rejected(self):
        self.put("a.txt", b"original\n")
        real = open

        def abrir(ruta, *a: object, **kw: object):
            if os.path.basename(os.fspath(ruta)) == "a.txt":
                raise PermissionError(13, "Permiso denegado")
            return real(ruta, *a, **kw)
        with mock.patch("builtins.open", abrir):
            plan = self.plan(fenced("a.txt", "cambiado"))
        item = self.change(plan, "a.txt")
        self.assertEqual(item.status, STATUS_REJECTED)
        self.assertEqual(item.reason, "no pude leerlo (Permiso denegado)")

    def test_a_file_that_goes_away_between_two_looks_is_rejected(self):
        self.put("a.txt", b"original\n")
        real = os.lstat
        miradas = {"n": 0}

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            if os.path.basename(os.fspath(ruta)) == "a.txt":
                miradas["n"] += 1
                if miradas["n"] > 1:
                    raise OSError("se lo llevaron")
            return real(ruta, *a, **kw)
        with mock.patch.object(os, "lstat", lstat):
            plan = self.plan(fenced("a.txt", "cambiado"))
        item = self.change(plan, "a.txt")
        self.assertEqual(item.status, STATUS_REJECTED)
        self.assertEqual(item.reason, "no pude leerlo (se lo llevaron)")

    def test_a_file_too_big_to_compare_is_rejected(self):
        self.put("grande.txt", b"x" * 200 + b"\n")
        with mock.patch.object(apply_txt, "MAX_APPLY_BYTES", 100):
            self.assert_rejected(fenced("grande.txt", "pequeño"),
                                 "grande.txt", "es demasiado grande")
        # Justo en el límite, sí.
        with mock.patch.object(apply_txt, "MAX_APPLY_BYTES", 201):
            plan = self.plan(fenced("grande.txt", "pequeño"))
        self.assertEqual(self.change(plan, "grande.txt").status,
                         STATUS_MODIFIED)

    def test_broken_utf16_is_rejected_instead_of_made_worse(self):
        # Un byte suelto al final, y un carácter a medias más allá de lo
        # que se mira para reconocer la codificación.
        bueno = "línea\n".encode("utf-16-le")
        casos = {"impar.txt": b"\xff\xfe" + bueno + b"\x41",
                 "lejos.txt": b"\xff\xfe" + bueno * 1000 + b"\x00\xd8"}
        for nombre, datos in casos.items():
            with self.subTest(nombre=nombre):
                self.put(nombre, datos)
                self.assert_rejected(fenced(nombre, "línea nueva"), nombre,
                                     "UTF-16 con datos dañados")

    def test_what_only_starts_like_utf16_is_binary_and_is_not_rewritten(
            self):
        """Hay archivos binarios que empiezan por los dos bytes con los
        que se anuncia UTF-16. Si lo que sigue no parece texto (aunque se
        pudiera «leer» como UTF-16 sin errores), no se reescribe línea a
        línea: sería estropearlo."""
        de_control = "".join(chr(codigo) for codigo in range(1, 9))
        no_es_texto = (de_control * 64).encode("utf-16-le")
        no_es_texto.decode("utf-16-le", "strict")     # se «lee» sin errores
        self.put("datos.bin", b"\xff\xfe" + no_es_texto)
        self.assert_rejected(fenced("datos.bin", "texto nuevo"), "datos.bin",
                             "es un archivo binario")

    def test_utf16_without_a_final_newline_keeps_ending_that_way(self):
        original = b"\xff\xfe" + "uno\r\ndos\r\ntres".encode("utf-16-le")
        ruta = self.put("u16.txt", original)
        plan = self.plan(fenced("u16.txt", "uno\nDOS\ntres"))
        self.assertEqual(self.change(plan, "u16.txt").status, STATUS_MODIFIED)
        self.apply(plan)
        self.assertEqual(ruta.read_bytes(),
                         b"\xff\xfe" + "uno\r\nDOS\r\ntres".encode("utf-16-le"))
        # Y cambiar justo la última línea tampoco le añade un salto.
        plan = self.plan(fenced("u16.txt", "uno\nDOS\nTRES"))
        self.apply(plan)
        self.assertEqual(ruta.read_bytes(),
                         b"\xff\xfe" + "uno\r\nDOS\r\nTRES".encode("utf-16-le"))


# ------------------------------------------------------------------ #
#  Avisos                                                             #
# ------------------------------------------------------------------ #
class Warnings(ApplyTestCase):

    def original(self, n: int = 20) -> List[str]:
        lineas = [f"linea {i}" for i in range(n)]
        self.put("a.txt", ("\n".join(lineas) + "\n").encode("utf-8"))
        return lineas

    def test_bare_dots_in_place_of_several_lines_are_suspicious(self):
        lineas = self.original()
        for puntos in ("...", "…", "# ...", "// …", "<!-- ... -->",
                       "/* ... */", "    ....."):
            with self.subTest(puntos=puntos):
                nuevo = lineas[:5] + [puntos] + lineas[15:]
                plan = self.plan(fenced("a.txt", "\n".join(nuevo)))
                item = self.change(plan, "a.txt")
                self.assertTrue(item.suspicious)
                self.assertIn("parece un resumen y sustituye 10 líneas",
                              item.warnings[0])
                self.assertNotIn("a.txt", plan.default_selection())

    def test_real_lines_in_place_of_several_lines_are_not(self):
        lineas = self.original()
        nuevo = lineas[:5] + ["una línea de verdad"] + lineas[9:]
        plan = self.plan(fenced("a.txt", "\n".join(nuevo)))
        item = self.change(plan, "a.txt")
        self.assertEqual(item.status, STATUS_MODIFIED)
        self.assertFalse(item.suspicious)
        self.assertEqual(item.warnings, [])
        self.assertIn("a.txt", plan.default_selection())

    def test_dots_replacing_only_a_couple_of_lines_are_not(self):
        lineas = self.original()
        nuevo = lineas[:5] + ["..."] + lineas[7:]
        plan = self.plan(fenced("a.txt", "\n".join(nuevo)))
        self.assertFalse(self.change(plan, "a.txt").suspicious)

    def test_changing_more_than_half_the_file_is_pointed_out(self):
        lineas = self.original()
        nuevo = [f"otra {i}" for i in range(11)] + lineas[11:]
        plan = self.plan(fenced("a.txt", "\n".join(nuevo)))
        item = self.change(plan, "a.txt")
        self.assertFalse(item.suspicious)
        self.assertEqual(item.warnings, ["cambia más de la mitad del archivo"])
        # La mitad justa no llega, y un archivo corto no avisa.
        nuevo = [f"otra {i}" for i in range(10)] + lineas[10:]
        plan = self.plan(fenced("a.txt", "\n".join(nuevo)))
        self.assertEqual(self.change(plan, "a.txt").warnings, [])
        self.put("corto.txt", b"a\nb\nc\n")
        plan = self.plan(fenced("corto.txt", "x\ny\nz"))
        self.assertEqual(self.change(plan, "corto.txt").warnings, [])

    def test_a_module_without_its_closing_rule_is_pointed_out(self):
        plan = self.plan(f"MODULO: nuevo.txt\n{DASH_LINE}\ncontenido\n")
        item = self.change(plan, "nuevo.txt")
        self.assertEqual(item.status, STATUS_NEW)
        self.assertEqual(len(item.warnings), 1)
        self.assertIn("no tiene separador final", item.warnings[0])
        # Con su separador, ningún aviso.
        plan = self.plan(module("nuevo.txt", "contenido"))
        self.assertEqual(self.change(plan, "nuevo.txt").warnings, [])

    def test_text_after_the_last_file_is_left_out_and_reported(self):
        texto = (f"MODULO: nuevo.txt\n{DASH_LINE}\ncontenido\n{EQUALS_LINE}\n"
                 "Espero que te sirva. ¡Suerte con el proyecto!\n")
        plan = self.plan(texto)
        item = self.change(plan, "nuevo.txt")
        self.assertEqual(item.new_lines, ["contenido"])
        self.assertEqual(len(plan.notes), 1)
        self.assertIn("Ignoré texto que no pertenece a ningún archivo (tras "
                      "«nuevo.txt»): «Espero que te sirva.", plan.notes[0])

    def test_a_text_without_files_says_what_it_expected(self):
        plan = self.plan("Hola, aquí no hay ningún archivo.\n")
        self.assertEqual(plan.changes, [])
        self.assertEqual(len(plan.notes), 1)
        self.assertIn("«MODULO: ruta»", plan.notes[0])
        self.assertEqual(self.apply(plan).written, [])

    def test_a_txt_from_another_project_is_pointed_out(self):
        otro = self.tmp / "otro-nombre"
        otro.mkdir()
        (otro / "a.txt").write_bytes(b"uno\n")
        salida = self.tmp / "salida.txt"
        consolidate_project(str(otro), str(salida), [])
        texto = salida.read_text(encoding="utf-8")
        plan = self.plan(texto)
        self.assertEqual(len(plan.notes), 1)
        self.assertIn("El TXT es del proyecto «otro-nombre» y la carpeta "
                      "elegida se llama «proyecto»", plan.notes[0])
        # El de su propia carpeta (aunque cambien las mayúsculas), no.
        mismo = self.tmp / "PROYECTO"
        mismo.mkdir()
        (mismo / "a.txt").write_bytes(b"uno\n")
        consolidate_project(str(mismo), str(salida), [])
        if not (self.tmp / "proyecto" / "a.txt").exists():
            plan = self.plan(salida.read_text(encoding="utf-8"))
            self.assertEqual(plan.notes, [])

    def test_a_header_without_files_only_says_there_are_no_files(
            self) -> None:
        """Con la cabecera de otro proyecto pero sin un solo archivo,
        avisar de que la carpeta no coincide ya no viene a cuento."""
        otro = self.tmp / "otro-nombre"
        otro.mkdir()
        (otro / "a.txt").write_bytes(b"uno\n")
        salida = self.tmp / "salida.txt"
        consolidate_project(str(otro), str(salida), [])
        entero = salida.read_text(encoding="utf-8")
        solo_cabecera = entero[:entero.index("MODULO:")]
        leido = parse_txt(solo_cabecera)
        self.assertEqual((leido.kind, leido.root, leido.modules),
                         ("proyecto", "otro-nombre", ()))
        plan = self.plan(solo_cabecera)
        self.assertEqual(plan.changes, [])
        self.assertEqual(len(plan.notes), 1)
        self.assertIn("«MODULO: ruta»", plan.notes[0])

    def test_the_txt_of_a_profile_says_where_each_file_goes(self) -> None:
        for nombre in ("uno", "dos"):
            self.put(f"{nombre}/app.py", f"print('{nombre}')\n".encode())
        salida = self.tmp / "perfil.txt"
        consolidate_many("ana", [self.project / "uno", self.project / "dos"],
                         salida, use_git=False)
        plan = self.plan(salida.read_text(encoding="utf-8"))
        self.assertEqual(plan.kind, "perfil")
        self.assertEqual(plan.notes, [
            "Es el TXT de un perfil: cada archivo va a la carpeta de su "
            "repositorio dentro de la elegida."])

    def test_a_folder_that_is_not_there_cannot_be_planned(self):
        with self.assertRaises(StepError) as error:
            plan_apply(str(self.tmp / "no-existe"), fenced("a.txt", "x"))
        self.assertIn("La carpeta del proyecto no existe",
                      str(error.exception))

    def test_each_change_has_its_line_for_the_console(self):
        self.original()
        self.put("igual.txt", b"igual\n")
        self.put("corto.txt", b"a\nb\n")
        plan = self.plan(
            fenced("nuevo.txt", "uno\ndos")
            + fenced("igual.txt", "igual")
            + fenced("corto.txt", "a\nB")
            + fenced("a.txt", "linea 0\n...\nlinea 19")
            + fenced("../fuera.txt", "x"))
        lineas = [describe(c) for c in plan.changes]
        self.assertEqual(lineas[0], "+ nuevo.txt  (+2 −0)")
        self.assertEqual(lineas[1], "= igual.txt: sin cambios")
        self.assertEqual(lineas[2], "~ corto.txt  (+1 −1)")
        self.assertEqual(lineas[3], "~ a.txt  (+1 −18)  ⚠ sospechoso")
        self.assertTrue(lineas[4].startswith("✖ "))
        self.assertIn("se saldría del proyecto", lineas[4])


# ------------------------------------------------------------------ #
#  Escribir                                                           #
# ------------------------------------------------------------------ #
class LastMomentChanges(ApplyTestCase):
    """Entre la última comprobación y la escritura quedan milésimas. Para
    probar ese hueco se anula la comprobación previa (`_verify_unchanged`)
    y se cambia algo: la escritura de CADA archivo tiene que defenderse
    sola."""

    def apply_without_recheck(self, plan: apply_txt.ApplyPlan) -> ApplyResult:
        with mock.patch.object(apply_txt, "_verify_unchanged",
                               lambda plan, chosen: None):
            return self.apply(plan)

    def test_a_file_edited_at_the_last_moment_is_not_overwritten(self):
        self.put("a.txt", b"uno\n")
        self.put("b.txt", b"dos\n")
        plan = self.plan(fenced("a.txt", "UNO") + fenced("b.txt", "DOS"))
        self.put("a.txt", b"uno, editado a mano en el ultimo momento\n")
        resultado = self.apply_without_recheck(plan)
        self.assertEqual(resultado.failed,
                         [("a.txt", "cambió mientras se aplicaba")])
        self.assertEqual(resultado.written, ["b.txt"])
        self.assertFalse(resultado.ok)
        self.assertEqual((self.project / "a.txt").read_bytes(),
                         b"uno, editado a mano en el ultimo momento\n")
        self.assertEqual((self.project / "b.txt").read_bytes(), b"DOS\n")

    def test_a_file_that_appears_at_the_last_moment_is_not_overwritten(self):
        plan = self.plan(fenced("nuevo.txt", "mío") + fenced("otro.txt", "o"))
        self.put("nuevo.txt", b"lo puso otro programa\n")
        resultado = self.apply_without_recheck(plan)
        self.assertEqual(resultado.failed, [(
            "nuevo.txt", "apareció un archivo con ese nombre mientras tanto")])
        self.assertEqual(resultado.created, ["otro.txt"])
        self.assertEqual((self.project / "nuevo.txt").read_bytes(),
                         b"lo puso otro programa\n")

    @unittest.skipUnless(LINKS, "enlaces de POSIX")
    def test_a_folder_that_becomes_a_link_at_the_last_moment_is_refused(self):
        self.put("sub/a.txt", b"a\n")
        plan = self.plan(fenced("sub/dentro/nuevo.txt", "N"))
        fuera = self.tmp / "fuera"
        fuera.mkdir()
        shutil.rmtree(str(self.project / "sub"))
        os.symlink(str(fuera), str(self.project / "sub"))
        resultado = self.apply_without_recheck(plan)
        self.assertEqual(resultado.failed, [(
            "sub/dentro/nuevo.txt", "«sub» ya no es una carpeta normal.")])
        self.assertEqual(os.listdir(fuera), [])

    def test_a_folder_that_becomes_a_file_at_the_last_moment_is_refused(self):
        self.put("sub/a.txt", b"a\n")
        plan = self.plan(fenced("sub/dentro/nuevo.txt", "N"))
        shutil.rmtree(str(self.project / "sub"))
        self.put("sub", b"ahora soy un archivo\n")
        resultado = self.apply_without_recheck(plan)
        self.assertEqual(resultado.failed, [(
            "sub/dentro/nuevo.txt", "«sub» ya no es una carpeta normal.")])
        self.assertEqual((self.project / "sub").read_bytes(),
                         b"ahora soy un archivo\n")

    def test_a_disk_that_fails_on_one_file_does_not_stop_the_others(self):
        self.put("a.txt", b"uno\n")
        self.put("b.txt", b"dos\n")
        plan = self.plan(fenced("a.txt", "UNO") + fenced("b.txt", "DOS"))
        real = apply_txt.write_bytes

        def write_bytes(ruta: Path, datos: bytes, **kw: object) -> None:
            if Path(ruta).name == "a.txt":
                raise OSError(28, "No queda espacio en el dispositivo")
            real(ruta, datos, **kw)
        with mock.patch.object(apply_txt, "write_bytes", write_bytes):
            resultado = self.apply(plan)
        self.assertEqual(resultado.failed,
                         [("a.txt", "No queda espacio en el dispositivo")])
        self.assertEqual(resultado.written, ["b.txt"])
        self.assertEqual((self.project / "a.txt").read_bytes(), b"uno\n")
        # La copia previa de los dos sigue ahí.
        self.assertEqual((Path(resultado.backup) / "a.txt").read_bytes(),
                         b"uno\n")

    def test_an_error_without_a_message_still_says_something(self):
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        with mock.patch.object(apply_txt, "write_bytes",
                               side_effect=OSError("fallo raro")):
            resultado = self.apply(plan)
        self.assertEqual(resultado.failed, [("a.txt", "fallo raro")])


class TheCopyBeforeWriting(ApplyTestCase):

    def test_a_copy_that_does_not_come_out_identical_stops_everything(self):
        self.put("a.txt", b"original exacto\n")
        plan = self.plan(fenced("a.txt", "cambiado"))

        def copia_mala(origen: str, destino: str) -> None:
            Path(destino).write_bytes(b"original exact")      # le falta algo
        antes = fingerprint(self.project)
        with mock.patch.object(shutil, "copy2", copia_mala):
            with self.assertRaises(StepError) as error:
                self.apply(plan)
        self.assertIn("La copia de seguridad de «a.txt» no salió idéntica",
                      str(error.exception))
        self.assertEqual(fingerprint(self.project), antes)

    def test_only_what_is_going_to_change_is_copied(self):
        self.put("a.txt", b"uno\n")
        self.put("sub/b.txt", b"dos\n")
        plan = self.plan(fenced("a.txt", "UNO") + fenced("sub/b.txt", "DOS")
                         + fenced("nuevo.txt", "N"))
        donde = Path(apply_txt._copy_backup(plan, plan.changes, self.backups))
        copiados = sorted(p.relative_to(donde).as_posix()
                          for p in donde.rglob("*") if p.is_file())
        self.assertEqual(copiados, ["LEEME.txt", "a.txt", "sub/b.txt"])
        self.assertIn(str(self.project),
                      (donde / "LEEME.txt").read_text(encoding="utf-8"))
        # Dos copias en el mismo segundo no comparten carpeta.
        otra = Path(apply_txt._copy_backup(plan, plan.changes, self.backups))
        self.assertNotEqual(otra, donde)
        self.assertEqual((donde / "a.txt").read_bytes(), b"uno\n")

    def test_a_plan_tampered_with_after_reviewing_is_refused(self):
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        item = self.change(plan, "a.txt")
        item.path = "../vecino.txt"
        antes = fingerprint(self.tmp)
        with self.assertRaises(StepError) as error:
            self.apply(plan, ["../vecino.txt"])
        self.assertIn("Cambió algo desde que revisaste", str(error.exception))
        self.assertEqual(fingerprint(self.tmp), antes)

    def test_a_file_that_can_no_longer_be_looked_at_counts_as_changed(self):
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        antes = fingerprint(self.project)
        real = os.lstat
        estado = {"activo": False}

        def lstat(ruta: str, *a: object, **kw: object) -> os.stat_result:
            if estado["activo"] and os.path.basename(
                    os.fspath(ruta)) == "a.txt":
                raise PermissionError(13, "Permiso denegado")
            return real(ruta, *a, **kw)
        self.assertEqual(apply_txt._current_signature(
            self.project / "no-existe"), None)
        with mock.patch.object(os, "lstat", lstat):
            estado["activo"] = True
            self.assertEqual(apply_txt._current_signature(
                self.project / "a.txt"), ("ilegible",))
            estado["activo"] = False
        self.assertEqual(fingerprint(self.project), antes)

    def test_the_result_is_ok_only_without_failures(self):
        self.assertTrue(ApplyResult().ok)
        self.assertTrue(ApplyResult(written=["a.txt"]).ok)
        self.assertFalse(ApplyResult(failed=[("a.txt", "motivo")]).ok)


# ------------------------------------------------------------------ #
#  Lo que salió de romper el código línea a línea                     #
# ------------------------------------------------------------------ #
class LineEndingsOfWhatIsWritten(ApplyTestCase):
    """Las líneas iguales salen byte a byte del original; las nuevas,
    con el final de línea que más use el archivo."""

    def result(self, original: bytes, nuevo: str) -> bytes:
        self.put("a.txt", original)
        plan = self.plan(fenced("a.txt", nuevo))
        self.assertEqual(self.change(plan, "a.txt").status, STATUS_MODIFIED)
        self.apply(plan, ["a.txt"])
        return (self.project / "a.txt").read_bytes()

    def test_a_mixed_file_gets_the_ending_it_uses_most(self):
        mas_unix = b"uno\r\ndos\r\ntres\ncuatro\ncinco\n"
        self.assertEqual(
            self.result(mas_unix, "uno\ndos\ntres\ncuatro\ncinco\nseis"),
            mas_unix + b"seis\n")
        mas_windows = b"uno\r\ndos\r\ntres\r\ncuatro\ncinco\n"
        self.assertEqual(
            self.result(mas_windows,
                        "uno\ndos\ntres\ncuatro\ncinco\nseis"),
            mas_windows + b"seis\r\n")

    def test_a_line_added_at_the_very_top_gets_no_blank_line_before(self):
        self.assertEqual(self.result(b"uno\ndos\n", "cero\nuno\ndos"),
                         b"cero\nuno\ndos\n")

    def test_lines_added_after_an_unfinished_last_line(self):
        # El original no acababa en salto de línea: se le pone UNO para
        # separar lo nuevo, y el archivo sigue acabando sin él.
        self.assertEqual(self.result(b"uno\ndos", "uno\ndos\ntres\ncuatro"),
                         b"uno\ndos\ntres\ncuatro")

    def test_removing_an_unfinished_last_line_keeps_the_previous_ending(self):
        # Se quita la última línea (la que no tenía final): la anterior
        # conserva el suyo, byte a byte.
        self.assertEqual(self.result(b"uno\ndos\ntres", "uno\ndos"),
                         b"uno\ndos\n")


class WhatLooksLikeASummary(ApplyTestCase):

    def suspicious(self, original: str, nuevo: str) -> bool:
        self.put("a.py", original.encode("utf-8"))
        plan = self.plan(fenced("a.py", nuevo))
        return self.change(plan, "a.py").suspicious

    def test_a_plain_comment_replacing_lines_is_not_a_summary(self):
        cuerpo = "".join(f"    paso_{i}()\n" for i in range(8))
        self.assertFalse(self.suspicious(
            "def main():\n" + cuerpo + "    return 0\n",
            "def main():\n    # ahora lo hace otra función\n    return 0"))

    def test_code_that_mentions_those_words_is_not_a_summary(self):
        cuerpo = "".join(f"    paso_{i}()\n" for i in range(8))
        self.assertFalse(self.suspicious(
            "def main():\n" + cuerpo + "    return 0\n",
            "def main():\n    estado = 'sin cambios'\n    return 0"))

    def test_a_summary_line_that_was_already_there_is_not_one(self):
        # El original ya tenía esa línea (dentro de un bloque largo que no
        # cambia): no la ha escrito la IA para ahorrarse copiar.
        original = ("# ...\n" + "".join(f"linea {i}\n" for i in range(8))
                    + "final\n")
        self.assertFalse(self.suspicious(
            original, original.replace("final\n", "FINAL")))

    def test_the_same_comment_swallowing_a_block_is_a_summary(self):
        cuerpo = "".join(f"    paso_{i}()\n" for i in range(8))
        self.assertTrue(self.suspicious(
            "def main():\n" + cuerpo + "    return 0\n",
            "def main():\n    # el resto igual\n    return 0"))


class ThePlanOfANewFile(ApplyTestCase):

    def test_a_new_file_is_shown_as_all_added(self):
        plan = self.plan(fenced("nuevo.txt", "uno\ndos"))
        item = self.change(plan, "nuevo.txt")
        self.assertEqual((item.status, item.added, item.data),
                         (STATUS_NEW, 2, b"uno\ndos\n"))
        self.assertEqual([(c.tag, c.a_start, c.a_end, c.b_start, c.b_end)
                          for c in item.codes],
                         [(apply_txt.diff.INSERT, 0, 0, 0, 2)])

    def test_an_empty_new_file_has_nothing_to_show(self):
        plan = self.plan("MODULO: vacio.txt\n```\n```\n\n")
        item = self.change(plan, "vacio.txt")
        self.assertEqual((item.status, item.added, item.data, item.codes),
                         (STATUS_NEW, 0, b"", []))


class APlanTamperedWith(ApplyTestCase):
    """Entre revisar y aplicar, el plan vive en memoria. Si algo lo
    cambia (un fallo de la interfaz, otro hilo), aplicar tiene que
    notarlo ANTES de escribir, y decirlo una vez por archivo."""

    def test_each_file_that_changed_is_named_once(self):
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        item = self.change(plan, "a.txt")
        item.path = "../vecino.txt"
        antes = fingerprint(self.tmp)
        with self.assertRaises(StepError) as error:
            self.apply(plan, ["../vecino.txt"])
        self.assertEqual(str(error.exception),
                         "Cambió algo desde que revisaste los cambios "
                         "(«../vecino.txt»). No he escrito nada: vuelve a "
                         "analizar el texto.")
        self.assertEqual(fingerprint(self.tmp), antes)

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix",
                         "enlaces de POSIX")
    def test_a_file_swapped_for_a_link_is_named_once_too(self):
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        (self.project / "a.txt").unlink()
        os.symlink(str(self.neighbour), str(self.project / "a.txt"))
        with self.assertRaises(StepError) as error:
            self.apply(plan, ["a.txt"])
        self.assertIn("(«a.txt»). No he escrito nada", str(error.exception))
        self.assertEqual(self.neighbour.read_bytes(), b"no me toques\n")

    def test_a_target_pointed_somewhere_else_is_refused(self):
        # La ruta dice «a.txt» pero el destino apunta al archivo de al
        # lado, y hasta su «huella» está puesta para que parezca que no
        # ha cambiado nada. El destino se vuelve a calcular: no coincide.
        self.put("a.txt", b"uno\n")
        plan = self.plan(fenced("a.txt", "UNO"))
        item = self.change(plan, "a.txt")
        item.target = self.neighbour
        item.signature = apply_txt._current_signature(self.neighbour)
        antes = fingerprint(self.tmp)
        with self.assertRaises(StepError) as error:
            self.apply(plan, ["a.txt"])
        self.assertIn("Cambió algo desde que revisaste", str(error.exception))
        self.assertEqual(fingerprint(self.tmp), antes)


class WhatTheCopyHasToSurvive(ApplyTestCase):

    def test_folders_inside_folders_and_two_files_in_one_are_copied(self):
        self.put("sub/b.txt", b"dos\n")
        self.put("sub/c.txt", b"tres\n")
        self.put("muy/dentro/d.txt", b"cuatro\n")
        plan = self.plan(fenced("sub/b.txt", "DOS") + fenced("sub/c.txt", "TRES")
                         + fenced("muy/dentro/d.txt", "CUATRO"))
        resultado = self.apply(plan)
        self.assertEqual(sorted(resultado.written),
                         ["muy/dentro/d.txt", "sub/b.txt", "sub/c.txt"])
        copia = Path(resultado.backup)
        self.assertEqual((copia / "sub" / "b.txt").read_bytes(), b"dos\n")
        self.assertEqual((copia / "sub" / "c.txt").read_bytes(), b"tres\n")
        self.assertEqual((copia / "muy" / "dentro" / "d.txt").read_bytes(),
                         b"cuatro\n")

    def test_a_file_that_changes_after_the_copy_stops_everything(self):
        # Dos archivos elegidos. Con la copia ya hecha, uno cambia (un
        # editor que guarda): ese cambio no está en la copia. No se
        # escribe NINGUNO de los dos, tampoco el que seguía igual.
        self.put("a.txt", b"uno\n")
        self.put("b.txt", b"dos\n")
        plan = self.plan(fenced("a.txt", "UNO") + fenced("b.txt", "DOS"))
        real = apply_txt._copy_backup

        def copia_y_cambio(*args: object, **kwargs: object) -> str:
            donde = real(*args, **kwargs)
            self.put("b.txt", b"dos, y algo guardado a ultima hora\n")
            return donde
        with mock.patch.object(apply_txt, "_copy_backup", copia_y_cambio):
            with self.assertRaises(StepError) as error:
                self.apply(plan)
        self.assertIn("Cambió algo desde que revisaste los cambios "
                      "(«b.txt»)", str(error.exception))
        self.assertEqual((self.project / "a.txt").read_bytes(), b"uno\n")
        self.assertEqual((self.project / "b.txt").read_bytes(),
                         b"dos, y algo guardado a ultima hora\n")


if __name__ == "__main__":
    unittest.main()
