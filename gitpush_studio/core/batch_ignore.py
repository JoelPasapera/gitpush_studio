# -*- coding: utf-8 -*-
"""Lo que se deja fuera de CADA proyecto en «Publicar varias carpetas».

Cada proyecto del lote se publica con:

  · lo COMÚN: el cuadro «Archivos y carpetas a ignorar» (el del diálogo
    del lote, que es el mismo de la ventana principal), tal como está al
    pulsar «Publicar»;
  · lo SUYO: los patrones de sus perfiles guardados (los de su misma
    carpeta). Antes no se miraban: un proyecto que en su perfil dejaba
    fuera «notas/» las PUBLICABA si iba en un lote con el cuadro de otro;
  · lo que YA deja fuera (su lista privada de git, ver `exclude`), que
    solo crece.

Volver a publicar algo que un proyecto ya deja fuera es siempre una
decisión explícita. Antes, en el lote, era imposible: quitar una línea
del cuadro no servía de nada, y la línea volvía sola al cuadro. Ahora:

  · el proyecto del formulario: lo que el cuadro te enseñó de su lista y
    quitaste (`form_released`, lo mismo que al publicarlo solo);
  · los demás: lo que su lista privada deja fuera y ya no pide nadie (ni
    el cuadro, ni sus perfiles, ni una decisión anterior de dejarlo
    fuera). Se pregunta ANTES de publicar, todos en una misma lista; si
    la respuesta es «no», se apunta (`remember_kept`) y no se vuelve a
    preguntar por eso en ese proyecto.

Este módulo solo decide: no escribe en las carpetas ni habla con GitHub.
"""

from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Mapping, Sequence, Tuple

from .exclude import read_private
from .fs import folder_key
from .git import Git

# Dónde apunta la configuración lo que ya se decidió dejar fuera de cada
# carpeta: {clave de la carpeta (`fs.folder_key`): [patrones]}.
KEPT_KEY = "kept_ignores"
# Como mucho, cuántos patrones se recuerdan por carpeta: un archivo de
# configuración editado a mano no debe crecer sin límite. Si se pasara,
# se olvidan los más antiguos (lo peor que pasa es que se vuelva a
# preguntar, con «no» como respuesta por defecto).
MAX_KEPT = 2000
# Cuántos proyectos se nombran en la pregunta antes de resumir el resto.
MAX_LISTED = 8

# Lee lo que la lista privada de una carpeta deja fuera (la parte del
# cuadro). Se puede cambiar en las pruebas.
Reader = Callable[[str], Sequence[str]]


def unique(items: Iterable[str]) -> List[str]:
    """Sin repetidos, en el orden en que aparecen por primera vez."""
    vistos = set()
    salida: List[str] = []
    for item in items:
        if item not in vistos:
            vistos.add(item)
            salida.append(item)
    return salida


def _patterns_in(value: object) -> List[str]:
    """Los patrones de un texto multilínea o de una lista de textos; lo
    que no sea texto se descarta (la configuración la puede haber editado
    una persona)."""
    if isinstance(value, str):
        lineas: Iterable[object] = value.splitlines()
    elif isinstance(value, (list, tuple)):
        lineas = value
    else:
        return []
    return unique(linea.strip() for linea in lineas
                  if isinstance(linea, str) and linea.strip())


def own_patterns(folder: str, profiles: object) -> List[str]:
    """Los patrones de los perfiles guardados de ESA carpeta (la misma
    carpeta escrita de cualquier manera). Si varios perfiles son de esa
    carpeta, se juntan: todos describen lo que no debe publicarse."""
    clave = folder_key(folder)
    if not clave or not isinstance(profiles, Mapping):
        return []
    juntos: List[str] = []
    for perfil in profiles.values():
        if not isinstance(perfil, dict):
            continue
        carpeta = perfil.get("folder")
        if not isinstance(carpeta, str) or folder_key(carpeta) != clave:
            continue
        juntos.extend(_patterns_in(perfil.get("ignore")))
    return unique(juntos)


def kept_patterns(kept: object, folder: str) -> List[str]:
    """Lo que ya se decidió dejar fuera de esa carpeta (vacío si la
    configuración no tiene la forma esperada)."""
    if not isinstance(kept, dict):
        return []
    return _patterns_in(kept.get(folder_key(folder)))


def remember_kept(kept: object, folder: str,
                  patterns: Iterable[str]) -> Dict[str, List[str]]:
    """Una copia de `kept` con `patterns` apuntados para esa carpeta. Lo
    que no tuviera la forma esperada se descarta."""
    limpio: Dict[str, List[str]] = {}
    if isinstance(kept, dict):
        for clave, lista in kept.items():
            patrones = _patterns_in(lista) if isinstance(lista, list) \
                else []
            if isinstance(clave, str) and clave and patrones:
                limpio[clave] = patrones
    clave = folder_key(folder)
    nuevos = _patterns_in(list(patterns))
    if clave and nuevos:
        juntos = unique(limpio.get(clave, []) + nuevos)
        limpio[clave] = juntos[-MAX_KEPT:]
    return limpio


def private_user_patterns(folder: str) -> List[str]:
    """Lo que la lista privada de git de la carpeta deja fuera (la parte
    del cuadro), o [] si no es un repositorio. Con git a mano: en un
    worktree la lista de verdad vive en otro sitio."""
    return list(read_private(folder, Git()).user)


@dataclass(frozen=True)
class ProjectIgnores:
    """Lo que se deja fuera de un proyecto del lote."""
    folder: str
    own: Tuple[str, ...]          # lo suyo (sus perfiles), además de lo común
    excluded: Tuple[str, ...]     # lo que su lista privada ya deja fuera
    candidates: Tuple[str, ...]   # ya fuera, y ya no lo pide nadie

    def patterns(self, common: Sequence[str]) -> List[str]:
        """Lo que se le pide dejar fuera en esta publicación."""
        return unique(list(common) + list(self.own))

    def left_out(self, common: Sequence[str]) -> List[str]:
        """Todo lo que quedará fuera si no se libera nada."""
        return unique(list(common) + list(self.own) + list(self.excluded))


def plan_ignores(folders: Iterable[str], common: Sequence[str],
                 profiles: object, kept: object, form_folder: str = "",
                 form_released: Sequence[str] = (),
                 reader: Reader = private_user_patterns
                 ) -> Dict[str, ProjectIgnores]:
    """{clave de carpeta: ProjectIgnores} de cada carpeta del lote.

    `common`: lo del cuadro; `profiles`: los perfiles guardados; `kept`:
    lo ya decidido (ver `remember_kept`); `form_folder` y
    `form_released`: la carpeta del formulario y lo que el cuadro te
    enseñó de ella y quitaste. La carpeta del formulario no suma lo de su
    perfil: el cuadro ES su lista, y más nueva que el perfil guardado
    (sumarlo desharía lo que acabas de quitar).
    """
    comunes = _patterns_in(list(common))
    clave_formulario = folder_key(form_folder)
    liberadas = set(_patterns_in(list(form_released)))
    planes: Dict[str, ProjectIgnores] = {}
    for folder in folders:
        clave = folder_key(folder)
        if not clave or clave in planes:
            continue
        excluded = _patterns_in(list(reader(folder)))
        if clave == clave_formulario:
            own: List[str] = []
            candidates = [p for p in excluded
                          if p in liberadas and p not in comunes]
        else:
            own = own_patterns(folder, profiles)
            pedidos = set(comunes) | set(own) \
                | set(kept_patterns(kept, folder))
            candidates = [p for p in excluded if p not in pedidos]
        planes[clave] = ProjectIgnores(folder=folder, own=tuple(own),
                                       excluded=tuple(excluded),
                                       candidates=tuple(candidates))
    return planes


def describe_candidates(items: Sequence[Tuple[str, Sequence[str]]]) -> str:
    """La pregunta antes de volver a publicar: qué y en qué proyecto."""
    lineas = [f"  · {nombre}: {', '.join(patrones)}"
              for nombre, patrones in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lineas.append(f"  … y {len(items) - MAX_LISTED} proyecto(s) más")
    return ("Estos proyectos dejan fuera algo que ya no está en el cuadro "
            "de ignorar (ni en sus perfiles):\n\n" + "\n".join(lineas)
            + "\n\n«Sí»: vuelve a publicarse en esta subida (con la vista "
              "previa activada lo verás en cada proyecto antes de "
              "confirmar).\n«No»: sigue fuera, y no te lo vuelvo a "
              "preguntar para estos proyectos.\n\n¿Volver a publicarlo?")
