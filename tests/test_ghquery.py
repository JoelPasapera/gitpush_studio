# -*- coding: utf-8 -*-
"""La consulta GraphQL de cada lote (`ghgraphql.build_query`): bien
escrita y VÁLIDA siempre, sea cual sea el lote.

Desde la 3.6.0 hasta la 3.9.4 la parte de las menciones dejaba una llave
sin cerrar: GitHub rechazaba toda consulta que las pedía («Expected NAME,
actual: (none)») y la descarga entera iba uno a uno por REST, muchísimo
más lenta. Las pruebas no lo vieron porque el GitHub de mentira leía las
consultas con expresiones regulares. Lo que se exige ahora:

  · cada consulta posible (cada combinación de lo que le puede faltar a
    un pull request, con issues y sin ellos) se lee entera con la
    gramática de GraphQL (`tests.graphqlsyntax`) y la acepta el GitHub
    de mentira, que la valida como GitHub contra su esquema: cada campo
    existe en su tipo, cada argumento es de los suyos, no sobran ni
    faltan llaves (`tests.fakegraphql`);
  · cada fragmento que se nombra está definido, y cada uno definido se
    nombra (GitHub rechaza las dos cosas);
  · las llaves las pone siempre `ghgraphql._block`, que no deja escribir
    un bloque vacío (tampoco eso es GraphQL);
  · no pide nada que GitHub tenga anunciado que quita: el id de una
    revisión es `fullDatabaseId`, no `databaseId`;
  · todo lo que pide, lo lee: de la respuesta no sobra ni un campo;
  · el GitHub de mentira rechaza lo que no vale antes que nada, como el
    de verdad (la descarga de punta a punta, en `test_ghfast`).
"""

import itertools
import unittest
from typing import Dict, Iterator, List, Sequence, Set, Tuple

from tests import fakegraphql
from tests.fakegithub import FakeGitHub, standard_repo
from tests.graphqlsyntax import (ELLIPSIS, NAME, Field, FragmentSpread,
                                 Selection, parse, syntax_error, tokenize)

from gitpush_studio.core import ghgraphql
from gitpush_studio.core.ghgraphql import (COMMITS, PARTS, REVIEWS,
                                           TIMELINE, BatchItem, build_query)


def pull_part_sets() -> List[Tuple[str, ...]]:
    """Todo lo que le puede faltar a un pull request: cada combinación no
    vacía de sus partes, en el orden de `PARTS`."""
    combinaciones: List[Tuple[str, ...]] = []
    for cuantas in range(1, len(PARTS) + 1):
        combinaciones.extend(itertools.combinations(PARTS, cuantas))
    return combinaciones


def fragments_named(query: str) -> List[str]:
    """Los fragmentos que la consulta nombra («...Rv»; no «... on Tipo»)."""
    piezas = tokenize(query)
    nombrados: List[str] = []
    for actual, siguiente in zip(piezas, piezas[1:]):
        if actual.kind == ELLIPSIS and siguiente.kind == NAME \
                and siguiente.value != "on":
            nombrados.append(siguiente.value)
    return nombrados


def fragments_defined(query: str) -> List[str]:
    """Los fragmentos que la consulta define («fragment Rv on …»)."""
    piezas = tokenize(query)
    definidos: List[str] = []
    for palabra, nombre, on in zip(piezas, piezas[1:], piezas[2:]):
        if (palabra.value, on.value) == ("fragment", "on") \
                and nombre.kind == NAME:
            definidos.append(nombre.value)
    return definidos


def fields_within(selections: Sequence[Selection]) -> Iterator[Field]:
    """Todos los campos de una selección, a cualquier profundidad."""
    for seleccion in selections:
        if isinstance(seleccion, Field):
            yield seleccion
        if not isinstance(seleccion, FragmentSpread):
            yield from fields_within(seleccion.selections)


# ------------------------------------------------------------------ #
#  Toda consulta posible, bien escrita y válida                       #
# ------------------------------------------------------------------ #
class WellWrittenQueriesTests(unittest.TestCase):

    def setUp(self) -> None:
        self.hub = FakeGitHub()
        self.addCleanup(self.hub.close)
        standard_repo(self.hub)

    def assertWellWritten(self, query: str) -> None:
        self.assertIsNone(syntax_error(query), query)
        self.assertEqual(sorted(set(fragments_named(query))),
                         sorted(fragments_defined(query)),
                         "fragmento nombrado sin definir, o definido sin "
                         "nombrar")
        # Y válida: el GitHub de mentira la ejecuta (da «data»; que algún
        # número no exista en su repositorio no la hace inválida).
        respuesta = fakegraphql.respond(query, {"owner": "ana",
                                                "name": "app"},
                                        self.hub.repos)
        self.assertIn("data", respuesta, respuesta.get("errors"))

    def test_every_pull_request_alone(self):
        for partes in pull_part_sets():
            with self.subTest(partes=partes):
                self.assertWellWritten(build_query([BatchItem(7, True,
                                                              partes)]))

    def test_an_issue_alone(self):
        self.assertWellWritten(build_query([BatchItem(3, False,
                                                      (TIMELINE,))]))

    def test_every_pull_request_with_an_issue(self):
        # Las menciones del issue y las del pull request comparten
        # `_TIMELINE`: el fallo de la 3.6.0 a la 3.9.4 estaba ahí.
        for partes in pull_part_sets():
            with self.subTest(partes=partes):
                self.assertWellWritten(build_query([
                    BatchItem(3, False, (TIMELINE,)),
                    BatchItem(7, True, partes)]))

    def test_a_full_batch(self):
        lote = [BatchItem(numero, False, (TIMELINE,))
                for numero in range(1, 51)]
        lote += [BatchItem(numero, True, PARTS) for numero in range(51, 101)]
        self.assertWellWritten(build_query(lote))

    def test_only_the_fragments_used_are_defined(self):
        solo_revisiones = build_query([BatchItem(7, True, (REVIEWS,))])
        self.assertEqual(fragments_defined(solo_revisiones), ["Rv"])
        sin_menciones = build_query([BatchItem(7, True, (REVIEWS, COMMITS))])
        self.assertEqual(fragments_defined(sin_menciones), ["Cm", "Rv"])
        # Un issue puede resultar ser un pull request: pide las dos.
        issue = build_query([BatchItem(3, False, (TIMELINE,))])
        self.assertEqual(fragments_defined(issue), ["Ti", "Tp"])

    def test_a_pull_request_with_nothing_missing_is_left_out(self):
        # Su bloque saldría vacío («p1: pullRequest(number: 1) { }»), y
        # GitHub rechazaría la consulta entera.
        consulta = build_query([BatchItem(1, True, ()),
                                BatchItem(2, True, (REVIEWS,))])
        self.assertNotIn("p1:", consulta)
        self.assertIn("p2: pullRequest(number: 2)", consulta)
        self.assertWellWritten(consulta)
        # Y queda hecho sin nada, como los demás sin nodo.
        resultado = ghgraphql.items_results({}, [BatchItem(1, True, ())])
        self.assertEqual(resultado[1].entries, [])
        self.assertEqual(resultado[1].fallback, set())
        self.assertFalse(resultado[1].failed)

    def test_nothing_github_is_removing_is_asked_for(self):
        # `PullRequestReview.databaseId` es un Int de 32 bits (los ids de
        # las revisiones ya no caben) y GitHub tiene anunciado que lo
        # quita desde 2024-07-01: el día que lo haga, rechazará toda
        # consulta que lo pida y todo iría uno a uno por REST. El id se
        # pide como `fullDatabaseId`.
        consulta = build_query([BatchItem(3, False, (TIMELINE,)),
                                BatchItem(7, True, PARTS)])
        documento = parse(consulta)
        pedidos = {campo.name
                   for fragmento in documento.fragments
                   for campo in fields_within(fragmento.selections)}
        self.assertIn("fullDatabaseId", pedidos)
        self.assertNotIn("databaseId", pedidos)
        self.assertNotIn("databaseId", consulta)

    def test_nothing_to_ask_for_is_not_a_query(self):
        with self.assertRaises(ValueError):
            build_query([BatchItem(1, True, ())])
        with self.assertRaises(ValueError):
            build_query([])


# ------------------------------------------------------------------ #
#  Todo lo que se pide, se lee                                        #
# ------------------------------------------------------------------ #
class _Tracked(dict):
    """Un diccionario de la respuesta que apunta qué campos se le leen
    (en `read`, con su ruta: «p2.reviews.nodes.state»)."""

    def __init__(self, fields: Dict[str, object], path: str,
                 read: Set[str]) -> None:
        super().__init__(fields)
        self.path = path
        self.read = read

    def get(self, key: str, default: object = None) -> object:
        self.read.add(f"{self.path}.{key}")
        return super().get(key, default)

    def __getitem__(self, key: str) -> object:
        self.read.add(f"{self.path}.{key}")
        return super().__getitem__(key)


def tracked(value: object, path: str, present: Set[str], read: Set[str]
            ) -> object:
    """`value` con cada diccionario cambiado por uno que apunta lo que se
    le lee. En `present` quedan las rutas de todo lo que hay (las de los
    elementos de una lista, juntas: sin su posición)."""
    if isinstance(value, list):
        return [tracked(elemento, path, present, read)
                for elemento in value]
    if not isinstance(value, dict):
        return value
    campos: Dict[str, object] = {}
    for nombre, dentro in value.items():
        ruta = f"{path}.{nombre}"
        present.add(ruta)
        campos[nombre] = tracked(dentro, ruta, present, read)
    return _Tracked(campos, path, read)


class EverythingAskedIsReadTests(unittest.TestCase):

    def test_no_field_of_the_answer_is_left_unread(self):
        # El GitHub de mentira da exactamente lo que se pide. Si de eso
        # queda algo sin leer, la consulta pide de más (y GitHub lo busca
        # y lo manda para nada, en cada issue y pull request).
        hub = FakeGitHub()
        self.addCleanup(hub.close)
        repo = standard_repo(hub)
        # Que haya de todo: una mención desde un issue y otra desde un
        # pull request, en un issue y en un pull request.
        desde_un_issue = {
            "event": "cross-referenced", "actor": repo.issues[0]["user"],
            "created_at": "2025-02-02T00:00:00Z",
            "source": {"type": "issue", "issue": {
                "number": 3, "title": "Pregunta", "state": "open",
                "repository": {"full_name": "ana/app"}}}}
        repo.timeline[1].append(dict(desde_un_issue))
        repo.timeline[2] = [dict(desde_un_issue), dict(repo.timeline[1][0])]
        lote = [BatchItem(1, False, (TIMELINE,)), BatchItem(2, True, PARTS)]
        respuesta = fakegraphql.respond(build_query(lote),
                                        {"owner": "ana", "name": "app"},
                                        hub.repos)
        presentes: Set[str] = set()
        leidos: Set[str] = set()
        datos = tracked(respuesta["data"]["repository"], "", presentes,
                        leidos)
        resultados = ghgraphql.items_results(datos, lote)
        self.assertEqual({numero: resultado.fallback
                          for numero, resultado in resultados.items()},
                         {1: set(), 2: set()})
        tipos = [entrada[0] for numero in (1, 2)
                 for entrada in resultados[numero].entries]
        self.assertEqual({tipo: tipos.count(tipo) for tipo in set(tipos)},
                         {"review": 3, "commit": 2, "mention": 4})
        self.assertEqual(sorted(presentes - leidos), [],
                         "se pide, llega y nadie lo lee")
        # Y la cuenta sale de verdad de todo lo pedido.
        self.assertIn(".p2.reviews.nodes.fullDatabaseId", presentes)
        self.assertIn(".n1.timelineItems.nodes.source.issueState", presentes)
        self.assertIn(".p2.timelineItems.nodes.source.prState", presentes)
        self.assertIn(".p2.commits.nodes.commit.author.user.login",
                      presentes)
        self.assertGreater(len(presentes), 40)


# ------------------------------------------------------------------ #
#  Las llaves                                                         #
# ------------------------------------------------------------------ #
class BlockTests(unittest.TestCase):

    def test_both_braces_always(self):
        self.assertEqual(ghgraphql._block("a", "b"), "a { b }")
        self.assertEqual(ghgraphql._block("a", "b", "c"), "a { b c }")
        anidado = ghgraphql._block("a", ghgraphql._block("b", "c"), "d")
        self.assertEqual(anidado, "a { b { c } d }")
        self.assertEqual(anidado.count("{"), anidado.count("}"))

    def test_an_empty_block_cannot_be_written(self):
        with self.assertRaises(ValueError) as visto:
            ghgraphql._block("nodes")
        self.assertIn("nodes", str(visto.exception))

    def test_every_piece_of_the_module_is_a_selection(self):
        # Cada trozo, puesto dentro de una selección, se lee entero: si a
        # uno le sobrara o le faltara una llave, saldría aquí, con su
        # nombre, y no en una consulta de cien alias.
        for nombre in ("_AUTHOR", "_REVIEW", "_COMMIT", "_SOURCE", "_PAGE",
                       "_TIMELINE"):
            with self.subTest(trozo=nombre):
                trozo = getattr(ghgraphql, nombre)
                self.assertIsNone(syntax_error("{ x { " + trozo + " } }"),
                                  trozo)


# ------------------------------------------------------------------ #
#  El GitHub de mentira lee como el de verdad                         #
# ------------------------------------------------------------------ #
class FakeGitHubReadsQueriesTests(unittest.TestCase):

    def setUp(self):
        self.hub = FakeGitHub()
        self.addCleanup(self.hub.close)
        standard_repo(self.hub)
        self.variables = {"owner": "ana", "name": "app"}

    def test_a_badly_written_query_is_not_run(self):
        roto = ghgraphql._TIMELINE[:-len(" }")]
        consulta = build_query([BatchItem(1, False, (TIMELINE,))])
        consulta = consulta.replace(ghgraphql._TIMELINE, roto)
        estado, respuesta = self.hub.graphql(consulta, self.variables)
        self.assertEqual(estado, 200)
        # Sin «data»: ni se ejecuta (como GitHub).
        self.assertEqual(respuesta, {"errors": [{
            "message": 'Expected NAME, actual: (none) ("") at '
                       f"[1, {len(consulta) + 1}]"}]})

    def test_it_is_read_before_looking_for_the_repository(self):
        # En GitHub, primero se lee la consulta y después se ejecuta: mal
        # escrita, da igual que el repositorio no exista.
        estado, respuesta = self.hub.graphql("{ a", {"owner": "nadie",
                                                     "name": "nada"})
        self.assertEqual(estado, 200)
        self.assertNotIn("data", respuesta)
        self.assertIn("Expected NAME", respuesta["errors"][0]["message"])

    def test_a_well_written_query_is_answered(self):
        consulta = build_query([BatchItem(1, False, (TIMELINE,)),
                                BatchItem(2, True, PARTS)])
        estado, respuesta = self.hub.graphql(consulta, self.variables)
        self.assertEqual(estado, 200)
        self.assertNotIn("errors", respuesta)
        self.assertEqual(sorted(respuesta["data"]["repository"]),
                         ["n1", "p2"])


if __name__ == "__main__":
    unittest.main()
