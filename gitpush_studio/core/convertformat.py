# -*- coding: utf-8 -*-
"""Pasar el repositorio de una carpeta de SHA-1 a SHA-256 (o al revés)
sin tocar ni uno de sus archivos.

Git no puede traer ni subir commits entre repositorios de formatos
distintos (ver `objectformat`), y el formato de un repositorio no se
puede cambiar: hay que crear otro y pasarle el historial. Es lo que hace
`convert`, en este orden:

  1. Comprueba que se puede: el `.git` es una carpeta de verdad (no un
     enlace ni el de un worktree o un submódulo), no hay operaciones de
     git a medias ni conflictos, ni worktrees enlazados, ni es una copia
     superficial o parcial, ni otro programa de git trabajando en ella.
  2. Crea un repositorio vacío del formato pedido DENTRO de la carpeta
     `.git` (git nunca lo toma por parte del proyecto, y está en el mismo
     disco: los cambios de sitio del paso 5 son instantáneos).
  3. `git fast-export | git fast-import`: todo el historial pasa al nuevo
     con sus autores, fechas y mensajes; solo cambian los identificadores.
     Las firmas de commits y etiquetas se quitan (se firmaron sobre los
     identificadores viejos: ya no valdrían). El flujo acaba con «done»:
     uno cortado a medias hace fallar la importación, no la deja a medias.
  4. Comprueba el resultado ANTES de tocar nada: las mismas referencias,
     cada una del mismo tipo y apuntando a lo mismo, el mismo número de
     commits en total y en cada rama, y en el commit que tienes sacado,
     archivo por archivo, la misma ruta, el mismo modo y el mismo
     contenido, más los mismos autores, fechas y mensaje.
     Si algo falla hasta aquí, el error lo dice: «No he tocado nada».
  5. Cambia las piezas del repositorio (objetos, referencias, índice)
     apuntando ANTES cada paso en un diario: si algo falla, todo vuelve a
     como estaba; si el programa se cierra a medias, `finish_interrupted`
     lo deshace la próxima vez.
  6. El repositorio anterior queda ENTERO, como repositorio válido, en
     «.git/gitpush-respaldo-<formato>-FECHA», con un LEEME.txt que dice
     cómo recuperarlo.

Mientras dura, un cerrojo del sistema (`interlock`) impide que otra
publicación convierta o deshaga la misma carpeta a la vez.

Se conserva tal cual: la configuración (remotos, identidad…), la lista
privada (`info/exclude`), los ganchos y los objetos de Git LFS (se
nombran por su contenido, no por git). Se rehace el índice desde el
último commit, con las marcas de «no mirar este archivo» que tuviera
(`--assume-unchanged`, `--skip-worktree`): los archivos de la carpeta no
se leen ni se tocan, y el paso «Añadiendo archivos» de la publicación
vuelve a preparar lo que haya cambiado. Se rehace la lista de cambios
guardados con «git stash», con sus mensajes. No pasan las ramas de
seguimiento del remoto (`refs/remotes`, se vuelven a traer) ni el resto
del reflog (el «deshacer» de git); siguen en el respaldo.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePath
from typing import (Callable, Dict, List, NamedTuple, Optional, Sequence,
                    Set, Tuple)

from . import atomic, interlock
from .errors import StepError
from .fs import NO_WINDOW
from .git import BASE_ENV, Git
from .lfs import lfs_available, lfs_tracked
from .objectformat import (FORMATS, SHA1, describe, format_of_oid,
                           local_format)
from .safekeeping import require_quiet_repo
from .snapshot import remove_tree

Log = Callable[..., None]

WORK_PREFIX = "gitpush-formato-"
LOCK_NAME = "gitpush-formato.lock"
BACKUP_PREFIX = "gitpush-respaldo-"
JOURNAL = "diario.json"
README = "LEEME.txt"
JOURNAL_VERSION = 1

# Piezas del repositorio actual que se lleva el respaldo (las que existan)
# y piezas del nuevo que ocupan su sitio. Todo lo demás de `.git` (config,
# info/exclude, hooks, lfs…) se queda donde está.
OLD_PIECES = ("objects", "refs", "packed-refs", "logs", "index",
              "FETCH_HEAD", "ORIG_HEAD", "AUTO_MERGE")
NEW_PIECES = ("objects", "refs", "packed-refs")

# Referencias que no se convierten: copias de lo que hay en el remoto, que
# se vuelven a traer en cuanto hacen falta.
SKIPPED_REFS = ("refs/remotes/", "refs/prefetch/")
# Con HEAD suelto (sin rama), su commit viaja en esta referencia temporal.
DETACHED_REF = "refs/gitpush/cabeza-suelta"
# Cada cambio guardado con «git stash» viaja en una referencia temporal
# con este prefijo: la lista vive en el reflog de «refs/stash», que no se
# convierte, y sin ella `git stash list` saldría vacía.
STASH_PREFIX = "refs/gitpush/guardado/"
TEMP_NAMESPACE = "refs/gitpush/"

# Cerrojos de git: si alguno existe, otro programa está trabajando.
_GIT_LOCKS = ("index.lock", "HEAD.lock", "config.lock", "packed-refs.lock")

# Extensiones de repositorio con las que convertir no es seguro.
_BLOCKING_EXTENSIONS = {
    "compatobjectformat": "ya lleva una tabla de traducción entre formatos",
    "partialclone": "es una copia parcial (le faltan archivos de su "
                    "historial)",
}

# Un antivirus o un editor con git abierto pueden retener una carpeta un
# instante en Windows: se reintenta antes de rendirse.
_MOVE_ATTEMPTS = 6

# Cuánto se espera a que fast-export termine cuando fast-import ya acabó
# (o no llegó a arrancar). Lo normal es nada: se entera enseguida de que
# nadie lee. Si no, se le para: nunca se queda la publicación colgada.
_WAIT_SECONDS = 30

# Leyendo archivos de git para comparar contenidos: de cuánto en cuánto.
_CHUNK = 1 << 20

_BUSY = ("Otra publicación está convirtiendo el repositorio de esta carpeta "
         "ahora mismo. Espera a que termine y vuelve a publicar.")
# Lo que dice todo fallo de antes del cambio de piezas.
UNTOUCHED = "No he tocado nada."


def _quiet(text: str, tag: str = "dim") -> None:
    """Registro que no dice nada (si quien llama no pasa uno)."""


def _remove_dir(path: Path) -> bool:
    """Borra una carpeta NUESTRA, también si dentro hay archivos de solo
    lectura (en Windows git deja así sus paquetes, y `rmtree` a secas no
    puede con ellos). True si ya no está."""
    try:
        remove_tree(str(path))
    except OSError:
        pass
    return not os.path.lexists(str(path))


@dataclass(frozen=True)
class Conversion:
    """Lo que hizo `convert`.

    `converted` es False si no hacía falta (la carpeta ya usaba ese
    formato). `refs`: ramas y etiquetas convertidas; `commits`: commits
    en total; `backup`: carpeta con el repositorio anterior;
    `staged_reset`: había cambios preparados con «git add» que no estaban
    en ningún commit (siguen en los archivos; se vuelven a preparar).
    """
    source: str
    target: str
    converted: bool
    refs: int = 0
    commits: int = 0
    backup: str = ""
    staged_reset: bool = False


@dataclass(frozen=True)
class _Head:
    """A qué apunta HEAD: una rama (`symbolic`, con o sin commits) o, si
    está suelto, directamente un commit (`symbolic` vacío)."""
    symbolic: str
    oid: str


@dataclass(frozen=True)
class _IndexFlags:
    """Rutas del índice con marcas que dicen a git que no mire el archivo
    de la carpeta. Perderlas al rehacer el índice haría que git viera (y la
    publicación subiera) cambios que el usuario pidió no subir."""
    assume_unchanged: Tuple[bytes, ...]
    skip_worktree: Tuple[bytes, ...]

    def __bool__(self) -> bool:
        return bool(self.assume_unchanged or self.skip_worktree)


# ------------------------------------------------------------------ #
#  ¿Se puede convertir?                                               #
# ------------------------------------------------------------------ #
def _own_git_dir(git: Git, folder: Path) -> Path:
    """La carpeta `.git` del proyecto, si es una carpeta de verdad y es
    la que usa git. Lanza StepError si no: un `.git` que es un archivo
    (worktree, submódulo) o un enlace apunta a otro repositorio, que
    cambiar desde aquí afectaría a otros proyectos."""
    gd = folder / ".git"
    if os.path.islink(str(gd)) or not gd.is_dir():
        raise StepError(
            "La carpeta .git de este proyecto es un enlace o apunta a otro "
            "repositorio (un worktree o un submódulo): no puedo convertirla "
            "sin riesgo para el otro. No he tocado nada.")
    p = git.run(["rev-parse", "--absolute-git-dir"], cwd=str(folder),
                check=False, echo=False)
    real = (p.stdout or "").strip()
    misma = bool(real) and os.path.normcase(os.path.realpath(real)) == \
        os.path.normcase(os.path.realpath(str(gd)))
    if p.returncode != 0 or not misma:
        raise StepError("Git no usa la carpeta .git de este proyecto (¿una "
                        "variable GIT_DIR o un enlace?): no la convierto. "
                        "No he tocado nada.")
    return gd


def _extensions(git: Git, folder: str) -> Dict[str, str]:
    """{extensión: valor} de la configuración del repositorio."""
    p = git.run(["config", "--get-regexp", r"^extensions\."], cwd=folder,
                check=False, echo=False)
    valores: Dict[str, str] = {}
    for linea in (p.stdout or "").splitlines():
        clave, _, valor = linea.partition(" ")
        valores[clave.split(".", 1)[-1].lower()] = valor.strip().lower()
    return valores


def _config_true(git: Git, folder: str, key: str) -> bool:
    p = git.run(["config", "--bool", "--get", key], cwd=folder, check=False,
                echo=False)
    return (p.stdout or "").strip() == "true"


def _has_refs(git: Git, folder: str, prefix: str) -> bool:
    p = git.run(["for-each-ref", "--count=1", "--format=%(refname)", prefix],
                cwd=folder, check=True, echo=False)
    return bool((p.stdout or "").strip())


def _require_convertible(git: Git, folder: str, gd: Path) -> None:
    """Lanza StepError, sin haber tocado nada, si convertir no es seguro."""
    require_quiet_repo(folder, git)
    for cerrojo in _GIT_LOCKS:
        if (gd / cerrojo).exists():
            raise StepError(
                "Otro programa de git está trabajando en esta carpeta ahora "
                f"mismo (existe «.git/{cerrojo}»). Ciérralo (un editor, GitHub"
                " Desktop…) y vuelve a publicar. No he tocado nada.")
    if (gd / "sequencer").exists():
        raise StepError(
            "La carpeta tiene un cherry-pick o un revert de varios commits a "
            "medias. Termínalo o cancélalo primero («git cherry-pick --abort»"
            "). No he tocado nada.")
    worktrees = gd / "worktrees"
    if worktrees.is_dir() and any(worktrees.iterdir()):
        raise StepError(
            "Este repositorio tiene otras copias de trabajo enlazadas (git "
            "worktree): convertirlo las dejaría inservibles. Quítalas con "
            "«git worktree remove» y vuelve a publicar. No he tocado nada.")
    if (gd / "shallow").exists():
        raise StepError(
            "El repositorio de esta carpeta es una copia superficial (sin todo "
            "su historial) y no se puede convertir entero. No he tocado nada.")
    if _has_refs(git, folder, "refs/notes/"):
        raise StepError(
            "El repositorio de esta carpeta tiene notas de git («git notes»): "
            "se guardan con el identificador de cada commit y, al cambiar "
            "todos, quedarían desenganchadas. No he tocado nada.")
    injertos = gd / "info" / "grafts"
    if (injertos.is_file() and injertos.stat().st_size > 0) or \
            _has_refs(git, folder, "refs/replace/"):
        raise StepError(
            "El repositorio de esta carpeta usa sustituciones de commits (git "
            "replace o injertos): convertirlo cambiaría la historia que ves. "
            "No he tocado nada.")
    extensiones = _extensions(git, folder)
    for nombre, porque in _BLOCKING_EXTENSIONS.items():
        if extensiones.get(nombre):
            raise StepError(f"El repositorio de esta carpeta {porque}: no "
                            "puedo convertirlo sin riesgo. No he tocado nada.")
    refs = extensiones.get("refstorage", "files") or "files"
    if refs != "files":
        raise StepError(
            f"El repositorio de esta carpeta guarda sus ramas en formato "
            f"«{refs}»: no puedo convertirlo sin riesgo. No he tocado nada.")
    if _config_true(git, folder, "core.sparseCheckout") or \
            _config_true(git, folder, "index.sparse"):
        raise StepError(
            "Esta carpeta solo tiene sacada una parte del repositorio (sparse "
            "checkout): no puedo convertirlo sin riesgo de que la publicación "
            "tome por borrado lo que no está sacado. No he tocado nada.")
    _require_lfs_if_used(git, folder)


def _require_lfs_if_used(git: Git, folder: str) -> None:
    """Con archivos de Git LFS, Git LFS tiene que estar instalado: el
    índice se rehace, git vuelve a leer cada archivo y, sin LFS, tomaría
    por cambiado cada archivo grande y lo subiría entero."""
    if lfs_available(git):
        return
    if lfs_tracked(git, folder, git.tracked_files(folder)):
        raise StepError(
            "Este proyecto tiene archivos en Git LFS y Git LFS no está "
            "instalado: sin él, convertir el repositorio haría que se "
            "subieran enteros. Instálalo (https://git-lfs.com) y vuelve a "
            "publicar. No he tocado nada.")


def _head(git: Git, folder: str) -> _Head:
    """A qué apunta HEAD."""
    p = git.run(["symbolic-ref", "-q", "HEAD"], cwd=folder, check=False,
                echo=False)
    simbolica = (p.stdout or "").strip() if p.returncode == 0 else ""
    oid = git.sha(folder, "HEAD")
    if not simbolica and not oid:
        raise StepError("No pude leer a qué apunta HEAD en esta carpeta. No "
                        "he tocado nada.")
    return _Head(symbolic=simbolica, oid=oid)


def _index_flags(git: Git, folder: str) -> _IndexFlags:
    """Las marcas de cada ruta del índice (`git ls-files -v`: minúscula =
    «assume unchanged»; S = «skip worktree»)."""
    p = git.run(["ls-files", "-v", "-z"], cwd=folder, check=True, echo=False,
                binary=True)
    asumidas: List[bytes] = []
    saltadas: List[bytes] = []
    for item in (p.stdout or b"").split(b"\0"):
        if len(item) < 3 or item[1:2] != b" ":
            continue
        etiqueta, ruta = item[:1], item[2:]
        if etiqueta.islower():
            asumidas.append(ruta)
        if etiqueta.upper() == b"S":
            saltadas.append(ruta)
    return _IndexFlags(tuple(asumidas), tuple(saltadas))


def _stash_entries(git: Git, folder: str) -> List[Tuple[str, str]]:
    """(commit, mensaje) de cada cambio guardado con «git stash», del más
    nuevo al más viejo, como los enseña `git stash list`."""
    if not git.sha(folder, "refs/stash"):
        return []
    p = git.run(["log", "--walk-reflogs", "--format=%H%x00%gs",
                 "refs/stash", "--"], cwd=folder, check=True, echo=False)
    entradas: List[Tuple[str, str]] = []
    for linea in (p.stdout or "").splitlines():
        oid, _, mensaje = linea.partition("\x00")
        if oid:
            entradas.append((oid, mensaje))
    return entradas


def _stash_ref(numero: int) -> str:
    return f"{STASH_PREFIX}{numero:04d}"


def _drop_temp_refs(git: Git, folder: str) -> None:
    """Borra las referencias temporales de la conversión (HEAD suelto y la
    lista de «git stash»). Solo las nuestras: «refs/gitpush/» también lo
    usan otras partes de la app."""
    p = git.run(["for-each-ref", "--format=%(refname)", STASH_PREFIX],
                cwd=folder, check=False, echo=False)
    temporales = [DETACHED_REF] + [r for r in (p.stdout or "").splitlines()
                                   if r.startswith(STASH_PREFIX)]
    for ref in temporales:
        git.run(["update-ref", "-d", ref], cwd=folder, check=False,
                echo=False)


def _has_staged_changes(git: Git, folder: str) -> bool:
    p = git.run(["diff-index", "--cached", "--quiet", "HEAD", "--"],
                cwd=folder, check=False, echo=False)
    return p.returncode != 0


# ------------------------------------------------------------------ #
#  Exportar e importar                                                #
# ------------------------------------------------------------------ #
def _ref_args() -> List[str]:
    """Qué referencias se convierten: todas las de «refs/» menos las que
    no hace falta. Las exclusiones van ANTES de --glob: así se aplican (y
    HEAD no entra: suelto, viaja en DETACHED_REF)."""
    args = [f"--exclude={prefijo}*" for prefijo in SKIPPED_REFS]
    return args + ["--glob=*"]


# Lo que se compara de cada referencia: su tipo, el del objeto al que
# apunta si es una etiqueta anotada, y quién, cuándo y con qué título se
# hizo el commit (o la etiqueta) al que lleva. Los identificadores no se
# pueden comparar entre formatos, pero así dos ramas o dos etiquetas
# cambiadas de sitio no pasan.
_REF_FIELDS = ("objecttype", "*objecttype", "authorname", "authoremail",
               "authordate:raw", "committerdate:raw", "subject",
               "*authorname", "*authoremail", "*authordate:raw",
               "*committerdate:raw", "*subject", "taggername",
               "taggerdate:raw")
RefInfo = Tuple[str, ...]


def _refs_described(git: Git, repo_args: Sequence[str]) -> Dict[str, RefInfo]:
    """{referencia: (tipo, tipo al que apunta, datos del commit…)} de un
    repositorio, menos las que no se convierten. `repo_args`: cómo se le
    indica a git cuál (`--git-dir=…`)."""
    formato = "%(refname)" + "".join(f"%00%({campo})" for campo in _REF_FIELDS)
    p = git.run([*repo_args, "for-each-ref", f"--format={formato}"],
                check=True, echo=False)
    refs: Dict[str, RefInfo] = {}
    for linea in (p.stdout or "").splitlines():
        nombre, *campos = linea.split("\x00")
        if nombre and not nombre.startswith(SKIPPED_REFS):
            refs[nombre] = tuple(campos)
    return refs


_SIGNED_COMMITS: Dict[str, bool] = {}


def _supports_signed_commits(git: Git) -> bool:
    """¿Conoce este git `fast-export --signed-commits`? (Los anteriores
    quitaban las firmas de los commits sin que se les pidiera.)"""
    if git.exe not in _SIGNED_COMMITS:
        p = git.run(["fast-export", "-h"], check=False, echo=False)
        ayuda = (p.stdout or "") + (p.stderr or "")
        _SIGNED_COMMITS[git.exe] = "--signed-commits" in ayuda
    return _SIGNED_COMMITS[git.exe]


def _export_command(git: Git) -> List[str]:
    orden = [git.exe, "fast-export", "--use-done-feature",
             "--signed-tags=strip", "--reencode=no"]
    if _supports_signed_commits(git):
        orden.append("--signed-commits=strip")
    return orden + _ref_args()


def _reason(raw: bytes) -> str:
    """La línea que explica un fallo de git: la primera «fatal:» o
    «error:» (la última suele ser el aviso del informe de fallo de
    fast-import, que no dice nada al usuario)."""
    lineas = [x.strip() for x in raw.decode("utf-8", "replace").splitlines()
              if x.strip()]
    for linea in lineas:
        if linea.lower().startswith(("fatal:", "error:")):
            return linea
    return lineas[-1] if lineas else ""


def _mentions_gitlink(raw: bytes) -> bool:
    """¿Falló fast-import por el enlace de un submódulo («M 160000 …»)? Ese
    identificador es de OTRO repositorio y no tiene equivalente."""
    return b"160000" in raw


def _failure_reason(export_code: int, export_err: bytes,
                    import_err: bytes) -> str:
    """El motivo que se enseña cuando falla la exportación o la importación.
    Si fast-export se paró, fast-import solo ve el flujo cortado («stream
    ends early»): el motivo de verdad es el de fast-export. Si no, el de
    fast-import (el que decide)."""
    importar = _reason(import_err)
    exportar = _reason(export_err)
    cortado = not importar or "stream ends early" in importar.lower()
    if export_code != 0 and cortado:
        return exportar or importar or "sin mensaje de git"
    return importar or exportar or "sin mensaje de git"


def _export_import(git: Git, folder: str, new_repo: Path, log: Log) -> None:
    """`git fast-export | git fast-import` del repositorio de `folder` al
    de `new_repo`. Lanza StepError si cualquiera de los dos falla."""
    exportar = _export_command(git)
    importar = [git.exe, f"--git-dir={new_repo}", "fast-import", "--quiet",
                "--done"]
    log("$ git " + " ".join(exportar[1:]) + " | git fast-import --quiet "
        "--done", "cmd")
    entorno = dict(os.environ)
    entorno.update(BASE_ENV)
    with tempfile.TemporaryFile() as err_exportar, \
            tempfile.TemporaryFile() as err_importar:
        try:
            p1 = subprocess.Popen(exportar, cwd=folder,
                                  stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=err_exportar,
                                  creationflags=NO_WINDOW, env=entorno)
        except FileNotFoundError:
            raise StepError("No encuentro git para convertir el "
                            "repositorio.") from None
        try:
            p2 = subprocess.Popen(importar, cwd=folder, stdin=p1.stdout,
                                  stdout=subprocess.DEVNULL,
                                  stderr=err_importar,
                                  creationflags=NO_WINDOW, env=entorno)
        except BaseException:
            p1.kill()
            p1.wait(timeout=_WAIT_SECONDS)
            raise
        # Si fast-import se para, fast-export recibe el cierre y se para
        # también (en vez de quedarse esperando a que alguien lea).
        p1.stdout.close()
        codigo_importar = p2.wait()
        try:
            codigo_exportar = p1.wait(timeout=_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            p1.kill()
            codigo_exportar = p1.wait()
        err_exportar.seek(0)
        err_importar.seek(0)
        salida_exportar = err_exportar.read()
        salida_importar = err_importar.read()
    if codigo_exportar == 0 and codigo_importar == 0:
        return
    motivo = _failure_reason(codigo_exportar, salida_exportar,
                             salida_importar)
    if _mentions_gitlink(salida_importar):
        raise StepError(
            "El historial de esta carpeta incluye submódulos (otros "
            "repositorios dentro), y sus enlaces no se pueden pasar a otro "
            "formato. No he tocado nada.")
    raise StepError(f"No pude pasar el historial al formato nuevo ({motivo}). "
                    "No he tocado nada.")


# ------------------------------------------------------------------ #
#  Comprobar antes de cambiar nada                                    #
# ------------------------------------------------------------------ #
def _count(git: Git, repo_args: Sequence[str], revs: Sequence[str]) -> int:
    p = git.run([*repo_args, "rev-list", "--count", *revs], check=True,
                echo=False)
    return int((p.stdout or "0").strip() or 0)


def _sha1_of_blobs(git: Git, repo_args: Sequence[str],
                   oids: Sequence[str]) -> Dict[str, str]:
    """{identificador: SHA-1 de su contenido como blob de git} de varios
    archivos de un repositorio de otro formato: el identificador que
    tendrían en un repositorio SHA-1. Se leen con un solo `cat-file
    --batch` y por trozos (un archivo enorme no se carga entero)."""
    pendientes = list(dict.fromkeys(oids))
    if not pendientes:
        return {}
    entorno = dict(os.environ)
    entorno.update(BASE_ENV)
    try:
        p = subprocess.Popen([git.exe, *repo_args, "cat-file", "--batch"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL,
                             creationflags=NO_WINDOW, env=entorno)
    except FileNotFoundError:
        raise StepError("No encuentro git para comprobar la conversión."
                        ) from None
    ids: Dict[str, str] = {}
    try:
        # Por lotes que caben en el búfer de la tubería: git responde en el
        # mismo orden y nunca quedan los dos esperando.
        for inicio_lote in range(0, len(pendientes), 256):
            lote = pendientes[inicio_lote:inicio_lote + 256]
            p.stdin.write(b"".join(oid.encode("ascii") + b"\n"
                                   for oid in lote))
            p.stdin.flush()
            for oid in lote:
                cabeza = p.stdout.readline().split()
                if len(cabeza) < 3 or cabeza[1] != b"blob":
                    raise StepError(f"falta el archivo {oid} del último "
                                    "commit")
                tamano = int(cabeza[2])
                resumen = hashlib.sha1(b"blob %d\0" % tamano)
                quedan = tamano
                while quedan:
                    trozo = p.stdout.read(min(quedan, _CHUNK))
                    if not trozo:
                        raise StepError("git cortó la lectura de un archivo")
                    resumen.update(trozo)
                    quedan -= len(trozo)
                p.stdout.read(1)                   # el salto de línea final
                ids[oid] = resumen.hexdigest()
    finally:
        for tubo in (p.stdin, p.stdout):
            try:
                tubo.close()
            except OSError:
                pass
        p.wait()
    return ids


def _tree_contents(git: Git, repo_args: Sequence[str], rev: str, fmt: str
                   ) -> List[Tuple[str, str, str, str]]:
    """(ruta, modo, tipo, contenido) de cada entrada del árbol de `rev`.

    «Contenido» es el SHA-1 del archivo como blob de git: en un
    repositorio SHA-1 es su identificador; en uno SHA-256 se calcula
    leyendo cada archivo. Así se comparan los dos repositorios archivo a
    archivo y byte a byte, aunque sus identificadores sean distintos."""
    p = git.run([*repo_args, "ls-tree", "-r", "--full-tree", "-z", rev],
                check=True, echo=False, binary=True)
    entradas: List[Tuple[str, str, str, str]] = []
    for item in (p.stdout or b"").split(b"\0"):
        if not item:
            continue
        cabeza, _, ruta = item.partition(b"\t")
        modo, tipo, oid = cabeza.decode("ascii", "replace").split()[:3]
        entradas.append((os.fsdecode(ruta), modo, tipo, oid))
    if fmt != SHA1:
        blobs = [oid for _ruta, _modo, tipo, oid in entradas if tipo == "blob"]
        ids = _sha1_of_blobs(git, repo_args, blobs)
        entradas = [(ruta, modo, tipo, ids[oid] if tipo == "blob" else oid)
                    for ruta, modo, tipo, oid in entradas]
    return sorted(entradas)


def _metadata(git: Git, repo_args: Sequence[str], rev: str) -> bytes:
    """Autor, committer, fechas y mensaje del commit `rev`, byte a byte."""
    p = git.run([*repo_args, "log", "-1", "--date=raw",
                 "--format=%an%x00%ae%x00%ad%x00%cn%x00%ce%x00%cd%x00%B", rev],
                check=True, echo=False, binary=True)
    return p.stdout or b""


def _verify(git: Git, gd: Path, new_repo: Path, head: _Head,
            old_refs: Dict[str, RefInfo], source: str, target: str) -> int:
    """Lanza StepError si el repositorio nuevo no es el viejo con otros
    identificadores. Devuelve el número total de commits."""
    viejo = [f"--git-dir={gd}"]
    nuevo = [f"--git-dir={new_repo}"]
    nuevas = _refs_described(git, nuevo)
    if nuevas != old_refs:
        distintas = sorted(set(old_refs) ^ set(nuevas)) or sorted(
            r for r in old_refs if old_refs[r] != nuevas.get(r))
        raise StepError("La conversión no dejó las mismas ramas y etiquetas "
                        f"(por ejemplo «{distintas[0]}»). No he tocado nada.")
    total = 0
    if old_refs:
        total = _count(git, viejo, _ref_args())
        if _count(git, nuevo, ["--all"]) != total:
            raise StepError("La conversión no dejó el mismo número de commits. "
                            "No he tocado nada.")
    for ref, info in old_refs.items():
        if ref.startswith("refs/heads/") and info[:1] == ("commit",):
            if _count(git, viejo, [ref]) != _count(git, nuevo, [ref]):
                raise StepError(f"La rama «{ref[len('refs/heads/'):]}» no "
                                "quedó con los mismos commits. No he tocado "
                                "nada.")
    if head.oid:
        despues = head.symbolic or DETACHED_REF
        if _tree_contents(git, viejo, head.oid, source) != \
                _tree_contents(git, nuevo, despues, target):
            raise StepError("La conversión no dejó los mismos archivos en tu "
                            "último commit. No he tocado nada.")
        if _metadata(git, viejo, head.oid) != _metadata(git, nuevo, despues):
            raise StepError("La conversión cambió el autor, la fecha o el "
                            "mensaje de tu último commit. No he tocado nada.")
    return total


# ------------------------------------------------------------------ #
#  El diario: lo que se cambió, para poder deshacerlo                 #
# ------------------------------------------------------------------ #
# Las rutas del diario son RELATIVAS a `.git`: así se deshace bien aunque
# la carpeta del proyecto haya cambiado de sitio o de nombre entre medias.
def _write_journal(path: Path, state: Dict[str, object]) -> None:
    atomic.write_text(str(path), json.dumps(state, ensure_ascii=False,
                                            indent=1))


def _safe_relative(rel: object) -> bool:
    """¿Es `rel` una ruta relativa que no se sale de `.git`? (Un diario
    manipulado no debe poder mover nada de fuera.)"""
    if not isinstance(rel, str) or not rel:
        return False
    ruta = PurePath(rel)
    return not ruta.is_absolute() and ".." not in ruta.parts and \
        not ruta.drive


def _read_journal(path: Path) -> Optional[Dict[str, object]]:
    """El diario, o None si no hay, no es de esta versión o tiene rutas
    que no son de dentro de `.git`."""
    try:
        estado = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(estado, dict) or \
            estado.get("version") != JOURNAL_VERSION:
        return None
    movimientos = estado.get("movimientos")
    if not isinstance(movimientos, list):
        return None
    for clave in ("hechos", "deshechos"):
        valor = estado.get(clave, 0)
        if not isinstance(valor, int) or isinstance(valor, bool) or \
                not 0 <= valor <= len(movimientos):
            return None
    rutas: List[object] = [estado.get("respaldo")]
    for par in movimientos:
        if not isinstance(par, list) or len(par) != 2:
            return None
        rutas.extend(par)
    rutas.extend(estado.get("creados", []) or [])
    if not all(_safe_relative(r) for r in rutas):
        return None
    return estado


def _move(src: str, dst: str) -> None:
    """Cambia `src` de sitio a `dst` (que no debe existir si es carpeta),
    reintentando si Windows la tiene retenida un instante."""
    for intento in range(_MOVE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if intento == _MOVE_ATTEMPTS - 1:
                raise
            time.sleep(0.1 * (intento + 1))


def _moved(state: Dict[str, object]) -> List[Tuple[str, str, bool]]:
    """(origen, destino, seguro) de cada pieza que PUDO moverse: las
    apuntadas como hechas (seguro=True) y la que estaba en marcha cuando
    se cortó (seguro=False: quizá no llegó a moverse).

    Las siguientes nunca empezaron y no se tocan: su destino puede ser
    justo una pieza ORIGINAL (los objetos nuevos van a «.git/objects»
    después de que los viejos se vayan al respaldo; si el corte llegó
    antes, en «.git/objects» siguen estando los de siempre)."""
    movimientos = list(state.get("movimientos", []))
    hechos = int(state.get("hechos", 0))
    piezas: List[Tuple[str, str, bool]] = []
    for numero in range(min(hechos + 1, len(movimientos))):
        origen, destino = movimientos[numero]
        piezas.append((origen, destino, numero < hechos))
    return piezas


def _remove_created(gd: Path, rels: Sequence[str]) -> List[str]:
    """Borra lo que git creó en `.git` DESPUÉS del cambio de piezas (el
    índice nuevo, el reflog nuevo…). Solo se llama antes de devolver
    ninguna pieza a su sitio: en ese momento, lo que haya con esos nombres
    es nuevo seguro (lo original está en el respaldo)."""
    problemas: List[str] = []
    for rel in rels:
        ruta = gd / rel
        try:
            if ruta.is_symlink() or ruta.is_file():
                ruta.unlink()
            elif ruta.is_dir() and not _remove_dir(ruta):
                problemas.append(str(ruta))
        except OSError:
            problemas.append(str(ruta))
    return problemas


def _undo_move(origen: str, destino: str, seguro: bool, sello: str
               ) -> bool:
    """Devuelve una pieza a su sitio. True si quedó bien (devuelta, o ya
    estaba en su sitio); False si no está en ninguno de los dos lados."""
    if not os.path.lexists(destino):
        return os.path.lexists(origen)      # nunca se movió, o ya volvió
    if os.path.lexists(origen):
        if not seguro:
            return True                     # el corte llegó antes de moverla
        # Algo ocupa su sitio (no debería): se aparta, no se borra.
        _move(origen, f"{origen}.gitpush-descartado-{sello}")
    _move(destino, origen)
    return True


def _undo(state: Dict[str, object], gd: Path,
          journal: Optional[Path] = None) -> List[str]:
    """Deshace lo apuntado en el diario y devuelve lo que no pudo
    deshacer (vacío si todo quedó como estaba).

    Por orden: borra lo creado después del cambio, devuelve cada pieza a
    su sitio (de la última a la primera) y restaura la configuración y
    HEAD desde las copias del respaldo. Cada paso se apunta en el diario
    (`journal`) en cuanto se da: si esto también se corta, la próxima vez
    se sigue desde ahí y nada se deshace dos veces. Deshacer dos veces sí
    sería grave: en «.git/objects» ya estarían otra vez los objetos de
    siempre, y «devolverlos» los mandaría a la carpeta de trabajo, que
    después se borra.
    """
    def guardar() -> None:
        if journal is not None:
            _write_journal(journal, state)

    if not state.get("creados_quitados"):
        problemas = _remove_created(gd, list(state.get("creados", []) or []))
        if problemas:
            return problemas
        state["creados_quitados"] = True
        guardar()
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    pendientes = list(reversed(_moved(state)))
    for numero in range(int(state.get("deshechos", 0)), len(pendientes)):
        rel_origen, rel_destino, seguro = pendientes[numero]
        origen, destino = str(gd / rel_origen), str(gd / rel_destino)
        try:
            bien = _undo_move(origen, destino, seguro, sello)
        except OSError:
            bien = False
        if not bien:
            return [origen]
        state["deshechos"] = numero + 1
        guardar()
    respaldo = gd / str(state.get("respaldo", ""))
    problemas = []
    for clave, nombre in (("config_tocada", "config"), ("head_tocada", "HEAD")):
        if not state.get(clave):
            continue
        try:
            atomic.write_bytes(str(gd / nombre),
                               (respaldo / nombre).read_bytes())
        except OSError:
            problemas.append(str(gd / nombre))
    return problemas


def _remove_backup_shell(backup: Path) -> None:
    """Borra la carpeta de respaldo de un intento deshecho, solo si ya no
    guarda ninguna pieza del repositorio (únicamente las copias de config
    y HEAD, que siguen en su sitio)."""
    if not backup.name.startswith(BACKUP_PREFIX) or not backup.is_dir() \
            or os.path.islink(str(backup)):
        return
    if any(os.path.lexists(str(backup / pieza)) for pieza in OLD_PIECES):
        return
    _remove_dir(backup)


# ------------------------------------------------------------------ #
#  El cambio de piezas                                                #
# ------------------------------------------------------------------ #
def _set_format_config(git: Git, gd: Path, target: str) -> None:
    archivo = str(gd / "config")
    # Con `--file` git no necesita el repositorio; el sitio desde donde se
    # lanza se fija igual, para no depender de dónde arrancó la app.
    sitio = str(gd)
    if target == "sha256":
        git.run(["config", "--file", archivo, "core.repositoryformatversion",
                 "1"], cwd=sitio, check=True, echo=False)
        git.run(["config", "--file", archivo, "extensions.objectformat",
                 target], cwd=sitio, check=True, echo=False)
        return
    p = git.run(["config", "--file", archivo, "--unset-all",
                 "extensions.objectformat"], cwd=sitio, check=False,
                echo=False)
    if p.returncode not in (0, 5):        # 5: no estaba
        raise StepError("No pude actualizar la configuración del "
                        "repositorio.")


def _index_paths(git: Git, folder: str) -> Set[bytes]:
    p = git.run(["ls-files", "-z"], cwd=folder, check=True, echo=False,
                binary=True)
    return {ruta for ruta in (p.stdout or b"").split(b"\0") if ruta}


def _restore_flags(git: Git, folder: str, flags: _IndexFlags) -> None:
    """Vuelve a poner en el índice nuevo las marcas que tenía el viejo (en
    las rutas que siguen en él) y comprueba que han quedado."""
    if not flags:
        return
    presentes = _index_paths(git, folder)
    esperadas = {
        "--assume-unchanged": sorted(set(flags.assume_unchanged) & presentes),
        "--skip-worktree": sorted(set(flags.skip_worktree) & presentes),
    }
    for opcion, rutas in esperadas.items():
        if rutas:
            git.run(["update-index", opcion, "-z", "--stdin"], cwd=folder,
                    check=True, echo=False, binary=True,
                    input=b"".join(ruta + b"\0" for ruta in rutas))
    quedan = _index_flags(git, folder)
    if sorted(quedan.assume_unchanged) != esperadas["--assume-unchanged"] or \
            sorted(quedan.skip_worktree) != esperadas["--skip-worktree"]:
        raise StepError("no pude conservar las marcas de los archivos que git "
                        "no debe mirar")


def _rebuild_stash(git: Git, folder: str, target: str,
                   entries: Sequence[Tuple[str, str]]) -> None:
    """Rehace en el repositorio ya convertido la lista de «git stash», del
    más viejo al más nuevo y con los mismos mensajes, y comprueba que ha
    quedado igual."""
    if not entries:
        return
    nuevos: List[str] = []
    for numero in range(len(entries)):
        oid = git.sha(folder, _stash_ref(numero))
        if format_of_oid(oid) != target:
            raise StepError("no encontré un cambio guardado (git stash) en el "
                            "repositorio convertido")
        nuevos.append(oid)
    git.run(["update-ref", "-d", "refs/stash"], cwd=folder, check=True,
            echo=False)
    for numero in reversed(range(len(entries))):
        git.run(["stash", "store", "-q", "-m", entries[numero][1],
                 nuevos[numero]], cwd=folder, check=True, echo=False)
    # Las referencias temporales las quita la limpieza de después del
    # cambio (`_drop_temp_refs`), también si esto se corta.
    quedan = _stash_entries(git, folder)
    if [oid for oid, _ in quedan] != nuevos or \
            [m for _, m in quedan] != [m for _, m in entries]:
        raise StepError("no pude rehacer la lista de cambios guardados (git "
                        "stash)")


def _check_result(git: Git, folder: str, target: str, head: _Head,
                  total: int) -> None:
    """Lanza StepError si el repositorio, ya en su sitio, no está bien."""
    if local_format(git, folder) != target:
        raise StepError("el repositorio no quedó en el formato pedido")
    if not head.oid:
        return
    actual = git.sha(folder, "HEAD")
    if format_of_oid(actual) != target:
        raise StepError("HEAD no quedó apuntando a un commit del formato "
                        "nuevo")
    if total and _count(git, ["-C", folder], ["HEAD"]) > total:
        raise StepError("HEAD tiene más commits de los convertidos")
    # El índice recién hecho tiene que ser exactamente el último commit.
    p = git.run(["diff-index", "--cached", "--quiet", "HEAD", "--"],
                cwd=folder, check=False, echo=False)
    if p.returncode != 0:
        raise StepError("el índice no quedó igual que el último commit")


def _readme_text(source: str, target: str, backup: Path) -> str:
    cuando = datetime.now().strftime("%d/%m/%Y %H:%M")
    return (f"Repositorio anterior de esta carpeta (formato {describe(source)}),"
            f" guardado por GitPush Studio el {cuando} al convertir el de la "
            f"carpeta a {describe(target)} para poder publicar en un "
            "repositorio de GitHub de ese formato.\n\n"
            "Está completo: todas sus ramas, etiquetas e historial, tal como "
            "estaban. Para mirar o recuperar algo, clónalo en otra carpeta:\n\n"
            f'    git clone "{backup}" recuperado\n\n'
            "Ocupa lo mismo que el historial del proyecto. Si no lo "
            "necesitas, puedes borrar esta carpeta.\n")


def _plan_moves(gd: Path, work_rel: str, backup_rel: str) -> List[List[str]]:
    """Los cambios de sitio, en orden y relativos a `.git`: primero se van
    al respaldo TODAS las piezas viejas y solo después llegan las nuevas.
    Así una pieza nueva nunca cae encima de una vieja (que no se puede
    borrar: sería perder el historial)."""
    movimientos: List[List[str]] = []
    for pieza in OLD_PIECES:
        if os.path.lexists(str(gd / pieza)):
            movimientos.append([pieza, f"{backup_rel}/{pieza}"])
    nuevo_rel = f"{work_rel}/nuevo"
    for pieza in NEW_PIECES:
        if os.path.lexists(str(gd / nuevo_rel / pieza)):
            movimientos.append([f"{nuevo_rel}/{pieza}", pieza])
    return movimientos


def _swap(git: Git, folder: str, gd: Path, work: Path, backup: Path,
          source: str, target: str, head: _Head, total: int,
          flags: _IndexFlags, stash: Sequence[Tuple[str, str]]) -> None:
    """Pone el repositorio nuevo en lugar del viejo, apuntando cada paso
    en el diario ANTES de darlo. Si algo falla, lo deshace y lanza
    StepError (el repositorio queda exactamente como estaba)."""
    diario = work / JOURNAL
    estado: Dict[str, object] = {
        "version": JOURNAL_VERSION, "fase": "cambiando",
        "origen": source, "destino": target, "respaldo": backup.name,
        "movimientos": _plan_moves(gd, work.name, backup.name), "hechos": 0,
        "config_tocada": False, "head_tocada": False, "creados": [],
        "creados_quitados": False, "deshechos": 0,
    }
    try:
        _write_journal(diario, estado)
    except OSError as error:
        _remove_dir(work)
        raise StepError("No pude escribir el diario de la conversión "
                        f"({error}). No he tocado nada.") from error
    try:
        backup.mkdir()
        shutil.copy2(str(gd / "HEAD"), str(backup / "HEAD"))
        shutil.copy2(str(gd / "config"), str(backup / "config"))
        movimientos = estado["movimientos"]
        for numero, (origen, destino) in enumerate(movimientos, 1):
            _move(str(gd / origen), str(gd / destino))
            estado["hechos"] = numero
            _write_journal(diario, estado)
        # Desde aquí, lo que git cree con el nombre de una pieza vieja (el
        # índice, el reflog…) es del repositorio nuevo: deshacer lo borra.
        ocupadas = {destino for origen, destino in movimientos
                    if origen.startswith(work.name + "/")}
        estado["creados"] = [pieza for pieza in OLD_PIECES
                             if pieza not in ocupadas]
        estado["config_tocada"] = True
        _write_journal(diario, estado)
        _set_format_config(git, gd, target)
        if not head.symbolic:
            estado["head_tocada"] = True
            _write_journal(diario, estado)
            nuevo = git.sha(folder, DETACHED_REF)
            if format_of_oid(nuevo) != target:
                raise StepError("no encontré tu commit actual en el "
                                "repositorio convertido")
            atomic.write_text(str(gd / "HEAD"), nuevo + "\n")
        _rebuild_stash(git, folder, target, stash)
        if head.oid:
            git.run(["read-tree", "HEAD"], cwd=folder, check=True,
                    echo=False)
            _restore_flags(git, folder, flags)
        _check_result(git, folder, target, head, total)
        estado["fase"] = "hecho"
        _write_journal(diario, estado)
    except BaseException as error:
        problemas = _undo(estado, gd, diario)
        if problemas:
            raise StepError(
                "La conversión falló a medias y no he podido dejar todo como "
                f"estaba (por ejemplo «{problemas[0]}»). Cierra los programas "
                "que estén usando la carpeta y vuelve a publicar: lo "
                "terminaré de deshacer entonces.") from error
        # El repositorio que vuelve no tiene referencias temporales: se
        # quitaron de él antes de empezar el cambio.
        _remove_dir(work)
        _remove_backup_shell(backup)
        if isinstance(error, (StepError, OSError, subprocess.SubprocessError)):
            raise StepError(
                f"No pude convertir el repositorio de la carpeta ({error}). "
                "Lo he dejado exactamente como estaba.") from error
        raise


# ------------------------------------------------------------------ #
#  Lo de fuera                                                        #
# ------------------------------------------------------------------ #
def _free_dir(base: Path, prefix: str, stamp: str) -> Path:
    candidato = base / f"{prefix}{stamp}"
    numero = 2
    while os.path.lexists(str(candidato)):
        candidato = base / f"{prefix}{stamp}-{numero}"
        numero += 1
    return candidato


def _leftovers(gd: Path) -> List[Path]:
    """Carpetas de trabajo de conversiones que no terminaron."""
    return [trabajo for trabajo in sorted(gd.glob(WORK_PREFIX + "*"))
            if trabajo.is_dir() and not os.path.islink(str(trabajo))]


def convert(git: Git, folder: str, target: str, log: Log = _quiet
            ) -> Conversion:
    """Convierte el repositorio de `folder` al formato `target` ("sha1" o
    "sha256") sin tocar sus archivos. Ver el comentario del módulo.

    Lanza StepError si no se puede o algo falla; en ese caso el
    repositorio queda exactamente como estaba.
    """
    if target not in FORMATS:
        raise ValueError(f"formato desconocido: {target!r}")
    # Todo con rutas absolutas: git se lanza desde sitios distintos (la
    # carpeta, el repositorio nuevo) y una ruta relativa apuntaría a otro
    # sitio en cada uno (por ejemplo, DENTRO de los archivos del proyecto).
    folder = os.path.abspath(folder)
    gd = _own_git_dir(git, Path(folder))
    origen = local_format(git, folder)
    if origen == target:
        return Conversion(source=origen, target=target, converted=False)
    try:
        with interlock.hold(str(gd / LOCK_NAME)):
            return _convert_locked(git, folder, gd, origen, target, log)
    except interlock.Busy:
        raise StepError(f"{_BUSY} {UNTOUCHED}") from None


class _Ready(NamedTuple):
    """El repositorio nuevo, ya comprobado, en la carpeta de trabajo; y lo
    que el cambio de piezas tiene que conservar del viejo."""
    head: _Head
    flags: _IndexFlags
    stash: Tuple[Tuple[str, str], ...]
    staged: bool                 # había cambios preparados con «git add»
    work: Path
    backup: Path
    refs: int                    # ramas y etiquetas (sin las temporales)
    total: int                   # commits en total


def _untouched(error: StepError) -> StepError:
    """El fallo de antes del cambio de piezas, diciendo que no se tocó
    nada (si no lo dice ya). Un «Falló: git …» a secas dejaría la duda."""
    texto = str(error)
    if UNTOUCHED in texto:
        return error
    return StepError(f"{texto} {UNTOUCHED}")


def _convert_locked(git: Git, folder: str, gd: Path, source: str,
                    target: str, log: Log) -> Conversion:
    try:
        listo = _prepare(git, folder, gd, source, target, log)
    except StepError as error:
        raise _untouched(error) from error
    _swap(git, folder, gd, listo.work, listo.backup, source, target,
          listo.head, listo.total, listo.flags, listo.stash)
    _drop_temp_refs(git, folder)
    _remove_dir(listo.work)       # si no se puede, se recoge la próxima vez
    try:
        atomic.write_text(str(listo.backup / README),
                          _readme_text(source, target, listo.backup))
    except OSError:
        pass                    # el respaldo vale igual sin su explicación
    return Conversion(source=source, target=target, converted=True,
                      refs=listo.refs, commits=listo.total,
                      backup=str(listo.backup), staged_reset=listo.staged)


def _prepare(git: Git, folder: str, gd: Path, source: str, target: str,
             log: Log) -> _Ready:
    """Todo lo de antes del cambio de piezas: comprobar que se puede, leer
    lo que hay que conservar, crear el repositorio nuevo y comprobarlo.

    El repositorio de la carpeta no cambia: las referencias temporales que
    se le ponen para que viajen el HEAD suelto y la lista de «git stash»
    se quitan antes de salir, también si algo falla. Lanza StepError.
    """
    if _leftovers(gd):
        raise StepError("Hay una conversión anterior sin terminar en esta "
                        "carpeta: vuelve a publicar para que la deshaga "
                        "primero.")
    _require_convertible(git, folder, gd)
    head = _head(git, folder)
    flags = _index_flags(git, folder)
    stash = tuple(_stash_entries(git, folder))
    preparado = bool(head.oid) and _has_staged_changes(git, folder)
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    trabajo = _free_dir(gd, WORK_PREFIX, sello)
    respaldo = _free_dir(gd, f"{BACKUP_PREFIX}{source}-", sello)
    nuevo = trabajo / "nuevo"
    try:
        trabajo.mkdir()
    except OSError as error:
        raise StepError("No pude crear la carpeta de trabajo de la conversión "
                        f"dentro de .git ({error}).") from error
    try:
        if not head.symbolic:
            git.run(["update-ref", DETACHED_REF, head.oid], cwd=folder,
                    check=True, echo=False)
        for numero, (oid, _mensaje) in enumerate(stash):
            git.run(["update-ref", _stash_ref(numero), oid], cwd=folder,
                    check=True, echo=False)
        refs = _refs_described(git, [f"--git-dir={gd}"])
        git.run(["init", "--bare", "-q", f"--object-format={target}",
                 str(nuevo)], cwd=folder, check=True, echo=False)
        _export_import(git, folder, nuevo, log)
        total = _verify(git, gd, nuevo, head, refs, source, target)
        # Las temporales ya viajan en el nuevo; en el viejo (que irá al
        # respaldo) sobran.
        _drop_temp_refs(git, folder)
    except BaseException as error:
        _drop_temp_refs(git, folder)
        _remove_dir(trabajo)
        if isinstance(error, (OSError, subprocess.SubprocessError)):
            raise StepError(f"No pude preparar la conversión ({error})."
                            ) from error
        raise
    propias = [ref for ref in refs if not ref.startswith(TEMP_NAMESPACE)]
    return _Ready(head=head, flags=flags, stash=stash, staged=preparado,
                  work=trabajo, backup=respaldo, refs=len(propias),
                  total=total)


def finish_interrupted(git: Git, folder: str, log: Log = _quiet) -> bool:
    """Deshace una conversión que se quedó a medias (el programa se cerró,
    se fue la luz) y deja el repositorio como estaba antes de ella; recoge
    los restos de una que sí terminó. Devuelve True si había algo que
    deshacer.

    No usa git hasta que el repositorio vuelve a estar entero (a medias,
    git ni siquiera lo reconoce como repositorio). Lanza StepError si no
    puede deshacerla del todo o si otra publicación está convirtiendo la
    carpeta ahora mismo: mejor no publicar sobre un repositorio a medio
    cambiar.
    """
    folder = os.path.abspath(folder)
    gd = Path(folder) / ".git"
    if os.path.islink(str(gd)) or not gd.is_dir() or not _leftovers(gd):
        return False
    try:
        with interlock.hold(str(gd / LOCK_NAME)):
            return _finish_locked(git, folder, gd, log)
    except interlock.Busy:
        raise StepError(_BUSY) from None


def _remove_leftover(trabajo: Path) -> None:
    """Borra la carpeta de trabajo de una conversión ya resuelta. Lanza
    StepError si no se puede: mientras esté, no se puede volver a
    convertir (se tomaría por una conversión a medias)."""
    if not _remove_dir(trabajo):
        raise StepError(
            "No pude borrar lo que quedó de una conversión anterior del "
            f"repositorio («.git/{trabajo.name}»). Cierra los programas que "
            "estén usando la carpeta y vuelve a publicar.")


def _finish_locked(git: Git, folder: str, gd: Path, log: Log) -> bool:
    hubo = False
    for trabajo in _leftovers(gd):
        estado = _read_journal(trabajo / JOURNAL)
        if estado is None or estado.get("fase") == "hecho":
            # Sin diario no se llegó a cambiar nada (se escribe antes del
            # primer cambio); con «hecho», todo estaba ya en su sitio y solo
            # quedaba recoger. En los dos casos el repositorio de la carpeta
            # tiene que estar entero: si no, algo de fuera lo ha tocado y no
            # se adivina.
            if not (gd / "objects").is_dir() or not (gd / "refs").is_dir():
                raise StepError(
                    "El repositorio de esta carpeta quedó a medio convertir y "
                    "no sé deshacerlo solo. Tu historial está entero en la "
                    f"carpeta «.git/{BACKUP_PREFIX}…»: no la borres y pide "
                    "ayuda antes de publicar.")
            _remove_leftover(trabajo)
            _drop_temp_refs(git, folder)
            continue
        problemas = _undo(estado, gd, trabajo / JOURNAL)
        if problemas:
            raise StepError(
                "Una conversión anterior del repositorio se quedó a medias y "
                f"no he podido deshacerla del todo (por ejemplo «{problemas[0]}»"
                "). Cierra los programas que estén usando la carpeta y vuelve "
                "a publicar.")
        _remove_leftover(trabajo)
        _remove_backup_shell(gd / str(estado.get("respaldo", "")))
        log("  ⚠ La última conversión del repositorio se quedó a medias: lo "
            "he dejado como estaba antes de ella.", "warn")
        hubo = True
    return hubo
