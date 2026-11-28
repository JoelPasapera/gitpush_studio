# -*- coding: utf-8 -*-
"""Aplicar un zip como nueva versión del proyecto.

Te entregan «app_3.8.0.zip» con el proyecto entero en su versión nueva.
Aquí se compara con tu carpeta y se lleva a ella, en dos tiempos:

    plan = plan_zip(zip, carpeta, ignorar)       # no toca NADA: solo mira
    … la ventana enseña cada archivo y eliges …
    resultado = apply_zip(plan, aplicar, borrar)

Reglas (cada una tiene su prueba):

  · Lo que trae el zip se escribe tal cual, byte a byte. Lo que ya está
    igual no se toca, tampoco si solo cambian los finales de línea
    («\\r\\n» de Windows frente a «\\n»).
  · Lo que no viene en el zip NO se borra, salvo los archivos que marques
    uno a uno. Y aun marcados, solo se borran si su contenido sigue
    siendo idéntico al que se guardó en la copia de antes.
  · Lo que ignoras en el proyecto (.gitignore, la lista privada, el
    cuadro de ignorar: tu .env, tus datos) ni se crea, ni se pisa, ni se
    borra.
  · Nunca fuera de la carpeta ni a través de un enlace; nunca dentro de
    .git; nada que el zip no pueda justificar (ver `zipsource`).
  · Antes de escribir, una copia exacta de lo que se va a pisar o borrar:
    en un repositorio, una rama «respaldo-FECHA» que no se publica y se
    recupera desde «Versiones»; fuera de git, una carpeta en
    ~/.gitpush_studio/respaldos.
  · Entre revisar y aplicar no puede cambiar nada, ni en la carpeta ni
    en el zip: si algo cambió, no se escribe nada.
  · Antes de escribir se descomprime entero lo que se va a escribir: un
    zip dañado a mitad no deja la carpeta a medias.
  · Si alguna escritura falla, no se borra nada.
"""

import os
import shutil
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Callable, Dict, Iterable, List, Optional, Sequence, Set,
                    Tuple)

from . import diff
from .apply_txt import (BACKUP_ROOT, FolderListings, make_parents,
                        resolve_target, split_safe_path)
from .atomic import create_exclusive, write_bytes
from .errors import StepError
from .fs import fmt_size
from .git import Git
from .ignore import (IgnoreMatcher, clean_patterns, merged_patterns,
                     nested_rules, read_gitignore)
from .safekeeping import backup as git_backup
from .safekeeping import (inside_real_folders, prune_empty_dirs,
                          remove_verified, stat_signature)
from .textenc import detect
from .versions import text_lines
from .walk import collect_included
from .zipsource import (ZipEntry, ZipListing, ZipReader, path_key,
                        read_listing)

STATUS_CHANGED = "cambia"
STATUS_NEW = "nuevo"
STATUS_MISSING = "no viene"      # está en la carpeta y no en el zip
STATUS_IGNORED = "ignorado"      # lo ignoras en el proyecto: no se toca
STATUS_REJECTED = "rechazado"
STATUS_SAME = "igual"
# En este orden se enseñan.
STATUSES = (STATUS_CHANGED, STATUS_NEW, STATUS_MISSING, STATUS_IGNORED,
            STATUS_REJECTED, STATUS_SAME)
WRITABLE = (STATUS_CHANGED, STATUS_NEW)

# Más allá de esto un archivo se compara byte a byte por trozos, sin
# mirar los finales de línea (no es código que se edite a mano).
MAX_COMPARE_BYTES = 64 * 1024 * 1024
# Más allá de esto no se cuentan las líneas que cambian (ni se enseñan).
MAX_DIFF_BYTES = 8 * 1024 * 1024
# Lo que se deja libre en el disco además de lo que se va a escribir.
FREE_SPACE_MARGIN = 64 * 1024 * 1024
# Lo que se lee de cada vez al comparar archivos grandes.
_CHUNK = 1024 * 1024

IGNORED_EXISTING = "lo ignoras en este proyecto: no lo toco"
IGNORED_NEW = "lo ignoras en este proyecto: no lo creo"
UNPUBLISHED = "tiene cambios tuyos sin publicar (quedan en la copia)"
NEVER_PUBLISHED = "nunca se ha publicado (queda en la copia)"


# ------------------------------------------------------------------ #
#  Datos                                                              #
# ------------------------------------------------------------------ #
@dataclass
class ZipChange:
    """Lo que pasaría con un archivo al aplicar el zip."""
    path: str                       # relativa a la carpeta, con «/»
    status: str
    entry: Optional[ZipEntry] = None    # None: no viene en el zip
    target: Optional[Path] = None   # el archivo en la carpeta
    reason: str = ""                # por qué no se toca
    warnings: List[str] = field(default_factory=list)
    signature: Optional[tuple] = None   # lstat del archivo al revisar
    local_size: int = 0
    text: bool = False              # ¿se pueden enseñar sus líneas?
    added: int = 0
    removed: int = 0

    @property
    def writable(self) -> bool:
        """¿Se puede escribir lo que trae el zip?"""
        return self.status in WRITABLE

    @property
    def deletable(self) -> bool:
        """¿Se puede borrar si se marca? Solo lo que no viene en el zip."""
        return self.status == STATUS_MISSING


@dataclass
class ZipPlan:
    """Lo que pasaría al aplicar el zip en la carpeta. No toca nada."""
    folder: Path
    listing: ZipListing
    root: str                       # la carpeta del zip que es el proyecto
    is_git: bool
    changes: List[ZipChange] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    foreign: bool = False           # ningún archivo del zip está aquí
    eol_only: int = 0               # iguales salvo los finales de línea

    def default_selection(self) -> List[str]:
        """Lo que se marca de entrada: lo que cambia y lo nuevo. Lo que no
        viene en el zip NUNCA viene marcado para borrar."""
        return [change.path for change in self.changes if change.writable]

    def counts(self) -> Dict[str, int]:
        out = {status: 0 for status in STATUSES}
        for change in self.changes:
            out[change.status] += 1
        return out

    def find(self, path: str) -> Optional[ZipChange]:
        for change in self.changes:
            if change.path == path:
                return change
        return None


@dataclass
class ZipResult:
    """Lo que se hizo al aplicar."""
    written: List[str] = field(default_factory=list)    # cambiados
    created: List[str] = field(default_factory=list)    # nuevos
    deleted: List[str] = field(default_factory=list)
    kept: List[str] = field(default_factory=list)       # marcados, no borrados
    failed: List[Tuple[str, str]] = field(default_factory=list)
    deletions_skipped: bool = False     # no se borró nada por un fallo
    backup: str = ""                    # rama o carpeta de la copia
    backup_kind: str = ""               # "rama" | "carpeta" | ""

    @property
    def ok(self) -> bool:
        return not self.failed


def _quiet(_text: str, _tag: str = "dim") -> None:
    """Quien no quiere enterarse de los detalles."""


# ------------------------------------------------------------------ #
#  La carpeta                                                         #
# ------------------------------------------------------------------ #
@dataclass
class _Folder:
    """Lo que hace falta saber de la carpeta para revisar el zip."""
    root: Path
    is_git: bool
    git: Optional[Git]
    extra: List[str]                # el cuadro de ignorar
    local: Dict[str, str]           # clave → ruta exacta de cada archivo
    clashes: Set[str]               # claves de dos archivos a la vez


def _project_files(root: Path, extra: Sequence[str], git: Optional[Git],
                   is_git: bool) -> List[str]:
    """Las rutas de los archivos del proyecto: lo que se publica (lo
    rastreado y lo nuevo, sin lo ignorado ni lo del cuadro)."""
    if is_git:
        caja = IgnoreMatcher(clean_patterns(extra))
        rutas = [rel for rel, _ruta, _tam in git.list_files(root)]
        return [rel for rel in rutas if not caja.ignored_path(rel.lower())]
    reglas = IgnoreMatcher(merged_patterns(root, extra))
    incluidos, _ignorados = collect_included(root, reglas,
                                             nested_gitignores=True)
    return [rel for rel, _ruta, _tam in incluidos]


def _read_folder(folder: str, extra: Sequence[str],
                 git: Optional[Git]) -> _Folder:
    root = Path(folder)
    if not root.is_dir():
        raise StepError("La carpeta del proyecto no existe.")
    root = root.resolve()
    is_git = (root / ".git").exists()
    if is_git and git is None:
        git = Git()
    locales: Dict[str, str] = {}
    choques: Set[str] = set()
    for rel in _project_files(root, extra, git, is_git):
        clave = path_key(rel)
        if clave in locales:
            choques.add(clave)
        locales[clave] = rel
    return _Folder(root=root, is_git=is_git, git=git,
                   extra=clean_patterns(extra), local=locales,
                   clashes=choques)


def _choose_root(listing: ZipListing, local: Dict[str, str]) -> str:
    """La carpeta del zip que corresponde a la del proyecto.

    Si todo el zip cuelga de una carpeta («gitpush_studio/…»), lo normal
    es que esa carpeta SEA el proyecto. Salvo que, tal cual, encajen más
    archivos con los de la carpeta (un proyecto que solo tiene «src/»).
    """
    top = listing.top_folder
    if not top:
        return ""
    corte = len(top) + 1
    rutas = [entry.path for entry in listing.entries if entry.path]
    con_raiz = sum(1 for ruta in rutas if path_key(ruta) in local)
    sin_raiz = sum(1 for ruta in rutas if path_key(ruta[corte:]) in local)
    if con_raiz > sin_raiz:
        return ""
    return top


def _relative(entry: ZipEntry, root: str) -> str:
    """La ruta de la entrada dentro del proyecto (su nombre tal cual si
    no era una ruta segura: así se enseña por qué se rechaza)."""
    if not entry.path:
        return entry.name
    if root and entry.path.startswith(root + "/"):
        return entry.path[len(root) + 1:]
    return entry.path


# ------------------------------------------------------------------ #
#  Comparar                                                           #
# ------------------------------------------------------------------ #
def eol_twins(local: bytes, incoming: bytes) -> bool:
    """¿Son el mismo texto salvo los finales de línea («\\r\\n» / «\\n»)?
    Solo en texto de 8 bits (en UTF-16 los bytes del salto son otros)."""
    for datos in (local, incoming):
        codificacion, _bom = detect(datos, strict=True)
        if codificacion != "utf-8":
            return False
    return local.replace(b"\r\n", b"\n") == incoming.replace(b"\r\n", b"\n")


def _same_stream(reader: ZipReader, entry: ZipEntry, target: Path,
                 local_size: int) -> bool:
    """¿Es el archivo idéntico a la entrada? Byte a byte y por trozos,
    sin cargar ninguno de los dos entero."""
    if local_size != entry.size:
        return False
    with open(str(target), "rb") as handle:
        for trozo in reader.chunks(entry):
            if handle.read(len(trozo)) != trozo:
                return False
        return handle.read(1) == b""


def _count_lines(change: ZipChange, old: Optional[bytes],
                 new: bytes) -> None:
    """Cuántas líneas entran y salen, si los dos lados son texto."""
    if len(new) > MAX_DIFF_BYTES or (old is not None
                                     and len(old) > MAX_DIFF_BYTES):
        return
    nuevas = text_lines(new)
    viejas = [] if old is None else text_lines(old)
    if nuevas is None or viejas is None:
        return
    codes = diff.opcodes(viejas, nuevas)
    change.added, change.removed = diff.change_counts(codes)
    change.text = True


def _compare_existing(change: ZipChange, reader: ZipReader,
                      plan: ZipPlan) -> None:
    """Un archivo que ya está en el proyecto: ¿cambia o es igual?"""
    try:
        info = os.lstat(str(change.target))
    except OSError as error:
        change.status = STATUS_REJECTED
        change.reason = f"no pude mirarlo ({error.strerror or error})"
        return
    if getattr(info, "st_nlink", 1) > 1:
        change.status = STATUS_REJECTED
        change.reason = ("tiene enlaces duros: reescribirlo los separaría y "
                         "dejaría versiones distintas")
        return
    change.signature = stat_signature(info)
    change.local_size = info.st_size
    entry = change.entry
    if info.st_size > MAX_COMPARE_BYTES or entry.size > MAX_COMPARE_BYTES:
        iguales = _same_stream(reader, entry, change.target, info.st_size)
        change.status = STATUS_SAME if iguales else STATUS_CHANGED
        return
    try:
        with open(str(change.target), "rb") as handle:
            local = handle.read()
    except OSError as error:
        change.status = STATUS_REJECTED
        change.reason = f"no pude leerlo ({error.strerror or error})"
        return
    nuevo = reader.read(entry)
    if local == nuevo:
        change.status = STATUS_SAME
        return
    if eol_twins(local, nuevo):
        change.status = STATUS_SAME
        plan.eol_only += 1
        return
    change.status = STATUS_CHANGED
    _count_lines(change, local, nuevo)


def _plan_entry(entry: ZipEntry, rel: str, carpeta: _Folder,
                reader: ZipReader, plan: ZipPlan,
                listings: Optional[FolderListings] = None) -> ZipChange:
    change = ZipChange(path=rel, status=STATUS_REJECTED, entry=entry)
    if not entry.usable:
        change.reason = entry.problem
        return change
    clave = path_key(rel)
    if clave in carpeta.clashes:
        change.reason = ("en la carpeta hay varios archivos con ese nombre "
                         "(solo cambian mayúsculas): no sé cuál es")
        return change
    exacto = carpeta.local.get(clave)
    if exacto is not None and exacto != rel:
        change.reason = (f"ya existe «{exacto}» (cambian mayúsculas, "
                         "minúsculas o tildes): no creo otro")
        return change
    # `zipsource` ya solo da por utilizables rutas seguras (relativas, sin
    # «..» ni .git). Se vuelve a mirar aquí, justo antes de decidir qué se
    # escribe: entrar en .git es poner código que git ejecutaría (sus
    # ganchos), y eso no puede depender de una sola comprobación.
    partes, problema = split_safe_path(rel)
    if problema:
        change.reason = problema
        return change
    target, existe, problema = resolve_target(carpeta.root, partes, listings)
    if problema:
        change.reason = problema
        return change
    change.target = target
    if exacto is not None:
        _compare_existing(change, reader, plan)
        return change
    if existe:
        # Está en la carpeta, pero no entre lo que se publica: lo ignoras.
        change.status = STATUS_IGNORED
        change.reason = IGNORED_EXISTING
        return change
    change.status = STATUS_NEW
    return change


# ------------------------------------------------------------------ #
#  Lo que ignoras                                                     #
# ------------------------------------------------------------------ #
def _git_ignored(git: Git, root: Path, rels: Sequence[str]) -> Set[str]:
    """Las rutas de `rels` que git ignora en este repositorio (.gitignore
    de cada carpeta, la lista privada, la global del equipo)."""
    if not rels:
        return set()
    entrada = b"".join(os.fsencode(rel) + b"\0" for rel in rels)
    proceso = git.run(["check-ignore", "-z", "--stdin"], cwd=str(root),
                      check=False, echo=False, binary=True, input=entrada)
    # 0: alguna se ignora; 1: ninguna. Cualquier otra cosa es que git no
    # pudo contestar, y «no lo sé» no es «no se ignora».
    if proceso.returncode not in (0, 1):
        raise StepError("No pude preguntar a git qué ignoras en este "
                        f"proyecto (salió con {proceso.returncode}). No he "
                        "tocado nada.")
    salida = proceso.stdout or b""
    return {os.fsdecode(rel) for rel in salida.split(b"\0") if rel}


def _ignored_by_files(root: Path, rel: str, base: IgnoreMatcher) -> bool:
    """Fuera de git: el .gitignore de la raíz, el cuadro de ignorar y el
    .gitignore de cada carpeta por la que pasa la ruta."""
    if base.ignored_path(rel.lower()):
        return True
    partes = rel.split("/")
    for corte in range(1, len(partes)):
        reglas = nested_rules(read_gitignore(root.joinpath(*partes[:corte])))
        if not reglas:
            continue
        resto = "/".join(partes[corte:]).lower()
        if IgnoreMatcher(reglas).ignored_path(resto):
            return True
    return False


def _mark_ignored_new(carpeta: _Folder, nuevos: List[ZipChange]) -> None:
    """Lo nuevo que caería en algo que ignoras no se crea."""
    caja = IgnoreMatcher(carpeta.extra)
    ignorados = {change.path for change in nuevos
                 if caja.ignored_path(change.path.lower())}
    resto = [change.path for change in nuevos
             if change.path not in ignorados]
    if carpeta.is_git:
        ignorados |= _git_ignored(carpeta.git, carpeta.root, resto)
    else:
        base = IgnoreMatcher(merged_patterns(carpeta.root, carpeta.extra))
        for rel in resto:
            if _ignored_by_files(carpeta.root, rel, base):
                ignorados.add(rel)
    for change in nuevos:
        if change.path in ignorados:
            change.status = STATUS_IGNORED
            change.reason = IGNORED_NEW


def _unpublished(git: Git, root: Path) -> Tuple[Set[str], Set[str]]:
    """(con cambios sin publicar, nunca publicados) según git."""
    proceso = git.run(["status", "--porcelain", "-z",
                       "--untracked-files=all", "--no-renames"],
                      cwd=str(root), check=True, echo=False, binary=True)
    cambiados: Set[str] = set()
    nunca: Set[str] = set()
    for item in (proceso.stdout or b"").split(b"\0"):
        if len(item) <= 3:
            continue
        ruta = os.fsdecode(item[3:])
        if item[:2] == b"??":
            nunca.add(ruta)
        else:
            cambiados.add(ruta)
    return cambiados, nunca


# ------------------------------------------------------------------ #
#  El plan                                                            #
# ------------------------------------------------------------------ #
def _plan_new_size(change: ZipChange, reader: ZipReader) -> None:
    """Las líneas de un archivo nuevo, si es texto y no es enorme."""
    if change.entry.size <= MAX_DIFF_BYTES:
        _count_lines(change, None, reader.read(change.entry))


def _missing(carpeta: _Folder, vienen: Set[str]) -> List[ZipChange]:
    """Los archivos del proyecto que el zip no trae."""
    faltan: List[ZipChange] = []
    for clave in sorted(carpeta.local):
        if clave in vienen:
            continue
        rel = carpeta.local[clave]
        target = carpeta.root.joinpath(*rel.split("/"))
        try:
            info = os.lstat(str(target))
        except OSError:
            continue                    # ya no está: no hay nada que decidir
        if not stat.S_ISREG(info.st_mode):
            continue                    # un enlace no se borra desde aquí
        faltan.append(ZipChange(path=rel, status=STATUS_MISSING,
                                target=target,
                                signature=stat_signature(info),
                                local_size=info.st_size))
    return faltan


def _notes(plan: ZipPlan, carpeta: _Folder) -> None:
    if plan.root:
        plan.notes.append(f"El zip trae la carpeta «{plan.root}»: su "
                          f"contenido va a «{carpeta.root.name}».")
    if plan.listing.skipped_junk:
        plan.notes.append(f"Se saltan {plan.listing.skipped_junk} entradas "
                          f"de «__MACOSX» (restos que añade macOS al "
                          "comprimir).")
    if plan.eol_only:
        plan.notes.append(f"{plan.eol_only} archivo(s) solo cambian los "
                          "finales de línea (\\r\\n o \\n): los dejo como "
                          "están.")
    if not plan.listing.usable:
        plan.notes.append("El zip no trae ningún archivo que se pueda "
                          "aplicar.")
    ya_estan = sum(1 for change in plan.changes
                   if change.status in (STATUS_SAME, STATUS_CHANGED))
    if carpeta.local and plan.listing.usable and not ya_estan:
        plan.foreign = True
        plan.notes.append("Ningún archivo del zip está ya en esta carpeta: "
                          "¿seguro que es la del proyecto?")


def plan_zip(zip_path: str, folder: str, extra_patterns: Sequence[str] = (),
             git: Optional[Git] = None,
             listing: Optional[ZipListing] = None) -> ZipPlan:
    """Qué pasaría al aplicar el zip en `folder`. No toca nada.

    `extra_patterns` es el cuadro de ignorar del proyecto. `listing` se
    puede pasar si el zip ya se leyó (y debe ser de `zip_path`).
    """
    carpeta = _read_folder(folder, extra_patterns, git)
    listing = listing or read_listing(zip_path)
    plan = ZipPlan(folder=carpeta.root, listing=listing,
                   root=_choose_root(listing, carpeta.local),
                   is_git=carpeta.is_git)
    vienen: Set[str] = set()
    nuevos: List[ZipChange] = []
    # Cada carpeta del proyecto se lee una vez para todo el zip: revisar no
    # escribe, así que lo leído sigue valiendo (al aplicar se vuelve a
    # mirar el disco, ver `_verify_unchanged`).
    listados = FolderListings()
    with ZipReader(listing) as reader:
        for entry in listing.entries:
            rel = _relative(entry, plan.root)
            if entry.path:
                vienen.add(path_key(rel))
            change = _plan_entry(entry, rel, carpeta, reader, plan, listados)
            plan.changes.append(change)
            if change.status == STATUS_NEW:
                nuevos.append(change)
        _mark_ignored_new(carpeta, nuevos)
        for change in nuevos:
            if change.status == STATUS_NEW:
                _plan_new_size(change, reader)
    plan.changes.extend(_missing(carpeta, vienen))
    if carpeta.is_git:
        cambiados, nunca = _unpublished(carpeta.git, carpeta.root)
        for change in plan.changes:
            if change.status not in (STATUS_CHANGED, STATUS_MISSING):
                continue
            if change.path in cambiados:
                change.warnings.append(UNPUBLISHED)
            elif change.path in nunca:
                change.warnings.append(NEVER_PUBLISHED)
    plan.changes.sort(key=lambda change: (STATUSES.index(change.status),
                                          path_key(change.path)))
    _notes(plan, carpeta)
    return plan


# ------------------------------------------------------------------ #
#  Aplicar                                                            #
# ------------------------------------------------------------------ #
def _signature(target: Path) -> Optional[tuple]:
    """La firma actual (None: no existe; «ilegible»: no se puede mirar)."""
    try:
        return stat_signature(os.lstat(str(target)))
    except FileNotFoundError:
        return None
    except OSError:
        return ("ilegible",)


def _verify_unchanged(plan: ZipPlan, changes: Sequence[ZipChange]) -> None:
    """StepError (sin escribir nada) si algo cambió desde la revisión."""
    cambiados: List[str] = []
    for change in changes:
        # Otra vez el camino tramo a tramo: una carpeta que entretanto se
        # cambió por un enlace (o por un archivo) también es un cambio.
        target, _existe, problema = resolve_target(plan.folder,
                                                   change.path.split("/"))
        if problema or target != change.target:
            cambiados.append(change.path)
            continue
        if _signature(change.target) != change.signature:
            cambiados.append(change.path)
    if cambiados:
        muestra = ", ".join(f"«{ruta}»" for ruta in cambiados[:5])
        raise StepError(f"Cambió algo en la carpeta desde que revisaste el "
                        f"zip ({muestra}). No he escrito nada: vuelve a "
                        "revisarlo.")


def _require_space(plan: ZipPlan, writes: Sequence[ZipChange],
                   touched: Sequence[ZipChange]) -> None:
    """StepError si en el disco no cabe lo que se va a escribir (más la
    copia de lo que se pisa o se borra)."""
    necesario = sum(change.entry.size for change in writes)
    necesario += sum(change.local_size for change in touched)
    necesario += FREE_SPACE_MARGIN
    try:
        libre = shutil.disk_usage(str(plan.folder)).free
    except OSError:
        return              # sin saberlo: si no cabe, la escritura fallará
    if libre < necesario:
        raise StepError(f"No hay sitio en el disco: hacen falta unos "
                        f"{fmt_size(necesario)} y quedan {fmt_size(libre)}. "
                        "No he tocado nada.")


def _same_files(one: Path, other: Path) -> bool:
    """¿Tienen los dos archivos exactamente los mismos bytes?"""
    try:
        with open(str(one), "rb") as a, open(str(other), "rb") as b:
            while True:
                trozo = a.read(_CHUNK)
                if trozo != b.read(_CHUNK):
                    return False
                if not trozo:
                    return True
    except OSError:
        return False


def _copy_backup(plan: ZipPlan, touched: Sequence[ZipChange],
                 backup_root: Path) -> str:
    """Fuera de git: copia exacta de lo que se va a pisar o borrar, fuera
    del proyecto. Devuelve la carpeta de la copia."""
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    base = backup_root / f"{plan.folder.name}-{stamp}"
    destination = base
    numero = 2
    while destination.exists():
        destination = Path(f"{base}-{numero}")
        numero += 1
    destination.mkdir(parents=True)
    for change in touched:
        copia = destination.joinpath(*change.path.split("/"))
        copia.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(change.target), str(copia))
        if not _same_files(copia, change.target):
            raise StepError(f"La copia de seguridad de «{change.path}» no "
                            "salió idéntica: no he tocado nada.")
    (destination / "LEEME.txt").write_text(
        f"Copia exacta de los archivos de «{plan.folder}» tal como estaban "
        f"antes de aplicar «{plan.listing.name}» "
        f"({time.strftime('%Y-%m-%d %H:%M')}).\n"
        "Para deshacer, copia estos archivos de vuelta a su sitio (y borra "
        "los que el zip creó).\n", encoding="utf-8")
    return str(destination)


def _backup(plan: ZipPlan, touched: Sequence[ZipChange], result: ZipResult,
            git: Optional[Git], identity: Optional[Tuple[str, str]],
            backup_root: Optional[Path],
            say: Callable[[str, str], None]) -> None:
    """La copia exacta de lo que se va a pisar o borrar. Sin ella no se
    escribe nada (StepError)."""
    if plan.is_git:
        rama = git_backup(git or Git(), str(plan.folder),
                          reason="antes de aplicar un zip", identity=identity,
                          at_risk=[change.path for change in touched])
        if not rama:
            raise StepError("No pude guardar la copia de seguridad. No he "
                            "tocado nada.")
        result.backup, result.backup_kind = rama, "rama"
        say(f"  Copia exacta previa en la rama «{rama}» (no se publica; se "
            "recupera desde «Versiones»).", "ok")
        return
    donde = _copy_backup(plan, touched, backup_root or BACKUP_ROOT)
    result.backup, result.backup_kind = donde, "carpeta"
    say(f"  Copia exacta previa en «{donde}».", "ok")


def _write_all(plan: ZipPlan, writes: Sequence[ZipChange], reader: ZipReader,
               result: ZipResult) -> None:
    """Escribe lo elegido: lo que cambia, de forma atómica (con sus
    permisos); lo nuevo, solo si sigue sin existir."""
    for change in writes:
        try:
            datos = reader.read(change.entry)
            if change.status == STATUS_CHANGED:
                if _signature(change.target) != change.signature:
                    raise StepError("cambió mientras se aplicaba")
                write_bytes(change.target, datos)
                result.written.append(change.path)
                continue
            make_parents(plan.folder, change.target)
            create_exclusive(change.target, datos)
            if change.entry.executable and os.name != "nt":
                os.chmod(str(change.target), 0o755)
            result.created.append(change.path)
        except FileExistsError:
            result.failed.append((change.path, "apareció un archivo con ese "
                                               "nombre mientras tanto"))
        except StepError as error:
            result.failed.append((change.path, str(error)))
        except OSError as error:
            result.failed.append((change.path, error.strerror or str(error)))


def _remove_copied(plan: ZipPlan, removals: Sequence[ZipChange],
                   copia: Path) -> Tuple[List[str], List[str]]:
    """Fuera de git: borra cada archivo SOLO si sigue idéntico a su copia
    (y se llega a él sin pasar por un enlace). (borrados, conservados)"""
    borrados: List[str] = []
    conservados: List[str] = []
    for change in removals:
        guardado = copia.joinpath(*change.path.split("/"))
        if not inside_real_folders(str(plan.folder), change.path):
            conservados.append(change.path)
            continue
        try:
            info = os.lstat(str(change.target))
        except OSError:
            conservados.append(change.path)
            continue
        if not stat.S_ISREG(info.st_mode) or \
                stat_signature(info) != change.signature or \
                not _same_files(change.target, guardado):
            conservados.append(change.path)
            continue
        try:
            os.unlink(str(change.target))
        except OSError:
            conservados.append(change.path)
            continue
        borrados.append(change.path)
    prune_empty_dirs(str(plan.folder), borrados)
    return borrados, conservados


def _delete_all(plan: ZipPlan, removals: Sequence[ZipChange],
                result: ZipResult, git: Optional[Git]) -> None:
    """Borra lo marcado que está a salvo en la copia; el resto se queda."""
    rutas = [change.path for change in removals]
    if plan.is_git:
        borrados, conservados = remove_verified(git or Git(),
                                                str(plan.folder),
                                                result.backup, rutas)
    else:
        borrados, conservados = _remove_copied(plan, removals,
                                               Path(result.backup))
    result.deleted.extend(borrados)
    result.kept.extend(conservados)


def apply_zip(plan: ZipPlan, selected: Iterable[str],
              delete: Iterable[str] = (), git: Optional[Git] = None,
              identity: Optional[Tuple[str, str]] = None,
              backup_root: Optional[Path] = None,
              log: Optional[Callable[[str, str], None]] = None) -> ZipResult:
    """Escribe lo elegido (`selected`) y borra lo marcado (`delete`).

    Solo cuenta lo que el plan permite: de `selected`, lo que cambia o es
    nuevo; de `delete`, lo que no viene en el zip. Antes de escribir nada
    se comprueba que ni la carpeta ni el zip cambiaron, que lo que se va
    a escribir se descomprime entero y sin daños, que cabe en el disco y
    se hace la copia exacta; si algo de eso falla, no se toca nada.
    """
    say = log or _quiet
    elegidos = set(selected)
    marcados = set(delete)
    writes = [change for change in plan.changes
              if change.writable and change.path in elegidos]
    removals = [change for change in plan.changes
                if change.deletable and change.path in marcados]
    result = ZipResult()
    if not writes and not removals:
        return result
    touched = [change for change in writes + removals
               if change.status != STATUS_NEW]
    with ZipReader(plan.listing) as reader:
        _verify_unchanged(plan, writes + removals)
        for change in writes:
            reader.verify(change.entry)
        _require_space(plan, writes, touched)
        if touched:
            _backup(plan, touched, result, git, identity, backup_root, say)
            _verify_unchanged(plan, writes + removals)
        _write_all(plan, writes, reader, result)
    if not removals:
        return result
    if result.failed:
        result.deletions_skipped = True
        say("  No he borrado nada: falló alguna escritura.", "warn")
        return result
    _delete_all(plan, removals, result, git)
    return result


# ------------------------------------------------------------------ #
#  Para enseñarlo                                                     #
# ------------------------------------------------------------------ #
def diff_lines(plan: ZipPlan, change: ZipChange
               ) -> Tuple[List[str], List[str], str]:
    """(líneas de antes, líneas de después, nota) de un archivo que
    cambia o es nuevo. Con nota no hay líneas (binario, enorme…)."""
    if not change.writable or change.entry is None:
        return [], [], "No hay nada que comparar."
    tamanos = [change.entry.size]
    if change.status == STATUS_CHANGED:
        tamanos.append(change.local_size)
    if max(tamanos) > MAX_DIFF_BYTES:
        return [], [], ("Es demasiado grande para compararlo aquí ("
                        + " → ".join(fmt_size(t) for t in reversed(tamanos))
                        + ").")
    with ZipReader(plan.listing) as reader:
        nuevo = reader.read(change.entry)
    viejo = b""
    if change.status == STATUS_CHANGED:
        try:
            with open(str(change.target), "rb") as handle:
                viejo = handle.read()
        except OSError as error:
            return [], [], f"No pude leerlo ({error.strerror or error})."
    viejas = text_lines(viejo)
    nuevas = text_lines(nuevo)
    if viejas is None or nuevas is None:
        antes = fmt_size(len(viejo)) if change.status == STATUS_CHANGED \
            else "no existía"
        return [], [], (f"Archivo binario: {antes} → "
                        f"{fmt_size(len(nuevo))}. No se puede comparar línea "
                        "a línea.")
    return viejas, nuevas, ""


def describe(change: ZipChange) -> str:
    """Una línea para la consola o la terminal."""
    if change.status == STATUS_REJECTED:
        return f"✖ {change.path}: {change.reason}"
    if change.status == STATUS_IGNORED:
        return f"· {change.path}: {change.reason}"
    if change.status == STATUS_SAME:
        return f"= {change.path}"
    if change.status == STATUS_MISSING:
        return (f"? {change.path}: no viene en el zip (no se borra salvo que "
                "lo pidas)")
    signo = "+" if change.status == STATUS_NEW else "~"
    if change.text:
        detalle = f"+{change.added} −{change.removed}"
    elif change.status == STATUS_NEW:
        detalle = fmt_size(change.entry.size)
    else:
        detalle = f"{fmt_size(change.local_size)} → " \
                  f"{fmt_size(change.entry.size)}"
    return f"{signo} {change.path}  ({detalle})"
