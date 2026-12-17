# -*- coding: utf-8 -*-
"""El zip de una versión nueva, leído sin fiarse de él.

Un zip puede traer cualquier cosa en sus nombres y en sus datos: rutas
absolutas, «..» que suben de carpeta, la carpeta .git (con ganchos que
git ejecutaría en tu equipo), enlaces simbólicos, el mismo archivo dos
veces, archivos cifrados, tamaños que mienten o datos dañados. Aquí:

  · `read_listing` lee la lista de lo que trae y anota, entrada por
    entrada, si se puede usar y, si no, por qué;
  · `ZipReader` lee los contenidos comprobando antes que el zip sigue
    siendo el mismo que se revisó, y que cada archivo sale entero y sin
    daños (el CRC que guarda el propio zip).

Nada de este módulo escribe en el disco: eso lo hace `apply_zip`, y solo
con lo que aquí se dio por bueno.
"""

import os
import stat
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

from .apply_txt import split_safe_path
from .errors import StepError
from .fs import fmt_size

# Un archivo más grande que esto no se aplica desde un zip: se leería
# entero en memoria para escribirlo de una vez. (GitHub tampoco admite
# archivos de más de 100 MB sin Git LFS.)
MAX_ENTRY_BYTES = 256 * 1024 * 1024
# Lo que puede ocupar todo el zip una vez descomprimido.
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
# Entradas como mucho: más que esto no es la versión de un proyecto.
MAX_ENTRIES = 200_000
# Lo que se lee de cada vez al comprobar un archivo grande.
CHUNK_BYTES = 1024 * 1024
# La carpeta que añade macOS al comprimir (copias de metadatos, no son
# archivos del proyecto).
MACOS_JUNK = "__MACOSX"
# Las compresiones que sabe leer `zipfile`.
_KNOWN_COMPRESSIONS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                       zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)
# El zip guarda permisos de Unix solo si se creó en un sistema Unix.
_UNIX_SYSTEM = 3
# Bit de «entrada cifrada» en las cabeceras del zip.
_ENCRYPTED_FLAG = 0x1


# ------------------------------------------------------------------ #
#  Datos                                                              #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class ZipEntry:
    """Un archivo del zip, tal como se revisó."""
    name: str                  # el nombre exacto dentro del zip
    path: str                  # ruta relativa con «/» ("" si no es segura)
    size: int                  # tamaño descomprimido que declara el zip
    crc: int                   # CRC-32 que declara el zip
    executable: bool = False   # con permiso de ejecución (zip de Unix)
    problem: str = ""          # por qué no se puede usar ("" si vale)

    @property
    def usable(self) -> bool:
        """¿Se puede escribir en el proyecto?"""
        return not self.problem

    @property
    def shown(self) -> str:
        """Lo que se enseña de esta entrada: su ruta, o su nombre tal cual
        si la ruta no era segura."""
        return self.path or self.name


@dataclass
class ZipListing:
    """Lo que trae un zip, revisado entrada por entrada."""
    source: str                        # ruta absoluta del zip
    signature: Tuple[int, int]         # (tamaño, fecha) al revisarlo
    entries: List[ZipEntry] = field(default_factory=list)
    top_folder: str = ""               # la carpeta que lo contiene todo
    skipped_junk: int = 0              # entradas de «__MACOSX»

    @property
    def usable(self) -> List[ZipEntry]:
        return [entry for entry in self.entries if entry.usable]

    @property
    def name(self) -> str:
        return os.path.basename(self.source)


# ------------------------------------------------------------------ #
#  Rutas                                                              #
# ------------------------------------------------------------------ #
def path_key(path: str) -> str:
    """La clave con la que se comparan dos rutas: la misma para «Main.py»
    y «main.py», y para «canción» escrita con la tilde suelta (macOS) o
    junta (Windows). En Windows y macOS son el mismo archivo."""
    return unicodedata.normalize("NFC", path).casefold()


def zip_signature(source: str) -> Tuple[int, int]:
    """(tamaño, fecha de modificación) del zip: si cambia, el zip ya no
    es el que se revisó."""
    try:
        info = os.stat(source)
    except OSError as error:
        raise StepError(f"No puedo leer el zip «{os.path.basename(source)}» "
                        f"({error.strerror or error}).") from error
    return info.st_size, info.st_mtime_ns


def _unix_mode(info: zipfile.ZipInfo) -> int:
    """Los permisos de Unix de la entrada (0 si el zip no los guarda)."""
    if info.create_system != _UNIX_SYSTEM:
        return 0
    return (info.external_attr >> 16) & 0xFFFF


def _is_directory(info: zipfile.ZipInfo) -> bool:
    """Las carpetas del zip no se escriben: salen de las rutas de los
    archivos. Algunos programas de Windows las guardan con «\\»."""
    if info.filename.endswith(("/", "\\")):
        return True
    return stat.S_ISDIR(_unix_mode(info))


def _first_part(info: zipfile.ZipInfo) -> str:
    return info.filename.replace("\\", "/").split("/", 1)[0]


def _entry_problem(info: zipfile.ZipInfo, parts: List[str],
                   path_problem: str) -> str:
    """Por qué no se puede usar esta entrada por sí sola, o ""."""
    if path_problem:
        return path_problem
    if info.flag_bits & _ENCRYPTED_FLAG:
        return "está cifrado (protegido con contraseña): no lo puedo leer"
    kind = stat.S_IFMT(_unix_mode(info))
    if kind == stat.S_IFLNK:
        return "es un enlace simbólico: no creo enlaces desde un zip"
    if kind not in (0, stat.S_IFREG):
        return "no es un archivo normal"
    if info.compress_type not in _KNOWN_COMPRESSIONS:
        return "usa una compresión que no sé leer"
    if info.file_size > MAX_ENTRY_BYTES:
        return (f"es demasiado grande ({fmt_size(info.file_size)}) para "
                "aplicarlo desde un zip: cópialo a mano")
    return ""


def _make_entry(info: zipfile.ZipInfo) -> ZipEntry:
    parts, path_problem = split_safe_path(info.filename)
    path = unicodedata.normalize("NFC", "/".join(parts)) if parts else ""
    mode = _unix_mode(info)
    return ZipEntry(name=info.filename, path=path, size=info.file_size,
                    crc=info.CRC, executable=bool(mode & 0o111),
                    problem=_entry_problem(info, parts, path_problem))


def _with_problem(entry: ZipEntry, problem: str) -> ZipEntry:
    return ZipEntry(name=entry.name, path=entry.path, size=entry.size,
                    crc=entry.crc, executable=entry.executable,
                    problem=problem)


def _mark_repeated(entries: List[ZipEntry]) -> List[ZipEntry]:
    """El mismo archivo dos veces (o con mayúsculas distintas, que en
    Windows es el mismo): no se sabe cuál es el bueno, no va ninguno."""
    veces: Dict[str, int] = {}
    for entry in entries:
        if entry.path:
            clave = path_key(entry.path)
            veces[clave] = veces.get(clave, 0) + 1
    marcadas: List[ZipEntry] = []
    for entry in entries:
        repeticiones = veces.get(path_key(entry.path), 0) if entry.path else 0
        if repeticiones > 1 and entry.usable:
            entry = _with_problem(entry, f"aparece {repeticiones} veces en "
                                         "el zip (quizá con otras "
                                         "mayúsculas): no sé cuál es el "
                                         "bueno")
        marcadas.append(entry)
    return marcadas


def _mark_file_and_folder(entries: List[ZipEntry]) -> List[ZipEntry]:
    """«a» como archivo y «a/b» a la vez: «a» no puede ser las dos cosas."""
    archivos = {path_key(entry.path) for entry in entries if entry.path}
    en_conflicto = set()
    for entry in entries:
        if not entry.path:
            continue
        partes = path_key(entry.path).split("/")
        for corte in range(1, len(partes)):
            carpeta = "/".join(partes[:corte])
            if carpeta in archivos:
                en_conflicto.add(carpeta)
                en_conflicto.add(path_key(entry.path))
    marcadas: List[ZipEntry] = []
    for entry in entries:
        if entry.path and entry.usable and \
                path_key(entry.path) in en_conflicto:
            entry = _with_problem(entry, "en el zip es a la vez un archivo y "
                                         "una carpeta (o está dentro de un "
                                         "archivo)")
        marcadas.append(entry)
    return marcadas


def _top_folder(entries: List[ZipEntry]) -> str:
    """La carpeta que lo contiene todo («gitpush_studio/…»), o "" si hay
    archivos sueltos arriba del todo o carpetas distintas."""
    primeras = set()
    for entry in entries:
        if not entry.path:
            continue
        partes = entry.path.split("/")
        if len(partes) < 2:
            return ""
        primeras.add(partes[0])
    if len(primeras) != 1:
        return ""
    return primeras.pop()


# ------------------------------------------------------------------ #
#  Leer la lista                                                      #
# ------------------------------------------------------------------ #
def _open(source: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(source)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError,
            ValueError, EOFError) as error:
        raise StepError(f"«{os.path.basename(source)}» no es un zip que "
                        f"pueda leer ({error}).") from error


def read_listing(source: str) -> ZipListing:
    """Lo que trae el zip `source`, revisado. No extrae nada.

    Lanza StepError si no es un zip, si no se puede leer o si es
    desproporcionado (más de MAX_ENTRIES entradas o más de
    MAX_TOTAL_BYTES descomprimido): eso no es la versión de un proyecto.
    """
    source = os.path.abspath(source)
    signature = zip_signature(source)
    with _open(source) as archive:
        infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise StepError(f"El zip trae {len(infos)} entradas: es demasiado "
                        "para ser la versión de un proyecto. No lo abro.")
    entries: List[ZipEntry] = []
    junk = 0
    total = 0
    for info in infos:
        if _first_part(info) == MACOS_JUNK:
            junk += 1
            continue
        if _is_directory(info):
            continue
        entry = _make_entry(info)
        entries.append(entry)
        if entry.usable:
            total += entry.size
    if total > MAX_TOTAL_BYTES:
        raise StepError(f"Descomprimido ocuparía {fmt_size(total)}: es "
                        "demasiado para ser la versión de un proyecto. No "
                        "lo abro.")
    entries = _mark_file_and_folder(_mark_repeated(entries))
    entries.sort(key=lambda entry: (path_key(entry.shown), entry.name))
    return ZipListing(source=source, signature=signature, entries=entries,
                      top_folder=_top_folder(entries), skipped_junk=junk)


# ------------------------------------------------------------------ #
#  Leer el contenido                                                  #
# ------------------------------------------------------------------ #
class ZipReader:
    """Lee archivos del zip revisado, sin fiarse de que siga igual.

        with ZipReader(listing) as reader:
            datos = reader.read(entrada)

    Al abrirlo se comprueba que el zip no cambió desde que se revisó
    (tamaño y fecha). Cada archivo se comprueba entero: que el zip lo
    siga describiendo igual (tamaño y CRC) y que al descomprimirlo salga
    exactamente eso (`zipfile` comprueba el CRC al llegar al final).
    Cualquier fallo es un StepError con el nombre del archivo.
    """

    def __init__(self, listing: ZipListing) -> None:
        self.listing = listing
        self._archive: Optional[zipfile.ZipFile] = None

    def __enter__(self) -> "ZipReader":
        if zip_signature(self.listing.source) != self.listing.signature:
            raise StepError(f"El zip «{self.listing.name}» cambió desde que "
                            "lo revisaste. No he tocado nada: vuelve a "
                            "revisarlo.")
        self._archive = _open(self.listing.source)
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._archive is not None:
            self._archive.close()
            self._archive = None

    def _info(self, entry: ZipEntry) -> zipfile.ZipInfo:
        if self._archive is None:
            raise StepError("El zip no está abierto.")
        if not entry.usable:
            raise StepError(f"«{entry.shown}» no se puede leer del zip: "
                            f"{entry.problem}.")
        try:
            info = self._archive.getinfo(entry.name)
        except KeyError as error:
            raise StepError(f"«{entry.shown}» ya no está en el zip: vuelve "
                            "a revisarlo.") from error
        if info.file_size != entry.size or info.CRC != entry.crc:
            raise StepError(f"«{entry.shown}» cambió dentro del zip desde "
                            "que lo revisaste: vuelve a revisarlo.")
        return info

    def chunks(self, entry: ZipEntry,
               size: int = CHUNK_BYTES) -> Iterator[bytes]:
        """El contenido de `entry` por trozos, comprobado entero."""
        info = self._info(entry)
        leidos = 0
        try:
            with self._archive.open(info) as handle:
                while True:
                    trozo = handle.read(size)
                    if not trozo:
                        break
                    leidos += len(trozo)
                    yield trozo
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError,
                RuntimeError, NotImplementedError, ValueError) as error:
            raise StepError(f"«{entry.shown}» está dañado dentro del zip "
                            f"({error}).") from error
        if leidos != entry.size:
            raise StepError(f"«{entry.shown}» no sale entero del zip "
                            f"({leidos} de {entry.size} bytes).")

    def read(self, entry: ZipEntry) -> bytes:
        """El contenido entero de `entry` (como mucho MAX_ENTRY_BYTES)."""
        return b"".join(self.chunks(entry))

    def verify(self, entry: ZipEntry) -> None:
        """Lo descomprime entero sin guardarlo: StepError si está dañado."""
        for _trozo in self.chunks(entry):
            pass
