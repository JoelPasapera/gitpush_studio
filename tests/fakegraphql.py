# -*- coding: utf-8 -*-
"""El GraphQL del GitHub de mentira: valida y ejecuta cada consulta como
GitHub, con la parte de su esquema que usa la app.

Lo que hace GitHub con una consulta, y aquí igual:

  1. LEERLA (`tests.graphqlsyntax`). La mal escrita se rechaza.
  2. VALIDARLA contra el esquema, entera y antes de ejecutar nada: un
     campo que ese tipo no tiene, un argumento que el campo no admite o
     uno obligatorio que falta, llaves donde no van (o que faltan), un
     fragmento sin definir, sin usar o para un tipo que ahí no puede
     darse, una variable sin declarar o sin usar, una lista sin «first»
     o con más de 100, dos campos que llegarían con el mismo nombre y
     son de tipos distintos… Cualquiera de esos fallos rechaza la
     consulta ENTERA: responde solo «errors», sin «data».
  3. EJECUTARLA: da exactamente lo que se pide —cada campo con su alias
     si lo lleva, los de un fragmento solo para su tipo— y nada más. Lo
     que no existe (un número que no es de un pull request) llega como
     null, con un error NOT_FOUND que dice dónde.

Hasta la 3.9.5 el GitHub de mentira daba siempre los mismos campos de
cada cosa, se pidieran o no: una consulta podía pedir un campo, el
programa leer otro, y las pruebas pasaban. Ahora lo que no se pide no
llega, y lo que no existe se rechaza.

El esquema (`OBJECTS` y `ABSTRACT`) lleva los nombres, tipos y argumentos
del que publica GitHub (comprobado campo a campo contra él), pero solo de
lo que la app usa o podría confundir. Lo que GitHub tiene anunciado que
quita NO está, para que pedirlo falle ya en las pruebas:
`PullRequestReview.databaseId` (un Int de 32 bits, donde los ids de las
revisiones ya no caben; el que vale es `fullDatabaseId`).

    respond(consulta, variables, repositorios, tope)
        la respuesta de GitHub: {"data": …} (con «errors» si algo no
        existe) o, rechazada, solo {"errors": […]}
"""

import itertools
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import (Callable, Dict, FrozenSet, Iterator, List, Mapping,
                    Optional, Protocol, Sequence, Set, Tuple)

from tests.graphqlsyntax import (Document, EnumValue, Field,
                                 FragmentDefinition, FragmentSpread,
                                 GraphQLSyntaxError, InlineFragment,
                                 Operation, Selection, Value, Variable,
                                 VariableDefinition, parse)

# Lo más que GitHub deja pedir de una lista en una consulta.
MAX_PAGE = 100
TYPENAME = "__typename"


# ------------------------------------------------------------------ #
#  El esquema (la parte del de GitHub que usa la app)                 #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class FieldDef:
    """Un campo del esquema: el tipo de lo que da (su nombre, sin «!» ni
    «[ ]») y los argumentos que admite, cada uno con su tipo como lo
    escribe GitHub («Int!» es obligatorio; «[Estado!]», una lista)."""
    type: str
    arguments: Mapping[str, str] = MappingProxyType({})

    @property
    def required(self) -> List[str]:
        """Los argumentos sin los que el campo no se puede pedir."""
        return [nombre for nombre, tipo in self.arguments.items()
                if tipo.endswith("!")]


@dataclass(frozen=True)
class AbstractType:
    """Una unión o una interfaz: los tipos de objeto que pueden darse en
    su lugar y, si es una interfaz, los campos que todos tienen."""
    possible: Tuple[str, ...]
    fields: Mapping[str, FieldDef]


_PAGING = {"first": "Int", "after": "String", "last": "Int",
           "before": "String"}
_LOGIN = {"login": FieldDef("String")}
_SUBJECT = {"number": FieldDef("Int"), "title": FieldDef("String"),
            "repository": FieldDef("Repository")}
# Lo que puede haber en la historia de un issue o de un pull request,
# además de las menciones: lo justo para probar que `itemTypes` filtra.
_OTHER_TIMELINE_ITEMS = ("IssueComment", "LabeledEvent", "ClosedEvent")
_TIMELINE_ITEMS = ("CrossReferencedEvent",) + _OTHER_TIMELINE_ITEMS


def _timeline_arguments(item_types: str) -> Dict[str, str]:
    """Los argumentos de `timelineItems` (el enumerado de `itemTypes` es
    uno en los issues y otro en los pull requests)."""
    return dict(_PAGING, itemTypes=f"[{item_types}!]", since="DateTime",
                skip="Int")


def _connection_of(node: str, *more: str) -> Dict[str, FieldDef]:
    """Los campos de una lista paginada de `node` (más los de `more`)."""
    campos = {"nodes": FieldDef(node), "pageInfo": FieldDef("PageInfo"),
              "totalCount": FieldDef("Int")}
    campos.update({nombre: FieldDef("Int") for nombre in more})
    return campos


OBJECTS: Dict[str, Dict[str, FieldDef]] = {
    "Query": {
        "repository": FieldDef("Repository", {
            "owner": "String!", "name": "String!",
            "followRenames": "Boolean"}),
    },
    "Repository": {
        "nameWithOwner": FieldDef("String"),
        "pullRequest": FieldDef("PullRequest", {"number": "Int!"}),
        "issueOrPullRequest": FieldDef("IssueOrPullRequest",
                                       {"number": "Int!"}),
    },
    "PullRequest": dict(
        _SUBJECT,
        state=FieldDef("PullRequestState"),
        reviews=FieldDef("PullRequestReviewConnection", dict(
            _PAGING, author="String", states="[PullRequestReviewState!]")),
        commits=FieldDef("PullRequestCommitConnection", _PAGING),
        timelineItems=FieldDef(
            "PullRequestTimelineItemsConnection",
            _timeline_arguments("PullRequestTimelineItemsItemType"))),
    "Issue": dict(
        _SUBJECT,
        state=FieldDef("IssueState"),
        timelineItems=FieldDef(
            "IssueTimelineItemsConnection",
            _timeline_arguments("IssueTimelineItemsItemType"))),
    "PullRequestReviewConnection": _connection_of("PullRequestReview"),
    "PullRequestCommitConnection": _connection_of("PullRequestCommit"),
    "PullRequestTimelineItemsConnection": _connection_of(
        "PullRequestTimelineItems", "filteredCount", "pageCount"),
    "IssueTimelineItemsConnection": _connection_of(
        "IssueTimelineItems", "filteredCount", "pageCount"),
    "PageInfo": {
        "hasNextPage": FieldDef("Boolean"),
        "hasPreviousPage": FieldDef("Boolean"),
        "endCursor": FieldDef("String"),
        "startCursor": FieldDef("String"),
    },
    "PullRequestReview": {
        # Sin `databaseId`: GitHub tiene anunciado que lo quita.
        "fullDatabaseId": FieldDef("BigInt"),
        "state": FieldDef("PullRequestReviewState"),
        "body": FieldDef("String"),
        "submittedAt": FieldDef("DateTime"),
        "url": FieldDef("URI"),
        "authorAssociation": FieldDef("CommentAuthorAssociation"),
        "author": FieldDef("Actor"),
        "commit": FieldDef("Commit"),
    },
    "PullRequestCommit": {"commit": FieldDef("Commit")},
    "Commit": {
        "oid": FieldDef("GitObjectID"),
        "message": FieldDef("String"),
        "committedDate": FieldDef("DateTime"),
        "authoredDate": FieldDef("DateTime"),
        "author": FieldDef("GitActor"),
    },
    "GitActor": {
        "name": FieldDef("String"),
        "email": FieldDef("String"),
        "user": FieldDef("User"),
    },
    "User": dict(_LOGIN),
    "Bot": dict(_LOGIN),
    "Organization": dict(_LOGIN),
    "Mannequin": dict(_LOGIN),
    "CrossReferencedEvent": {
        "createdAt": FieldDef("DateTime"),
        "referencedAt": FieldDef("DateTime"),
        "actor": FieldDef("Actor"),
        "source": FieldDef("ReferencedSubject"),
    },
    "IssueComment": {"createdAt": FieldDef("DateTime")},
    "LabeledEvent": {"createdAt": FieldDef("DateTime")},
    "ClosedEvent": {"createdAt": FieldDef("DateTime")},
}

ABSTRACT: Dict[str, AbstractType] = {
    "IssueOrPullRequest": AbstractType(("Issue", "PullRequest"), {}),
    "ReferencedSubject": AbstractType(("Issue", "PullRequest"), {}),
    "Actor": AbstractType(("User", "Bot", "Organization", "Mannequin"),
                          _LOGIN),
    "IssueTimelineItems": AbstractType(_TIMELINE_ITEMS, {}),
    "PullRequestTimelineItems": AbstractType(_TIMELINE_ITEMS, {}),
}

# Cómo se llama en GraphQL cada cosa de la historia que da REST.
TIMELINE_TYPES = {"cross-referenced": "CrossReferencedEvent",
                  "commented": "IssueComment", "labeled": "LabeledEvent",
                  "closed": "ClosedEvent"}


def item_type(type_name: str) -> str:
    """Cómo se nombra un tipo de la historia en `itemTypes`:
    «CrossReferencedEvent» es «CROSS_REFERENCED_EVENT»."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", type_name).upper()


# Los enumerados que pueden ir en un argumento, con sus valores (de los
# de la historia, los que este GitHub de mentira sabe dar).
_ITEM_TYPES = tuple(item_type(tipo) for tipo in _TIMELINE_ITEMS)
ENUMS: Dict[str, Tuple[str, ...]] = {
    "IssueTimelineItemsItemType": _ITEM_TYPES,
    "PullRequestTimelineItemsItemType": _ITEM_TYPES,
    "PullRequestReviewState": ("APPROVED", "CHANGES_REQUESTED", "COMMENTED",
                               "DISMISSED", "PENDING"),
}
# Los demás tipos que puede tener un argumento o una variable, y qué
# valor de Python les vale (un DateTime se escribe como texto).
INPUT_SCALARS: Dict[str, type] = {"Int": int, "String": str, "Boolean": bool,
                                  "DateTime": str}
INT_RANGE = range(-2 ** 31, 2 ** 31)       # un Int de GraphQL: 32 bits


def is_composite(type_name: str) -> bool:
    """¿Tiene campos lo de ese tipo? (Si no, es un valor suelto: un
    número, un texto, un enumerado…)"""
    return type_name in OBJECTS or type_name in ABSTRACT


def possible_types(type_name: str) -> Tuple[str, ...]:
    """Los tipos de objeto que pueden darse donde se espera `type_name`."""
    if type_name in ABSTRACT:
        return ABSTRACT[type_name].possible
    return (type_name,)


def field_definition(type_name: str, field: str) -> Optional[FieldDef]:
    """El campo `field` del tipo `type_name`, o None si no lo tiene."""
    if type_name in ABSTRACT:
        return ABSTRACT[type_name].fields.get(field)
    return OBJECTS[type_name].get(field)


# ------------------------------------------------------------------ #
#  Lo que puede salir mal                                             #
# ------------------------------------------------------------------ #
class QueryRejected(Exception):
    """GitHub no acepta la consulta: no llega a ejecutarla."""


class NotFound(Exception):
    """Lo que se pide no existe: llega null, con un error NOT_FOUND."""


# Un objeto que se da por GraphQL: {«__typename», y cada campo del esquema
# con su valor (o, si el campo lleva argumentos, quien lo calcula)}.
Node = Dict[str, object]
Resolver = Callable[[Dict[str, object]], object]


class RepoData(Protocol):
    """Lo que este módulo usa de un repositorio del GitHub de mentira
    (`fakegithub.FakeRepo`): sus datos, como los da REST."""
    full_name: str
    issues: List[dict]
    pulls: List[dict]
    reviews: Dict[int, List[dict]]
    commits: Dict[int, List[dict]]
    timeline: Dict[int, List[dict]]

    def pull_numbers(self) -> set:
        """Los números que son de un pull request."""

    def item_numbers(self) -> set:
        """Los números de todos los issues y pull requests."""

    def merged(self, number: int) -> bool:
        """¿Es un pull request fusionado?"""

    def timeline_size(self, number: int) -> int:
        """Lo que GitHub cuenta en `totalCount` de su historia."""


# ------------------------------------------------------------------ #
#  Validar                                                            #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class _Entry:
    """Un campo pedido y el tipo en el que se pide (para saber, entre
    dos que llegarían con el mismo nombre, si pueden ir juntos)."""
    parent: str
    field: Field


def _base_type(written: str) -> str:
    """El nombre de un tipo sin lo que lo envuelve: de «[Int!]!», «Int»."""
    return written.strip("[]!")


def _accepts(expected: str, declared: str) -> bool:
    """¿Vale una variable declarada de tipo `declared` donde se espera
    `expected`? Lo mismo, o más estricto (un «Int!» vale por un «Int»)."""
    if expected.endswith("!"):
        return declared.endswith("!") and _accepts(expected[:-1],
                                                   declared[:-1])
    if declared.endswith("!"):
        return _accepts(expected, declared[:-1])
    if expected.startswith("["):
        return declared.startswith("[") and _accepts(expected[1:-1],
                                                     declared[1:-1])
    return expected == declared


def _shown(value: Value) -> str:
    """Un valor, como lo cita un error."""
    if isinstance(value, Variable):
        return "$" + value.name
    if isinstance(value, EnumValue):
        return value.name
    if isinstance(value, list):
        return "[" + ", ".join(_shown(elemento) for elemento in value) + "]"
    if isinstance(value, bool) or value is None:
        return {True: "true", False: "false", None: "null"}[value]
    return repr(value).replace("'", '"')


class _Validator:
    """Las comprobaciones que GitHub hace a una consulta antes de
    ejecutarla. `check` lanza QueryRejected con el primer fallo."""

    def __init__(self, document: Document) -> None:
        self.document = document
        self.fragments: Dict[str, FragmentDefinition] = {}
        self.declared: Dict[str, VariableDefinition] = {}
        self.spread: Set[str] = set()          # fragmentos nombrados
        self.variables_used: Set[str] = set()
        # Cada «{ … }» ya validado, con el tipo de lo que lo lleva: entre
        # sus campos se buscan después los que no pueden ir juntos.
        self.selection_sets: List[Tuple[Sequence[Selection], str]] = []

    def check(self) -> Operation:
        """Valida el documento y devuelve su (única) operación."""
        operacion = self._only_operation()
        self._declare_variables(operacion)
        self._declare_fragments()
        self._no_directives(operacion.directives)
        self._selections(operacion.selections, "Query")
        for fragmento in self.document.fragments:
            self._fragment(fragmento)
        self._fragments_all_used()
        self._no_fragment_cycles()
        self._variables_all_used(operacion)
        for selecciones, tipo in self.selection_sets:
            self._no_conflicts(selecciones, tipo)
        return operacion

    def _only_operation(self) -> Operation:
        if len(self.document.operations) != 1:
            raise QueryRejected("El GitHub de mentira ejecuta documentos "
                                "con UNA operación (este tiene "
                                f"{len(self.document.operations)}).")
        operacion = self.document.operations[0]
        if operacion.kind != "query":
            raise QueryRejected("El GitHub de mentira solo lee: no sabe de "
                                f"«{operacion.kind}».")
        return operacion

    def _no_directives(self, directives: Sequence[object]) -> None:
        if directives:
            raise QueryRejected("El GitHub de mentira no entiende de "
                                "directivas (@…): la app no usa ninguna.")

    # ---- campos ------------------------------------------------------
    def _selections(self, selections: Sequence[Selection], parent: str
                    ) -> None:
        for seleccion in selections:
            if isinstance(seleccion, Field):
                self._field(seleccion, parent)
            elif isinstance(seleccion, FragmentSpread):
                self._spread(seleccion, parent)
            else:
                self._inline(seleccion, parent)
        self.selection_sets.append((selections, parent))

    def _field(self, field: Field, parent: str) -> None:
        self._no_directives(field.directives)
        if field.name == TYPENAME:
            self._arguments(field, FieldDef("String"))
            self._leaf(field, "String")
            return
        definicion = field_definition(parent, field.name)
        if definicion is None:
            if parent in ABSTRACT and not ABSTRACT[parent].fields:
                raise QueryRejected("Selections can't be made directly on "
                                    f"unions (see selections on {parent})")
            raise QueryRejected(f"Field '{field.name}' doesn't exist on "
                                f"type '{parent}'")
        self._arguments(field, definicion)
        if not is_composite(definicion.type):
            self._leaf(field, definicion.type)
            return
        if not field.selections:
            raise QueryRejected(
                f"Field must have selections (field '{field.name}' returns "
                f"{definicion.type} but has no selections. Did you mean "
                f"'{field.name} {{ ... }}'?)")
        self._selections(field.selections, definicion.type)

    def _leaf(self, field: Field, type_name: str) -> None:
        """Un valor suelto no lleva llaves."""
        if field.selections:
            pedido = ", ".join(f'"{s.name}"' for s in field.selections
                               if isinstance(s, Field))
            raise QueryRejected(
                f"Selections can't be made on scalars (field '{field.name}' "
                f"returns {type_name} but has selections [{pedido}])")

    # ---- argumentos --------------------------------------------------
    def _arguments(self, field: Field, definition: FieldDef) -> None:
        dados: Set[str] = set()
        for argumento in field.arguments:
            if argumento.name in dados:
                raise QueryRejected("There can be only one argument named "
                                    f'"{argumento.name}"')
            dados.add(argumento.name)
            esperado = definition.arguments.get(argumento.name)
            if esperado is None:
                raise QueryRejected(f"Field '{field.name}' doesn't accept "
                                    f"argument '{argumento.name}'")
            if not self._fits(argumento.value, esperado):
                raise QueryRejected(
                    f"Argument '{argumento.name}' on Field '{field.name}' "
                    f"has an invalid value ({_shown(argumento.value)}). "
                    f"Expected type '{esperado}'.")
        faltan = [nombre for nombre in definition.required
                  if nombre not in dados]
        if faltan:
            raise QueryRejected(f"Field '{field.name}' is missing required "
                                f"arguments: {', '.join(faltan)}")
        if definition.type.endswith("Connection"):
            self._page_size(field)

    def _fits(self, value: Value, expected: str) -> bool:
        """¿Vale `value` donde el esquema espera algo de tipo `expected`
        («Int!», «[Estado!]»…)? Una variable vale si se declaró de un tipo
        que quepa ahí."""
        if isinstance(value, Variable):
            return self._variable_fits(value.name, expected)
        if expected.endswith("!"):
            return value is not None and self._fits(value, expected[:-1])
        if value is None:
            return True
        if expected.startswith("["):
            # Un valor suelto vale por una lista de uno.
            elementos = value if isinstance(value, list) else [value]
            return all(self._fits(elemento, expected[1:-1])
                       for elemento in elementos)
        if expected in ENUMS:
            return isinstance(value, EnumValue) \
                and value.name in ENUMS[expected]
        clase = INPUT_SCALARS[expected]
        if clase is int:
            # En Python, True es también un int: aquí no vale.
            return isinstance(value, int) and not isinstance(value, bool) \
                and value in INT_RANGE
        return isinstance(value, clase)

    def _variable_fits(self, name: str, expected: str) -> bool:
        self.variables_used.add(name)
        variable = self.declared.get(name)
        if variable is None:
            # Sin declarar: lo dice `_variables_all_used`, con su mensaje.
            return True
        if expected.endswith("!") and not variable.type.endswith("!") \
                and variable.has_default and variable.default is not None:
            # Con un valor por defecto, nunca llegará sin valor.
            expected = expected[:-1]
        return _accepts(expected, variable.type)

    def _page_size(self, field: Field) -> None:
        """GitHub no da una lista sin saber cuántos se piden, ni más de
        100 de una vez."""
        argumentos = dict(field.arguments)
        if "first" not in argumentos and "last" not in argumentos:
            raise QueryRejected(
                "You must provide a `first` or `last` value to properly "
                f"paginate the `{field.name}` connection.")
        for nombre in ("first", "last"):
            cuantos = argumentos.get(nombre)
            if isinstance(cuantos, int) and not 0 <= cuantos <= MAX_PAGE:
                raise QueryRejected(
                    f"Requesting {cuantos} records on the `{field.name}` "
                    f"connection exceeds the `{nombre}` limit of {MAX_PAGE} "
                    "records.")

    # ---- fragmentos --------------------------------------------------
    def _declare_fragments(self) -> None:
        for fragmento in self.document.fragments:
            if fragmento.name in self.fragments:
                raise QueryRejected(f'Fragment name "{fragmento.name}" must '
                                    "be unique")
            self.fragments[fragmento.name] = fragmento

    def _spread(self, spread: FragmentSpread, parent: str) -> None:
        self._no_directives(spread.directives)
        fragmento = self.fragments.get(spread.name)
        if fragmento is None:
            raise QueryRejected(f"Fragment {spread.name} was used, but not "
                                "defined")
        self.spread.add(spread.name)
        self._can_apply(fragmento.type_condition, parent)

    def _inline(self, inline: InlineFragment, parent: str) -> None:
        self._no_directives(inline.directives)
        tipo = inline.type_condition or parent
        self._can_apply(tipo, parent)
        self._selections(inline.selections, tipo)

    def _fragment(self, fragment: FragmentDefinition) -> None:
        """Lo de dentro de un fragmento se valida aunque nadie lo use."""
        self._no_directives(fragment.directives)
        self._known_type(fragment.type_condition)
        self._selections(fragment.selections, fragment.type_condition)

    def _known_type(self, type_name: str) -> None:
        if not is_composite(type_name):
            raise QueryRejected(f"No such type {type_name}, so it can't be "
                                "a fragment condition")

    def _can_apply(self, condition: str, parent: str) -> None:
        """Un fragmento para un tipo solo cabe donde ese tipo puede darse."""
        self._known_type(condition)
        if not set(possible_types(condition)) & set(possible_types(parent)):
            raise QueryRejected(f"Fragment on {condition} can't be spread "
                                f"inside {parent}")

    def _fragments_all_used(self) -> None:
        for nombre in sorted(set(self.fragments) - self.spread):
            raise QueryRejected(f"Fragment {nombre} was defined, but not "
                                "used")

    def _no_fragment_cycles(self) -> None:
        """Un fragmento no puede acabar nombrándose a sí mismo."""
        for nombre in self.fragments:
            if nombre in self._spreads_within(nombre, set()):
                raise QueryRejected(f"Fragment {nombre} contains an "
                                    "infinite loop")

    def _spreads_within(self, name: str, seen: Set[str]) -> Set[str]:
        """Los fragmentos que `name` nombra, directamente o a través de
        otros (`seen`: los ya recorridos, para no dar vueltas)."""
        nombrados: Set[str] = set()
        for spread in _spreads(self.fragments[name].selections):
            nombrados.add(spread)
            if spread not in seen and spread in self.fragments:
                seen.add(spread)
                nombrados |= self._spreads_within(spread, seen)
        return nombrados

    # ---- variables ---------------------------------------------------
    def _declare_variables(self, operation: Operation) -> None:
        for variable in operation.variables:
            if variable.name in self.declared:
                raise QueryRejected("There can only be one variable named "
                                    f'"{variable.name}"')
            self._no_directives(variable.directives)
            tipo = _base_type(variable.type)
            if tipo not in INPUT_SCALARS and tipo not in ENUMS:
                raise QueryRejected(f"{tipo} isn't a defined input type "
                                    f"(on ${variable.name})")
            if variable.has_default \
                    and not self._fits(variable.default, variable.type):
                raise QueryRejected(
                    f"Default value for ${variable.name} doesn't match type "
                    f"{variable.type}")
            self.declared[variable.name] = variable

    def _variables_all_used(self, operation: Operation) -> None:
        nombre = operation.name or "anonymous query"
        for variable in sorted(self.variables_used - set(self.declared)):
            raise QueryRejected(f"Variable ${variable} is used by {nombre} "
                                "but not declared")
        for variable in sorted(set(self.declared) - self.variables_used):
            raise QueryRejected(f"Variable ${variable} is declared by "
                                f"{nombre} but not used")

    # ---- campos que llegarían con el mismo nombre ------------------------
    def _entries(self, selections: Sequence[Selection], parent: str,
                 seen: FrozenSet[str] = frozenset()) -> List[_Entry]:
        """Todos los campos de un «{ … }», con los de sus fragmentos (sean
        del tipo que sean: se valida sin saber cuál se dará)."""
        entradas: List[_Entry] = []
        for seleccion in selections:
            if isinstance(seleccion, Field):
                entradas.append(_Entry(parent, seleccion))
            elif isinstance(seleccion, InlineFragment):
                entradas += self._entries(seleccion.selections,
                                          seleccion.type_condition or parent,
                                          seen)
            elif seleccion.name not in seen:
                fragmento = self.fragments[seleccion.name]
                entradas += self._entries(fragmento.selections,
                                          fragmento.type_condition,
                                          seen | {seleccion.name})
        return entradas

    def _no_conflicts(self, selections: Sequence[Selection], parent: str
                      ) -> None:
        """Dos campos de un mismo «{ … }» que llegarían con el mismo
        nombre tienen que poder ir juntos."""
        entradas = self._entries(selections, parent)
        for una, otra in itertools.combinations(entradas, 2):
            if una.field.response_name == otra.field.response_name:
                self._can_merge(una, otra, exclusive=False)

    def _type_of(self, entry: _Entry) -> str:
        if entry.field.name == TYPENAME:
            return "String"
        definicion = field_definition(entry.parent, entry.field.name)
        if definicion is None:
            raise AssertionError("un campo sin validar: "
                                 f"{entry.parent}.{entry.field.name}")
        return definicion.type

    def _can_merge(self, one: _Entry, other: _Entry, exclusive: bool
                   ) -> None:
        """Las reglas de GraphQL para dos campos con el mismo nombre de
        respuesta. Si pueden darse a la vez (no son de dos tipos de objeto
        distintos, `exclusive`), tienen que ser el mismo campo con los
        mismos argumentos. En cualquier caso, si son valores sueltos han
        de ser del MISMO tipo; si no, lo mismo para lo que piden dentro."""
        nombre = one.field.response_name
        final = (" Use different aliases on the fields to fetch both if "
                 "this was intentional.")
        exclusive = exclusive or (one.parent != other.parent
                                  and one.parent in OBJECTS
                                  and other.parent in OBJECTS)
        if not exclusive and one.field.name != other.field.name:
            raise QueryRejected(
                f"Fields '{nombre}' conflict because '{one.field.name}' and "
                f"'{other.field.name}' are different fields." + final)
        if not exclusive and dict(one.field.arguments) \
                != dict(other.field.arguments):
            raise QueryRejected(f"Fields '{nombre}' conflict because they "
                                "have differing arguments." + final)
        tipos = (self._type_of(one), self._type_of(other))
        if not is_composite(tipos[0]) or not is_composite(tipos[1]):
            if tipos[0] != tipos[1]:
                raise QueryRejected(
                    f"Fields '{nombre}' conflict because they return "
                    f"conflicting types '{tipos[0]}' and '{tipos[1]}'."
                    + final)
            return
        for una in self._entries(one.field.selections, tipos[0]):
            for otra in self._entries(other.field.selections, tipos[1]):
                if una.field.response_name == otra.field.response_name:
                    self._can_merge(una, otra, exclusive)


def _spreads(selections: Sequence[Selection]) -> Iterator[str]:
    """Los nombres de los fragmentos que se nombran en una selección, a
    cualquier profundidad."""
    for seleccion in selections:
        if isinstance(seleccion, FragmentSpread):
            yield seleccion.name
        else:
            yield from _spreads(seleccion.selections)


# ------------------------------------------------------------------ #
#  Ejecutar                                                           #
# ------------------------------------------------------------------ #
class _Executor:
    """Da de cada objeto lo que la consulta pide de él, y nada más."""

    def __init__(self, document: Document, variables: Dict[str, object]
                 ) -> None:
        self.fragments = {fragmento.name: fragmento
                          for fragmento in document.fragments}
        self.variables = variables
        self.errors: List[Dict[str, object]] = []

    def complete(self, value: object, selections: Sequence[Selection],
                 path: List[object]) -> object:
        """`value` como llega en la respuesta: de un objeto, los campos
        pedidos; de una lista, cada elemento; lo demás, tal cual."""
        if isinstance(value, list):
            return [self.complete(elemento, selections, path + [posicion])
                    for posicion, elemento in enumerate(value)]
        if not isinstance(value, dict) or not selections:
            return value
        respuesta: Dict[str, object] = {}
        for nombre, campos in self._collect(value, selections).items():
            respuesta[nombre] = self._resolve(value, campos, path + [nombre])
        return respuesta

    def _collect(self, node: Node, selections: Sequence[Selection]
                 ) -> Dict[str, List[Field]]:
        """Los campos que tocan a `node` (los de los fragmentos, solo si
        son para su tipo), por nombre de respuesta y en el orden pedido."""
        campos: Dict[str, List[Field]] = {}
        for seleccion in selections:
            if isinstance(seleccion, Field):
                campos.setdefault(seleccion.response_name,
                                  []).append(seleccion)
                continue
            if isinstance(seleccion, FragmentSpread):
                fragmento = self.fragments[seleccion.name]
                condicion, dentro = fragmento.type_condition, \
                    fragmento.selections
            else:
                condicion, dentro = seleccion.type_condition, \
                    seleccion.selections
            if condicion and node[TYPENAME] not in possible_types(condicion):
                continue
            for nombre, mas in self._collect(node, dentro).items():
                campos.setdefault(nombre, []).extend(mas)
        return campos

    def _resolve(self, node: Node, fields: Sequence[Field],
                 path: List[object]) -> object:
        campo = fields[0]
        if campo.name == TYPENAME:
            return node[TYPENAME]
        valor = node[campo.name]
        if callable(valor):
            try:
                valor = valor(self._argument_values(campo))
            except NotFound as error:
                self.errors.append({"type": "NOT_FOUND", "path": path,
                                    "message": str(error)})
                return None
        dentro: List[Selection] = []
        for pedido in fields:
            dentro.extend(pedido.selections)
        return self.complete(valor, dentro, path)

    def _argument_values(self, field: Field) -> Dict[str, object]:
        return {argumento.name: self._plain(argumento.value)
                for argumento in field.arguments}

    def _plain(self, value: Value) -> object:
        """Un valor de la consulta como dato: la variable, con lo que
        vale; el enumerado, con su nombre."""
        if isinstance(value, Variable):
            return self.variables.get(value.name)
        if isinstance(value, EnumValue):
            return value.name
        if isinstance(value, list):
            return [self._plain(elemento) for elemento in value]
        if isinstance(value, dict):
            return {nombre: self._plain(elemento)
                    for nombre, elemento in value.items()}
        return value


def _variable_values(operation: Operation, given: object
                     ) -> Dict[str, object]:
    """Lo que vale cada variable declarada: lo que se mandó o, si no, su
    valor por defecto. Una obligatoria («Tipo!») sin valor rechaza la
    consulta."""
    dadas = given if isinstance(given, dict) else {}
    valores: Dict[str, object] = {}
    for variable in operation.variables:
        valor = dadas.get(variable.name)
        if valor is None and variable.has_default:
            valor = variable.default
        if valor is None and variable.type.endswith("!"):
            raise QueryRejected(f"Variable ${variable.name} of type "
                                f"{variable.type} was provided invalid value")
        valores[variable.name] = valor
    return valores


# ------------------------------------------------------------------ #
#  Los datos de REST, como los da GraphQL                             #
# ------------------------------------------------------------------ #
def _object(type_name: str, **fields: object) -> Node:
    """Un objeto del tipo `type_name` con esos campos; los demás de su
    tipo, sin valor (null). Un campo que el esquema no tiene es un error
    del GitHub de mentira, no de la consulta."""
    sobran = set(fields) - set(OBJECTS[type_name])
    if sobran:
        raise KeyError(f"{type_name} no tiene {sorted(sobran)} en el "
                       "esquema del GitHub de mentira")
    nodo: Node = {TYPENAME: type_name}
    nodo.update({nombre: None for nombre in OBJECTS[type_name]})
    nodo.update(fields)
    return nodo


def _actor(user: object) -> Optional[Node]:
    """Un usuario de REST como «Actor»: GraphQL llama a los bots sin
    «[bot]». None si la cuenta ya no existe."""
    if not isinstance(user, dict) or not user.get("login"):
        return None
    login = str(user["login"])
    tipo = str(user.get("type") or "User")
    if tipo == "Bot" and login.endswith("[bot]"):
        login = login[:-len("[bot]")]
    return _object(tipo, login=login)


def _review(review: Dict[str, object]) -> Node:
    """Una revisión. Su id va en `fullDatabaseId`, un BigInt: GitHub lo
    manda como TEXTO, porque no cabe en un Int de GraphQL (32 bits)."""
    ident = review.get("id")
    commit = review.get("commit_id")
    return _object(
        "PullRequestReview",
        fullDatabaseId=None if ident is None else str(ident),
        state=review.get("state"), body=review.get("body") or "",
        submittedAt=review.get("submitted_at"), url=review.get("html_url"),
        authorAssociation=review.get("author_association"),
        author=_actor(review.get("user")),
        commit=_object("Commit", oid=commit) if commit else None)


def _commit(raw: Dict[str, object]) -> Node:
    """Un commit de un pull request. GraphQL solo enlaza la cuenta de su
    autor si es de una PERSONA (REST enlaza también la de un bot)."""
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    autor = commit.get("author") if isinstance(commit.get("author"), dict) \
        else {}
    committer = commit.get("committer") \
        if isinstance(commit.get("committer"), dict) else {}
    quien = raw.get("author")
    es_persona = isinstance(quien, dict) \
        and quien.get("type", "User") == "User"
    return _object("PullRequestCommit", commit=_object(
        "Commit", oid=raw.get("sha"), message=commit.get("message"),
        committedDate=committer.get("date"), authoredDate=autor.get("date"),
        author=_object(
            "GitActor", name=autor.get("name"), email=autor.get("email"),
            user=_object("User", login=quien["login"]) if es_persona
            else None)))


def _page(type_name: str, items: List[Node], arguments: Dict[str, object],
          cap: int, total: Optional[int] = None) -> Node:
    """Una lista paginada como la da GitHub: los `first` primeros (o los
    que quepan en `cap`), y `pageInfo.hasNextPage` dice si quedaron más.
    `totalCount`, lo que diga `total` (en una historia, TODO lo que pasó
    en ella, se pida lo que se pida: ver `timeline_size`)."""
    pedidos = arguments.get("first")
    no_sabe = sorted(set(arguments) - {"first"})
    if not isinstance(pedidos, int) or no_sabe:
        raise QueryRejected("El GitHub de mentira solo sabe dar los «first» "
                            f"primeros de una lista (no sabe de {no_sabe}).")
    nodos = items[:min(pedidos, cap)]
    pagina = _object("PageInfo", hasNextPage=len(items) > len(nodos),
                     hasPreviousPage=False)
    conexion = _object(type_name, nodes=nodos, pageInfo=pagina,
                       totalCount=len(items) if total is None else total)
    if "filteredCount" in OBJECTS[type_name]:
        conexion.update(filteredCount=len(items), pageCount=len(nodos))
    return conexion


class _Repository:
    """Un repositorio del GitHub de mentira (con sus datos como los da
    REST), visto por GraphQL."""

    def __init__(self, repo: RepoData, cap: int) -> None:
        self.repo = repo
        self.cap = cap

    def node(self) -> Node:
        return _object("Repository", nameWithOwner=self.repo.full_name,
                       pullRequest=self._pull_request,
                       issueOrPullRequest=self._issue_or_pull_request)

    # ---- por su número -------------------------------------------------
    def _pull_request(self, arguments: Dict[str, object]) -> Node:
        numero = arguments.get("number")
        if numero not in self.repo.pull_numbers():
            raise NotFound("Could not resolve to a PullRequest with the "
                           f"number of {numero}.")
        return self._subject(int(numero))

    def _issue_or_pull_request(self, arguments: Dict[str, object]) -> Node:
        numero = arguments.get("number")
        if numero not in self.repo.item_numbers():
            raise NotFound("Could not resolve to an issue or pull request "
                           f"with the number of {numero}.")
        return self._subject(int(numero))

    def _subject(self, number: int) -> Node:
        """El issue o el pull request `number`, con lo suyo."""
        aqui = _object("Repository", nameWithOwner=self.repo.full_name)
        datos = self._listed(number)
        if number not in self.repo.pull_numbers():
            return _object(
                "Issue", number=number, title=datos.get("title"),
                state=str(datos.get("state") or "open").upper(),
                repository=aqui,
                timelineItems=self._timeline("IssueTimelineItemsConnection",
                                             number))
        estado = "MERGED" if self.repo.merged(number) \
            else str(datos.get("state") or "open").upper()
        return _object(
            "PullRequest", number=number, title=datos.get("title"),
            state=estado, repository=aqui,
            reviews=lambda arguments: _page(
                "PullRequestReviewConnection",
                [_review(r) for r in self.repo.reviews.get(number, [])],
                arguments, self.cap),
            commits=lambda arguments: _page(
                "PullRequestCommitConnection",
                [_commit(c) for c in self.repo.commits.get(number, [])],
                arguments, self.cap),
            timelineItems=self._timeline(
                "PullRequestTimelineItemsConnection", number))

    def _listed(self, number: int) -> Dict[str, object]:
        """Lo que dicen de `number` los listados (título, estado)."""
        for listado in (self.repo.pulls, self.repo.issues):
            for datos in listado:
                if datos.get("number") == number:
                    return datos
        return {}

    # ---- su historia ---------------------------------------------------
    def _timeline(self, type_name: str, number: int) -> Resolver:
        def historia(arguments: Dict[str, object]) -> Node:
            cosas = [self._timeline_item(evento)
                     for evento in self.repo.timeline.get(number, [])]
            pedidos = arguments.pop("itemTypes", None)
            if isinstance(pedidos, str):
                pedidos = [pedidos]            # un valor suelto: lista de uno
            if pedidos is not None:
                cosas = [cosa for cosa in cosas
                         if item_type(str(cosa[TYPENAME])) in pedidos]
            return _page(type_name, cosas, arguments, self.cap,
                         total=self.repo.timeline_size(number))
        return historia

    def _timeline_item(self, event: Dict[str, object]) -> Node:
        tipo = TIMELINE_TYPES[str(event.get("event"))]
        if tipo != "CrossReferencedEvent":
            return _object(tipo, createdAt=event.get("created_at"))
        return _object("CrossReferencedEvent",
                       createdAt=event.get("created_at"),
                       referencedAt=event.get("created_at"),
                       actor=_actor(event.get("actor")),
                       source=self._source(event))

    def _source(self, event: Dict[str, object]) -> Node:
        """Desde dónde se mencionó. Un pull request fusionado es «MERGED»
        en GraphQL (en REST, «closed»)."""
        origen = event.get("source") if isinstance(event.get("source"),
                                                   dict) else {}
        issue = origen.get("issue") if isinstance(origen.get("issue"), dict) \
            else {}
        es_pr = isinstance(issue.get("pull_request"), dict)
        repositorio = issue.get("repository") \
            if isinstance(issue.get("repository"), dict) else {}
        donde = repositorio.get("full_name")
        estado = str(issue.get("state") or "").upper()
        if es_pr and donde == self.repo.full_name \
                and self.repo.merged(issue.get("number")):
            estado = "MERGED"
        return _object("PullRequest" if es_pr else "Issue",
                       number=issue.get("number"), title=issue.get("title"),
                       state=estado,
                       repository=_object("Repository", nameWithOwner=donde))


def _root(repositories: Mapping[str, RepoData], cap: int) -> Node:
    """Por dónde empieza toda consulta: `repository(owner:, name:)`."""
    def repository(arguments: Dict[str, object]) -> Node:
        nombre = f"{arguments.get('owner')}/{arguments.get('name')}"
        repo = repositories.get(nombre.lower())
        if repo is None:
            raise NotFound("Could not resolve to a Repository with the "
                           f"name '{nombre}'.")
        return _Repository(repo, cap).node()
    return _object("Query", repository=repository)


# ------------------------------------------------------------------ #
#  La respuesta                                                       #
# ------------------------------------------------------------------ #
def _rejected(message: str) -> Dict[str, object]:
    """Como responde GitHub a una consulta que no acepta: sin «data»."""
    return {"errors": [{"message": message}]}


def respond(query: str, variables: object,
            repositories: Mapping[str, RepoData], cap: int = MAX_PAGE
            ) -> Dict[str, object]:
    """Lo que responde GitHub a `query`.

    `repositories`: los del GitHub de mentira, por «dueño/nombre» en
    minúsculas. `cap`: los nodos que da como mucho cada lista (menos de
    100, para forzar «no cabe» con pocos datos)."""
    try:
        documento = parse(query)
        operacion = _Validator(documento).check()
        ejecutor = _Executor(documento,
                             _variable_values(operacion, variables))
        data = ejecutor.complete(_root(repositories, cap),
                                 operacion.selections, [])
    except GraphQLSyntaxError as error:
        return _rejected(str(error))
    except QueryRejected as error:
        return _rejected(str(error))
    respuesta: Dict[str, object] = {"data": data}
    if ejecutor.errors:
        respuesta["errors"] = ejecutor.errors
    return respuesta
