# -*- coding: utf-8 -*-
"""Cerrojo entre procesos sobre un archivo, que el sistema suelta solo si
el proceso que lo tiene se cierra o muere.

Un archivo «.lock» que se crea y se borra no sirve para esto: si el
programa se cierra de golpe, el archivo se queda y nadie sabe si alguien
sigue trabajando o es un resto. Este cerrojo es del sistema operativo
(`fcntl.flock` en Linux y macOS, `msvcrt.locking` en Windows): mientras el
proceso vive y no lo suelta, cualquier otro que lo pida recibe `Busy`; en
cuanto se cierra, queda libre sin que nadie tenga que limpiar nada.

El archivo en sí se queda donde está (vacío): borrarlo al terminar abriría
una carrera en la que dos procesos creerían tener el cerrojo a la vez.

    with interlock.hold(ruta):
        ...                       # nadie más con el mismo cerrojo a la vez
"""

import os
from contextlib import contextmanager
from typing import Iterator

from .fs import IS_WINDOWS

if IS_WINDOWS:  # sin cubrir: esta importación solo ocurre en Windows
    import msvcrt
else:
    import fcntl


class Busy(Exception):
    """Otro proceso (u otra parte de este) tiene ya el cerrojo."""


def _lock(descriptor: int) -> None:
    """Toma el cerrojo sin esperar; lanza OSError si otro lo tiene."""
    if IS_WINDOWS:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(descriptor: int) -> None:
    if IS_WINDOWS:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def hold(path: str) -> Iterator[None]:
    """Tiene el cerrojo de `path` mientras dura el `with`. Lanza `Busy`,
    sin esperar, si ya lo tiene otro."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            _lock(descriptor)
        except OSError as error:
            raise Busy(path) from error
        try:
            yield
        finally:
            _unlock(descriptor)
    finally:
        os.close(descriptor)
