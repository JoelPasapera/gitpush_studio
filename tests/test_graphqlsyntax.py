# -*- coding: utf-8 -*-
"""El lector de GraphQL de las pruebas (`tests.graphqlsyntax`).

El GitHub de mentira lee con él cada consulta. Si aceptara una mal
escrita, volvería a pasar lo de la 3.6.0 a la 3.9.4 (una llave sin cerrar
que solo vio GitHub, y la descarga entera uno a uno por REST); si
rechazara una bien escrita, o entendiera otra cosa de lo que dice, las
pruebas de la descarga fallarían sin motivo o pasarían sin él. Aquí se le
pasa todo lo que admite la gramática y mucho de lo que no, y se exige que
diga dónde está el fallo con la forma de los errores de GitHub y que el
árbol que saca sea el de la consulta.

Contrastado además, fuera de estas pruebas, con graphql-core 3.2.3 (la
referencia en Python de la especificación) sobre consultas estropeadas al
azar: el mismo veredicto en todas (981.000) y, en las que seguían siendo
válidas (149.000), el mismo árbol.
"""

import unittest
from unittest import mock

from tests.graphqlsyntax import (Argument, Directive, Document, EnumValue,
                                 Field, FragmentDefinition, FragmentSpread,
                                 GraphQLSyntaxError, InlineFragment,
                                 Operation, Token, Variable,
                                 VariableDefinition, check, parse,
                                 string_value, syntax_error, tokenize)

from gitpush_studio.core import ghgraphql, github


def missing_at_end(text: str) -> str:
    """El error de GitHub cuando el texto se acaba con algo abierto."""
    return f'Expected NAME, actual: (none) ("") at [1, {len(text) + 1}]'


# ------------------------------------------------------------------ #
#  Lo bien escrito pasa                                               #
# ------------------------------------------------------------------ #
class WellWrittenTests(unittest.TestCase):

    def assertWellWritten(self, text: str) -> None:
        self.assertIsNone(syntax_error(text), text)

    def test_the_queries_of_the_app(self):
        self.assertWellWritten(github.REPOS_QUERY)
        lote = [ghgraphql.BatchItem(1, False, (ghgraphql.TIMELINE,)),
                ghgraphql.BatchItem(2, True, ghgraphql.PARTS)]
        self.assertWellWritten(ghgraphql.build_query(lote))

    def test_operations_and_fragments(self):
        for texto in (
                "{ a }",
                "query { a }",
                "query Nombre { a }",
                "mutation { a }",
                "subscription Sub { a }",
                "query($a: Int, $b: [String!]!, $c: [[Int]] = [[1]]) { a }",
                "query($a: Int = 3 @d) @e(f: 1) { a }",
                "{ a: b(c: 1) @include(if: true) { d } }",
                "{ ...F } fragment F on T @d { a }",
                "{ ... on T { a } ... @skip(if: false) { b } ... { c } }",
                "{ ...F @d(x: 1) } fragment F on T { a }",
                "query Q { a } fragment F on T { b } { c }"):
            with self.subTest(texto=texto):
                self.assertWellWritten(texto)

    def test_every_kind_of_value(self):
        for valor in ("0", "-0", "7", "-12", "1.5", "-0.25", "1e5", "2E-3",
                      "6.02e+23", '""', '"texto"',
                      '"\\" \\\\ \\/ \\b \\f \\n \\r \\t"',
                      '"\\u00e9 \\u{1F600} \\uD83D\\uDE00"',
                      '"\\\\uD800"',                  # una barra y «uD800»
                      '"""bloque"""',
                      '"""varias\nlíneas con "comillas" y \\""" dentro"""',
                      "true", "false", "null", "ENUMERADO",
                      "[]", "[1, 2, [3]]", "{}", "{a: {b: [1, {c: null}]}}",
                      "$variable", "[$a, {b: $c}]"):
            with self.subTest(valor=valor):
                self.assertWellWritten(f"{{ campo(x: {valor}) }}")

    def test_keywords_are_also_names(self):
        self.assertWellWritten("{ query mutation subscription fragment on "
                               "true false null }")
        self.assertWellWritten("query query { on: fragment }")
        self.assertWellWritten("{ ...query } fragment query on on { a }")

    def test_what_does_not_count(self):
        # Espacios, saltos de línea, comas y comentarios, en cualquier
        # cantidad; y una marca de orden de bytes al principio.
        self.assertWellWritten("\ufeff# principio\n{ a,,, b\t,\r\n"
                               "  c # final de línea\n}\n# fin")


# ------------------------------------------------------------------ #
#  Lo mal escrito no                                                  #
# ------------------------------------------------------------------ #
class BadlyWrittenTests(unittest.TestCase):

    def assertRejected(self, text: str, message: str) -> None:
        self.assertEqual(syntax_error(text), message, text)

    def test_the_brace_missing_in_3_9_4(self):
        # La consulta de la 3.6.0 a la 3.9.4: las menciones con una llave
        # sin cerrar. GitHub la rechazaba entera y todo iba uno a uno por
        # REST.
        roto = ghgraphql._TIMELINE[:-len(" }")]
        lote = [ghgraphql.BatchItem(1, False, (ghgraphql.TIMELINE,)),
                ghgraphql.BatchItem(2, True, ghgraphql.PARTS)]
        with mock.patch.object(ghgraphql, "_TIMELINE", roto):
            consulta = ghgraphql.build_query(lote)
        self.assertRejected(consulta, missing_at_end(consulta))

    def test_the_message_github_gave_with_ghidra(self):
        # El aviso que llegó de GitHub: «… at [1, 4305]», el carácter que
        # vendría tras los 4304 de la consulta.
        consulta = "{ " + "a" * 4302
        self.assertEqual(len(consulta), 4304)
        self.assertRejected(consulta,
                            'Expected NAME, actual: (none) ("") at [1, 4305]')

    def test_braces_and_brackets_that_do_not_match(self):
        for texto, mensaje in (
                ("{ a { b }", missing_at_end("{ a { b }")),
                ("{ a } }", "Expected query, mutation, subscription, "
                            'fragment or LCURLY, actual: RCURLY ("}") '
                            "at [1, 7]"),
                ("query($a: [Int) { b }",
                 'Expected RBRACKET, actual: RPAREN (")") at [1, 15]'),
                ("{ a(x: [1, 2) }",
                 'Expected a value, actual: RPAREN (")") at [1, 13]'),
                ("{ a(x: 1 }",
                 'Expected NAME, actual: RCURLY ("}") at [1, 10]')):
            with self.subTest(texto=texto):
                self.assertRejected(texto, mensaje)

    def test_nothing_inside_is_not_graphql(self):
        # Una selección, unos argumentos o unas variables vacías: lo que
        # `ghgraphql._block` nunca deja escribir.
        for texto, mensaje in (
                ("{ }", 'Expected NAME, actual: RCURLY ("}") at [1, 3]'),
                ("{ a { } }",
                 'Expected NAME, actual: RCURLY ("}") at [1, 7]'),
                ("{ a() }", 'Expected NAME, actual: RPAREN (")") at [1, 5]'),
                ("query () { a }",
                 'Expected VAR_SIGN, actual: RPAREN (")") at [1, 8]'),
                ("{ a(x: ) }",
                 'Expected a value, actual: RPAREN (")") at [1, 8]')):
            with self.subTest(texto=texto):
                self.assertRejected(texto, mensaje)

    def test_where_it_fails_counts_lines_and_columns(self):
        texto = "query {\n  a {\n    b(x: 1,)\n    c(\n  }\n}"
        self.assertRejected(texto,
                            'Expected NAME, actual: RCURLY ("}") at [5, 3]')

    def test_pieces_that_are_not_graphql(self):
        for texto, mensaje in (
                ('{ a(x: "sin cerrar) }', "Unterminated string at [1, 8]"),
                ('{ a(x: "dos\nlíneas") }', "Unterminated string at [1, 8]"),
                ('{ a(x: """sin cerrar) }', "Unterminated string at [1, 8]"),
                # «\"""» no cierra un texto de bloque: es parte de él.
                ('{ a(x: """escapado \\""") }',
                 "Unterminated string at [1, 8]"),
                ('{ a(x: "ok \\q") }', "Invalid escape sequence at [1, 12]"),
                ('{ a(x: "\\uD800") }',
                 "Invalid Unicode escape sequence at [1, 8]"),
                ('{ a(x: "\\uDE00\\uD83D") }',
                 "Invalid Unicode escape sequence at [1, 8]"),
                ('{ a(x: "\\u{D800}") }',
                 "Invalid Unicode escape sequence at [1, 8]"),
                ('{ a(x: "\\u{110000}") }',
                 "Invalid Unicode escape sequence at [1, 8]"),
                ("{ a(x: 01) }", "Invalid number at [1, 8]"),
                ("{ a(x: 1.) }", "Invalid number at [1, 8]"),
                ("{ a(x: 1a) }", "Invalid number at [1, 8]"),
                ("{ a(x: 1e) }", "Invalid number at [1, 8]"),
                ("{ a(x: -) }", "Invalid number at [1, 8]"),
                ("{ a(x: .5) }", 'Unexpected character "." at [1, 8]'),
                ("{ .. a }", 'Unexpected character "." at [1, 3]'),
                ("{ año }", 'Unexpected character "\\u00f1" at [1, 4]'),
                ("{\u00a0a }", 'Unexpected character "\\u00a0" at [1, 2]'),
                ("{ a? }", 'Unexpected character "?" at [1, 4]')):
            with self.subTest(texto=texto):
                self.assertRejected(texto, mensaje)

    def test_pieces_in_the_wrong_place(self):
        for texto, mensaje in (
                ("", 'Expected a definition, actual: (none) ("") at [1, 1]'),
                ("# solo un comentario", "Expected a definition, actual: "
                                         '(none) ("") at [1, 21]'),
                ("mutation", 'Expected LCURLY, actual: (none) ("") at [1, 9]'),
                ("query Q", 'Expected LCURLY, actual: (none) ("") at [1, 8]'),
                ("{ a } &", "Expected query, mutation, subscription, "
                            'fragment or LCURLY, actual: AMP ("&") at [1, 7]'),
                ("fragment on on T { a }", 'Unexpected Name "on" at [1, 10]'),
                ("fragment F { a }",
                 'Expected "on", actual: LCURLY ("{") at [1, 12]'),
                ("{ ...on }", 'Expected NAME, actual: RCURLY ("}") at [1, 9]'),
                ("{ ... on { a } }",
                 'Expected NAME, actual: LCURLY ("{") at [1, 10]'),
                ("{ a: }", 'Expected NAME, actual: RCURLY ("}") at [1, 6]'),
                ("{ a @ }", 'Expected NAME, actual: RCURLY ("}") at [1, 7]'),
                ("{ a(x 1) }", 'Expected COLON, actual: INT ("1") at [1, 7]'),
                ("query($a) { b }",
                 'Expected COLON, actual: RPAREN (")") at [1, 9]'),
                # Una variable no vale donde el valor tiene que ser fijo.
                ("query($a: Int = $b) { a }",
                 'Expected a value, actual: VAR_SIGN ("$") at [1, 17]'),
                ("query($a: Int = [1, $b]) { a }",
                 'Expected a value, actual: VAR_SIGN ("$") at [1, 21]')):
            with self.subTest(texto=texto):
                self.assertRejected(texto, mensaje)

    def test_check_raises_what_syntax_error_says(self):
        with self.assertRaises(GraphQLSyntaxError) as visto:
            check("{ a")
        self.assertEqual(str(visto.exception), missing_at_end("{ a"))
        self.assertIsInstance(visto.exception, ValueError)
        self.assertIsNone(check("{ a }"))


# ------------------------------------------------------------------ #
#  El árbol                                                           #
# ------------------------------------------------------------------ #
def field(name: str, *selections: object, alias: str = "",
          arguments: tuple = ()) -> Field:
    """Un campo sin directivas, para escribir árboles con pocas letras."""
    return Field(name, alias, tuple(arguments), (), tuple(selections))


class TreeTests(unittest.TestCase):

    def test_fields_aliases_arguments_and_what_is_inside(self):
        arbol = parse("{ uno: campo(n: 12, quien: $q) { dentro otro } "
                      "suelto }")
        self.assertEqual(arbol, Document((Operation("query", "", (), (), (
            field("campo", field("dentro"), field("otro"), alias="uno",
                  arguments=(Argument("n", 12),
                             Argument("quien", Variable("q")))),
            field("suelto"))),), ()))
        campo = arbol.operations[0].selections[0]
        self.assertEqual(campo.response_name, "uno")
        self.assertEqual(arbol.operations[0].selections[1].response_name,
                         "suelto")

    def test_operations_variables_and_directives(self):
        arbol = parse("query Q($a: Int = 3, $b: [String!]!, $c: Boolean "
                      "= null @d) @e(f: 1) { x @skip(if: $c) } "
                      "mutation { m } subscription S { s }")
        consulta, mutacion, suscripcion = arbol.operations
        self.assertEqual((consulta.kind, consulta.name), ("query", "Q"))
        self.assertEqual(consulta.variables, (
            VariableDefinition("a", "Int", True, 3, ()),
            VariableDefinition("b", "[String!]!", False, None, ()),
            VariableDefinition("c", "Boolean", True, None,
                               (Directive("d", ()),))))
        self.assertEqual(consulta.directives,
                         (Directive("e", (Argument("f", 1),)),))
        self.assertEqual(consulta.selections, (Field(
            "x", "", (), (Directive("skip", (Argument("if",
                                                      Variable("c")),)),),
            ()),))
        self.assertEqual((mutacion.kind, mutacion.name), ("mutation", ""))
        self.assertEqual((suscripcion.kind, suscripcion.name),
                         ("subscription", "S"))

    def test_fragments_named_and_inline(self):
        arbol = parse("{ ...F @d ... on T { a } ... { b } ... @e { c } } "
                      "fragment F on Tipo @g { z }")
        self.assertEqual(arbol.operations[0].selections, (
            FragmentSpread("F", (Directive("d", ()),)),
            InlineFragment("T", (), (field("a"),)),
            InlineFragment("", (), (field("b"),)),
            InlineFragment("", (Directive("e", ()),), (field("c"),))))
        self.assertEqual(arbol.fragments, (FragmentDefinition(
            "F", "Tipo", (Directive("g", ()),), (field("z"),)),))

    def test_every_kind_of_value(self):
        def valor(escrito: str) -> object:
            arbol = parse("{ campo(x: " + escrito + ") }")
            return arbol.operations[0].selections[0].arguments[0].value
        for escrito, esperado in (
                ("0", 0), ("-12", -12), ("1.5", 1.5), ("2E-3", 0.002),
                ("6.02e+23", 6.02e23), ("true", True), ("false", False),
                ("null", None), ("ENUMERADO", EnumValue("ENUMERADO")),
                ("$variable", Variable("variable")), ('""', ""),
                ('"texto"', "texto"), ("[]", []), ("{}", {}),
                ("[1, [CROSS], $a]", [1, [EnumValue("CROSS")],
                                      Variable("a")]),
                ("{a: {b: [1, null]}, c: $d}",
                 {"a": {"b": [1, None]}, "c": Variable("d")})):
            with self.subTest(escrito=escrito):
                leido = valor(escrito)
                self.assertEqual(leido, esperado)
                self.assertIs(type(leido), type(esperado))

    def test_what_a_string_is_worth(self):
        for escrito, esperado in (
                ('"\\" \\\\ \\/ \\b \\f \\n \\r \\t"',
                 '" \\ / \b \f \n \r \t'),
                ('"caf\\u00e9 \\u{1F600} \\uD83D\\uDE00"',
                 "café \U0001F600 \U0001F600"),
                # Una barra y «u0041»: no es un escape.
                ('"\\\\u0041"', "\\u0041"),
                ('"""bloque"""', "bloque"),
                # De un bloque se quitan la sangría común y las líneas en
                # blanco del principio y del final; dentro, «\"""» son
                # tres comillas, y lo demás va tal cual (sin escapes).
                ('"""\n    uno\n      dos\n\n    tres\n  """',
                 "uno\n  dos\n\ntres"),
                ('""" primera\n   segunda\n  tercera"""',
                 " primera\n segunda\ntercera"),
                ('"""con \\""" dentro y \\n sin escapar"""',
                 'con """ dentro y \\n sin escapar'),
                ('"""\r\n  a\r  b\n"""', "a\nb"),
                ('""""""', ""), ('"""\n\n   \n"""', "")):
            with self.subTest(escrito=escrito):
                self.assertEqual(string_value(escrito), esperado)

    def test_the_tree_of_the_real_query(self):
        lote = [ghgraphql.BatchItem(1, False, (ghgraphql.TIMELINE,)),
                ghgraphql.BatchItem(2, True, ghgraphql.PARTS)]
        arbol = parse(ghgraphql.build_query(lote))
        operacion, = arbol.operations
        self.assertEqual([(v.name, v.type) for v in operacion.variables],
                         [("owner", "String!"), ("name", "String!")])
        repositorio, = operacion.selections
        self.assertEqual(repositorio.name, "repository")
        self.assertEqual(repositorio.arguments, (
            Argument("owner", Variable("owner")),
            Argument("name", Variable("name"))))
        issue, pull = repositorio.selections
        self.assertEqual((issue.alias, issue.name, issue.arguments),
                         ("n1", "issueOrPullRequest",
                          (Argument("number", 1),)))
        self.assertEqual(issue.selections, (FragmentSpread("Ti", ()),
                                            FragmentSpread("Tp", ())))
        self.assertEqual((pull.alias, pull.name, pull.arguments),
                         ("p2", "pullRequest", (Argument("number", 2),)))
        self.assertEqual([(f.name, f.type_condition)
                          for f in arbol.fragments],
                         [("Cm", "PullRequest"), ("Rv", "PullRequest"),
                          ("Ti", "Issue"), ("Tp", "PullRequest")])
        historia, = arbol.fragments[2].selections
        self.assertEqual(historia.arguments, (
            Argument("first", 100),
            Argument("itemTypes", [EnumValue("CROSS_REFERENCED_EVENT")])))


# ------------------------------------------------------------------ #
#  Las piezas                                                         #
# ------------------------------------------------------------------ #
class TokenizeTests(unittest.TestCase):

    def test_each_piece_with_where_it_starts(self):
        piezas = tokenize('query {\n  a: b(x: -1.5e3, y: "t", z: 4)\n}')
        self.assertEqual(piezas, [
            Token("NAME", "query", 1, 1), Token("LCURLY", "{", 1, 7),
            Token("NAME", "a", 2, 3), Token("COLON", ":", 2, 4),
            Token("NAME", "b", 2, 6), Token("LPAREN", "(", 2, 7),
            Token("NAME", "x", 2, 8), Token("COLON", ":", 2, 9),
            Token("FLOAT", "-1.5e3", 2, 11), Token("NAME", "y", 2, 19),
            Token("COLON", ":", 2, 20), Token("STRING", '"t"', 2, 22),
            Token("NAME", "z", 2, 27), Token("COLON", ":", 2, 28),
            Token("INT", "4", 2, 30), Token("RPAREN", ")", 2, 31),
            Token("RCURLY", "}", 3, 1)])

    def test_a_block_string_moves_the_lines(self):
        piezas = tokenize('{ a(x: """uno\ndos\ntres""") ...F }')
        self.assertEqual(piezas[5], Token("STRING", '"""uno\ndos\ntres"""',
                                          1, 8))
        self.assertEqual(piezas[6], Token("RPAREN", ")", 3, 8))
        self.assertEqual(piezas[7], Token("ELLIPSIS", "...", 3, 10))

    def test_what_does_not_count_gives_no_pieces(self):
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize(" ,\t\n\r\ufeff# comentario"), [])


if __name__ == "__main__":
    unittest.main()
