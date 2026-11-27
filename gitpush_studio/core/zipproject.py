# -*- coding: utf-8 -*-
"""¿De qué proyecto es este zip, y qué versión trae?

Cuando sueltas «gitpush_studio_3.8.0.zip» en la ventana, la app propone
la carpeta donde aplicarlo y el mensaje con el que publicarlo. Nada de
esto escribe: son propuestas que la ventana enseña y que puedes cambiar.

  · La carpeta: entre la del formulario, las de tus perfiles y la que
    usaste la última vez con un zip igual, la que ya tiene más archivos
    del zip (`rank_folders`).
  · La versión: la del nombre del zip (`version_from_name`).
  · El mensaje: «Versión 3.8.0: …» con la primera frase de la sección de
    esa versión en el README que trae el zip (`suggested_message`).
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Set

from .errors import StepError
from .fs import folder_key
from .walk import project_entries
from .zipsource import ZipListing, ZipReader, path_key

# El resumen del mensaje, como mucho (luego se corta por una palabra).
MAX_SUMMARY = 100
# Desde aquí, la carpeta «ya tiene casi todo»: entre dos así gana la que
# usaste la última vez con este zip.
STRONG_SHARE = 0.5
# Un README más grande que esto no se lee para el mensaje.
MAX_README_BYTES = 2 * 1024 * 1024

# «3.8.0», «2.1», «1.0.0.4»: no pegado a otros números, puntos o letras
# («1.5MB» no es una versión; «_3.8.0» o «-v2.1_final», sí).
_VERSION = re.compile(r"(?<![\d.])(\d+(?:\.\d+){1,3})(?![\d.]|[A-Za-z])")
# Lo que queda al final del nombre al quitarle la versión: «_», «-v»…
_VERSION_JOINT = re.compile(r"[ _\-.(]*v?$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_MARK = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]+>")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


# ------------------------------------------------------------------ #
#  Versión y mensaje                                                  #
# ------------------------------------------------------------------ #
def version_from_name(name: str) -> str:
    """La versión que lleva el nombre del zip («app_3.8.0.zip» → "3.8.0"),
    o "" si no lleva. Si hay varias, la última."""
    base = os.path.basename(name or "")
    stem = base[:-4] if base.lower().endswith(".zip") else base
    found = _VERSION.findall(stem)
    return found[-1] if found else ""


def _plain(text: str) -> str:
    """El texto de una línea de Markdown, sin sus marcas."""
    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _HTML_TAG.sub("", text)
    for marca in ("**", "__", "`"):
        text = text.replace(marca, "")
    return " ".join(text.split())


def _first_sentence(text: str) -> str:
    final = _SENTENCE_END.search(text)
    frase = text[:final.end()] if final else text
    if len(frase) <= MAX_SUMMARY:
        return frase
    corte = frase.rfind(" ", 0, MAX_SUMMARY - 1)
    if corte <= 0:
        corte = MAX_SUMMARY - 1
    return frase[:corte].rstrip(" ,;:") + "…"


def summary_from_readme(readme: str, version: str) -> str:
    """La primera frase de la sección de `version` del README, o "".

    La sección es un encabezado de nivel 2 o más que nombra la versión
    («## Qué cambia en 3.8.0»): el título del README («# App 3.8.0»)
    no cuenta, porque debajo no se cuenta qué cambió.
    """
    if not version or not readme:
        return ""
    exacta = re.compile(r"(?<![\d.])" + re.escape(version) + r"(?![\d.])")
    lineas = readme.splitlines()
    inicio: Optional[int] = None
    for numero, linea in enumerate(lineas):
        encabezado = _HEADING.match(linea.strip())
        if encabezado and len(encabezado.group(1)) >= 2 and \
                exacta.search(encabezado.group(2)):
            inicio = numero + 1
            break
    if inicio is None:
        return ""
    parrafo: List[str] = []
    for linea in lineas[inicio:]:
        limpia = linea.strip()
        if _HEADING.match(limpia):
            break
        if not limpia:
            if parrafo:
                break
            continue
        parrafo.append(_LIST_MARK.sub("", limpia))
    return _first_sentence(_plain(" ".join(parrafo)))


def suggested_message(zip_name: str, readme: str = "") -> str:
    """«Versión 3.8.0: <primera frase de su sección en el README>», solo
    «Versión 3.8.0» si el README no la cuenta, o "" si el nombre del zip
    no lleva versión (entonces se usa el mensaje de siempre)."""
    version = version_from_name(zip_name)
    if not version:
        return ""
    resumen = summary_from_readme(readme, version)
    if resumen:
        return f"Versión {version}: {resumen}"
    return f"Versión {version}"


def readme_text(listing: ZipListing, root: str) -> str:
    """El README.md que trae el zip en la carpeta `root` ("" si no trae o
    no se puede leer: el mensaje es una ayuda, no algo imprescindible)."""
    buscado = path_key(f"{root}/README.md" if root else "README.md")
    for entry in listing.usable:
        if path_key(entry.path) != buscado or entry.size > MAX_README_BYTES:
            continue
        try:
            with ZipReader(listing) as reader:
                datos = reader.read(entry)
        except StepError:
            return ""
        return datos.decode("utf-8", "replace")
    return ""


# ------------------------------------------------------------------ #
#  ¿En qué carpeta?                                                   #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class FolderCandidate:
    """Una carpeta donde podría ir el zip."""
    folder: str
    label: str = ""            # «la del formulario», «perfil «web»»…
    remembered: bool = False   # la que se usó la última vez con este zip


@dataclass(frozen=True)
class FolderMatch:
    """Cuánto se parece una carpeta a lo que trae el zip."""
    folder: str
    label: str
    share: float               # parte de los archivos del zip que ya tiene
    remembered: bool
    same_name: bool            # se llama como la carpeta del zip

    @property
    def reason(self) -> str:
        """Por qué se propone, en una frase para la ventana."""
        partes: List[str] = []
        if self.label:
            partes.append(self.label)
        if self.share > 0:
            partes.append(f"ya tiene el {round(self.share * 100)} % de los "
                          "archivos del zip")
        if self.remembered:
            partes.append("es la que usaste la última vez con este zip")
        elif self.same_name and self.share == 0:
            partes.append("se llama como la carpeta del zip")
        return " · ".join(partes)


def remember_key(listing: ZipListing) -> str:
    """Con qué nombre se recuerda la carpeta de este zip para la próxima
    vez: su carpeta raíz, o el nombre del zip sin la versión."""
    if listing.top_folder:
        return listing.top_folder.casefold()
    stem = listing.name[:-4] if listing.name.lower().endswith(".zip") \
        else listing.name
    version = version_from_name(listing.name)
    if version:
        stem = stem.replace(version, "")
        # Lo que separaba el nombre de la versión: «app_», «web-v».
        stem = _VERSION_JOINT.sub("", stem)
    return stem.strip(" _-.()").casefold()


def project_keys(folder: str) -> Set[str]:
    """Las rutas de los archivos del proyecto (como `path_key`)."""
    entries, _ignorados = project_entries(folder)
    return {path_key(rel) for rel, _ruta, _tam in entries}


def _share(listing: ZipListing, local: Set[str]) -> float:
    paths = [entry.path for entry in listing.usable]
    if not paths:
        return 0.0
    tal_cual = sum(1 for path in paths if path_key(path) in local)
    sin_raiz = 0
    if listing.top_folder:
        corte = len(listing.top_folder) + 1
        sin_raiz = sum(1 for path in paths if path_key(path[corte:]) in local)
    return max(tal_cual, sin_raiz) / len(paths)


def _order(match: FolderMatch) -> tuple:
    """Primero las que ya tienen casi todo; entre ellas, la de la última
    vez; luego, cuánto tienen; y por último, el nombre."""
    if match.share >= STRONG_SHARE:
        tramo = 2
    elif match.share > 0:
        tramo = 1
    else:
        tramo = 0
    return (tramo, match.remembered, match.share, match.same_name)


def rank_folders(listing: ZipListing, candidates: Sequence[FolderCandidate],
                 files_of: Callable[[str], Set[str]] = project_keys
                 ) -> List[FolderMatch]:
    """Las carpetas candidatas que encajan con el zip, la mejor primero.

    Solo salen las que tienen algo que ver: algún archivo del zip, la de
    la última vez o el mismo nombre que la carpeta del zip. Una carpeta
    que no existe (o repetida) no sale. Si no se puede leer una carpeta,
    cuenta como vacía: es una propuesta, y la ventana deja elegir otra.
    """
    vistas: Set[str] = set()
    encajan: List[FolderMatch] = []
    for candidata in candidates:
        clave = folder_key(candidata.folder)
        if not clave or clave in vistas or not os.path.isdir(clave):
            continue
        vistas.add(clave)
        try:
            locales = files_of(candidata.folder)
        except (StepError, OSError):
            locales = set()
        mismo_nombre = bool(listing.top_folder) and \
            Path(clave).name.casefold() == listing.top_folder.casefold()
        match = FolderMatch(folder=candidata.folder, label=candidata.label,
                            share=_share(listing, locales),
                            remembered=candidata.remembered,
                            same_name=mismo_nombre)
        if match.share > 0 or match.remembered or match.same_name:
            encajan.append(match)
    encajan.sort(key=_order, reverse=True)
    return encajan
