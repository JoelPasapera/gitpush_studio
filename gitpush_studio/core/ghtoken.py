# -*- coding: utf-8 -*-
"""El token de GitHub que escribes en una ventana: ¿vale?, ¿se guarda?

Varias ventanas tienen un campo para el token, relleno con el que está
guardado: publicar varias carpetas, clonar, clonar varios, publicar una
versión, activar Pages y crear un repositorio. Hasta la 3.7.0 solo la
última guardaba lo que se escribía; en las demás servía para esa vez y,
al volver a abrir, aparecía el de antes (a menudo ya caducado), y
publicar fallaba con «el token no es válido».

La regla ahora es una sola, igual en todas:

    un token nuevo se guarda, salvo que GitHub diga que no vale.

Aquí está la parte que no depende de la interfaz: reconocer la forma de
un token de GitHub, preguntarle a GitHub si lo acepta (sin confundir «no
vale» con «no he podido preguntar») y decidir qué hay que guardar.
"""

import re
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from . import github
from .errors import StepError

# Lo que contestó GitHub, resumido en tres casos.
ACCEPTED = "aceptado"        # dice de qué cuenta es
REJECTED = "rechazado"       # 401: inválido, caducado o revocado
UNKNOWN = "sin comprobar"    # sin conexión, límite de peticiones u otra
#                              respuesta: no se sabe si vale

# Las formas que tienen los tokens de GitHub. Las longitudes son mínimos,
# no exactas: GitHub avisa de que pueden crecer.
_TOKEN_SHAPES = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{30,}"        # clásico (ghp_), OAuth, apps…
    r"|github_pat_[A-Za-z0-9_]{40,}"     # de permisos detallados
    r"|[0-9a-f]{40}")                    # los antiguos: 40 hexadecimales

# La firma de `github.api`: (método, ruta, token) → (código, cuerpo).
ApiCall = Callable[..., Tuple[int, object]]


@dataclass(frozen=True)
class TokenCheck:
    """Lo que contestó GitHub sobre un token concreto."""
    verdict: str          # ACCEPTED | REJECTED | UNKNOWN
    login: str = ""       # la cuenta del token, si GitHub la dijo
    reason: str = ""      # por qué no se pudo comprobar (con UNKNOWN)


def looks_like_token(text: str) -> bool:
    """¿Tiene `text` la forma de un token de GitHub?

    Solo lo que tiene esa forma se comprueba con GitHub (y solo eso se
    guarda sin haberlo comprobado). Lo demás es casi seguro un error al
    pegar —el nombre de usuario, una URL o, peor, una contraseña—, y una
    contraseña no tiene por qué viajar a ningún servidor.
    """
    return bool(_TOKEN_SHAPES.fullmatch(text or ""))


def check(token: str, api: Optional[ApiCall] = None) -> TokenCheck:
    """Pregunta a GitHub de quién es `token` (`GET /user`). Nunca lanza.

    A diferencia de `github.whoami`, separa las dos formas de no saber la
    cuenta: que GitHub RECHACE el token (401: no vale) o que no se le
    haya podido preguntar (sin conexión, límite de peticiones, cualquier
    otra respuesta). Lo primero impide guardarlo; lo segundo no.

    `api` existe para las pruebas; por defecto es `github.api`, buscada
    al llamar (así se puede sustituir desde fuera).
    """
    llamar = api if api is not None else github.api
    try:
        codigo, cuerpo = llamar("GET", "/user", token)
    except StepError as error:
        return TokenCheck(UNKNOWN, reason=str(error))
    if codigo == 401:
        return TokenCheck(REJECTED)
    login = cuerpo.get("login") if isinstance(cuerpo, dict) else None
    if codigo == 200 and isinstance(login, str) and login:
        return TokenCheck(ACCEPTED, login=login)
    return TokenCheck(UNKNOWN, reason=f"GitHub respondió {codigo}.")


def to_remember(saved: str, typed: str,
                answer: Optional[TokenCheck]) -> str:
    """El token que hay que guardar ahora, o "" si no hay nada que tocar.

    `saved` es el que ya está guardado, `typed` lo que hay escrito en el
    campo y `answer` lo que contestó GitHub sobre ESE texto (None si
    todavía no se le ha preguntado).

        campo vacío                        → nada: vaciar el campo no
                                             borra el token guardado
        igual que el guardado              → nada
        GitHub lo acepta                   → ese
        GitHub lo rechaza                  → nada: sigue el anterior
        sin comprobar, con forma de token  → ese («no lo sé» no es «no
                                             vale», y lo has escrito tú)
        sin comprobar, sin forma de token  → nada
    """
    nuevo = (typed or "").strip()
    if not nuevo or nuevo == (saved or "").strip():
        return ""
    if answer is not None and answer.verdict == ACCEPTED:
        return nuevo
    if answer is not None and answer.verdict == REJECTED:
        return ""
    if looks_like_token(nuevo):
        return nuevo
    return ""
