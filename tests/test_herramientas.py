# -*- coding: utf-8 -*-
"""Las herramientas de `tools/` que vigilan al resto.

Si la revisión estática dejara pasar un nombre sin definir, si el medidor
de cobertura diera por ejecutada una línea que no lo fue, o si las
pruebas de mutación dieran por «detectada» una rotura que nadie detecta,
todo lo demás se apoyaría en una medida falsa. Aquí se comprueba que
cada una ve lo que tiene que ver, y que no ve lo que no hay.

Las copias del proyecto que usan las mutaciones se prueban con un
proyecto diminuto hecho aquí mismo: una función y dos pruebas.
"""

import io
import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Dict, List
from unittest import mock

import tests

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools"))

import cobertura  # noqa: E402
import consola  # noqa: E402
import copias  # noqa: E402
import estatico  # noqa: E402
import mutaciones  # noqa: E402
import mutaciones_auto  # noqa: E402


class TmpCase(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def source(self, nombre: str, texto: str) -> Path:
        ruta = self.tmp / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(textwrap.dedent(texto), encoding="utf-8")
        return ruta


# ------------------------------------------------------------------ #
#  Revisión estática                                                  #
# ------------------------------------------------------------------ #
class StaticChecks(TmpCase):

    def warnings(self, texto: str, nombre: str = "modulo.py") -> List[str]:
        return estatico.Revision(self.source(nombre, texto)).revisar()

    def assert_warns(self, texto: str, esperado: str) -> None:
        avisos = self.warnings(texto)
        self.assertEqual(len(avisos), 1, avisos)
        self.assertIn(esperado, avisos[0])

    def test_clean_code_has_nothing_to_say(self):
        limpio = '''
            import os
            from typing import List, Optional


            def nombres(carpeta: str, tope: Optional[int] = None) -> List[str]:
                """Los nombres de una carpeta."""
                encontrados = sorted(os.listdir(carpeta))
                if tope is not None:
                    encontrados = encontrados[:tope]
                return encontrados
            '''
        self.assertEqual(self.warnings(limpio), [])

    def test_an_import_nobody_uses_is_pointed_out(self):
        self.assert_warns("import os\nimport sys\nprint(sys.argv)\n",
                          "se importa «os» y no se usa")
        # En un `__init__.py` se importa para ofrecerlo a otros.
        self.assertEqual(self.warnings("import os\n", "paq/__init__.py"), [])

    def test_a_name_used_only_inside_a_text_annotation_counts_as_used(self):
        self.assertEqual(self.warnings(
            "from concurrent.futures import Future\n\n\n"
            "def esperar(futuro: 'Future[int]') -> int:\n"
            "    return futuro.result()\n"), [])

    def test_a_name_that_exists_nowhere_is_pointed_out(self):
        self.assert_warns("def f():\n    return valro + 1\n",
                          "«valro» no está definido")
        self.assert_warns("def f(x: 'Futuro') -> None:\n    return None\n",
                          "«Futuro» no está definido")

    def test_syntax_newer_than_python_3_9_is_pointed_out(self):
        casos = {
            "def f(x: int | None) -> None:\n    return None\n": "3.10",
            "from typing import TypeAlias\nX: TypeAlias = int\n": "3.10",
            "import tomllib\nprint(tomllib)\n": "3.11",
            "for a, b in zip([1], [2], strict=True):\n    print(a, b)\n":
                "3.10",
        }
        for texto, version in casos.items():
            with self.subTest(texto=texto):
                avisos = self.warnings(texto)
                self.assertEqual(len(avisos), 1, avisos)
                self.assertIn(version, avisos[0])

    @unittest.skipUnless(sys.version_info >= (3, 10), "sintaxis de 3.10")
    def test_match_is_pointed_out_where_it_can_be_parsed(self):
        avisos = self.warnings("def f(x):\n    match x:\n        case 1:\n"
                               "            return 1\n    return 0\n")
        self.assertEqual(len(avisos), 1, avisos)
        self.assertIn("3.10", avisos[0])

    def test_invisible_characters_written_as_they_are_are_pointed_out(self):
        for invisible in ("\u200b", "\u202e", "\u00a0", "\ufeff"):
            with self.subTest(codigo=hex(ord(invisible))):
                avisos = self.warnings(f'TEXTO = "a{invisible}b"\n')
                self.assertEqual(len(avisos), 1, avisos)
                self.assertIn(f"U+{ord(invisible):04X}", avisos[0])
        # Escritos como escape se ven, y están bien.
        self.assertEqual(self.warnings('TEXTO = "a\\u200bb"\n'), [])

    def test_squeezed_code_is_pointed_out(self):
        self.assert_warns("x = 1; y = 2\nprint(x, y)\n", "dos órdenes")
        self.assert_warns("def f(x):\n    if x: return 1\n    return 0\n",
                          "misma línea")

    def test_text_without_a_stated_encoding_is_pointed_out(self):
        casos = {
            'open("a.txt").read()\n': "`open` en modo texto",
            'open("a.txt", "w").write("x")\n': "`open` en modo texto",
            'open("a.txt", mode="a").write("x")\n': "`open` en modo texto",
            'from pathlib import Path\nPath("a").read_text()\n':
                "`read_text`",
            'from pathlib import Path\nPath("a").write_text("x")\n':
                "`write_text`",
            'import subprocess\nsubprocess.run(["x"], text=True)\n':
                "`run` con `text=True`",
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                avisos = self.warnings(texto)
                self.assertEqual(len(avisos), 1, avisos)
                self.assertIn(esperado, avisos[0])
                self.assertIn("encoding", avisos[0])

    def test_binary_or_explicit_text_is_fine(self):
        bien = '''
            import subprocess
            from pathlib import Path

            open("a.bin", "rb").read()
            open("a.bin", mode="wb").write(b"x")
            open("a.txt", encoding="utf-8").read()
            Path("a").read_text(encoding="utf-8")
            Path("a").read_text("utf-8")
            Path("a").write_text("x", encoding="utf-8")
            Path("a").write_text("x", "utf-8")
            Path("a").read_bytes()
            subprocess.run(["x"], capture_output=True)
            subprocess.run(["x"], text=True, encoding="utf-8")
            '''
        self.assertEqual(self.warnings(bien), [])

    def test_a_line_marked_as_reviewed_is_left_alone(self):
        self.assertEqual(self.warnings("import os  # noqa: F401\n"), [])

    def test_something_that_is_not_python_is_reported_not_raised(self):
        avisos = self.warnings("def f(:\n")
        self.assertEqual(len(avisos), 1)
        self.assertIn("no es Python válido", avisos[0])

    def test_the_exit_code_says_whether_something_was_found(self):
        bueno = self.source("bueno.py", "print(1)\n")
        malo = self.source("malo.py", "import os\n")
        with mock.patch("sys.stdout", io.StringIO()) as salida:
            self.assertEqual(estatico.main([str(bueno)]), 0)
            self.assertIn("1 archivos sin problemas", salida.getvalue())
            self.assertEqual(estatico.main([str(bueno), str(malo)]), 1)
            self.assertIn("1 aviso(s) en 2 archivos", salida.getvalue())
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(estatico.main([str(self.tmp / "nada")]), 2)

    def test_this_very_project_is_clean(self):
        self.assertEqual(
            estatico.revisar(estatico._archivos(estatico.POR_DEFECTO)), [])


# ------------------------------------------------------------------ #
#  Cobertura                                                          #
# ------------------------------------------------------------------ #
class CoverageHelpers(TmpCase):

    FUENTE = textwrap.dedent('''
        import os


        def uno(x):
            if x:
                return 1
            return 0


        class Caja:

            def abrir(self):
                try:
                    return os.getcwd()
                except OSError:  # sin cubrir: solo si la carpeta desaparece
                    registrar()
                    return ""

            @staticmethod
            def cerrar():
                return None  # sin cubrir: no hace nada
        ''')

    def test_functions_and_methods_are_found_with_their_lines(self):
        rangos = cobertura.rangos_de_funciones(self.FUENTE)
        self.assertEqual(sorted(rangos), ["Caja.abrir", "Caja.cerrar", "uno"])
        self.assertEqual(rangos["uno"], (5, 8))
        self.assertEqual(rangos["Caja.abrir"], (13, 18))
        # Con decorador, la función empieza en el decorador.
        self.assertEqual(rangos["Caja.cerrar"], (20, 22))

    def test_a_mark_on_a_block_header_covers_the_whole_block(self):
        marcadas = cobertura.lineas_marcadas(self.FUENTE)
        lineas = self.FUENTE.splitlines()
        con_codigo = sorted(numero for numero in marcadas
                            if lineas[numero - 1].strip())
        self.assertEqual(con_codigo, [16, 17, 18, 22])
        self.assertEqual(marcadas[17], "solo si la carpeta desaparece")
        self.assertEqual(marcadas[22], "no hace nada")

    def test_executable_lines_leave_out_blanks_and_comments(self):
        ruta = self.source("m.py", '''
            # un comentario

            def f(x):
                """Documentación."""
                y = x + 1

                return y
            ''')
        self.assertEqual(sorted(cobertura.lineas_ejecutables(ruta)),
                         [4, 6, 8])

    def test_the_zone_list_of_this_project_is_valid_and_not_stale(self):
        zonas = cobertura.cargar_zonas()
        self.assertGreater(len(zonas), 15)
        for archivo, funciones in zonas.items():
            with self.subTest(archivo=archivo):
                self.assertTrue((RAIZ / archivo).is_file())
                tramos = cobertura.tramos_de_zona(archivo, funciones)
                self.assertTrue(tramos)
                for primera, ultima in tramos.values():
                    self.assertLessEqual(primera, ultima)

    def test_a_zone_naming_a_function_that_is_gone_stops_everything(self):
        with self.assertRaises(SystemExit) as salida:
            cobertura.tramos_de_zona("gitpush_studio/core/atomic.py",
                                     ["ya_no_existe"])
        self.assertIn("ya_no_existe", str(salida.exception))

    def test_a_zone_file_that_is_not_what_it_should_be_is_refused(self):
        for contenido in ('["lista"]', '{"a.py": "texto"}', '{"a.py": [1]}'):
            ruta = self.source("zonas.json", contenido)
            with self.assertRaises(SystemExit):
                cobertura.cargar_zonas(ruta)
        ruta = self.source("zonas.json",
                           '{"_": "comentario", "a.py": ["f", "g"]}')
        self.assertEqual(cobertura.cargar_zonas(ruta), {"a.py": ["f", "g"]})


# ------------------------------------------------------------------ #
#  Copias del proyecto                                                #
# ------------------------------------------------------------------ #
def tiny_project(carpeta: Path) -> Path:
    """Un proyecto mínimo: `sumar` y dos pruebas (una mira el resultado y
    otra solo que no falle)."""
    raiz = carpeta / "mini"
    (raiz / "pruebas").mkdir(parents=True)
    for sobra in ("__pycache__", "pruebas/__pycache__", "entorno"):
        (raiz / sobra).mkdir()
        (raiz / sobra / "viejo.pyc").write_bytes(b"cache")
    (raiz / ".oculto").write_text("no hace falta", encoding="utf-8")
    (raiz / "cuentas.py").write_text(
        "def sumar(a, b):\n    return a + b\n", encoding="utf-8")
    (raiz / "pruebas" / "__init__.py").write_text("", encoding="utf-8")
    (raiz / "pruebas" / "test_cuentas.py").write_text(textwrap.dedent('''
        import os
        import time
        import unittest

        import cuentas


        class Suma(unittest.TestCase):

            def test_mira_el_resultado(self):
                self.assertEqual(cuentas.sumar(2, 3), 5)

            def test_solo_que_no_falle(self):
                cuentas.sumar(2, 3)

            def test_la_casa_es_la_de_la_copia(self):
                self.assertIn("gitpush-mutaciones-", os.environ["HOME"])

            def test_que_se_cuelga_si_resta(self):
                while cuentas.sumar(2, 3) < 0:
                    time.sleep(0.05)
        '''), encoding="utf-8")
    return raiz


class ProjectCopies(TmpCase):

    def setUp(self) -> None:
        super().setUp()
        self.real = tiny_project(self.tmp)
        self.copia = copias.Copia(self.real, carpetas=["pruebas"])
        self.addCleanup(self.copia.cerrar)

    def test_the_copy_has_the_code_and_nothing_else(self):
        self.assertTrue((self.copia.proyecto / "cuentas.py").is_file())
        self.assertTrue((self.copia.proyecto / "pruebas"
                         / "test_cuentas.py").is_file())
        # Ni cachés, ni carpetas que no se pidieron, ni archivos ocultos.
        self.assertFalse((self.copia.proyecto / "__pycache__").exists())
        self.assertFalse((self.copia.proyecto / "pruebas"
                          / "__pycache__").exists())
        self.assertFalse((self.copia.proyecto / "entorno").exists())
        self.assertFalse((self.copia.proyecto / ".oculto").exists())

    def test_breaking_the_copy_never_touches_the_real_project(self):
        original = (self.real / "cuentas.py").read_bytes()
        self.copia.mutar("cuentas.py", b"def sumar(a, b):\n    return 0\n")
        self.assertEqual((self.real / "cuentas.py").read_bytes(), original)
        self.assertEqual((self.copia.proyecto / "cuentas.py").read_bytes(),
                         b"def sumar(a, b):\n    return 0\n")
        # Mientras está roto, «leer» sigue dando el original.
        self.assertEqual(self.copia.leer("cuentas.py"), original)
        self.copia.restaurar()
        self.assertEqual((self.copia.proyecto / "cuentas.py").read_bytes(),
                         original)

    def test_a_break_that_a_test_notices_is_detected(self):
        self.copia.mutar("cuentas.py", b"def sumar(a, b):\n    return a - b\n")
        veredicto = self.copia.probar_lista(
            ["pruebas.test_cuentas.Suma.test_mira_el_resultado"], 60)
        self.assertTrue(veredicto.detectada)
        self.assertEqual(veredicto.motivo, copias.DETECTADA_POR_FALLO)
        self.assertIn("AssertionError", veredicto.salida)

    def test_a_break_no_test_notices_survives(self):
        self.copia.mutar("cuentas.py", b"def sumar(a, b):\n    return a - b\n")
        veredicto = self.copia.probar_lista(
            ["pruebas.test_cuentas.Suma.test_solo_que_no_falle",
             "pruebas.test_cuentas.Suma.test_la_casa_es_la_de_la_copia"], 60)
        self.assertFalse(veredicto.detectada)

    def test_tests_that_hang_count_as_detected_and_are_killed(self):
        self.copia.mutar("cuentas.py", b"def sumar(a, b):\n    return a - b\n")
        veredicto = self.copia.probar_lista(
            ["pruebas.test_cuentas.Suma.test_que_se_cuelga_si_resta"], 2)
        self.assertTrue(veredicto.detectada)
        self.assertEqual(veredicto.motivo, copias.DETECTADA_POR_CUELGUE)

    def test_without_breaking_anything_everything_passes(self):
        veredicto = self.copia.probar(["discover", "-s", "pruebas", "-t",
                                       "."], 60)
        self.assertFalse(veredicto.detectada, veredicto.salida)

    def test_long_lists_are_split_and_stop_at_the_first_failure(self):
        lotes: List[List[str]] = []

        def probar(argumentos: List[str], segundos: float) -> copias.Veredicto:
            lotes.append(list(argumentos))
            return copias.Veredicto(len(lotes) == 2, "falla el segundo")
        nombres = [f"prueba{i}" for i in range(copias.PRUEBAS_POR_PROCESO * 3)]
        with mock.patch.object(self.copia, "probar", probar):
            veredicto = self.copia.probar_lista(nombres, 60)
        self.assertTrue(veredicto.detectada)
        self.assertEqual(len(lotes), 2)
        self.assertEqual(lotes[0][0], "-f")
        self.assertEqual(lotes[0][1:], nombres[:copias.PRUEBAS_POR_PROCESO])

    def test_work_is_dealt_out_evenly(self):
        self.assertEqual(copias.repartir(list("abcde"), 2),
                         [["a", "c", "e"], ["b", "d"]])
        self.assertEqual(copias.repartir([], 3), [[], [], []])
        self.assertEqual(copias.procesadores(3), 3)
        self.assertGreaterEqual(copias.procesadores(0), 1)
        self.assertGreaterEqual(copias.procesadores(None), 1)


# ------------------------------------------------------------------ #
#  El lote escrito a mano                                             #
# ------------------------------------------------------------------ #
class HandWrittenBatch(TmpCase):

    def test_the_batch_of_this_project_still_matches_the_code(self):
        lote = mutaciones.cargar(str(mutaciones.LOTE))
        self.assertGreater(len(lote), 300)
        no_aplican = [m["desc"] for m in lote if mutaciones.estado(m) != "ok"]
        self.assertEqual(no_aplican, [])
        descripciones = [m["desc"] for m in lote]
        self.assertEqual(len(descripciones), len(set(descripciones)))

    def test_a_mutation_is_only_valid_if_its_text_appears_exactly_once(self):
        base = {"file": "gitpush_studio/core/atomic.py", "new": "", "desc": ""}
        self.assertEqual(mutaciones.estado(dict(base, old="_REINTENTOS = 6")),
                         "ok")
        self.assertIn("no aplica", mutaciones.estado(
            dict(base, old="esto no está en el archivo")))
        self.assertIn("ambigua", mutaciones.estado(dict(base, old="import ")))
        self.assertIn("no existe", mutaciones.estado(
            dict(base, file="gitpush_studio/no-existe.py", old="x")))

    def test_a_batch_that_is_not_a_list_is_refused(self):
        ruta = self.source("lote.json", '{"no": "es una lista"}')
        with self.assertRaises(SystemExit):
            mutaciones.cargar(str(ruta))

    def test_running_a_batch_detects_survives_and_restores(self):
        real = tiny_project(self.tmp)
        lote = [
            {"file": "cuentas.py", "old": "a + b", "new": "a - b",
             "desc": "resta", "tests": ["-f", "pruebas.test_cuentas.Suma."
                                        "test_mira_el_resultado"]},
            {"file": "cuentas.py", "old": "a + b", "new": "a - b",
             "desc": "resta sin mirar", "tests": [
                 "pruebas.test_cuentas.Suma.test_solo_que_no_falle"]},
            {"file": "cuentas.py", "old": "no está", "new": "",
             "desc": "vieja", "tests": []},
        ]
        with mock.patch.object(mutaciones, "RAIZ", real), \
                mock.patch.object(
                    mutaciones, "Copia",
                    lambda: copias.Copia(real, carpetas=["pruebas"])), \
                mock.patch("sys.stdout", io.StringIO()) as salida:
            vivas, malas = mutaciones.probar_lote(lote, 2, 60)
        self.assertEqual((vivas, malas), (["resta sin mirar"], ["vieja"]))
        self.assertIn("✔ detectada: resta", salida.getvalue())
        self.assertIn("✖ SOBREVIVE: resta sin mirar", salida.getvalue())
        self.assertEqual((real / "cuentas.py").read_text(encoding="utf-8"),
                         "def sumar(a, b):\n    return a + b\n")


# ------------------------------------------------------------------ #
#  Las roturas automáticas                                            #
# ------------------------------------------------------------------ #
class AutomaticBreaks(TmpCase):

    FUENTE = textwrap.dedent('''
        def borrar(rutas, copia, registro):
            """Borra lo que está en la copia."""
            borradas = []
            for ruta in rutas:
                if not copia or ruta not in copia:
                    registro.log("se queda")
                    continue
                try:
                    quitar(ruta)
                except OSError:
                    conservar(ruta)
                    continue
                borradas.append(ruta)
            return borradas if borradas else None


        def igual(a, b, estricto=True):
            return a == b
        ''')

    def breaks(self) -> List[mutaciones_auto.Mutante]:
        generador = mutaciones_auto.Generador(
            "modulo.py", self.FUENTE, [(1, 99)], set())
        import ast
        generador.visit(ast.parse(self.FUENTE))
        return generador.mutantes

    def by_operator(self) -> Dict[str, List[str]]:
        por_operador: Dict[str, List[str]] = {}
        for rotura in self.breaks():
            por_operador.setdefault(rotura.operador, []).append(
                f"{' '.join(rotura.original.split())} → "
                f"{' '.join(rotura.cambiado.split())}")
        return por_operador

    def test_every_kind_of_break_is_generated(self):
        roturas = self.by_operator()
        self.assertEqual(roturas[mutaciones_auto.CONDICION], [
            "not copia or ruta not in copia → "
            "not (not copia or ruta not in copia)",
            "borradas → not (borradas)"])
        self.assertEqual(roturas[mutaciones_auto.Y_O], [
            "not copia or ruta not in copia → "
            "(not copia) and (ruta not in copia)"])
        self.assertEqual(roturas[mutaciones_auto.SIN_NOT],
                         ["not copia → (copia)"])
        self.assertEqual(sorted(roturas[mutaciones_auto.COMPARACION]), [
            "a == b → (a) != (b)",
            "ruta not in copia → (ruta) in (copia)"])
        self.assertEqual(roturas[mutaciones_auto.CONSTANTE], ["True → False"])
        self.assertEqual(roturas[mutaciones_auto.SIN_CAPTURAR],
                         ["conservar(ruta) continue → raise"])
        self.assertEqual(sorted(roturas[mutaciones_auto.SIN_ORDEN]), [
            "borradas.append(ruta) → pass", "conservar(ruta) → pass",
            "continue → pass", "continue → pass", "quitar(ruta) → pass"])

    def test_what_only_reports_and_the_final_return_are_left_alone(self):
        textos = [f"{r.original}" for r in self.breaks()
                  if r.operador == mutaciones_auto.SIN_ORDEN]
        self.assertNotIn('registro.log("se queda")', textos)
        self.assertFalse([t for t in textos if t.startswith("return")])

    def test_a_condition_that_only_decides_what_is_said_is_left_alone(self):
        fuente = textwrap.dedent('''
            def copiar(rama, registro):
                if rama:
                    registro.log("rama: " + (rama if rama else "ninguna"))
                if not rama:
                    registro.log("sin rama")
                else:
                    registro.log("con rama")
                if rama:
                    registro.log("se guarda")
                    guardar(rama)
                return rama
            ''')
        generador = mutaciones_auto.Generador("modulo.py", fuente, [(1, 99)],
                                              set())
        import ast
        generador.visit(ast.parse(fuente))
        roturas = sorted((r.linea, r.operador, r.original)
                         for r in generador.mutantes)
        # Solo el tercer «if» hace algo además de informar.
        self.assertEqual(roturas, [
            (9, mutaciones_auto.CONDICION, "rama"),
            (11, mutaciones_auto.SIN_ORDEN, "guardar(rama)")])

    def test_nothing_inside_a_call_that_only_reports_is_broken(self):
        fuente = textwrap.dedent('''
            def avisar(nombre, registro, intentos):
                registro.log("hecho", "ok" if nombre else "warn")
                registro.log("van %d" % intentos if intentos > 1 else "uno")
                return nombre or "nadie"
            ''')
        generador = mutaciones_auto.Generador("modulo.py", fuente, [(1, 99)],
                                              set())
        import ast
        generador.visit(ast.parse(fuente))
        roturas = sorted((r.linea, r.operador, r.original)
                         for r in generador.mutantes)
        self.assertEqual(roturas, [
            (5, mutaciones_auto.Y_O, 'nombre or "nadie"')])

    def test_each_break_knows_where_its_function_starts_and_ends(self):
        tramos = {(r.funcion, r.funcion_desde, r.funcion_hasta)
                  for r in self.breaks()}
        self.assertEqual(tramos, {("borrar", 2, 15), ("igual", 18, 19)})

    def test_every_break_gives_valid_python_that_differs_in_one_place(self):
        datos = self.FUENTE.encode("utf-8")
        for rotura in self.breaks():
            with self.subTest(rotura=rotura.descripcion()):
                roto = mutaciones_auto.aplicar(datos, rotura)
                self.assertNotEqual(roto, datos)
                compile(roto, "modulo.py", "exec")
                self.assertEqual(roto[:rotura.inicio], datos[:rotura.inicio])
                self.assertEqual(roto[rotura.inicio + len(
                    rotura.cambiado.encode("utf-8")):], datos[rotura.fin:])

    def test_each_break_knows_its_function(self):
        funciones = {r.funcion for r in self.breaks()}
        self.assertEqual(funciones, {"borrar", "igual"})

    def test_identical_breaks_in_one_function_are_told_apart(self):
        roturas = [r for r in self.breaks()
                   if r.operador == mutaciones_auto.SIN_ORDEN
                   and r.original == "continue"]
        roturas.sort(key=lambda r: r.inicio)
        mutaciones_auto.numerar(roturas)
        self.assertEqual([r.ocurrencia for r in roturas], [0, 1])
        self.assertNotEqual(roturas[0].clave(), roturas[1].clave())
        # Numerar otra vez da lo mismo.
        mutaciones_auto.numerar(roturas)
        self.assertEqual([r.ocurrencia for r in roturas], [0, 1])

    def test_positions_survive_accents_before_the_break(self):
        fuente = 'def f(x):\n    título = "añadir ñandú"; return x == título\n'
        generador = mutaciones_auto.Generador("m.py", fuente, [(1, 9)], set())
        import ast
        generador.visit(ast.parse(fuente))
        comparaciones = [r for r in generador.mutantes
                         if r.operador == mutaciones_auto.COMPARACION]
        self.assertEqual(len(comparaciones), 1)
        roto = mutaciones_auto.aplicar(fuente.encode("utf-8"),
                                       comparaciones[0]).decode("utf-8")
        self.assertIn('return (x) != (título)', roto)

    def test_lines_outside_the_zone_or_marked_are_not_broken(self):
        import ast
        generador = mutaciones_auto.Generador("m.py", self.FUENTE, [(17, 18)],
                                              set())
        generador.visit(ast.parse(self.FUENTE))
        self.assertEqual({r.funcion for r in generador.mutantes}, {"igual"})
        generador = mutaciones_auto.Generador("m.py", self.FUENTE, [(1, 99)],
                                              {18})
        generador.visit(ast.parse(self.FUENTE))
        self.assertNotIn(18, {r.linea for r in generador.mutantes})

    def test_the_breaks_of_this_project_can_all_be_listed(self):
        total = 0
        for archivo, funciones in cobertura.cargar_zonas().items():
            roturas = mutaciones_auto.mutantes_de(archivo, funciones)
            total += len(roturas)
            claves = [(r.inicio, r.fin, r.cambiado) for r in roturas]
            self.assertEqual(len(claves), len(set(claves)), archivo)
        self.assertGreater(total, 2000)

    def test_asking_for_one_file_or_one_function(self):
        todas = mutaciones_auto.zonas_pedidas([])
        self.assertEqual(todas, cobertura.cargar_zonas())
        self.assertEqual(mutaciones_auto.zonas_pedidas(["core/sync.py"]),
                         {"gitpush_studio/core/sync.py": ["*"]})
        self.assertEqual(
            mutaciones_auto.zonas_pedidas(
                ["gitpush_studio/core/git.py:update_clone"]),
            {"gitpush_studio/core/git.py": ["update_clone"]})
        with self.assertRaises(SystemExit):
            mutaciones_auto.zonas_pedidas(["core/no-es-zona.py"])


class TheMapOfTestsPerLine(TmpCase):

    def setUp(self) -> None:
        super().setUp()
        self.mapa = mutaciones_auto.Mapa(
            pruebas=["lenta", "rapida", "media"],
            duraciones=[3.0, 0.1, 1.0],
            lineas={"core/x.py": {10: [0, 1], 11: [2], 30: [0]}})

    def test_tests_come_fastest_first(self):
        self.assertEqual(self.mapa.de("gitpush_studio/core/x.py", 10, 11),
                         [1, 2, 0])
        self.assertEqual(self.mapa.de("gitpush_studio/core/x.py", 12, 29), [])
        self.assertEqual(self.mapa.del_archivo("gitpush_studio/core/x.py"),
                         [1, 2, 0])
        self.assertEqual(self.mapa.de("gitpush_studio/core/otro.py", 1, 99),
                         [])

    def test_a_break_on_a_line_only_run_at_import_uses_the_whole_file(self):
        rotura = mutaciones_auto.Mutante(
            "gitpush_studio/core/x.py", "", mutaciones_auto.CONSTANTE,
            1, 1, 0, 4, "True", "False")
        self.assertEqual(mutaciones_auto._pruebas_para(self.mapa, rotura),
                         [1, 2, 0])

    def test_a_break_in_a_signature_uses_the_tests_of_that_function(self):
        # La línea del «def» (9) solo se ejecuta al cargar el módulo: las
        # pruebas que pueden notar un valor por defecto cambiado son las
        # que pasan por el cuerpo de ESA función (líneas 10 y 11), no
        # todas las del archivo.
        rotura = mutaciones_auto.Mutante(
            "gitpush_studio/core/x.py", "f", mutaciones_auto.CONSTANTE,
            9, 9, 0, 4, "True", "False", funcion_desde=9, funcion_hasta=11)
        self.assertEqual(mutaciones_auto._pruebas_para(self.mapa, rotura),
                         [1, 2, 0])
        solo_la_once = mutaciones_auto.Mutante(
            "gitpush_studio/core/x.py", "g", mutaciones_auto.CONSTANTE,
            9, 9, 0, 4, "True", "False", funcion_desde=11, funcion_hasta=12)
        self.assertEqual(
            mutaciones_auto._pruebas_para(self.mapa, solo_la_once), [2])
        # Una función por la que no pasa ninguna prueba: las del archivo.
        sin_pruebas = mutaciones_auto.Mutante(
            "gitpush_studio/core/x.py", "h", mutaciones_auto.CONSTANTE,
            20, 20, 0, 4, "True", "False", funcion_desde=20,
            funcion_hasta=25)
        self.assertEqual(
            mutaciones_auto._pruebas_para(self.mapa, sin_pruebas), [1, 2, 0])

    # ---- repartidas entre clases de pruebas --------------------------------
    def test_spreading_takes_one_of_each_group_before_two_of_the_same(self):
        def grupo(numero: int) -> str:
            return "par" if numero % 2 == 0 else "impar"
        self.assertEqual(mutaciones_auto.repartir([5, 1, 2, 9, 3, 4], grupo),
                         [5, 2, 1, 4, 9, 3])
        self.assertEqual(mutaciones_auto.repartir([], grupo), [])
        self.assertEqual(mutaciones_auto.repartir([7, 3, 1], grupo),
                         [7, 3, 1])

    def test_one_test_of_each_class_comes_before_two_of_the_same(self):
        """Las pruebas de una clase suelen mirar lo mismo: con un tope,
        cuentan más cuarenta clases distintas que cuarenta pruebas de
        tres clases."""
        mapa = mutaciones_auto.Mapa(
            pruebas=["tests.test_m.Una.test_a", "tests.test_m.Una.test_b",
                     "tests.test_m.Una.test_c", "tests.test_m.Otra.test_a",
                     "tests.test_n.Una.test_a"],
            duraciones=[0.1, 0.2, 0.3, 0.4, 0.5],
            lineas={"core/x.py": {10: [0, 1, 2, 3, 4]}})
        self.assertEqual(mapa.de("gitpush_studio/core/x.py", 10, 10),
                         [0, 3, 4, 1, 2])
        self.assertEqual(mutaciones_auto.clase_de_la_prueba(
            "tests.test_m.Una.test_a"), "tests.test_m.Una")

    # ---- lo que solo se ejecuta al cargar: el cuerpo de una clase ----------
    def test_tests_that_name_a_class_are_found_by_reading_them(self):
        carpeta = self.tmp / "tests"
        self.source("tests/test_a.py", """
            from paquete import ajustes
            from paquete.ajustes import Ajustes

            def ayuda():
                return Ajustes()

            class PorDefecto:
                def test_lo_que_vale_si_no_se_dice(self):
                    assert Ajustes().prudente
                def test_con_el_modulo_delante(self):
                    assert ajustes.Ajustes().prudente
                def test_otra_cosa(self):
                    assert ayuda()
                def no_es_una_prueba(self):
                    return Ajustes()
            """)
        self.source("tests/test_roto.py", "esto no ( es python\n")
        self.source("tests/ayuda.py", """
            class NoCuenta:
                def test_fuera_de_un_archivo_de_pruebas(self):
                    return Ajustes()
            """)
        self.assertEqual(
            mutaciones_auto.pruebas_que_nombran("Ajustes", carpeta),
            ["tests.test_a.PorDefecto.test_lo_que_vale_si_no_se_dice",
             "tests.test_a.PorDefecto.test_con_el_modulo_delante"])
        self.assertEqual(mutaciones_auto.pruebas_que_nombran("Nadie",
                                                             carpeta), [])

    def test_a_break_in_a_class_body_starts_with_the_tests_naming_it(self):
        """Los valores por defecto de una clase de datos solo se ejecutan
        al cargar el módulo, y la prueba que los mira (construye la clase
        y compara) no pasa por ninguna línea del archivo: el mapa no la
        conoce. Sin esto, esa rotura «sobrevivía» teniendo su prueba."""
        self.source("tests/test_a.py", """
            class PorDefecto:
                def test_lo_que_vale_si_no_se_dice(self):
                    assert Ajustes().prudente
            """)
        mapa = mutaciones_auto.Mapa(
            pruebas=["tests.test_b.Otra.test_pasa_por_el_archivo",
                     "tests.test_a.PorDefecto.test_lo_que_vale_si_no_se_dice"],
            duraciones=[0.1, 0.1],
            lineas={"core/x.py": {30: [0]}})
        en_la_clase = mutaciones_auto.Mutante(
            "gitpush_studio/core/x.py", "Ajustes", mutaciones_auto.CONSTANTE,
            5, 5, 0, 4, "True", "False")
        with mock.patch.object(mutaciones_auto, "RAIZ", self.tmp), \
                mock.patch.dict(mutaciones_auto._LA_NOMBRAN, clear=True):
            self.assertEqual(
                mutaciones_auto._pruebas_para(mapa, en_la_clase), [1, 0])
            # Fuera de toda clase no hay nombre que buscar.
            suelta = mutaciones_auto.Mutante(
                "gitpush_studio/core/x.py", "", mutaciones_auto.CONSTANTE,
                5, 5, 0, 4, "True", "False")
            self.assertEqual(mutaciones_auto._pruebas_para(mapa, suelta), [0])
            # Y en la firma de una función mandan las de su cuerpo.
            en_la_firma = mutaciones_auto.Mutante(
                "gitpush_studio/core/x.py", "Ajustes",
                mutaciones_auto.CONSTANTE, 29, 29, 0, 4, "True", "False",
                funcion_desde=29, funcion_hasta=31)
            self.assertEqual(
                mutaciones_auto._pruebas_para(mapa, en_la_firma), [0])

    def test_a_saved_map_is_only_good_for_the_code_it_was_made_with(self):
        ruta = self.tmp / "mapa.json"
        mutaciones_auto.guardar_mapa(ruta, self.mapa, "huella-1")
        leido = mutaciones_auto.cargar_mapa(ruta, "huella-1")
        self.assertEqual(leido, self.mapa)
        self.assertIsNone(mutaciones_auto.cargar_mapa(ruta, "huella-2"))
        self.assertIsNone(mutaciones_auto.cargar_mapa(self.tmp / "no", "x"))
        ruta.write_text("esto no es JSON", encoding="utf-8")
        self.assertIsNone(mutaciones_auto.cargar_mapa(ruta, "huella-1"))

    def test_the_fingerprint_changes_when_any_file_changes(self):
        with mock.patch.object(mutaciones_auto, "RAIZ", self.tmp):
            self.source("gitpush_studio/a.py", "x = 1\n")
            self.source("tests/test_a.py", "y = 1\n")
            primera = mutaciones_auto.huella_del_codigo()
            self.assertEqual(mutaciones_auto.huella_del_codigo(), primera)
            self.source("tests/test_a.py", "y = 2\n")
            segunda = mutaciones_auto.huella_del_codigo()
            self.source("gitpush_studio/b.py", "")
            tercera = mutaciones_auto.huella_del_codigo()
        self.assertEqual(len({primera, segunda, tercera}), 3)


class AcceptedBreaks(TmpCase):

    def test_an_accepted_break_must_say_why(self):
        entrada = {"archivo": "a.py", "funcion": "f", "operador": "x",
                   "original": "a", "cambiado": "b"}
        con_motivo = self.source("aceptadas.json", json.dumps(
            [dict(entrada, motivo="es un atajo: el resultado es el mismo")]))
        self.assertEqual(
            mutaciones_auto.cargar_aceptadas(con_motivo),
            {("a.py", "f", "x", "a", "b", 0):
             "es un atajo: el resultado es el mismo"})
        la_segunda = self.source("aceptadas.json", json.dumps(
            [dict(entrada, motivo="la segunda de dos iguales",
                  ocurrencia=1)]))
        self.assertEqual(list(mutaciones_auto.cargar_aceptadas(la_segunda)),
                         [("a.py", "f", "x", "a", "b", 1)])
        for motivo in ("", "   "):
            sin_motivo = self.source("aceptadas.json", json.dumps(
                [dict(entrada, motivo=motivo)]))
            with self.assertRaises(SystemExit):
                mutaciones_auto.cargar_aceptadas(sin_motivo)
        self.assertEqual(mutaciones_auto.cargar_aceptadas(self.tmp / "no"),
                         {})

    def test_the_accepted_ones_of_this_project_all_say_why_and_still_exist(
            self):
        aceptadas = mutaciones_auto.cargar_aceptadas(mutaciones_auto.ACEPTADAS)
        vigentes = set()
        for archivo, funciones in cobertura.cargar_zonas().items():
            for rotura in mutaciones_auto.mutantes_de(archivo, funciones):
                vigentes.add(rotura.clave())
        caducadas = [clave for clave in aceptadas if clave not in vigentes]
        self.assertEqual(caducadas, [])

    def test_an_accepted_break_that_a_test_detects_does_not_belong(self):
        """Aceptar una rotura es decir «el código roto hace lo mismo». Si
        alguna prueba la nota, no era verdad: la lista se comprueba
        ejecutando TODAS las pruebas que pasan por cada aceptada."""
        def rotura(original: str, aceptada: str) -> mutaciones_auto.Mutante:
            una = mutaciones_auto.Mutante("gitpush_studio/core/x.py", "f",
                                          mutaciones_auto.CONDICION, 3, 3, 0,
                                          1, original, f"not ({original})")
            una.aceptada = aceptada
            return una
        da_igual = rotura("atajo", "solo ahorra tiempo")
        no_daba_igual = rotura("comprobacion", "creía que daba igual")
        sin_aceptar = rotura("otra", "")
        lista = {da_igual.clave(): da_igual.aceptada,
                 no_daba_igual.clave(): no_daba_igual.aceptada}
        topes: List[int] = []

        def probar_todos(roturas: List[mutaciones_auto.Mutante], mapa: object,
                         trabajos: int, tope: int, avisar: object) -> None:
            topes.append(tope)
            for una in roturas:
                una.detectada = una is no_daba_igual

        def revisar(roturas: List[mutaciones_auto.Mutante],
                    aceptadas: Dict[tuple, str]) -> tuple:
            salida = io.StringIO()
            with mock.patch.object(mutaciones_auto, "probar_todos",
                                   probar_todos), \
                    mock.patch.object(sys, "stdout", salida):
                codigo = mutaciones_auto.revisar_aceptadas(
                    roturas, aceptadas, mutaciones_auto.Mapa(), 1)
            return codigo, salida.getvalue()

        codigo, dicho = revisar([da_igual, no_daba_igual, sin_aceptar], lista)
        self.assertEqual(codigo, 1)
        self.assertEqual(topes, [0])               # todas las pruebas
        self.assertIsNone(sin_aceptar.detectada)   # esa no se toca aquí
        self.assertIn("detectan 1 rotura(s) aceptadas", dicho)
        self.assertIn(no_daba_igual.descripcion(), dicho)
        self.assertNotIn(da_igual.descripcion(), dicho)
        # Con la que sobraba fuera de la lista, la lista está bien.
        no_daba_igual.aceptada = ""
        del lista[no_daba_igual.clave()]
        codigo, dicho = revisar([da_igual, no_daba_igual, sin_aceptar], lista)
        self.assertEqual(codigo, 0)
        self.assertIn("Las 1 aceptadas siguen dando igual", dicho)
        # Una entrada que ya no corresponde a ninguna rotura también sobra.
        lista[("gitpush_studio/core/x.py", "g", "condición", "ya no está",
               "not (ya no está)", 0)] = "el código cambió"
        codigo, dicho = revisar([da_igual, no_daba_igual, sin_aceptar], lista)
        self.assertEqual(codigo, 1)
        self.assertIn("1 entrada(s) de la lista ya no corresponden", dicho)
        self.assertIn("(g) [condición] ya no está", dicho)

    def test_the_report_counts_and_lists_the_survivors(self):
        def rotura(detectada: bool, aceptada: str = "") -> object:
            una = mutaciones_auto.Mutante("a.py", "f", "condición", 3, 3, 0,
                                          1, "x", "not (x)")
            una.detectada, una.aceptada = detectada, aceptada
            return una
        lineas = mutaciones_auto.informe(
            [rotura(True), rotura(False), rotura(False, "da igual")])
        self.assertEqual(lineas[0], "  a.py: 1 de 3 detectadas, 1 aceptadas, "
                                    "1 SOBREVIVEN")
        self.assertIn("Sobreviven 1:", lineas)
        self.assertIn("a.py:3 (f) [condición] x  →  not (x)", lineas[-1])
        self.assertEqual(mutaciones_auto.informe([rotura(True)]),
                         ["  a.py: 1 de 1 detectadas"])


# ------------------------------------------------------------------ #
#  La salida y el entorno de git de las pruebas                       #
# ------------------------------------------------------------------ #
class OutputAndEnvironment(unittest.TestCase):

    def test_a_strict_output_becomes_tolerant_and_keeps_its_encoding(self):
        estricta = io.TextIOWrapper(io.BytesIO(), encoding="cp1252",
                                    errors="strict")
        consola.tolerar(estricta)
        estricta.write("✔ hecho")
        estricta.flush()
        self.assertEqual(estricta.buffer.getvalue(), b"? hecho")

    def test_what_is_not_a_strict_text_output_is_left_alone(self):
        ya = io.TextIOWrapper(io.BytesIO(), encoding="cp1252",
                              errors="backslashreplace")
        consola.tolerar(ya)
        self.assertEqual(ya.errors, "backslashreplace")
        consola.tolerar(None)
        consola.tolerar(io.StringIO())

    def test_git_gets_its_own_clean_configuration(self):
        entorno = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name",
                   "GIT_CONFIG_VALUE_0": "Alguien", "GIT_AUTHOR_NAME": "A",
                   "GIT_COMMITTER_EMAIL": "c@x", "EMAIL": "e@x", "PATH": "/bin",
                   "GIT_SSL_CAINFO": "/certificados"}
        carpeta = tests.isolate_git(tests.MODE_CLEAN, entorno)
        self.addCleanup(shutil.rmtree, carpeta, True)
        self.assertEqual(sorted(entorno), [
            "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_SSL_CAINFO",
            "PATH"])
        self.assertEqual(entorno["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(Path(entorno["GIT_CONFIG_GLOBAL"]).read_text(encoding="utf-8"), "")
        self.assertEqual(Path(entorno["GIT_CONFIG_GLOBAL"]).parent,
                         Path(carpeta))

    def test_the_windows_mode_brings_what_git_for_windows_sets(self):
        entorno: Dict[str, str] = {}
        carpeta = tests.isolate_git(tests.MODE_WINDOWS, entorno)
        self.addCleanup(shutil.rmtree, carpeta, True)
        texto = Path(entorno["GIT_CONFIG_GLOBAL"]).read_text(encoding="utf-8")
        for ajuste in ("autocrlf = true", "symlinks = false",
                       "filemode = false"):
            self.assertIn(ajuste, texto)

    def test_the_machine_mode_touches_nothing(self):
        entorno = {"GIT_AUTHOR_NAME": "A", "PATH": "/bin"}
        self.assertEqual(tests.isolate_git(tests.MODE_MACHINE, entorno), "")
        self.assertEqual(entorno, {"GIT_AUTHOR_NAME": "A", "PATH": "/bin"})

    def test_an_unknown_mode_is_an_error_that_names_the_valid_ones(self):
        with self.assertRaises(ValueError) as error:
            tests.isolate_git("otro", {})
        for valido in (tests.MODE_CLEAN, tests.MODE_WINDOWS,
                       tests.MODE_MACHINE):
            self.assertIn(valido, str(error.exception))

    def test_this_run_is_isolated_unless_asked_otherwise(self):
        import os
        if tests.MODE == tests.MODE_MACHINE:
            self.assertEqual(tests.GIT_HOME, "")
        else:
            self.assertTrue(os.environ["GIT_CONFIG_GLOBAL"].startswith(
                tests.GIT_HOME))
            self.assertEqual(os.environ["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertEqual(tests.inherited_overrides(dict(os.environ)), [])


if __name__ == "__main__":
    unittest.main()
