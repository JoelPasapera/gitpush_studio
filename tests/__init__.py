# -*- coding: utf-8 -*-
"""Las pruebas no dependen de la configuración de git de quien las ejecuta.

Un equipo de desarrollo tiene su nombre y su correo en la configuración
global de git, quizá firma los commits, usa su propia rama por defecto…
Una máquina de integración continua recién creada no tiene NADA de eso, y
Git para Windows trae además sus propios ajustes (finales de línea
convertidos, sin enlaces simbólicos, sin bit de ejecución). Una prueba
que pasa «porque en mi equipo git ya sabe quién soy» falla en los demás,
y una que escribe en la configuración global ensucia la de verdad.

Al importar este paquete (lo hace `unittest` antes de la primera prueba)
se le da a git una configuración global propia, en una carpeta temporal,
y se ignora la del sistema. Se elige con la variable de entorno
`GITPUSH_PRUEBAS_GIT`:

    limpio    (por defecto) como un git recién instalado: sin identidad,
              sin firma y sin ajustes de nadie.
    windows   lo que trae Git para Windows: `core.autocrlf=true`,
              `core.symlinks=false`, `core.filemode=false`… para ejercitar
              en cualquier sistema los caminos que dependen de eso.
    equipo    no toca nada: la configuración real de este equipo.

Hace falta git 2.32 o posterior (`GIT_CONFIG_GLOBAL`); con uno anterior
la variable no tiene efecto y las pruebas usan la configuración del
equipo, como antes.
"""

import atexit
import os
import shutil
import tempfile
from typing import Dict, List

MODE_VARIABLE = "GITPUSH_PRUEBAS_GIT"
MODE_CLEAN = "limpio"
MODE_WINDOWS = "windows"
MODE_MACHINE = "equipo"

# Lo que Git para Windows deja configurado al instalarse y cambia el
# comportamiento de git (el gestor de credenciales no: aquí no existe).
WINDOWS_CONFIG = """\
[core]
\tautocrlf = true
\tsymlinks = false
\tfilemode = false
\tlongpaths = true
\tfscache = true
[init]
\tdefaultBranch = master
[pull]
\trebase = false
"""

CONFIGS: Dict[str, str] = {MODE_CLEAN: "", MODE_WINDOWS: WINDOWS_CONFIG}

# Variables con las que el entorno le cuela configuración o identidad a
# git por encima de cualquier archivo.
_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_AUTHOR_",
             "GIT_COMMITTER_")
_NAMES = ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_SYSTEM",
          "GIT_CONFIG", "EMAIL")


def inherited_overrides(environment: Dict[str, str]) -> List[str]:
    """Nombres de las variables de `environment` que alterarían a git."""
    return sorted(name for name in environment
                  if name in _NAMES or name.startswith(_PREFIXES))


def isolate_git(mode: str, environment: Dict[str, str]) -> str:
    """Prepara `environment` para el modo pedido. Devuelve la carpeta
    temporal creada ("" en el modo «equipo»)."""
    if mode == MODE_MACHINE:
        return ""
    if mode not in CONFIGS:
        raise ValueError(
            f"{MODE_VARIABLE}={mode!r}: los valores válidos son "
            f"{MODE_CLEAN}, {MODE_WINDOWS} y {MODE_MACHINE}.")
    folder = tempfile.mkdtemp(prefix="gitpush-pruebas-git-")
    path = os.path.join(folder, "gitconfig")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(CONFIGS[mode])
    for name in inherited_overrides(environment):
        del environment[name]
    environment["GIT_CONFIG_GLOBAL"] = path
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    return folder


MODE = os.environ.get(MODE_VARIABLE, "").strip().lower() or MODE_CLEAN
GIT_HOME = isolate_git(MODE, os.environ)
if GIT_HOME:
    atexit.register(shutil.rmtree, GIT_HOME, True)


# ------------------------------------------------------------------ #
#  El llavero del sistema                                             #
# ------------------------------------------------------------------ #
# En macOS y Linux el token se guarda en el llavero del sistema, bajo un
# nombre fijo. Una prueba que guarda un token (por ejemplo, «el token
# nuevo que escribes se guarda») escribiría en ESA entrada y dejaría al
# que ejecuta las pruebas con un token falso en lugar del suyo. Aquí se
# le da a la aplicación un nombre propio de esta ejecución y se borra al
# terminar. (En Windows el token va cifrado dentro de la configuración,
# que las pruebas ya apartan a una carpeta temporal.)
from gitpush_studio.core import secrets as _secrets  # noqa: E402

REAL_KEYCHAIN_SERVICE = _secrets.SERVICE
_secrets.SERVICE = f"{REAL_KEYCHAIN_SERVICE} (pruebas {os.getpid()})"
if os.name != "nt":
    atexit.register(_secrets._keychain_delete)
