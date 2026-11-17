# -*- coding: utf-8 -*-
"""La salida de las herramientas, a prueba de consolas antiguas.

En Windows, cuando la salida va a un archivo o a otro programa
(«python tools/estatico.py > informe.txt», o los registros de un
servidor de integración), Python la escribe con la codificación ANSI
del sistema. Un «✔» o un «✖» no existen ahí, y `print` lanzaba
UnicodeEncodeError en vez de escribir el informe.
"""

import sys
from typing import Optional, TextIO


def tolerar(flujo: Optional[TextIO]) -> None:
    """Hace que `flujo` escriba «?» en lugar de fallar con lo que su
    codificación no sabe representar. Lo que ya era tolerante (o no es
    un flujo de texto de los de Python) se deja como está."""
    if flujo is None or getattr(flujo, "errors", None) != "strict":
        return
    reconfigurar = getattr(flujo, "reconfigure", None)
    if reconfigurar is None:
        return
    try:
        reconfigurar(errors="replace")
    except (ValueError, OSError):
        pass


def preparar_salida() -> None:
    """Llamar al empezar: la salida y los errores dejan de poder fallar
    por un símbolo."""
    tolerar(sys.stdout)
    tolerar(sys.stderr)
