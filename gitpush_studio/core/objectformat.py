# -*- coding: utf-8 -*-
"""SHA-1 o SHA-256: con qué algoritmo nombra git los objetos de un
repositorio, el de la carpeta y el de GitHub.

Git nombra cada commit, carpeta y archivo con un identificador calculado
de su contenido: SHA-1 (40 caracteres hexadecimales) en los repositorios
de siempre y SHA-256 (64) en los nuevos. El formato se elige al crear el
repositorio y no cambia nunca. Y git no puede traer ni subir commits
entre repositorios de formatos distintos: el mismo commit tiene un nombre
distinto en cada uno.

Desde el 3 de diciembre de 2026 GitHub deja elegir SHA-256 al crear un
repositorio (en la web o con su API; por defecto sigue siendo SHA-1). Con
la carpeta en SHA-1 y el repositorio de GitHub en SHA-256 (o al revés):

  · `git fetch` falla con «mismatched algorithms: client sha1; server
    sha256»;
  · `git push` falla con «the receiving end does not support this
    repository's hash algorithm» o, por https y con algo ya en GitHub,
    sale «rechazado (fetch first)»: GitHub tiene un commit que aquí no se
    puede tener.

Hasta la 3.9.6 la publicación tomaba el primero por «la rama aún no
existe en GitHub», intentaba subir y explicaba el rechazo como «alguien
más subió algo mientras publicabas»: falso, y volver a publicar fallaba
igual siempre.

Este módulo solo AVERIGUA formatos y RECONOCE esos errores; convertir el
repositorio de la carpeta es cosa de `convertformat`.

    local_format(git, carpeta)       "sha1" | "sha256": el de la carpeta
    probe_remote(git, url, carpeta)  RemoteFormat: el de GitHub, preguntándole
    mismatch_in(salida)              (cliente, servidor) si git se quejó de
                                     algoritmos distintos al traer
    hash_problem(salida)             ¿algún error de formatos distintos?
    mismatch_explanation(…)          el porqué, en una frase para el usuario
    FormatMismatch                   la pregunta que se hace antes de convertir
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Mapping, Optional, Tuple

from .errors import StepError
from .urls import readable_url

# Solo para los tipos: `git` usa este módulo para explicar sus errores, y
# importarlo aquí al cargar sería un ciclo.
if TYPE_CHECKING:  # sin cubrir: solo lo leen los comprobadores de tipos
    from .git import Git

SHA1 = "sha1"
SHA256 = "sha256"
FORMATS = (SHA1, SHA256)

# Largo, en caracteres hexadecimales, del identificador de cada formato.
HEX_LENGTH: Dict[str, int] = {SHA1: 40, SHA256: 64}

# Cómo se le enseña cada formato al usuario.
_NAMES: Dict[str, str] = {SHA1: "SHA-1", SHA256: "SHA-256"}

# `git ls-remote` con esta variable escribe en la salida de errores cada
# paquete del protocolo que manda y recibe. Entre los que RECIBE está la
# capacidad «object-format=…» con la que el servidor anuncia su formato;
# es la única forma de saberlo cuando el repositorio de GitHub aún está
# vacío (sin commits no hay identificadores que medir).
TRACE_VARIABLE = "GIT_TRACE_PACKET"

# Una línea de esa traza: «… packet:   ls-remote< object-format=sha256».
# El «<» marca lo RECIBIDO (con «>» es lo que se manda); el nombre de
# delante cambia según el proceso que lee («git», «ls-remote»…).
_TRACE_LINE = re.compile(r"packet:\s+\S*\s?[<>]\s?")
_RECEIVED = re.compile(r"packet:\s+\S*\s?<\s?(?P<payload>.*)$", re.MULTILINE)
_CAPABILITY = re.compile(r"object-format=(?P<algo>[a-z0-9]+)")

# Lo que dice git cuando los formatos no casan (con LC_ALL=C, en inglés).
_MISMATCH = re.compile(r"mismatched algorithms: client (?P<client>[a-z0-9]+);"
                       r" server (?P<server>[a-z0-9]+)")
_HASH_PROBLEMS = (
    "mismatched algorithms",                                  # git fetch
    "mismatched object format",                               # el servidor
    "does not support this repository's hash algorithm",      # git push
    "the server does not support algorithm",                  # git fetch
)

_HEX = re.compile(r"^[0-9a-f]+$")


def describe(fmt: str) -> str:
    """«SHA-1» o «SHA-256», para enseñarlo; el texto tal cual si no es
    ninguno de los dos."""
    return _NAMES.get(fmt, fmt)


def format_of_oid(oid: str) -> str:
    """El formato de un identificador por su largo, o "" si no lo es."""
    texto = (oid or "").strip().lower()
    if not _HEX.match(texto):
        return ""
    for fmt, largo in HEX_LENGTH.items():
        if len(texto) == largo:
            return fmt
    return ""


# ------------------------------------------------------------------ #
#  El de la carpeta                                                   #
# ------------------------------------------------------------------ #
def local_format(git: "Git", folder: str) -> str:
    """El formato del repositorio de `folder`: "sha1" o "sha256".

    Lanza StepError si git no puede leer el repositorio: con esta
    respuesta se decide si convertirlo, y un «no lo sé» tomado por SHA-1
    podría llevar a convertir lo que no hace falta.
    """
    orden = ["rev-parse", "--show-object-format"]
    p = git.run(orden, cwd=folder, check=False, echo=False)
    if p.returncode != 0:
        raise StepError("No pude leer el repositorio de la carpeta "
                        f"(falló «git {' '.join(orden)}»).")
    valor = (p.stdout or "").strip().lower()
    if valor in FORMATS:
        return valor
    # Un git anterior a 2.29 no conoce la opción y la repite tal cual;
    # entonces manda la configuración (y sin ella, solo existe SHA-1).
    p = git.run(["config", "--get", "extensions.objectformat"], cwd=folder,
                check=False, echo=False)
    valor = (p.stdout or "").strip().lower()
    return valor if valor in FORMATS else SHA1


# ------------------------------------------------------------------ #
#  El de GitHub                                                       #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class RemoteFormat:
    """Lo que se supo del repositorio de GitHub.

    `format`: "sha1", "sha256" o "" si no se pudo saber. `reached`: si el
    servidor contestó. `output`: lo que dijo git SIN la traza del
    protocolo (para explicar un fallo: credenciales, red, no existe).
    """
    format: str
    reached: bool
    output: str


def split_trace(stderr: str) -> Tuple[str, str]:
    """(líneas de la traza del protocolo, el resto de la salida)."""
    traza, resto = [], []
    for linea in (stderr or "").splitlines():
        (traza if _TRACE_LINE.search(linea) else resto).append(linea)
    return "\n".join(traza), "\n".join(resto)


def capability_format(trace: str) -> str:
    """El formato que el servidor anunció en la traza, o "" si no anunció
    ninguno. Solo cuentan los paquetes RECIBIDOS: lo que el cliente manda
    puede repetirlo, pero quien sabe la respuesta es el servidor."""
    for linea in _RECEIVED.finditer(trace or ""):
        encontrado = _CAPABILITY.search(linea.group("payload"))
        if encontrado:
            return encontrado.group("algo")
    return ""


def listed_format(stdout: str) -> str:
    """El formato de los identificadores que lista `git ls-remote`
    («<identificador>\\t<referencia>» por línea), o "" si no hay ninguno."""
    for linea in (stdout or "").splitlines():
        partes = linea.split()
        if partes:
            fmt = format_of_oid(partes[0])
            if fmt:
                return fmt
    return ""


def probe_remote(git: "Git", url: str, folder: str,
                 env: Optional[Mapping[str, str]] = None,
                 timeout: int = 60) -> RemoteFormat:
    """Pregunta al repositorio `url` qué formato usa, sin descargar nada.

    `git ls-remote <url> HEAD` con la traza del protocolo encendida:

      · si GitHub ya tiene commits, el largo de sus identificadores lo dice;
      · si está vacío, lo dice la capacidad «object-format» que anuncia;
      · si contestó y no anunció ninguna, es SHA-1 (así lo define el
        protocolo de git: sin ese anuncio, el servidor solo sabe SHA-1).

    Nunca lanza: si no se pudo preguntar (red, credenciales, no existe),
    `format` queda vacío y `output` dice por qué. La traza no lleva
    credenciales (el token va en una cabecera HTTP, no en los paquetes)
    y no se enseña en la consola.
    """
    if not url or url.startswith("-"):
        return RemoteFormat("", False, "URL no válida")
    entorno = dict(env or {})
    entorno[TRACE_VARIABLE] = "1"
    try:
        p = git.run(["ls-remote", url, "HEAD"], cwd=folder, check=False,
                    echo=False, timeout=timeout, env_extra=entorno)
    except StepError as e:                     # tardó demasiado
        return RemoteFormat("", False, str(e))
    traza, resto = split_trace(p.stderr or "")
    salida = "\n".join(t for t in ((p.stdout or "").strip(), resto.strip())
                       if t)
    if p.returncode != 0:
        return RemoteFormat("", False, salida)
    fmt = listed_format(p.stdout or "") or capability_format(traza)
    if not fmt and _RECEIVED.search(traza):
        fmt = SHA1
    if not fmt:
        # Sin HEAD y sin una traza que se entienda (otro git): el largo de
        # los identificadores de sus ramas, si tiene alguna.
        try:
            ramas = git.run(["ls-remote", "--heads", url], cwd=folder,
                            check=False, echo=False, timeout=timeout,
                            env_extra=dict(env or {}))
        except StepError:
            ramas = None
        if ramas is not None and ramas.returncode == 0:
            fmt = listed_format(ramas.stdout or "")
    return RemoteFormat(fmt, True, salida)


# ------------------------------------------------------------------ #
#  Los errores de formatos distintos                                  #
# ------------------------------------------------------------------ #
def mismatch_in(output_lower: str) -> Optional[Tuple[str, str]]:
    """(formato de la carpeta, formato de GitHub) si git dijo «mismatched
    algorithms: client X; server Y»; None si no."""
    encontrado = _MISMATCH.search(output_lower or "")
    if not encontrado:
        return None
    return encontrado.group("client"), encontrado.group("server")


def hash_problem(output_lower: str) -> bool:
    """¿Falló git porque los dos repositorios usan formatos distintos?"""
    texto = output_lower or ""
    return any(pista in texto for pista in _HASH_PROBLEMS)


def mismatch_explanation(local: str = "", remote: str = "") -> str:
    """El porqué, para el usuario. Sin los formatos (no siempre se saben),
    la frase vale igual."""
    if local in FORMATS and remote in FORMATS and local != remote:
        return (f"El repositorio de GitHub usa {describe(remote)} y el de tu "
                f"carpeta {describe(local)}: son dos formas distintas de "
                "nombrar los commits y git no puede pasar commits de una a "
                "otra.")
    return ("El repositorio de GitHub y el de tu carpeta usan formatos "
            "distintos (SHA-1 y SHA-256): son dos formas distintas de "
            "nombrar los commits y git no puede pasar commits de una a "
            "otra.")


@dataclass(frozen=True)
class FormatMismatch:
    """La carpeta `folder` usa el formato `local` y el repositorio `url`
    el formato `remote`: para publicar hay que convertir el de la carpeta
    (ver `convertformat`), y eso se pregunta antes.

    `url` se guarda tal cual (puede llevar credenciales si así lo
    configuró el usuario): para enseñarla, `web`, que nunca las lleva.
    """
    folder: str
    url: str
    local: str
    remote: str

    @property
    def web(self) -> str:
        return readable_url(self.url)

    def explanation(self) -> str:
        """Una frase para la consola, la terminal o un aviso."""
        return mismatch_explanation(self.local, self.remote)
