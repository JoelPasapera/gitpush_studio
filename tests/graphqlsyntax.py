# -*- coding: utf-8 -*-
"""La sintaxis de GraphQL, para las pruebas: el GitHub de mentira lee con
esto cada consulta, igual que el de verdad.

Hasta la 3.9.4 el GitHub de mentira leía las consultas con expresiones
regulares, y una llave sin cerrar en la parte de las menciones (desde la
3.6.0) pasó todas las pruebas. En GitHub, cada consulta con menciones
volvía rechazada («Expected NAME, actual: (none)») y la descarga entera
iba uno a uno por REST, muchísimo más lenta.

Sigue la sección 2 («Language») de la especificación de GraphQL (octubre
de 2021) en todo lo que puede llevar un documento de consultas:
operaciones con sus variables, selecciones, campos con alias y
argumentos, fragmentos con nombre y en línea, directivas y todos los
valores (números, textos, listas, objetos, variables y enumerados). No
conoce el esquema de GitHub: dice si el texto está bien escrito y qué
pide (qué existe y qué no, lo sabe `tests.fakegraphql`).

    parse(texto)          el árbol de la consulta (`Document`): sus
                          operaciones y fragmentos, y de cada campo su
                          alias, sus argumentos y lo que pide dentro
    syntax_error(texto)   None si está bien escrito; si no, el porqué,
                          con la forma de los errores de GitHub:
                          «Expected NAME, actual: (none) ("") at [1, 504]»
    check(texto)          lo mismo, lanzando GraphQLSyntaxError
    tokenize(texto)       las piezas del texto (`Token`), en orden

Lo de fuera de un documento de consultas (definiciones de tipos, de
esquemas…) no lo admite: la app nunca lo manda.
"""

import json
import re
from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Tuple, Union

# Las clases de pieza, con nombres como los de los errores de GitHub.
NAME = "NAME"
INT = "INT"
FLOAT = "FLOAT"
STRING = "STRING"
ELLIPSIS = "ELLIPSIS"
PUNCTUATORS = {
    "!": "BANG", "$": "VAR_SIGN", "&": "AMP", "(": "LPAREN",
    ")": "RPAREN", ":": "COLON", "=": "EQUALS", "@": "DIR_SIGN",
    "[": "LBRACKET", "]": "RBRACKET", "{": "LCURLY", "|": "PIPE",
    "}": "RCURLY"}
OPERATION_TYPES = ("query", "mutation", "subscription")

# Lo que no cuenta entre pieza y pieza: espacios, saltos de línea, comas
# (en GraphQL son solo separadores) y comentarios hasta el final de línea.
_IGNORED = re.compile(r"(?:[\ufeff \t\r\n,]|#[^\n\r]*)+")
_NAME = re.compile(r"[_A-Za-z][_0-9A-Za-z]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
# Lo que no puede ir pegado detrás de un número: otra cifra («01» no es
# un número), un punto («1.») o el principio de un nombre («1a»).
_AFTER_NUMBER = re.compile(r"[0-9._A-Za-z]")
_DIGITS = "0123456789"
# Lo de dentro de un texto entre comillas: en una sola línea y, tras «\»,
# solo los escapes que existen (\" \\ \/ \b \f \n \r \t, \uXXXX y \u{X…}).
# Se para donde algo ya no vale: allí debe estar la comilla de cierre.
_STRING_CHARACTERS = re.compile(
    r'(?:[^"\\\n\r]|\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4}|u\{[0-9A-Fa-f]+\}))*')
# Los escapes de un texto ya leído, de izquierda a derecha: así «\\u0041»
# es una barra seguida de «u0041», no un escape.
_ESCAPE = re.compile(r"\\(?:u\{([0-9A-Fa-f]+)\}|u([0-9A-Fa-f]{4})|.)")
# Un texto de bloque («"""…"""») puede tener saltos de línea; dentro, solo
# «\"""» es especial. Una «\» que empieza «\"""» no vale como carácter
# suelto: si valiera, «\"""» podría leerse como «\» más el cierre.
_BLOCK_STRING = re.compile(r'"""(?:\\"""|(?!\\""")(?!""")[\s\S])*"""')
# Lo que puede nombrar un «\u»: un carácter Unicode de verdad. Las dos
# mitades de un par sustituto («\uD83D\uDE00») solo valen juntas.
_MAX_CODE_POINT = 0x10FFFF
_LEADING_SURROGATES = range(0xD800, 0xDC00)
_TRAILING_SURROGATES = range(0xDC00, 0xE000)
# Lo que vale cada escape de una letra («\n» es un salto de línea).
_SIMPLE_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f",
                   "n": "\n", "r": "\r", "t": "\t"}
# Los fines de línea de un texto de bloque, y sus blancos de sangría.
_LINE_END = re.compile(r"\r\n|\n|\r")
_BLANKS = " \t"
# Los nombres que, como valor, no son un enumerado.
_NAMED_VALUES = {"true": True, "false": False, "null": None}


class Token(NamedTuple):
    """Una pieza del texto y dónde empieza (línea y columna, desde 1)."""
    kind: str
    value: str
    line: int
    column: int


class GraphQLSyntaxError(ValueError):
    """El texto no es GraphQL bien escrito."""


# ------------------------------------------------------------------ #
#  Las piezas                                                         #
# ------------------------------------------------------------------ #
class _Cursor:
    """Por dónde va la lectura del texto, con su línea y su columna."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.line = 1
        self.line_start = 0

    @property
    def column(self) -> int:
        return self.pos - self.line_start + 1

    def advance(self, end: int) -> None:
        """Pasa hasta `end`, contando los saltos de línea del camino."""
        trozo = self.text[self.pos:end]
        saltos = trozo.count("\n")
        if saltos:
            self.line += saltos
            self.line_start = self.pos + trozo.rindex("\n") + 1
        self.pos = end


def tokenize(text: str) -> List[Token]:
    """Las piezas del texto, en orden. GraphQLSyntaxError si hay algo que
    no es ninguna pieza (un carácter extraño, un texto sin cerrar…)."""
    cursor = _Cursor(text)
    piezas: List[Token] = []
    while True:
        ignorado = _IGNORED.match(text, cursor.pos)
        if ignorado:
            cursor.advance(ignorado.end())
        if cursor.pos >= len(text):
            return piezas
        piezas.append(_next_token(cursor))


def _next_token(cursor: _Cursor) -> Token:
    """La pieza que empieza donde está el cursor (y lo pasa)."""
    text = cursor.text
    inicio = cursor.pos
    if text.startswith("...", inicio):
        return _take(cursor, ELLIPSIS, inicio + 3)
    caracter = text[inicio]
    if caracter in PUNCTUATORS:
        return _take(cursor, PUNCTUATORS[caracter], inicio + 1)
    if text.startswith('"""', inicio):
        return _block_string_token(cursor)
    if caracter == '"':
        return _string_token(cursor)
    nombre = _NAME.match(text, inicio)
    if nombre is not None:
        return _take(cursor, NAME, nombre.end())
    if caracter == "-" or caracter in _DIGITS:
        return _number_token(cursor)
    raise _error_here(cursor, f"Unexpected character {json.dumps(caracter)}")


def _take(cursor: _Cursor, kind: str, end: int) -> Token:
    """La pieza de clase `kind` desde el cursor hasta `end` (y lo pasa)."""
    pieza = Token(kind, cursor.text[cursor.pos:end], cursor.line,
                  cursor.column)
    cursor.advance(end)
    return pieza


def _error_here(cursor: _Cursor, problem: str) -> GraphQLSyntaxError:
    """El error `problem`, señalando donde está el cursor."""
    return GraphQLSyntaxError(f"{problem} at [{cursor.line}, "
                              f"{cursor.column}]")


def _number_token(cursor: _Cursor) -> Token:
    """Un número entero (INT) o con decimales o exponente (FLOAT)."""
    numero = _NUMBER.match(cursor.text, cursor.pos)
    if numero is None or _AFTER_NUMBER.match(cursor.text, numero.end()):
        raise _error_here(cursor, "Invalid number")
    con_decimales = numero.group(1) is not None or numero.group(2) is not None
    return _take(cursor, FLOAT if con_decimales else INT, numero.end())


def _string_token(cursor: _Cursor) -> Token:
    """Un texto entre comillas. Si está mal, dice dónde: el escape que no
    existe, o la comilla de apertura de un texto sin cerrar."""
    caracteres = _STRING_CHARACTERS.match(cursor.text, cursor.pos + 1)
    # El patrón admite cero caracteres, así que siempre encuentra algo.
    fin = caracteres.end() if caracteres is not None else cursor.pos + 1
    detras = cursor.text[fin:fin + 1]
    if detras == "\\":
        # Un texto es de una sola línea: la columna es la del cursor más
        # lo que se ha avanzado.
        columna = cursor.column + (fin - cursor.pos)
        raise GraphQLSyntaxError(f"Invalid escape sequence at "
                                 f"[{cursor.line}, {columna}]")
    if detras != '"':
        raise _error_here(cursor, "Unterminated string")
    if not _valid_unicode_escapes(cursor.text[cursor.pos:fin + 1]):
        raise _error_here(cursor, "Invalid Unicode escape sequence")
    return _take(cursor, STRING, fin + 1)


def _block_string_token(cursor: _Cursor) -> Token:
    """Un texto de bloque: entre tres comillas a cada lado, y puede ocupar
    varias líneas."""
    bloque = _BLOCK_STRING.match(cursor.text, cursor.pos)
    if bloque is None:
        raise _error_here(cursor, "Unterminated string")
    return _take(cursor, STRING, bloque.end())


def _is_surrogate(point: int) -> bool:
    return point in _LEADING_SURROGATES or point in _TRAILING_SURROGATES


def _valid_unicode_escapes(literal: str) -> bool:
    """¿Nombra cada «\\u» de un texto (ya leído por `_string_token`) un
    carácter Unicode de verdad? Con llaves, hasta U+10FFFF y nunca un
    sustituto; con cuatro cifras, un sustituto solo vale como primera
    mitad de un par pegado a su segunda mitad («\\uD83D\\uDE00»)."""
    escapes = list(_ESCAPE.finditer(literal))
    posicion = 0
    while posicion < len(escapes):
        escape = escapes[posicion]
        posicion += 1
        con_llaves, cuatro_cifras = escape.group(1), escape.group(2)
        if con_llaves is not None:
            punto = int(con_llaves, 16)
            if punto > _MAX_CODE_POINT or _is_surrogate(punto):
                return False
            continue
        if cuatro_cifras is None:
            continue                       # \n, \t, \" y los demás
        unidad = int(cuatro_cifras, 16)
        if unidad in _TRAILING_SURROGATES:
            return False
        if unidad in _LEADING_SURROGATES:
            if not _is_pair_end(escapes, posicion, escape.end()):
                return False
            posicion += 1                  # la segunda mitad ya está vista
    return True


def _is_pair_end(escapes: List["re.Match[str]"], index: int,
                 end: int) -> bool:
    """¿Es `escapes[index]` la segunda mitad de un par sustituto, pegada
    (empieza en `end`) a la primera?"""
    if index >= len(escapes):
        return False
    siguiente = escapes[index]
    cuatro_cifras = siguiente.group(2)
    return siguiente.start() == end and cuatro_cifras is not None \
        and int(cuatro_cifras, 16) in _TRAILING_SURROGATES


# ------------------------------------------------------------------ #
#  El árbol de una consulta                                           #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class Variable:
    """«$nombre», donde va un valor."""
    name: str


@dataclass(frozen=True)
class EnumValue:
    """Un valor de enumerado: un nombre suelto («CROSS_REFERENCED_EVENT»)."""
    name: str


# Un valor ya leído: None, bool, int, float, str (un texto, ya sin
# comillas ni escapes), Variable, EnumValue, o una lista o un diccionario
# de valores.
Value = object


class Argument(NamedTuple):
    """«nombre: valor» de un campo o de una directiva."""
    name: str
    value: Value


@dataclass(frozen=True)
class Directive:
    """«@nombre(argumentos)»."""
    name: str
    arguments: Tuple[Argument, ...]


@dataclass(frozen=True)
class Field:
    """Un campo pedido: «alias: nombre(argumentos) { lo de dentro }»."""
    name: str
    alias: str                                 # "" si no lleva
    arguments: Tuple[Argument, ...]
    directives: Tuple[Directive, ...]
    selections: Tuple["Selection", ...]        # () si no pide nada dentro

    @property
    def response_name(self) -> str:
        """Con qué nombre llega en la respuesta: el alias, si lo lleva;
        si no, el del campo."""
        return self.alias or self.name


@dataclass(frozen=True)
class FragmentSpread:
    """«...Nombre»: ahí van los campos de ese fragmento."""
    name: str
    directives: Tuple[Directive, ...]


@dataclass(frozen=True)
class InlineFragment:
    """«... on Tipo { … }»: campos solo para ese tipo (sin «on Tipo»,
    para el que sea)."""
    type_condition: str                        # "" si no lleva
    directives: Tuple[Directive, ...]
    selections: Tuple["Selection", ...]


Selection = Union[Field, FragmentSpread, InlineFragment]


@dataclass(frozen=True)
class VariableDefinition:
    """«$nombre: Tipo = valor» de una operación."""
    name: str
    type: str                                  # como se escribe: «[Int!]!»
    has_default: bool
    default: Value                             # None si no lleva
    directives: Tuple[Directive, ...]


@dataclass(frozen=True)
class Operation:
    """«query Nombre($variables) { … }»; «{ … }» a secas es una query sin
    nombre."""
    kind: str                                  # query, mutation, subscription
    name: str                                  # "" si no lleva
    variables: Tuple[VariableDefinition, ...]
    directives: Tuple[Directive, ...]
    selections: Tuple[Selection, ...]


@dataclass(frozen=True)
class FragmentDefinition:
    """«fragment Nombre on Tipo { … }»."""
    name: str
    type_condition: str
    directives: Tuple[Directive, ...]
    selections: Tuple[Selection, ...]


@dataclass(frozen=True)
class Document:
    """Una consulta entera: sus operaciones y sus fragmentos, en el orden
    en que se escribieron."""
    operations: Tuple[Operation, ...]
    fragments: Tuple[FragmentDefinition, ...]


# ------------------------------------------------------------------ #
#  Lo que vale un texto                                               #
# ------------------------------------------------------------------ #
def string_value(literal: str) -> str:
    """El texto que nombra una pieza STRING (con sus comillas): sin ellas
    y con cada escape convertido en su carácter."""
    if literal.startswith('"""'):
        return _block_string_value(literal[3:-3])
    cuerpo = literal[1:-1]
    escapes = list(_ESCAPE.finditer(cuerpo))
    partes: List[str] = []
    leido = 0
    posicion = 0
    while posicion < len(escapes):
        escape = escapes[posicion]
        partes.append(cuerpo[leido:escape.start()])
        con_llaves, cuatro_cifras = escape.group(1), escape.group(2)
        if con_llaves is not None:
            partes.append(chr(int(con_llaves, 16)))
        elif cuatro_cifras is None:
            partes.append(_SIMPLE_ESCAPES[escape.group()[1]])
        elif int(cuatro_cifras, 16) in _LEADING_SURROGATES:
            # Las dos mitades de un par nombran UN carácter.
            posicion += 1
            escape = escapes[posicion]
            partes.append(_from_surrogates(int(cuatro_cifras, 16),
                                           int(escape.group(2), 16)))
        else:
            partes.append(chr(int(cuatro_cifras, 16)))
        leido = escape.end()
        posicion += 1
    partes.append(cuerpo[leido:])
    return "".join(partes)


def _from_surrogates(leading: int, trailing: int) -> str:
    """El carácter que nombran las dos mitades de un par sustituto."""
    return chr(0x10000 + ((leading - 0xD800) << 10) + (trailing - 0xDC00))


def _block_string_value(raw: str) -> str:
    """Lo que vale un texto de bloque (lo de entre las tres comillas),
    según la especificación: sin la sangría común de sus líneas (la
    primera no cuenta) y sin las líneas en blanco del principio y del
    final. Dentro, «\\\"\"\"» son tres comillas."""
    lineas = _LINE_END.split(raw.replace('\\"""', '"""'))
    sangrias = [len(linea) - len(linea.lstrip(_BLANKS))
                for linea in lineas[1:] if linea.strip(_BLANKS)]
    comun = min(sangrias) if sangrias else 0
    lineas = lineas[:1] + [linea[comun:] for linea in lineas[1:]]
    while lineas and not lineas[0].strip(_BLANKS):
        lineas.pop(0)
    while lineas and not lineas[-1].strip(_BLANKS):
        lineas.pop()
    return "\n".join(lineas)


# ------------------------------------------------------------------ #
#  La gramática                                                       #
# ------------------------------------------------------------------ #
class _Parser:
    """Descenso recursivo por la gramática de la especificación: un
    método por regla, que consume sus piezas o lanza GraphQLSyntaxError
    con lo que esperaba y lo que encontró."""

    def __init__(self, tokens: List[Token], end: Tuple[int, int]) -> None:
        self.tokens = tokens
        self.index = 0
        # Dónde acaba el texto: allí se señala lo que falta al final.
        self.end = end

    # ---- mirar y consumir ------------------------------------------
    def peek(self) -> Optional[Token]:
        if self.index < len(self.tokens):
            return self.tokens[self.index]
        return None

    def at(self, kind: str, value: Optional[str] = None) -> bool:
        pieza = self.peek()
        if pieza is None or pieza.kind != kind:
            return False
        return value is None or pieza.value == value

    def expect(self, kind: str, value: Optional[str] = None) -> Token:
        if not self.at(kind, value):
            raise self.error(json.dumps(value) if value else kind)
        pieza = self.tokens[self.index]
        self.index += 1
        return pieza

    def error(self, expected: str) -> GraphQLSyntaxError:
        """Lo que se esperaba y lo que hay, como lo dice GitHub."""
        pieza = self.peek()
        if pieza is None:
            linea, columna = self.end
            return GraphQLSyntaxError(f"Expected {expected}, actual: (none) "
                                      f'("") at [{linea}, {columna}]')
        return GraphQLSyntaxError(
            f"Expected {expected}, actual: {pieza.kind} "
            f"({json.dumps(pieza.value)}) at [{pieza.line}, {pieza.column}]")

    # ---- documento ---------------------------------------------------
    def document(self) -> Document:
        if self.peek() is None:
            raise self.error("a definition")
        operaciones: List[Operation] = []
        fragmentos: List[FragmentDefinition] = []
        while self.peek() is not None:
            definicion = self.definition()
            if isinstance(definicion, Operation):
                operaciones.append(definicion)
            else:
                fragmentos.append(definicion)
        return Document(tuple(operaciones), tuple(fragmentos))

    def definition(self) -> Union[Operation, FragmentDefinition]:
        if self.at("LCURLY"):
            return Operation("query", "", (), (), self.selection_set())
        pieza = self.peek()
        if pieza is not None and pieza.kind == NAME \
                and pieza.value in OPERATION_TYPES:
            self.index += 1
            nombre = self.expect(NAME).value if self.at(NAME) else ""
            variables: Tuple[VariableDefinition, ...] = ()
            if self.at("LPAREN"):
                variables = self.variable_definitions()
            directivas = self.directives(const=False)
            return Operation(pieza.value, nombre, variables, directivas,
                             self.selection_set())
        if self.at(NAME, "fragment"):
            self.index += 1
            nombre = self.fragment_name()
            tipo = self.type_condition()
            directivas = self.directives(const=False)
            return FragmentDefinition(nombre, tipo, directivas,
                                      self.selection_set())
        raise self.error("query, mutation, subscription, fragment or LCURLY")

    # ---- variables y tipos ----------------------------------------
    def variable_definitions(self) -> Tuple[VariableDefinition, ...]:
        self.expect("LPAREN")
        definiciones = [self.variable_definition()]
        while not self.at("RPAREN"):
            definiciones.append(self.variable_definition())
        self.expect("RPAREN")
        return tuple(definiciones)

    def variable_definition(self) -> VariableDefinition:
        nombre = self.variable()
        self.expect("COLON")
        tipo = self.type_reference()
        con_valor = self.at("EQUALS")
        valor: Value = None
        if con_valor:
            self.index += 1
            valor = self.value(const=True)
        return VariableDefinition(nombre, tipo, con_valor, valor,
                                  self.directives(const=True))

    def variable(self) -> str:
        """«$nombre»: devuelve el nombre."""
        self.expect("VAR_SIGN")
        return self.expect(NAME).value

    def type_reference(self) -> str:
        """Un tipo, como se escribe: «Int», «String!», «[Int!]!»."""
        if self.at("LBRACKET"):
            self.index += 1
            tipo = "[" + self.type_reference() + "]"
            self.expect("RBRACKET")
        else:
            tipo = self.expect(NAME).value
        if self.at("BANG"):
            self.index += 1
            tipo += "!"
        return tipo

    # ---- selecciones ------------------------------------------------
    def selection_set(self) -> Tuple[Selection, ...]:
        """«{ … }» con al menos una selección: «{ }» no es GraphQL. Si el
        texto se acaba dentro, lo que falta es un nombre (otra selección):
        «Expected NAME, actual: (none)»."""
        self.expect("LCURLY")
        selecciones = [self.selection()]
        while not self.at("RCURLY"):
            selecciones.append(self.selection())
        self.expect("RCURLY")
        return tuple(selecciones)

    def selection(self) -> Selection:
        if not self.at(ELLIPSIS):
            return self.field()
        self.index += 1
        pieza = self.peek()
        if pieza is not None and pieza.kind == NAME and pieza.value != "on":
            nombre = self.fragment_name()
            return FragmentSpread(nombre, self.directives(const=False))
        tipo = ""
        if self.at(NAME, "on"):
            self.index += 1
            tipo = self.expect(NAME).value
        directivas = self.directives(const=False)
        return InlineFragment(tipo, directivas, self.selection_set())

    def field(self) -> Field:
        nombre = self.expect(NAME).value
        alias = ""
        if self.at("COLON"):
            self.index += 1
            alias, nombre = nombre, self.expect(NAME).value
        argumentos: Tuple[Argument, ...] = ()
        if self.at("LPAREN"):
            argumentos = self.arguments(const=False)
        directivas = self.directives(const=False)
        selecciones: Tuple[Selection, ...] = ()
        if self.at("LCURLY"):
            selecciones = self.selection_set()
        return Field(nombre, alias, argumentos, directivas, selecciones)

    def arguments(self, const: bool) -> Tuple[Argument, ...]:
        self.expect("LPAREN")
        argumentos = [self.argument(const)]
        while not self.at("RPAREN"):
            argumentos.append(self.argument(const))
        self.expect("RPAREN")
        return tuple(argumentos)

    def argument(self, const: bool) -> Argument:
        nombre = self.expect(NAME).value
        self.expect("COLON")
        return Argument(nombre, self.value(const))

    def directives(self, const: bool) -> Tuple[Directive, ...]:
        directivas: List[Directive] = []
        while self.at("DIR_SIGN"):
            self.index += 1
            nombre = self.expect(NAME).value
            argumentos: Tuple[Argument, ...] = ()
            if self.at("LPAREN"):
                argumentos = self.arguments(const)
            directivas.append(Directive(nombre, argumentos))
        return tuple(directivas)

    def fragment_name(self) -> str:
        """El nombre de un fragmento: cualquiera menos «on»."""
        pieza = self.peek()
        if pieza is not None and pieza.kind == NAME and pieza.value == "on":
            raise GraphQLSyntaxError(f'Unexpected Name "on" at '
                                     f"[{pieza.line}, {pieza.column}]")
        return self.expect(NAME).value

    def type_condition(self) -> str:
        """«on Tipo»: devuelve el tipo."""
        self.expect(NAME, "on")
        return self.expect(NAME).value

    # ---- valores ------------------------------------------------------
    def value(self, const: bool) -> Value:
        """Un valor: variable (no donde tiene que ser fijo), número,
        texto, true/false/null/enumerado, lista u objeto."""
        pieza = self.peek()
        if pieza is None:
            raise self.error("a value")
        if pieza.kind == "VAR_SIGN" and not const:
            return Variable(self.variable())
        if pieza.kind == "LBRACKET":
            return self.list_value(const)
        if pieza.kind == "LCURLY":
            return self.object_value(const)
        if pieza.kind not in (INT, FLOAT, STRING, NAME):
            raise self.error("a value")
        self.index += 1
        if pieza.kind == INT:
            return int(pieza.value)
        if pieza.kind == FLOAT:
            return float(pieza.value)
        if pieza.kind == STRING:
            return string_value(pieza.value)
        if pieza.value in _NAMED_VALUES:
            return _NAMED_VALUES[pieza.value]
        return EnumValue(pieza.value)

    def list_value(self, const: bool) -> List[Value]:
        self.expect("LBRACKET")
        valores: List[Value] = []
        while not self.at("RBRACKET"):
            valores.append(self.value(const))
        self.expect("RBRACKET")
        return valores

    def object_value(self, const: bool) -> Dict[str, Value]:
        self.expect("LCURLY")
        campos: Dict[str, Value] = {}
        while not self.at("RCURLY"):
            nombre = self.expect(NAME).value
            self.expect("COLON")
            campos[nombre] = self.value(const)
        self.expect("RCURLY")
        return campos


def _end_of(text: str) -> Tuple[int, int]:
    """La línea y la columna justo detrás del último carácter."""
    lineas = text.split("\n")
    return len(lineas), len(lineas[-1]) + 1


def parse(text: str) -> Document:
    """El árbol de `text`. Lanza GraphQLSyntaxError si no es un documento
    de consultas de GraphQL bien escrito."""
    return _Parser(tokenize(text), _end_of(text)).document()


def check(text: str) -> None:
    """Lanza GraphQLSyntaxError si `text` no es un documento de consultas
    de GraphQL bien escrito."""
    parse(text)


def syntax_error(text: str) -> Optional[str]:
    """None si `text` está bien escrito; si no, el porqué (como GitHub)."""
    try:
        check(text)
    except GraphQLSyntaxError as error:
        return str(error)
    return None
