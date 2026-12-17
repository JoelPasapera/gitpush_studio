# -*- coding: utf-8 -*-
"""El GraphQL del GitHub de mentira (`tests.fakegraphql`).

Con él se prueba toda la descarga por GraphQL. Si aceptara lo que GitHub
rechaza, o diera lo que no se le pide, un fallo de la consulta pasaría
las pruebas: así pasó una llave sin cerrar, de la 3.6.0 a la 3.9.4. Aquí
se le exige lo que hace GitHub:

  · rechazar, entera y sin «data», la consulta que no vale: cada regla,
    con una consulta que la incumple (las mismas las rechaza la
    referencia de GraphQL contra el esquema que publica GitHub);
  · dar EXACTAMENTE lo pedido: ni un campo de más, cada alias con su
    nombre, los fragmentos solo para su tipo;
  · null y un error NOT_FOUND para lo que no existe;
  · no tener lo que GitHub tiene anunciado que quita (el `databaseId` de
    una revisión), y dar los ids grandes como texto;
  · y que su esquema no se contradiga.
"""

import unittest
from typing import Dict

from tests import fakegraphql
from tests.fakegithub import REVIEW_IDS, FakeGitHub, _user, standard_repo
from tests.fakegraphql import ABSTRACT, ENUMS, INPUT_SCALARS, OBJECTS

from gitpush_studio.core import ghgraphql
from gitpush_studio.core.ghgraphql import PARTS, TIMELINE, BatchItem

# Toda consulta empieza por el repositorio.
HEAD = ("query($owner: String!, $name: String!) "
        "{ repository(owner: $owner, name: $name) ")
VARIABLES = {"owner": "ana", "name": "app"}


class Case(unittest.TestCase):
    """Un GitHub de mentira con «ana/app» (ver `standard_repo`)."""

    def setUp(self) -> None:
        self.hub = FakeGitHub()
        self.addCleanup(self.hub.close)
        self.repo = standard_repo(self.hub)

    def ask(self, selection: str, cap: int = 100) -> Dict[str, object]:
        """La respuesta a lo que se pide de «ana/app»."""
        return fakegraphql.respond(HEAD + "{ " + selection + " } }",
                                   VARIABLES, self.hub.repos, cap)

    def repository(self, selection: str, cap: int = 100) -> Dict[str, object]:
        """Lo que llega del repositorio (sin ningún error)."""
        respuesta = self.ask(selection, cap)
        self.assertNotIn("errors", respuesta)
        return respuesta["data"]["repository"]

    def rejection(self, query: str) -> str:
        """Por qué se rechaza `query` (que tiene que volver sin «data»)."""
        respuesta = fakegraphql.respond(query, VARIABLES, self.hub.repos)
        self.assertNotIn("data", respuesta, query)
        self.assertEqual(len(respuesta["errors"]), 1)
        return str(respuesta["errors"][0]["message"])


# ------------------------------------------------------------------ #
#  Lo que GitHub no acepta                                            #
# ------------------------------------------------------------------ #
class RejectedTests(Case):

    def assertRejected(self, selection: str, message: str) -> None:
        self.assertEqual(self.rejection(HEAD + "{ " + selection + " } }"),
                         message, selection)

    def test_a_badly_written_query(self):
        consulta = HEAD + "{ nameWithOwner }"        # falta una llave
        self.assertEqual(self.rejection(consulta),
                         'Expected NAME, actual: (none) ("") at '
                         f"[1, {len(consulta) + 1}]")

    def test_fields_that_do_not_exist(self):
        for seleccion, mensaje in (
                ("p2: pullRequest(number: 2) { oid }",
                 "Field 'oid' doesn't exist on type 'PullRequest'"),
                ("nombre",
                 "Field 'nombre' doesn't exist on type 'Repository'"),
                ("p2: pullRequest(number: 2) { reviews(first: 5) "
                 "{ nodes { author { login email } } } }",
                 "Field 'email' doesn't exist on type 'Actor'"),
                # De una unión no se pide nada directamente: hay que decir
                # de cuál de sus tipos («... on Issue { … }»).
                ("n1: issueOrPullRequest(number: 1) { number }",
                 "Selections can't be made directly on unions (see "
                 "selections on IssueOrPullRequest)")):
            with self.subTest(seleccion=seleccion):
                self.assertRejected(seleccion, mensaje)

    def test_what_github_is_removing_is_already_gone(self):
        # `PullRequestReview.databaseId`: un Int de 32 bits donde los ids
        # ya no caben. GitHub lo tiene anunciado para quitar desde
        # 2024-07-01; el día que lo haga responderá esto.
        self.assertRejected(
            "p2: pullRequest(number: 2) { reviews(first: 5) "
            "{ nodes { databaseId } } }",
            "Field 'databaseId' doesn't exist on type 'PullRequestReview'")
        self.assertNotIn("databaseId", OBJECTS["PullRequestReview"])
        self.assertIn("fullDatabaseId", OBJECTS["PullRequestReview"])

    def test_braces_where_they_do_not_go_or_missing(self):
        for seleccion, mensaje in (
                ("p2: pullRequest(number: 2) { number { x } }",
                 "Selections can't be made on scalars (field 'number' "
                 'returns Int but has selections ["x"])'),
                ("p2: pullRequest(number: 2)",
                 "Field must have selections (field 'pullRequest' returns "
                 "PullRequest but has no selections. Did you mean "
                 "'pullRequest { ... }'?)"),
                ("p2: pullRequest(number: 2) { reviews(first: 5) "
                 "{ pageInfo } }",
                 "Field must have selections (field 'pageInfo' returns "
                 "PageInfo but has no selections. Did you mean "
                 "'pageInfo { ... }'?)")):
            with self.subTest(seleccion=seleccion):
                self.assertRejected(seleccion, mensaje)

    def test_arguments(self):
        invalido = ("Argument '{}' on Field '{}' has an invalid value ({}). "
                    "Expected type '{}'.")
        for seleccion, mensaje in (
                ("p2: pullRequest(numero: 2) { number }",
                 "Field 'pullRequest' doesn't accept argument 'numero'"),
                ("p2: pullRequest { number }",
                 "Field 'pullRequest' is missing required arguments: "
                 "number"),
                ("p2: pullRequest(number: 2, number: 3) { number }",
                 'There can be only one argument named "number"'),
                ('p2: pullRequest(number: "2") { number }',
                 invalido.format("number", "pullRequest", '"2"', "Int!")),
                ("p2: pullRequest(number: null) { number }",
                 invalido.format("number", "pullRequest", "null", "Int!")),
                ("p2: pullRequest(number: true) { number }",
                 invalido.format("number", "pullRequest", "true", "Int!")),
                # Un Int de GraphQL es de 32 bits.
                ("p2: pullRequest(number: 2147483648) { number }",
                 invalido.format("number", "pullRequest", "2147483648",
                                 "Int!")),
                ("n1: issueOrPullRequest(number: 1) { ... on Issue "
                 "{ timelineItems(first: 5, itemTypes: "
                 "[CROSS_REFERENCE_EVENT]) { nodes { __typename } } } }",
                 invalido.format("itemTypes", "timelineItems",
                                 "[CROSS_REFERENCE_EVENT]",
                                 "[IssueTimelineItemsItemType!]")),
                ('n1: issueOrPullRequest(number: 1) { ... on Issue '
                 '{ timelineItems(first: 5, itemTypes: ["LABELED_EVENT"]) '
                 '{ nodes { __typename } } } }',
                 invalido.format("itemTypes", "timelineItems",
                                 '["LABELED_EVENT"]',
                                 "[IssueTimelineItemsItemType!]"))):
            with self.subTest(seleccion=seleccion):
                self.assertRejected(seleccion, mensaje)

    def test_lists_without_a_size_or_too_big(self):
        self.assertRejected(
            "p2: pullRequest(number: 2) { reviews { nodes { state } } }",
            "You must provide a `first` or `last` value to properly "
            "paginate the `reviews` connection.")
        self.assertRejected(
            "p2: pullRequest(number: 2) { commits(first: 101) "
            "{ nodes { commit { oid } } } }",
            "Requesting 101 records on the `commits` connection exceeds "
            "the `first` limit of 100 records.")
        # Justo 100 sí.
        self.repository("p2: pullRequest(number: 2) { commits(first: 100) "
                        "{ nodes { commit { oid } } } }")

    def test_fragments(self):
        pr = "p2: pullRequest(number: 2) "
        for consulta, mensaje in (
                (HEAD + "{ " + pr + "{ ...Rv } } }",
                 "Fragment Rv was used, but not defined"),
                (HEAD + "{ " + pr + "{ number } } } "
                 "fragment Rv on PullRequest { number }",
                 "Fragment Rv was defined, but not used"),
                (HEAD + "{ " + pr + "{ ...Rv } } } "
                 "fragment Rv on PullRequest { number } "
                 "fragment Rv on PullRequest { title }",
                 'Fragment name "Rv" must be unique'),
                (HEAD + "{ " + pr + "{ ... on Pull { number } } } }",
                 "No such type Pull, so it can't be a fragment condition"),
                (HEAD + "{ " + pr + "{ ...F } } } fragment F on Int { x }",
                 "No such type Int, so it can't be a fragment condition"),
                (HEAD + "{ " + pr + "{ ... on Issue { number } } } }",
                 "Fragment on Issue can't be spread inside PullRequest"),
                (HEAD + "{ " + pr + "{ ...Ti } } } "
                 "fragment Ti on Issue { number }",
                 "Fragment on Issue can't be spread inside PullRequest"),
                (HEAD + "{ " + pr + "{ ...A } } } "
                 "fragment A on PullRequest { number ...B } "
                 "fragment B on PullRequest { title ...A }",
                 "Fragment A contains an infinite loop"),
                # Lo de dentro de un fragmento también tiene que existir.
                (HEAD + "{ " + pr + "{ ...Rv } } } "
                 "fragment Rv on PullRequest { nada }",
                 "Field 'nada' doesn't exist on type 'PullRequest'")):
            with self.subTest(consulta=consulta):
                self.assertEqual(self.rejection(consulta), mensaje)

    def test_variables(self):
        campo = "{ repository(owner: $owner, name: $name) { nameWithOwner } }"
        invalido = ("Argument '{0}' on Field 'repository' has an invalid "
                    "value (${0}). Expected type 'String!'.")
        for consulta, mensaje in (
                ("query($owner: String!) " + campo,
                 "Variable $name is used by anonymous query but not "
                 "declared"),
                ("query Q($owner: String!) " + campo,
                 "Variable $name is used by Q but not declared"),
                ("query($owner: String!, $name: String!, $n: Int) " + campo,
                 "Variable $n is declared by anonymous query but not used"),
                ("query($owner: String!, $owner: String!, $name: String!) "
                 + campo,
                 'There can only be one variable named "owner"'),
                ("query($owner: String!, $name: Int!) " + campo,
                 invalido.format("name")),
                # Una variable que puede llegar sin valor no vale donde el
                # valor es obligatorio…
                ("query($owner: String, $name: String!) " + campo,
                 invalido.format("owner")),
                ("query($owner: Texto!, $name: String!) " + campo,
                 "Texto isn't a defined input type (on $owner)"),
                ("query($owner: String! = 3, $name: String!) " + campo,
                 "Default value for $owner doesn't match type String!")):
            with self.subTest(consulta=consulta):
                self.assertEqual(self.rejection(consulta), mensaje)
        # … salvo que tenga un valor por defecto.
        respuesta = fakegraphql.respond(
            'query($owner: String = "ana", $name: String!) ' + campo,
            {"name": "app"}, self.hub.repos)
        self.assertEqual(respuesta, {"data": {"repository": {
            "nameWithOwner": "ana/app"}}})

    def test_a_required_variable_without_a_value(self):
        respuesta = fakegraphql.respond(HEAD + "{ nameWithOwner } }",
                                        {"owner": "ana"}, self.hub.repos)
        self.assertEqual(respuesta, {"errors": [{
            "message": "Variable $name of type String! was provided "
                       "invalid value"}]})

    def test_two_fields_that_would_arrive_with_the_same_name(self):
        final = (" Use different aliases on the fields to fetch both if "
                 "this was intentional.")
        for seleccion, mensaje in (
                # El de la app: `state` es de un tipo en los issues y de
                # otro en los pull requests.
                ("n1: issueOrPullRequest(number: 1) { ... on Issue "
                 "{ state } ... on PullRequest { state } }",
                 "Fields 'state' conflict because they return conflicting "
                 "types 'IssueState' and 'PullRequestState'."),
                ("p2: pullRequest(number: 2) { x: number x: title }",
                 "Fields 'x' conflict because 'number' and 'title' are "
                 "different fields."),
                ("x: pullRequest(number: 2) { number } "
                 "x: pullRequest(number: 4) { number }",
                 "Fields 'x' conflict because they have differing "
                 "arguments."),
                # También a través de dos fragmentos, y niveles más abajo.
                ("n1: issueOrPullRequest(number: 1) { ... on Issue "
                 "{ timelineItems(first: 1) { x: totalCount } } "
                 "... on PullRequest { timelineItems(first: 1) "
                 "{ x: pageInfo { hasNextPage } } } }",
                 "Fields 'x' conflict because they return conflicting "
                 "types 'Int' and 'PageInfo'.")):
            with self.subTest(seleccion=seleccion):
                self.assertRejected(seleccion, mensaje + final)

    def test_fields_that_can_arrive_with_the_same_name(self):
        # El mismo campo dos veces vale. Y en dos tipos de objeto
        # distintos (que nunca se dan a la vez), hasta con argumentos
        # distintos: llega el de su tipo.
        datos = self.repository(
            "nameWithOwner nameWithOwner "
            "n1: issueOrPullRequest(number: 1) { "
            "... on Issue { number timelineItems(first: 1) "
            "{ nodes { __typename } } } "
            "... on PullRequest { number timelineItems(first: 2) "
            "{ nodes { __typename } } } }")
        self.assertEqual(datos, {
            "nameWithOwner": "ana/app",
            "n1": {"number": 1, "timelineItems": {
                "nodes": [{"__typename": "CrossReferencedEvent"}]}}})

    def test_what_this_fake_does_not_do(self):
        # Mejor rechazar que hacer como que se entiende.
        for consulta, trozo in (
                (HEAD + "{ nameWithOwner @include(if: true) } }",
                 "no entiende de directivas"),
                ("query A { __typename } query B { __typename }",
                 "UNA operación (este tiene 2)"),
                ("mutation { __typename }", "no sabe de «mutation»"),
                (HEAD + '{ p2: pullRequest(number: 2) { reviews(first: 5, '
                 'after: "x") { nodes { state } } } } }',
                 "solo sabe dar los «first» primeros")):
            with self.subTest(consulta=consulta):
                self.assertIn(trozo, self.rejection(consulta))


# ------------------------------------------------------------------ #
#  Lo que se pide, y nada más                                         #
# ------------------------------------------------------------------ #
class OnlyWhatIsAskedTests(Case):

    def test_only_the_fields_asked_for(self):
        datos = self.repository(
            "p2: pullRequest(number: 2) { reviews(first: 1) "
            "{ nodes { state author { login } } } }")
        self.assertEqual(datos, {"p2": {"reviews": {"nodes": [
            {"state": "CHANGES_REQUESTED", "author": {"login": "luis"}}]}}})

    def test_each_alias_with_its_name(self):
        datos = self.repository(
            "uno: pullRequest(number: 2) { numero: number titulo: title } "
            "otro: pullRequest(number: 4) { number estado: state }")
        self.assertEqual(datos, {
            "uno": {"numero": 2, "titulo": "Añadir soporte ARM"},
            "otro": {"number": 4, "estado": "CLOSED"}})

    def test_fragments_only_for_their_type(self):
        seleccion = ("{ __typename ... on Issue { issueState: state } "
                     "... on PullRequest { prState: state title } }")
        datos = self.repository(
            f"n1: issueOrPullRequest(number: 1) {seleccion} "
            f"n2: issueOrPullRequest(number: 2) {seleccion}")
        self.assertEqual(datos, {
            "n1": {"__typename": "Issue", "issueState": "CLOSED"},
            # Fusionado: MERGED en GraphQL (en REST, «closed»).
            "n2": {"__typename": "PullRequest", "prState": "MERGED",
                   "title": "Añadir soporte ARM"}})

    def test_named_fragments_and_the_fields_of_an_interface(self):
        respuesta = fakegraphql.respond(
            HEAD + "{ p2: pullRequest(number: 2) { ...Rv } } } "
            "fragment Rv on PullRequest { reviews(first: 2) { nodes "
            "{ author { __typename login ... on User { nombre: login } "
            "... on Bot { bot: login } } } } }",
            VARIABLES, self.hub.repos)
        persona = {"__typename": "User", "login": "luis", "nombre": "luis"}
        self.assertEqual(respuesta, {"data": {"repository": {"p2": {
            "reviews": {"nodes": [
                {"author": persona},
                {"author": {"__typename": "User", "login": "ana",
                            "nombre": "ana"}}]}}}}})

    def test_the_real_query_gets_just_what_it_asks(self):
        lote = [BatchItem(1, False, (TIMELINE,)), BatchItem(2, True, PARTS)]
        respuesta = fakegraphql.respond(ghgraphql.build_query(lote),
                                        VARIABLES, self.hub.repos)
        self.assertNotIn("errors", respuesta)
        repositorio = respuesta["data"]["repository"]
        self.assertEqual(sorted(repositorio), ["n1", "p2"])
        self.assertEqual(sorted(repositorio["n1"]), ["timelineItems"])
        self.assertEqual(sorted(repositorio["p2"]),
                         ["commits", "reviews", "timelineItems"])
        revision = repositorio["p2"]["reviews"]["nodes"][0]
        self.assertEqual(sorted(revision), [
            "author", "authorAssociation", "body", "commit",
            "fullDatabaseId", "state", "submittedAt", "url"])
        self.assertEqual(revision["author"], {"login": "luis",
                                              "__typename": "User"})
        self.assertEqual(revision["commit"], {"oid": "1111111aaaa"})
        self.assertEqual(repositorio["n1"]["timelineItems"], {
            "pageInfo": {"hasNextPage": False},
            "nodes": [{
                "createdAt": "2025-01-05T14:00:00Z",
                "actor": {"login": "ana", "__typename": "User"},
                "source": {"__typename": "PullRequest", "number": 2,
                           "title": "Añadir soporte ARM",
                           "prState": "MERGED",
                           "repository": {"nameWithOwner": "ana/app"}}}]})

    def test_ids_too_big_for_an_int_come_as_text(self):
        # Como en GitHub: el id de una revisión es un BigInt, que llega
        # escrito («3000000301»), no como número.
        datos = self.repository("p2: pullRequest(number: 2) { "
                                "reviews(first: 5) { nodes "
                                "{ fullDatabaseId } } }")
        self.assertGreater(REVIEW_IDS, 2 ** 31)
        self.assertEqual(
            [nodo["fullDatabaseId"] for nodo in datos["p2"]["reviews"]["nodes"]],
            [str(REVIEW_IDS + k) for k in (301, 302, 303, 304)])

    def test_bots_people_and_accounts_that_are_gone(self):
        self.repo.reviews[4] = [
            {"id": 1, "user": _user("renovate[bot]", "Bot"),
             "state": "COMMENTED", "submitted_at": "2025-03-01T11:00:00Z"},
            {"id": 2, "user": None, "state": "COMMENTED",
             "submitted_at": "2025-03-01T12:00:00Z"}]
        self.repo.commits[4].append({
            "sha": "4444444dddd", "author": _user("dependabot[bot]", "Bot"),
            "commit": {"author": {"name": "dependabot[bot]",
                                  "email": "bot@ejemplo.org"}}})
        datos = self.repository(
            "p4: pullRequest(number: 4) { reviews(first: 5) { nodes "
            "{ author { __typename login } } } commits(first: 5) { nodes "
            "{ commit { author { name user { login } } } } } }")
        # Los bots, sin «[bot]»; la cuenta borrada, null.
        self.assertEqual(datos["p4"]["reviews"]["nodes"], [
            {"author": {"__typename": "Bot", "login": "renovate"}},
            {"author": None}])
        # El autor de un commit solo se enlaza si es una persona.
        self.assertEqual(datos["p4"]["commits"]["nodes"], [
            {"commit": {"author": {"name": "Luis",
                                   "user": {"login": "luis"}}}},
            {"commit": {"author": {"name": "dependabot[bot]",
                                   "user": None}}}])


# ------------------------------------------------------------------ #
#  Lo que no existe, y las listas                                     #
# ------------------------------------------------------------------ #
class MissingAndListsTests(Case):

    def test_what_does_not_exist_is_null_with_an_error(self):
        respuesta = self.ask("p1: pullRequest(number: 1) { number } "
                             "p2: pullRequest(number: 2) { number } "
                             "n99: issueOrPullRequest(number: 99) "
                             "{ __typename }")
        self.assertEqual(respuesta["data"], {"repository": {
            "p1": None, "p2": {"number": 2}, "n99": None}})
        self.assertEqual(respuesta["errors"], [
            {"type": "NOT_FOUND", "path": ["repository", "p1"],
             "message": "Could not resolve to a PullRequest with the "
                        "number of 1."},
            {"type": "NOT_FOUND", "path": ["repository", "n99"],
             "message": "Could not resolve to an issue or pull request "
                        "with the number of 99."}])

    def test_a_repository_that_does_not_exist(self):
        respuesta = fakegraphql.respond(
            HEAD + "{ nameWithOwner } }", {"owner": "nadie", "name": "nada"},
            self.hub.repos)
        self.assertEqual(respuesta, {
            "data": {"repository": None},
            "errors": [{"type": "NOT_FOUND", "path": ["repository"],
                        "message": "Could not resolve to a Repository with "
                                   "the name 'nadie/nada'."}]})

    def test_a_list_says_whether_it_came_whole(self):
        pedir = ("p2: pullRequest(number: 2) { reviews(first: %d) "
                 "{ totalCount pageInfo { hasNextPage } nodes { state } } }")
        entera = self.repository(pedir % 100)["p2"]["reviews"]
        self.assertEqual(len(entera["nodes"]), 4)
        self.assertEqual(entera["pageInfo"], {"hasNextPage": False})
        self.assertEqual(entera["totalCount"], 4)
        cortada = self.repository(pedir % 3)["p2"]["reviews"]
        self.assertEqual(len(cortada["nodes"]), 3)
        self.assertEqual(cortada["pageInfo"], {"hasNextPage": True})
        # `graphql_cap`: como si GitHub diera menos de las que se piden.
        con_tope = self.repository(pedir % 100, cap=1)["p2"]["reviews"]
        self.assertEqual(len(con_tope["nodes"]), 1)
        self.assertEqual(con_tope["pageInfo"], {"hasNextPage": True})

    def test_item_types_filter_a_history_but_not_its_total(self):
        # La historia del issue 1: una mención y un comentario (y, en el
        # listado de comentarios, otros tres).
        pedir = ("n1: issueOrPullRequest(number: 1) { ... on Issue "
                 "{ timelineItems(first: 100%s) { totalCount "
                 "pageInfo { hasNextPage } nodes { __typename } } } }")
        todo = self.repository(pedir % "")["n1"]["timelineItems"]
        self.assertEqual(todo["nodes"], [
            {"__typename": "CrossReferencedEvent"},
            {"__typename": "IssueComment"}])
        solo = self.repository(pedir % ", itemTypes: [CROSS_REFERENCED_EVENT]")
        solo = solo["n1"]["timelineItems"]
        self.assertEqual(solo["nodes"], [{"__typename":
                                          "CrossReferencedEvent"}])
        # Un valor suelto vale por una lista de uno.
        suelto = self.repository(pedir % ", itemTypes: ISSUE_COMMENT")
        self.assertEqual(suelto["n1"]["timelineItems"]["nodes"],
                         [{"__typename": "IssueComment"}])
        # `totalCount` cuenta TODO, se filtre lo que se filtre (por eso la
        # app no lo usa para saber si una lista vino entera).
        self.assertEqual(solo["totalCount"], todo["totalCount"])
        self.assertEqual(todo["totalCount"], 5)
        self.assertEqual(solo["pageInfo"], {"hasNextPage": False})


# ------------------------------------------------------------------ #
#  El esquema no se contradice                                        #
# ------------------------------------------------------------------ #
class SchemaTests(unittest.TestCase):

    def test_every_type_named_is_known(self):
        for tipo, campos in OBJECTS.items():
            for nombre, definicion in campos.items():
                with self.subTest(campo=f"{tipo}.{nombre}"):
                    for escrito in definicion.arguments.values():
                        base = escrito.strip("[]!")
                        self.assertTrue(base in INPUT_SCALARS
                                        or base in ENUMS, escrito)
        for abstracto in ABSTRACT.values():
            for posible in abstracto.possible:
                self.assertIn(posible, OBJECTS)
                for nombre, definicion in abstracto.fields.items():
                    # Lo que tiene una interfaz lo tienen todos sus tipos.
                    self.assertEqual(OBJECTS[posible][nombre], definicion)

    def test_what_a_history_can_hold(self):
        for tipo in fakegraphql.TIMELINE_TYPES.values():
            for union in ("IssueTimelineItems", "PullRequestTimelineItems"):
                self.assertIn(tipo, ABSTRACT[union].possible)
            for enumerado in ("IssueTimelineItemsItemType",
                              "PullRequestTimelineItemsItemType"):
                self.assertIn(fakegraphql.item_type(tipo), ENUMS[enumerado])
        self.assertEqual(fakegraphql.item_type("CrossReferencedEvent"),
                         "CROSS_REFERENCED_EVENT")
        self.assertEqual(fakegraphql.item_type("IssueComment"),
                         "ISSUE_COMMENT")

    def test_an_object_only_has_the_fields_of_its_type(self):
        nodo = fakegraphql._object("PageInfo", hasNextPage=True)
        self.assertEqual(nodo, {"__typename": "PageInfo",
                                "hasNextPage": True, "hasPreviousPage": None,
                                "endCursor": None, "startCursor": None})
        with self.assertRaises(KeyError):
            fakegraphql._object("PageInfo", siguiente=True)

    def test_which_variable_fits_where(self):
        cabe = fakegraphql._accepts
        self.assertTrue(cabe("Int", "Int"))
        self.assertTrue(cabe("Int", "Int!"), "más estricto, vale")
        self.assertFalse(cabe("Int!", "Int"), "podría llegar sin valor")
        self.assertFalse(cabe("Int", "String"))
        self.assertTrue(cabe("[Int!]", "[Int!]!"))
        self.assertFalse(cabe("[Int!]", "[Int]"))
        self.assertFalse(cabe("[Int]", "Int"))


if __name__ == "__main__":
    unittest.main()
