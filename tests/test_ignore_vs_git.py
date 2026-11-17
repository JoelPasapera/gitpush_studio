# -*- coding: utf-8 -*-
"""El comparador de ignorados, contrastado contra GIT DE VERDAD.

`IgnoreMatcher` se usa cuando la carpeta todavía no es un repositorio y
para filtrar lo que entra en el TXT del proyecto. Si sus reglas no son
las de git, el usuario escribe un patrón en el cuadro de ignorar, ve que
se escribe en el .gitignore, da por hecho que ese archivo queda fuera…
y acaba publicado o dentro del TXT, que lleva todo el código junto.

Por eso aquí no se comprueban casos elegidos a mano: se monta un
repositorio con archivos reales y, para cada patrón, se compara archivo
por archivo lo que dice `git check-ignore` con lo que dice el
comparador. Cualquier regla de git que no entendamos sale aquí.
"""

import os
import random
import shutil
import subprocess
import tempfile
import unittest
import warnings
from typing import List

from tests.gitenv import HAVE_GIT

from gitpush_studio.core.ignore import (IgnoreMatcher, anchor_pattern,
                                        dangling_escape, segment_regex)

ARCHIVOS = [
    ".env", "sub/.env", "a/b/.env", "main.py", "src/app.js",
    "build/out.o", "a/build/out.o", "notas.log", "sub/notas.log",
    "datos[2024].csv", "datos2024.csv", "temp1", "temp/x", "x.tmp",
    "a/b/c.tmp", "secretos/clave.txt", "a/secretos/clave.txt",
    "Datos/tabla.csv", "datos/tabla.csv", "doc/guía.md", "con espacio.txt",
    "node_modules/p/i.js", "a/node_modules/p/i.js", "keep.txt",
    "informe final .txt", "back\\slash.txt",
    # Casos que distinguen una regla de otra; sin ellos, una traducción
    # equivocada pasaría la comparación por casualidad:
    "doc/sub/nota.md",          # ¿«doc/*.md» cruza la barra?
    "datos[2024]x.csv",         # ¿se mezclan comodines escapados y no?
    "a/build/dentro/hondo.o",   # ¿una carpeta excluida arrastra lo suyo?
    "bu/x.txt", "a/bu/y.txt",
    "abd", "acd", "sub/abd",    # ¿una barra dentro de «[…]» separa carpetas?
]

# Lo que un usuario escribe de verdad en el cuadro de ignorar.
PATRONES = [
    "**/.env", ".env", "/.env", "*.log", "**/*.log", "build/", "**/build/",
    "secretos/**", "secretos/*", "**/secretos/*", "[Dd]atos/*.csv",
    "node_modules/", "*.tmp", "temp?", "a/b/*.tmp", "/main.py",
    "doc/*.md", "**/*.js", "datos\\[2024\\].csv", "sub/**", "a/**/.env",
    "*", "?.tmp", "con espacio.txt", "[!k]*.txt", "a/**/*.tmp",
    "**/temp?", "/sub/", "doc/", "*.o",
    # Y los patrones que distinguen esas reglas:
    "a/bu*",                    # carpeta por comodín: arrastra su contenido
    "a/bu*/",
    "datos\\[2024\\]*.csv",     # escapado Y comodín en el mismo tramo
    "doc/*/nota.md",
    "a/*/dentro",
    # «/**/x» es «x a cualquier profundidad»: la «/» inicial no ancla.
    "/**/.env", "/**/build/", "/**/notas.log", "/**/secretos/clave.txt",
    # Una «/» dentro de un conjunto no separa carpetas (y el conjunto
    # nunca casa con ella), pero sí ancla el patrón a la raíz.
    "a[b/c]d", "s[u/]b/notas.log", "doc[/]sub/nota.md", "a[!/]d",
    "sub\\/notas.log",
]


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class MatcherAgreesWithGit(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", cls.tmp], check=True,
                       capture_output=True)
        cls.creados = []
        for rel in ARCHIVOS:
            ruta = os.path.join(cls.tmp, rel)
            try:
                os.makedirs(os.path.dirname(ruta) or cls.tmp, exist_ok=True)
                with open(ruta, "w", encoding="utf-8") as fh:
                    fh.write("x")
            except OSError:
                continue          # nombres que este sistema no admite
            cls.creados.append(rel)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def git_ignora(self, rel):
        return subprocess.run(["git", "check-ignore", "-q", "--", rel],
                              cwd=self.tmp,
                              capture_output=True).returncode == 0

    def escribir(self, *patrones):
        with open(os.path.join(self.tmp, ".gitignore"), "w",
                  encoding="utf-8") as fh:
            fh.write("\n".join(patrones) + "\n")

    def test_every_pattern_matches_exactly_what_git_matches(self):
        for pat in PATRONES:
            self.escribir(pat)
            matcher = IgnoreMatcher([pat])
            for rel in self.creados:
                with self.subTest(patron=pat, archivo=rel):
                    self.assertEqual(matcher.ignored_path(rel.lower()),
                                     self.git_ignora(rel))

    def test_several_patterns_at_once_also_agree(self):
        grupos = [["*.log", "build/", "**/.env"],
                  ["node_modules/", "*.tmp", "/main.py"],
                  ["secretos/**", "[Dd]atos/*.csv", "doc/*.md"]]
        for grupo in grupos:
            self.escribir(*grupo)
            matcher = IgnoreMatcher(grupo)
            for rel in self.creados:
                with self.subTest(patrones=grupo, archivo=rel):
                    self.assertEqual(matcher.ignored_path(rel.lower()),
                                     self.git_ignora(rel))

    def test_a_path_turned_into_a_pattern_excludes_only_that_path(self):
        """`anchor_pattern` convierte una ruta concreta en patrón. Git y
        el comparador tienen que excluir ESE archivo y ninguno más.

        La única diferencia admitida es por mayúsculas: el comparador no
        las distingue a propósito (en Windows y macOS el sistema de
        archivos tampoco), así que puede excluir «Datos/x» cuando se
        pidió «datos/x». Esa diferencia sobra por el lado seguro —deja
        FUERA del TXT algo que nadie pidió incluir—; la contraria sería
        la grave, y es la que esta prueba prohíbe.
        """
        for rel in self.creados:
            pat = anchor_pattern(rel)
            self.escribir(pat)
            matcher = IgnoreMatcher([pat])
            with self.subTest(archivo=rel):
                self.assertTrue(self.git_ignora(rel),
                                f"git no excluye «{rel}» con «{pat}»")
                self.assertTrue(matcher.ignored_path(rel.lower()),
                                f"el comparador no excluye «{rel}»")
            for otro in self.creados:
                if otro == rel:
                    continue
                mio = matcher.ignored_path(otro.lower())
                suyo = self.git_ignora(otro)
                with self.subTest(archivo=rel, otro=otro):
                    if mio == suyo:
                        continue
                    self.assertTrue(
                        mio and otro.lower() == rel.lower(),
                        f"con «{pat}»: git={suyo} comparador={mio} para "
                        f"«{otro}» (solo se admite diferir en mayúsculas)")

    def test_the_matcher_never_includes_what_git_excludes(self):
        """La dirección que importa: si git excluye un archivo, el
        comparador también. Al revés sobra por el lado seguro; así
        nunca entra en el TXT algo que el usuario mandó fuera."""
        for pat in PATRONES:
            self.escribir(pat)
            matcher = IgnoreMatcher([pat])
            for rel in self.creados:
                if not self.git_ignora(rel):
                    continue
                with self.subTest(patron=pat, archivo=rel):
                    self.assertTrue(
                        matcher.ignored_path(rel.lower()),
                        f"git excluye «{rel}» con «{pat}» y el comparador "
                        "lo dejaría pasar")


# Nombres cortos, de un solo tramo y en minúsculas (el comparador no
# distingue mayúsculas a propósito): lo que un corchete puede tener
# dentro, y lo que hay justo antes y después en la tabla ASCII.
NOMBRES_CORTOS = [
    "a", "b", "c", "d", "e", "z", "0", "1", "9", "ab", "ac", "bd", "a1",
    "d1", "a.b", "x.txt", "]", "[", "-", "!", "^", ":", "_", "~", " ",
    "a]", "]a", "a-", "a:", "[a", "[]", "a-c", "^a", "!a",
]

# Corchetes escritos a mano, uno por cada regla de `wildmatch.c`.
CORCHETES = [
    "[]a]", "[!]a]", "[^a]", "[!a]", "[]", "[!]", "[^]", "[]]", "[!]]",
    "[a-c]", "[!a-c]", "[z-a]", "[a-]", "[-a]", "[a-c-e]", "[--0]",
    "[]-a]", "[\\]]", "[\\\\]", "[a\\-z]", "[\\a-c]", "[a-\\c]",
    "[[]", "[[a]", "[][]", "[a", "[", "a[", "*[", "[a\\", "[a-\\",
    "[*]", "[?]", "[a.]", "a[.]b", "[a^]", "[^^]", "[!!]", "[!^]",
    "[[:digit:]]", "[[:alpha:]]", "d[[:digit:]]", "[a[:digit:]]",
    "[![:alnum:]]", "[[:punct:]]", "[[:space:]]", "[[:xdigit:]]",
    "[[:alpha:]-z]", "[[:]", "[[:x]", "[[:nada:]]", "[[:digit:]",
    "[a-c][!]]", "[!a-c]x.txt", "?[a-c]", "[a-c]*", "*[!t]",
    "\\", "a\\", "*\\", "\\a", "\\[", "x.tx\\t",
]
PIEZAS = ["[", "]", "!", "^", "-", "\\", ":", "a", "b", "c", "z", "0", "9",
          "*", "?", "[:digit:]", "[:alpha:]", "[:x:]", "d", "_", ".", "1"]


def random_patterns(cuantos: int, semilla: int) -> List[str]:
    """Patrones al azar hechos con lo que da problemas. La misma semilla
    da siempre los mismos: un fallo se puede repetir."""
    azar = random.Random(semilla)
    patrones = []
    while len(patrones) < cuantos:
        patron = "".join(azar.choice(PIEZAS)
                         for _ in range(azar.randint(1, 7)))
        # «#» y «!» al principio no son patrones (comentario, negación).
        if patron[0] not in "#!":
            patrones.append(patron)
    return patrones


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BracketsAgreeWithGit(unittest.TestCase):
    """«[…]» tiene más reglas de las que parece, y una traducción a medias
    falla de dos maneras: deja pasar al TXT un archivo que git excluye, o
    revienta con un patrón raro. Aquí se compara con git patrón a patrón."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", cls.tmp], check=True,
                       capture_output=True)
        for nombre in NOMBRES_CORTOS:
            try:
                with open(os.path.join(cls.tmp, nombre), "w",
                          encoding="utf-8") as handle:
                    handle.write("x")
            except OSError:
                continue          # nombres que este sistema no admite
        # Solo cuentan los que existen con ESE nombre: Windows convierte
        # «a:» en otra cosa sin dar error, y quita los espacios del final.
        existentes = set(os.listdir(cls.tmp))
        cls.creados = [nombre for nombre in NOMBRES_CORTOS
                       if nombre in existentes]

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def git_ignores(self, patron: str) -> List[str]:
        with open(os.path.join(self.tmp, ".git", "info", "exclude"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write(patron + "\n")
        salida = subprocess.run(
            ["git", "ls-files", "-z", "--others", "--ignored",
             "--exclude-standard"], cwd=self.tmp, capture_output=True,
            check=True).stdout
        return sorted(os.fsdecode(x) for x in salida.split(b"\0") if x)

    def matcher_ignores(self, patron: str) -> List[str]:
        matcher = IgnoreMatcher([patron])
        return sorted(n for n in self.creados if matcher.ignored_path(n))

    def test_each_rule_of_git_gives_the_same_answer(self):
        for patron in CORCHETES:
            with self.subTest(patron=patron):
                self.assertEqual(self.matcher_ignores(patron),
                                 self.git_ignores(patron))

    def test_random_patterns_give_the_same_answer(self):
        for patron in random_patterns(400, semilla=20261114):
            with self.subTest(patron=patron):
                self.assertEqual(self.matcher_ignores(patron),
                                 self.git_ignores(patron))

    def test_the_rules_are_really_exercised(self):
        # Si git no excluyera nada con ninguno, coincidir no probaría nada.
        con_algo = [p for p in CORCHETES if self.git_ignores(p)]
        sin_nada = [p for p in CORCHETES if not self.git_ignores(p)]
        self.assertGreater(len(con_algo), 25)
        self.assertGreater(len(sin_nada), 15)


class NoPatternBreaksTheMatcher(unittest.TestCase):
    """Sin git: ningún texto escrito en el cuadro lanza una excepción ni
    un aviso de `re` (antes, «[!]», «[z-a]» o «[\\]]» reventaban)."""

    def test_garbage_never_raises_and_never_warns(self):
        letras = PIEZAS + ["A", "Z", "/", "**", " ", "é", "ñ", "#", "("]
        azar = random.Random(7)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            for _ in range(3000):
                patron = "".join(azar.choice(letras)
                                 for _ in range(azar.randint(1, 9)))
                with self.subTest(patron=patron):
                    matcher = IgnoreMatcher([patron])
                    for rel in ("a", "a/b", "é", "x.txt", "a/[/]"):
                        matcher.ignored_path(rel)

    def test_a_broken_bracket_matches_nothing_at_all(self):
        for patron in ("dato[s.txt", "a[", "[", "*[", "sub/[x", "a[b/c"):
            with self.subTest(patron=patron):
                matcher = IgnoreMatcher([patron])
                for rel in ("dato[s.txt", "a[", "[", "sub/[x", "a[b/c",
                            "datos.txt"):
                    self.assertFalse(matcher.ignored_path(rel), rel)

    def test_a_class_never_matches_the_slash(self):
        for patron in ("a[!x]b", "a[^x]b", "a[/]b", "a[.-0]b", "a[[:punct:]]b"):
            with self.subTest(patron=patron):
                self.assertFalse(IgnoreMatcher([patron]).ignored_path("a/b"))
                self.assertNotRegex("a/b", "^(?:%s)$" % segment_regex(patron))

    def test_a_range_written_with_capitals_keeps_what_is_in_between(self):
        # «[A-z]» incluye «_» y «^»: pasar el patrón a minúsculas («[a-z]»)
        # los dejaría fuera, y git sí los excluye.
        matcher = IgnoreMatcher(["x[A-z]y"])
        for rel in ("x_y", "x^y", "xay", "xzy"):
            self.assertTrue(matcher.ignored_path(rel), rel)
        self.assertFalse(matcher.ignored_path("x1y"))

    def test_the_translation_alone_refuses_what_git_refuses(self):
        # Trozos que el comparador no llega a pedir (los descarta antes),
        # pero que la traducción tiene que rechazar igual por sí sola.
        from gitpush_studio.core.ignore import NEVER, split_segments
        for trozo in ("[a\\", "[a-\\", "[[:digit:", "x[", "[!"):
            with self.subTest(trozo=trozo):
                self.assertEqual(segment_regex(trozo), NEVER)
        self.assertEqual(split_segments("a[b/c]d/e"), ["a[b/c]d", "e"])
        self.assertEqual(split_segments("a[b/c"), ["a[b", "c"])
        self.assertEqual(split_segments("a\\/b/c"), ["a\\/b", "c"])
        self.assertEqual(split_segments("/a//b/"), ["", "a", "", "b", ""])
        self.assertEqual(split_segments(""), [""])
        # La barra que va justo detrás de un escape o de un «[…]» sí
        # separa carpetas: lo que se salta es solo el escape o el conjunto.
        self.assertEqual(split_segments("\\x/y"), ["\\x", "y"])
        self.assertEqual(split_segments("[ab]/c"), ["[ab]", "c"])
        self.assertEqual(split_segments("[ab][cd]/e"), ["[ab][cd]", "e"])

    def test_an_empty_list_of_patterns_ignores_nothing(self):
        vacio = IgnoreMatcher([])
        self.assertTrue(vacio.empty)
        self.assertIs(vacio.ignored_path("a.txt"), False)
        self.assertIs(vacio.ignored_path("dir/sub/a.txt"), False)
        self.assertIs(vacio.ignored("dir", "dir", True), False)

    def test_a_folder_only_rule_does_not_take_a_file_of_that_name(self):
        """«build/» habla de carpetas. En una lista plana de rutas, lo
        último de cada ruta es un archivo: se llama igual, pero no casa."""
        matcher = IgnoreMatcher(["build/"])
        self.assertIs(matcher.ignored_path("build/salida.o"), True)
        self.assertIs(matcher.ignored_path("src/build/salida.o"), True)
        self.assertIs(matcher.ignored_path("build"), False)
        self.assertIs(matcher.ignored_path("src/build"), False)

    def test_a_lone_backslash_at_the_end_is_not_a_pattern(self):
        self.assertTrue(dangling_escape("a\\"))
        self.assertTrue(dangling_escape("a\\\\\\"))
        self.assertFalse(dangling_escape("a\\\\"))
        self.assertFalse(dangling_escape("a"))
        self.assertFalse(dangling_escape(""))
        self.assertTrue(IgnoreMatcher(["a\\", "/"]).empty)
        self.assertFalse(IgnoreMatcher(["a\\\\"]).empty)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class FolderWalkAgreesWithGit(unittest.TestCase):
    """El recorrido de carpetas SIN repositorio (el que decide qué entra
    en el TXT) contra lo que git dejaría fuera en esa misma carpeta:
    .gitignore anidados y .gitignore guardados con marca BOM."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def crear(self, rel, texto="x", bom=False):
        ruta = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(ruta) or self.tmp, exist_ok=True)
        with open(ruta, "wb") as fh:
            fh.write((b"\xef\xbb\xbf" if bom else b"")
                     + texto.encode("utf-8"))

    def comparar(self):
        from gitpush_studio.core.walk import project_entries
        mios, _ = project_entries(self.tmp, use_git=False)
        mios = sorted(r for r, _, _ in mios)
        subprocess.run(["git", "init", "-q", self.tmp], check=True,
                       capture_output=True)
        p = subprocess.run(["git", "ls-files", "-z", "--others",
                            "--exclude-standard"], cwd=self.tmp,
                           capture_output=True)
        de_git = sorted(x.decode("utf-8") for x in p.stdout.split(b"\0")
                        if x)
        # Lo grave sería incluir algo que git deja fuera.
        sobran = sorted(set(mios) - set(de_git))
        self.assertEqual(sobran, [], "entrarían en el TXT aunque git los "
                                     "excluye")
        self.assertEqual(mios, de_git)

    def test_nested_gitignore_files(self):
        self.crear("api/.gitignore", "secrets.yml\n/local/\n")
        self.crear("api/secrets.yml", "clave: 1")
        self.crear("api/local/datos.txt")
        self.crear("api/app.py")
        self.crear("web/secrets.yml")          # fuera del alcance de api/
        self.crear("web/local/datos.txt")
        self.crear("api/v2/.gitignore", "*.tmp\n")
        self.crear("api/v2/a.tmp")
        self.crear("api/v2/b.py")
        self.crear("x.tmp")                    # el *.tmp de v2 no llega aquí
        self.comparar()

    def test_a_gitignore_saved_with_bom(self):
        self.crear(".gitignore", ".env\n*.log\n", bom=True)
        self.crear(".env", "DB_PASSWORD=secreta")
        self.crear("app.log")
        self.crear("main.py")
        self.comparar()


if __name__ == "__main__":
    unittest.main()
