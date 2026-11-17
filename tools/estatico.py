# -*- coding: utf-8 -*-
"""Comprobaciones estáticas del proyecto, sin instalar nada.

    python tools/estatico.py                 # el paquete, las pruebas y tools/
    python tools/estatico.py ruta.py otra/   # solo eso

Mira cada archivo .py sin ejecutarlo y avisa de lo que una prueba no
tiene por qué encontrar:

  · importaciones que no se usan (salvo en los `__init__.py`, que las
    hacen para ofrecerlas a otros);
  · nombres que se usan y no están definidos en ningún sitio del módulo
    (una errata, una importación que se quitó de más), también dentro de
    las anotaciones de tipos escritas como texto;
  · sintaxis y bibliotecas posteriores a Python 3.9, que es la versión
    más antigua en la que tiene que funcionar todo;
  · caracteres invisibles escritos tal cual en el código (de formato, de
    control, espacios que no son el espacio normal): tienen que ir como
    escapes (`"\\u200b"`), para que se vean;
  · código apretado: dos órdenes en una línea, o el cuerpo de un `if`,
    un `for`… en la misma línea que su cabecera;
  · texto que se lee o se escribe sin decir su codificación (`open`,
    `read_text`, `write_text`, `subprocess` con `text=True`): en Windows
    sería la ANSI del sistema y no UTF-8, y lo que funciona en Linux se
    rompe allí con el primer acento.

Una línea con `# noqa` se da por revisada y no se avisa de ella. Sale con
código 1 si encuentra algo.
"""

import ast
import builtins
import sys
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))

from consola import preparar_salida  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
# Lo que se revisa si no se dice otra cosa.
POR_DEFECTO = ("gitpush_studio", "tests", "tools", "GitPushStudio.py",
               "GitPushStudio.pyw")

# Nombres que existen siempre aunque nadie los defina en el módulo.
_IMPLICITOS = frozenset(dir(builtins)) | frozenset({
    "__file__", "__name__", "__doc__", "__spec__", "__path__",
    "__package__", "__builtins__", "__class__", "__debug__",
    # Solo existe en Windows; quien lo usa lo protege con `os.name`.
    "WindowsError",
})
# Funciones y excepciones integradas que no existen en Python 3.9.
_INTEGRADOS_NUEVOS = {
    "aiter": "3.10", "anext": "3.10", "EncodingWarning": "3.10",
    "ExceptionGroup": "3.11", "BaseExceptionGroup": "3.11",
    "PythonFinalizationError": "3.13",
}
# Módulos de la biblioteca estándar que no existen en Python 3.9.
_MODULOS_NUEVOS = {"tomllib": "3.11"}
# Nombres de `typing` que no existen en Python 3.9.
_TYPING_NUEVOS = {
    "ParamSpec": "3.10", "ParamSpecArgs": "3.10", "ParamSpecKwargs": "3.10",
    "Concatenate": "3.10", "TypeAlias": "3.10", "TypeGuard": "3.10",
    "is_typeddict": "3.10", "Self": "3.11", "Never": "3.11",
    "LiteralString": "3.11", "assert_never": "3.11", "assert_type": "3.11",
    "reveal_type": "3.11", "NotRequired": "3.11", "Required": "3.11",
    "Unpack": "3.11", "TypeVarTuple": "3.11", "dataclass_transform": "3.11",
    "override": "3.12", "TypeAliasType": "3.12", "ReadOnly": "3.13",
    "TypeIs": "3.13", "NoDefault": "3.13",
}
# Argumentos con nombre que llegaron después de Python 3.9.
_ARGUMENTOS_NUEVOS = {
    ("zip", "strict"): "3.10",
    ("dataclass", "slots"): "3.10",
    ("dataclass", "kw_only"): "3.10",
    ("dataclass", "match_args"): "3.10",
}
# Cabeceras cuyo cuerpo tiene que empezar en la línea siguiente.
_CON_CUERPO = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With,
               ast.AsyncWith, ast.Try, ast.FunctionDef,
               ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)
# Categorías Unicode de lo que no se ve (o se confunde con un espacio).
_INVISIBLES = ("Cf", "Zl", "Zp")
_BLANCOS_NORMALES = " \t\n\r\f"


def _archivos(rutas: Sequence[str]) -> List[Path]:
    """Los .py (y .pyw) de `rutas` (archivos o carpetas), ordenados."""
    encontrados: List[Path] = []
    for texto in rutas:
        ruta = Path(texto)
        if not ruta.is_absolute():
            ruta = RAIZ / ruta
        if ruta.is_dir():
            encontrados.extend(sorted(
                hijo for hijo in ruta.rglob("*.py*")
                if hijo.suffix in (".py", ".pyw")
                and "__pycache__" not in hijo.parts))
        elif ruta.is_file():
            encontrados.append(ruta)
    return encontrados


def _nombre(ruta: Path) -> str:
    """La ruta tal como se enseña: relativa al proyecto si está dentro."""
    try:
        return ruta.resolve().relative_to(RAIZ).as_posix()
    except ValueError:
        return str(ruta)


def _anotaciones(arbol: ast.AST) -> Iterator[ast.expr]:
    """Cada anotación de tipos del módulo (argumentos, retornos y
    variables)."""
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.arg) and nodo.annotation is not None:
            yield nodo.annotation
        elif isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and nodo.returns is not None:
            yield nodo.returns
        elif isinstance(nodo, ast.AnnAssign):
            yield nodo.annotation


def _nombres_en_texto(anotacion: ast.expr) -> Set[str]:
    """Los nombres que usa una anotación escrita como texto
    («"Future[object]"» usa `Future` y `object`)."""
    usados: Set[str] = set()
    for nodo in ast.walk(anotacion):
        if not (isinstance(nodo, ast.Constant)
                and isinstance(nodo.value, str)):
            continue
        try:
            interior = ast.parse(nodo.value, mode="eval")
        except SyntaxError:
            continue
        usados.update(n.id for n in ast.walk(interior)
                      if isinstance(n, ast.Name))
    return usados


def _definidos(arbol: ast.AST) -> Set[str]:
    """Todo nombre al que el módulo da valor en algún sitio (en cualquier
    función o clase: basta para no dar falsos avisos)."""
    nombres: Set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Name) \
                and isinstance(nodo.ctx, (ast.Store, ast.Del)):
            nombres.add(nodo.id)
        elif isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            nombres.add(nodo.name)
        elif isinstance(nodo, ast.arg):
            nombres.add(nodo.arg)
        elif isinstance(nodo, (ast.Import, ast.ImportFrom)):
            for alias in nodo.names:
                nombres.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(nodo, ast.ExceptHandler) and nodo.name:
            nombres.add(nodo.name)
        elif isinstance(nodo, (ast.Global, ast.Nonlocal)):
            nombres.update(nodo.names)
    return nombres


def _usados(arbol: ast.AST) -> Dict[str, int]:
    """Nombre → primera línea en la que se lee (también en anotaciones
    escritas como texto)."""
    usados: Dict[str, int] = {}

    def apuntar(nombre: str, linea: int) -> None:
        usados[nombre] = min(linea, usados.get(nombre, linea))

    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Name) and isinstance(nodo.ctx, ast.Load):
            apuntar(nodo.id, nodo.lineno)
    for anotacion in _anotaciones(arbol):
        for nombre in _nombres_en_texto(anotacion):
            apuntar(nombre, anotacion.lineno)
    return usados


def _exportados(arbol: ast.AST) -> Set[str]:
    """Los nombres que el módulo ofrece en `__all__`."""
    nombres: Set[str] = set()
    for nodo in ast.walk(arbol):
        if not isinstance(nodo, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "__all__"
                   for t in nodo.targets):
            continue
        nombres.update(c.value for c in ast.walk(nodo.value)
                       if isinstance(c, ast.Constant)
                       and isinstance(c.value, str))
    return nombres


def _importa_todo(arbol: ast.AST) -> bool:
    """¿Hay un `from x import *`? (Entonces no se sabe qué está
    definido.)"""
    return any(isinstance(nodo, ast.ImportFrom)
               and any(alias.name == "*" for alias in nodo.names)
               for nodo in ast.walk(arbol))


class Revision:
    """La revisión de un archivo: acumula los avisos."""

    def __init__(self, ruta: Path) -> None:
        self.ruta = ruta
        self.fuente = ruta.read_text(encoding="utf-8")
        self.lineas = self.fuente.splitlines()
        self.avisos: List[str] = []

    def avisar(self, linea: int, texto: str) -> None:
        """Apunta un aviso, salvo que la línea lleve `# noqa`."""
        if 0 < linea <= len(self.lineas) \
                and "# noqa" in self.lineas[linea - 1]:
            return
        self.avisos.append(f"{_nombre(self.ruta)}:{linea}: {texto}")

    # ---- cada comprobación ------------------------------------------------
    def importaciones_sin_usar(self, arbol: ast.AST) -> None:
        if self.ruta.name == "__init__.py":
            return
        usados = set(_usados(arbol)) | _exportados(arbol)
        for nodo in ast.walk(arbol):
            if not isinstance(nodo, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(nodo, ast.ImportFrom) \
                    and nodo.module == "__future__":
                continue
            for alias in nodo.names:
                nombre = (alias.asname or alias.name).split(".")[0]
                if nombre != "*" and nombre not in usados:
                    self.avisar(nodo.lineno,
                                f"se importa «{nombre}» y no se usa")

    def nombres_sin_definir(self, arbol: ast.AST) -> None:
        if _importa_todo(arbol):
            return
        conocidos = _definidos(arbol) | _IMPLICITOS
        for nombre, linea in sorted(_usados(arbol).items(),
                                    key=lambda par: par[1]):
            if nombre not in conocidos:
                self.avisar(linea, f"«{nombre}» no está definido")

    def posterior_a_3_9(self, arbol: ast.AST) -> None:
        for nodo in ast.walk(arbol):
            self._sintaxis_nueva(nodo)
            self._biblioteca_nueva(nodo)
        for anotacion in _anotaciones(arbol):
            if any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
                   for n in ast.walk(anotacion)):
                self.avisar(anotacion.lineno, "anotación «X | Y»: necesita "
                                              "Python 3.10 (usa Optional o "
                                              "Union)")

    def _sintaxis_nueva(self, nodo: ast.AST) -> None:
        nuevas = (("Match", "match/case", "3.10"),
                  ("TryStar", "except*", "3.11"),
                  ("TypeAlias", "la orden «type»", "3.12"))
        for clase, que, version in nuevas:
            tipo = getattr(ast, clase, None)
            if tipo is not None and isinstance(nodo, tipo):
                self.avisar(getattr(nodo, "lineno", 0),
                            f"{que}: necesita Python {version}")
        if getattr(nodo, "type_params", None):
            self.avisar(getattr(nodo, "lineno", 0),
                        "parámetros de tipo entre corchetes: necesitan "
                        "Python 3.12")

    def _biblioteca_nueva(self, nodo: ast.AST) -> None:
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                self._modulo_nuevo(alias.name.split(".")[0], nodo.lineno)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            self._modulo_nuevo(nodo.module.split(".")[0], nodo.lineno)
            if nodo.module == "typing":
                for alias in nodo.names:
                    version = _TYPING_NUEVOS.get(alias.name)
                    if version:
                        self.avisar(nodo.lineno,
                                    f"typing.{alias.name}: necesita Python "
                                    f"{version}")
        elif isinstance(nodo, ast.Name) and isinstance(nodo.ctx, ast.Load):
            version = _INTEGRADOS_NUEVOS.get(nodo.id)
            if version:
                self.avisar(nodo.lineno,
                            f"«{nodo.id}»: necesita Python {version}")
        elif isinstance(nodo, ast.Call):
            self._argumento_nuevo(nodo)

    def _modulo_nuevo(self, modulo: str, linea: int) -> None:
        version = _MODULOS_NUEVOS.get(modulo)
        if version:
            self.avisar(linea, f"el módulo «{modulo}» necesita Python "
                               f"{version}")

    def _argumento_nuevo(self, llamada: ast.Call) -> None:
        funcion = llamada.func
        nombre = funcion.id if isinstance(funcion, ast.Name) \
            else getattr(funcion, "attr", "")
        for argumento in llamada.keywords:
            version = _ARGUMENTOS_NUEVOS.get((nombre, argumento.arg or ""))
            if version:
                self.avisar(llamada.lineno,
                            f"{nombre}({argumento.arg}=…): necesita Python "
                            f"{version}")

    def caracteres_invisibles(self) -> None:
        for numero, linea in enumerate(self.lineas, 1):
            for caracter in linea:
                categoria = unicodedata.category(caracter)
                invisible = categoria in _INVISIBLES \
                    or (categoria == "Cc"
                        and caracter not in _BLANCOS_NORMALES) \
                    or (categoria == "Zs" and caracter != " ")
                if invisible:
                    nombre = unicodedata.name(caracter, "sin nombre")
                    self.avisar(numero,
                                f"carácter invisible U+{ord(caracter):04X} "
                                f"({nombre}) escrito tal cual: ponlo como "
                                "escape")
                    break

    def codigo_apretado(self, arbol: ast.AST) -> None:
        primera_de_linea: Dict[int, ast.stmt] = {}
        for nodo in ast.walk(arbol):
            if isinstance(nodo, _CON_CUERPO):
                cuerpo: Optional[List[ast.stmt]] = getattr(nodo, "body", None)
                if cuerpo and cuerpo[0].lineno == nodo.lineno:
                    self.avisar(nodo.lineno, "el cuerpo va en la misma línea "
                                             "que su cabecera")
            if isinstance(nodo, ast.stmt):
                anterior = primera_de_linea.setdefault(nodo.lineno, nodo)
                if anterior is not nodo and not self._contiene(anterior, nodo):
                    self.avisar(nodo.lineno, "dos órdenes en la misma línea")

    @staticmethod
    def _contiene(fuera: ast.AST, dentro: ast.AST) -> bool:
        """¿`dentro` es parte de `fuera`? (Una cabecera y lo que lleva
        dentro empiezan en la misma línea sin ser dos órdenes.)"""
        return any(nodo is dentro for nodo in ast.walk(fuera)) \
            or any(nodo is fuera for nodo in ast.walk(dentro))

    # ---- todo junto ---------------------------------------------------------
    def codificacion_implicita(self, arbol: ast.AST) -> None:
        """Texto que se lee o se escribe sin decir en qué codificación."""
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Call):
                que = _texto_sin_codificacion(nodo)
                if que:
                    self.avisar(nodo.lineno,
                                f"{que} sin `encoding=`: en Windows no "
                                "sería UTF-8")

    def revisar(self) -> List[str]:
        try:
            arbol = ast.parse(self.fuente, filename=str(self.ruta))
        except SyntaxError as error:
            return [f"{_nombre(self.ruta)}:{error.lineno}: no es Python "
                    f"válido ({error.msg})"]
        self.importaciones_sin_usar(arbol)
        self.nombres_sin_definir(arbol)
        self.posterior_a_3_9(arbol)
        self.caracteres_invisibles()
        self.codigo_apretado(arbol)
        self.codificacion_implicita(arbol)
        return self.avisos


_LANZAN_PROCESOS = ("run", "Popen", "check_output", "check_call", "call")


def _modo_de_open(llamada: ast.Call) -> str:
    """El modo con el que se abre («r» si no se dice), o "?" si no es
    un texto fijo y no se puede saber."""
    modo: ast.expr = ast.Constant("r")
    if len(llamada.args) > 1:
        modo = llamada.args[1]
    for argumento in llamada.keywords:
        if argumento.arg == "mode":
            modo = argumento.value
    if isinstance(modo, ast.Constant) and isinstance(modo.value, str):
        return modo.value
    return "?"


def _texto_sin_codificacion(llamada: ast.Call) -> str:
    """Qué llamada trabaja con texto sin decir su codificación, o ""."""
    nombres = {argumento.arg for argumento in llamada.keywords}
    if "encoding" in nombres or None in nombres:
        return ""                          # la dice, o va en un **opciones
    funcion = llamada.func
    if isinstance(funcion, ast.Name):
        if funcion.id == "open" and "b" not in _modo_de_open(llamada) \
                and "?" not in _modo_de_open(llamada):
            return "`open` en modo texto"
        return ""
    if not isinstance(funcion, ast.Attribute):
        return ""
    if funcion.attr == "read_text" and not llamada.args:
        return "`read_text`"
    if funcion.attr == "write_text" and len(llamada.args) == 1:
        return "`write_text`"
    if funcion.attr in _LANZAN_PROCESOS and "text" in nombres:
        return f"`{funcion.attr}` con `text=True`"
    return ""


def revisar(rutas: Iterable[Path]) -> List[str]:
    """Los avisos de todos esos archivos."""
    avisos: List[str] = []
    for ruta in rutas:
        avisos.extend(Revision(ruta).revisar())
    return avisos


def main(argv: Optional[Sequence[str]] = None) -> int:
    preparar_salida()
    argumentos = list(sys.argv[1:] if argv is None else argv)
    archivos = _archivos(argumentos or POR_DEFECTO)
    if not archivos:
        print("No hay archivos .py que revisar.", file=sys.stderr)
        return 2
    avisos = revisar(archivos)
    for aviso in avisos:
        print(aviso)
    if avisos:
        print(f"\n✖ {len(avisos)} aviso(s) en {len(archivos)} archivos.")
        return 1
    print(f"✔ {len(archivos)} archivos sin problemas estáticos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
