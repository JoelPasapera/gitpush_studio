# -*- coding: utf-8 -*-
"""Torre de control: el estado de todos tus proyectos, de un vistazo.

Los proyectos son los perfiles guardados y, detrás, las carpetas de
«Publicar varias carpetas» que no tienen perfil (cada carpeta sale una
sola vez). De cada uno se miran cinco cosas, cada una por su lado:

  · Sin subir  lo que cambió en la carpeta y aún no está en GitHub;
  · GitHub     si GitHub tiene commits que tu carpeta no tiene (va por
               delante) o tu carpeta commits que GitHub no tiene;
  · Web        si el repositorio publica una web con GitHub Pages, y si
               esa web responde;
  · Pruebas    cómo acabó lo último de GitHub Actions en la rama;
  · Secretos   lo que la revisión de seguridad marcaría al publicar.

SOLO MIRA, no cambia nada:

  · en las carpetas y en sus .git: git se llama con «--no-optional-locks»
    (así «status» no reescribe el índice) y GitHub se consulta con
    «ls-remote», que no trae nada, en vez de «fetch»;
  · en GitHub: solo peticiones GET;
  · y nunca pide credenciales en una ventana: si algo no se puede mirar,
    lo dice («Sin acceso», «Sin conexión») y sigue con lo demás.

Cada comprobación devuelve un `CheckResult`; `TowerRun` las ejecuta todas
en paralelo y avisa de cada resultado según llega, para que la ventana
(o la terminal) los vaya enseñando.
"""

import os
import threading
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import github
from .batch import repo_url
from .errors import StepError
from .fs import folder_key, normalize_path
from .git import Git, auth_env, looks_like_auth_error, looks_transient
from .ignore import IgnoreMatcher, clean_patterns
from .net import open_url
from .safekeeping import operation_in_progress
from .scan import scan_project
from .urls import parse_owner_repo, repo_web_url

# ------------------------------------------------------------------ #
#  Niveles y comprobaciones                                           #
# ------------------------------------------------------------------ #
OK = "ok"              # todo bien
NONE = "none"          # no aplica: sin web, sin pruebas, sin repositorio
PENDING = "pending"    # aún se está mirando
RUNNING = "running"    # en GitHub hay algo en marcha (unas pruebas)
UNKNOWN = "unknown"    # no se pudo saber: sin conexión, sin acceso
WARN = "warn"          # merece atención: cambios sin subir, GitHub delante
ERROR = "error"        # algo va mal: web caída, pruebas que fallan, secretos
LEVELS = (OK, NONE, PENDING, RUNNING, UNKNOWN, WARN, ERROR)
# El símbolo de cada nivel (lo usan la ventana y la terminal).
LEVEL_ICONS = {OK: "✔", NONE: "—", PENDING: "…", RUNNING: "⏳",
               UNKNOWN: "?", WARN: "⚠", ERROR: "✖"}
# De menos a más grave, para saber qué es lo peor de un proyecto.
SEVERITY = {NONE: 0, OK: 1, PENDING: 2, RUNNING: 3, UNKNOWN: 4, WARN: 5,
            ERROR: 6}

LOCAL = "local"
REMOTE = "remote"
PAGES = "pages"
ACTIONS = "actions"
SECRETS = "secrets"
# En el orden de las columnas de la ventana.
CHECKS = (LOCAL, REMOTE, PAGES, ACTIONS, SECRETS)
# Las que necesitan red (la terminal las salta con --offline).
NETWORK_CHECKS = (REMOTE, PAGES, ACTIONS)
CHECK_TITLES = {LOCAL: "Sin subir", REMOTE: "GitHub", PAGES: "Web",
                ACTIONS: "Pruebas", SECRETS: "Secretos"}

# Marcas con las que se hace el resumen de arriba.
FLAG_CHANGES = "cambios"            # archivos sin subir
FLAG_LOCAL_AHEAD = "por_subir"      # commits de la carpeta que GitHub no tiene
FLAG_GITHUB_AHEAD = "por_traer"     # commits de GitHub que la carpeta no tiene

# Lo que se espera a cada cosa antes de darla por perdida (segundos).
REMOTE_TIMEOUT = 20
API_TIMEOUT = 15
PROBE_TIMEOUT = 10
# Cuántas comprobaciones a la vez, y cuántas revisiones de secretos (las
# que más leen del disco) de esas.
WORKERS = 6
SCANS_AT_ONCE = 2
# Cómo acaba una ejecución de GitHub Actions que cuenta como fallida.
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure",
                      "action_required")
# Y una que no se sabe cómo habría acabado.
DOUBTFUL_CONCLUSIONS = ("cancelled", "stale")
# Cuántas rutas se nombran como mucho en el detalle de los secretos.
MAX_NAMED = 5
# Lo que se dice de GitHub mientras la carpeta no es un repositorio.
NOT_PUBLISHED_YET = ("La carpeta aún no es un repositorio: se compara con "
                     "GitHub después de publicarla por primera vez.")


@dataclass(frozen=True)
class TowerProject:
    """Un proyecto de la torre: una carpeta y el repositorio donde se
    publica."""
    name: str                    # el nombre del perfil, o el del repositorio
    folder: str
    url: str = ""                # la URL del repositorio ("" si no tiene)
    branch: str = "main"
    ignore: Tuple[str, ...] = ()  # el cuadro de ignorar de su perfil
    use_token: bool = True       # el perfil se conecta con el token guardado
    profile: str = ""            # el perfil del que sale ("" si no es de uno)

    @property
    def key(self) -> str:
        """La clave de su carpeta: la misma carpeta escrita de dos maneras
        es el mismo proyecto."""
        return folder_key(self.folder)

    def owner_repo(self) -> Tuple[str, str]:
        """(usuario, repositorio) si la URL es de GitHub; ("", "") si no."""
        owner, repo = parse_owner_repo(self.url)
        return (owner or "", repo or "")


@dataclass(frozen=True)
class CheckResult:
    """Lo que dice una comprobación de un proyecto."""
    level: str
    text: str                    # lo que cabe en la celda: «3 archivos»
    detail: str = ""             # la explicación entera, con qué hacer
    url: str = ""                # dónde verlo: la web, las pruebas…
    count: int = 0               # cuántos (archivos, commits, secretos)
    flags: Tuple[str, ...] = ()  # marcas para el resumen

    def has(self, flag: str) -> bool:
        return flag in self.flags


PENDING_RESULT = CheckResult(PENDING, "…", "Mirando…")


def is_repository(project: TowerProject) -> bool:
    """¿Es ya su carpeta un repositorio de git? Si no lo es (nunca se
    publicó, o la carpeta no está), en GitHub aún no hay nada suyo que
    mirar."""
    return (Path(project.folder) / ".git").exists()


def plural(count: int, singular: str, plural_form: str) -> str:
    """«1 archivo», «3 archivos»: la cuenta con su palabra bien puesta."""
    return f"{count} {singular if count == 1 else plural_form}"


def joined(parts: Iterable[str]) -> str:
    """Las partes que no están vacías, separadas por « · »."""
    return " · ".join(parte for parte in parts if parte)


# ------------------------------------------------------------------ #
#  Qué proyectos                                                      #
# ------------------------------------------------------------------ #
def projects_from_config(config: Dict[str, object]) -> List[TowerProject]:
    """Los perfiles guardados (por orden alfabético, como en la barra
    lateral) y, detrás, las carpetas de «Publicar varias carpetas» que no
    son de ningún perfil, en el orden de esa lista. Una carpeta sale una
    sola vez, y las filas sin carpeta no salen."""
    proyectos: List[TowerProject] = []
    vistas = set()
    perfiles = config.get("profiles")
    perfiles = perfiles if isinstance(perfiles, dict) else {}
    for nombre in sorted(perfiles, key=lambda n: str(n).lower()):
        perfil = perfiles[nombre]
        if not isinstance(perfil, dict):
            continue
        proyecto = TowerProject(
            name=str(nombre),
            folder=normalize_path(str(perfil.get("folder") or "")),
            url=str(perfil.get("url") or "").strip(),
            branch=str(perfil.get("branch") or "").strip() or "main",
            ignore=tuple(clean_patterns(str(perfil.get("ignore") or ""))),
            use_token=perfil.get("use_token", True) is not False,
            profile=str(nombre))
        if proyecto.folder and proyecto.key not in vistas:
            vistas.add(proyecto.key)
            proyectos.append(proyecto)

    lote = config.get("batch")
    lote = lote if isinstance(lote, dict) else {}
    dueno = str(lote.get("owner") or "").strip()
    rama = str(lote.get("branch") or "").strip() or "main"
    filas = lote.get("projects")
    for fila in filas if isinstance(filas, list) else []:
        if not isinstance(fila, dict):
            continue
        carpeta = normalize_path(str(fila.get("folder") or ""))
        repositorio = str(fila.get("repo") or "").strip()
        if not carpeta or folder_key(carpeta) in vistas:
            continue
        vistas.add(folder_key(carpeta))
        proyectos.append(TowerProject(
            name=repositorio or Path(carpeta).name or carpeta,
            folder=carpeta,
            url=repo_url(dueno, repositorio) if dueno and repositorio
            else "",
            branch=rama))
    return proyectos


# ------------------------------------------------------------------ #
#  Sin subir: la carpeta                                              #
# ------------------------------------------------------------------ #
def _status_entries(git: Git, folder: str) -> List[Tuple[str, str]]:
    """[(código XY, ruta)] de `git status`, sin tocar nada: con
    «--no-optional-locks» git no reescribe el índice aunque lo vea
    desactualizado (lo haría un «status» normal). Lanza StepError si git
    no puede contestar."""
    orden = ["--no-optional-locks", "status", "--porcelain", "-z",
             "--untracked-files=all"]
    p = git.run(orden, cwd=folder, check=False, echo=False)
    if p.returncode != 0:
        raise StepError("git no pudo decir qué cambió en la carpeta.")
    entradas: List[Tuple[str, str]] = []
    trozos = (p.stdout or "").split("\0")
    posicion = 0
    while posicion < len(trozos):
        trozo = trozos[posicion]
        posicion += 1
        if len(trozo) < 4:
            continue
        codigo, ruta = trozo[:2], trozo[3:]
        if "R" in codigo or "C" in codigo:
            posicion += 1                  # la ruta de origen va aparte
        entradas.append((codigo, ruta))
    return entradas


def _kind_of(code: str) -> str:
    """«nuevo», «borrado» o «modificado» según el código de `status`."""
    if code == "??" or "A" in code:
        return "nuevo"
    if "D" in code:
        return "borrado"
    return "modificado"


def check_local(project: TowerProject, git: Git) -> CheckResult:
    """¿Hay cambios en la carpeta que aún no están en GitHub?"""
    carpeta = project.folder
    if not Path(carpeta).is_dir():
        return CheckResult(ERROR, "No existe",
                           f"No encuentro la carpeta «{carpeta}». ¿La "
                           "moviste o le cambiaste el nombre?")
    if not git.is_repo(carpeta):
        return CheckResult(WARN, "Nunca publicada",
                           "La carpeta aún no es un repositorio de git: se "
                           "preparará al publicarla por primera vez.",
                           flags=(FLAG_CHANGES,))
    que = operation_in_progress(carpeta)
    if que:
        return CheckResult(ERROR, "Operación a medias",
                           f"Hay {que} en esta carpeta: termínala o "
                           "cancélala antes de publicar.")
    try:
        entradas = _status_entries(git, carpeta)
    except StepError as error:
        return CheckResult(UNKNOWN, "No se pudo mirar", str(error))
    # Lo que el cuadro de ignorar de su perfil deja fuera no se subirá
    # aunque git aún no lo sepa (se le dice al publicar), y un repositorio
    # anidado («vendor/» con su propio .git) tampoco se sube.
    cuadro = IgnoreMatcher(list(project.ignore))
    cuentas = {"modificado": 0, "nuevo": 0, "borrado": 0}
    for codigo, ruta in entradas:
        if codigo == "??" and cuadro.ignored_path(ruta.rstrip("/").lower()):
            continue
        if ruta.endswith("/") and os.path.lexists(
                os.path.join(carpeta, ruta, ".git")):
            continue
        cuentas[_kind_of(codigo)] += 1
    total = sum(cuentas.values())
    if not total:
        return CheckResult(OK, "Al día", "No hay nada sin subir en la "
                                         "carpeta.")
    desglose = joined((
        plural(cuentas["modificado"], "modificado", "modificados")
        if cuentas["modificado"] else "",
        plural(cuentas["nuevo"], "nuevo", "nuevos")
        if cuentas["nuevo"] else "",
        plural(cuentas["borrado"], "borrado", "borrados")
        if cuentas["borrado"] else ""))
    return CheckResult(WARN, plural(total, "archivo", "archivos"),
                       f"Sin subir: {desglose}. Se suben con «🚀 Publicar "
                       "en GitHub».", count=total, flags=(FLAG_CHANGES,))


# ------------------------------------------------------------------ #
#  GitHub: ¿quién va por delante?                                     #
# ------------------------------------------------------------------ #
def _no_prompt_env(project: TowerProject, token: str) -> Dict[str, str]:
    """El entorno de «ls-remote»: el token solo si el perfil se conecta
    con él (y solo hacia github.com, ver `auth_env`), y nunca una ventana
    del administrador de credenciales de Git para Windows."""
    entorno = {"GCM_INTERACTIVE": "never"}
    if project.use_token and token:
        entorno.update(auth_env(project.url, token))
    return entorno


def check_remote(project: TowerProject, git: Git, token: str = "",
                 timeout: float = REMOTE_TIMEOUT) -> CheckResult:
    """Compara la rama de GitHub con la carpeta sin traer nada."""
    if not project.url:
        return CheckResult(NONE, "Sin repositorio",
                           "Este proyecto no tiene la URL de su repositorio "
                           "de GitHub.")
    carpeta = project.folder
    if not Path(carpeta).is_dir() or not git.is_repo(carpeta):
        return CheckResult(NONE, "—", NOT_PUBLISHED_YET)
    web = repo_web_url(project.url)
    try:
        # Dentro de la carpeta, con su configuración: lo mismo que usa
        # git al publicar desde ella.
        p = git.run(["ls-remote", "--heads", project.url,
                     f"refs/heads/{project.branch}"], cwd=carpeta,
                    check=False, echo=False, timeout=timeout,
                    env_extra=_no_prompt_env(project, token))
    except StepError as error:
        return CheckResult(UNKNOWN, "Sin conexión", str(error), url=web)
    if p.returncode != 0:
        salida = ((p.stdout or "") + (p.stderr or "")).lower()
        if looks_like_auth_error(salida) or "not found" in salida:
            return CheckResult(UNKNOWN, "Sin acceso",
                               "GitHub no deja ver el repositorio. ¿Es "
                               "privado y falta el token, o ya no existe?",
                               url=web)
        if looks_transient(salida):
            return CheckResult(UNKNOWN, "Sin conexión",
                               "No pude conectar con GitHub. Revisa tu "
                               "conexión.", url=web)
        return CheckResult(UNKNOWN, "No se pudo mirar",
                           "git no pudo consultar el repositorio.", url=web)
    campos = (p.stdout or "").split("\n")[0].split()
    remoto = campos[0] if campos else ""
    if not remoto:
        return CheckResult(WARN, "Rama sin publicar",
                           f"La rama «{project.branch}» aún no existe en "
                           "GitHub: se creará al publicar.", url=web,
                           flags=(FLAG_LOCAL_AHEAD,))
    try:
        local = git.sha(carpeta, "HEAD")
    except StepError as error:
        return CheckResult(UNKNOWN, "No se pudo mirar", str(error), url=web)
    if local == remoto:
        return CheckResult(OK, "Al día", "Tu carpeta y GitHub están en el "
                                         "mismo commit.", url=web)
    conocido = git.run(["cat-file", "-e", remoto + "^{commit}"],
                       cwd=carpeta, check=False, echo=False).returncode == 0
    if not local or not conocido:
        return CheckResult(WARN, "Va por delante",
                           "GitHub tiene commits que tu carpeta no tiene. "
                           "Tráelos con «⬇⬆ Traer cambios de GitHub» antes "
                           "de publicar.", url=web,
                           flags=(FLAG_GITHUB_AHEAD,))
    p = git.run(["rev-list", "--left-right", "--count",
                 f"{remoto}...{local}"], cwd=carpeta, check=False,
                echo=False)
    numeros = (p.stdout or "").split()
    if p.returncode != 0 or len(numeros) != 2 or \
            not all(n.isdigit() for n in numeros):
        return CheckResult(UNKNOWN, "No se pudo mirar",
                           "git no pudo comparar tu carpeta con GitHub.",
                           url=web)
    detras, delante = int(numeros[0]), int(numeros[1])
    commits_github = plural(detras, "commit", "commits")
    commits_tuyos = plural(delante, "commit", "commits")
    if detras and delante:
        return CheckResult(WARN, "Separados",
                           f"GitHub tiene {commits_github} que tu carpeta "
                           f"no tiene, y tu carpeta {commits_tuyos} que "
                           "GitHub no tiene. «⬇⬆ Traer cambios de GitHub» "
                           "los junta.", url=web, count=detras,
                           flags=(FLAG_GITHUB_AHEAD, FLAG_LOCAL_AHEAD))
    if detras:
        return CheckResult(WARN, f"Va {detras} por delante",
                           f"GitHub tiene {commits_github} que tu carpeta "
                           "no tiene. Tráelos con «⬇⬆ Traer cambios de "
                           "GitHub» antes de publicar.", url=web,
                           count=detras, flags=(FLAG_GITHUB_AHEAD,))
    return CheckResult(WARN, f"{commits_tuyos} por subir",
                       f"Tu carpeta tiene {commits_tuyos} que GitHub no "
                       "tiene: se suben al publicar.", url=web,
                       count=delante, flags=(FLAG_LOCAL_AHEAD,))


# ------------------------------------------------------------------ #
#  La web (GitHub Pages)                                              #
# ------------------------------------------------------------------ #
ApiCall = Callable[..., Tuple[int, object]]
Probe = Callable[[str, float], int]


def probe_url(url: str, timeout: float = PROBE_TIMEOUT) -> int:
    """El código HTTP con el que contesta `url`, siguiendo solo
    redirecciones seguras (ver `net`). Lanza OSError (o ValueError) si no
    contesta; una dirección que no es http(s) no se abre."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("no es una dirección web")
    cabeceras = {"User-Agent": github.USER_AGENT}
    try:
        with open_url(url, cabeceras, None, "GET", timeout) as respuesta:
            return int(respuesta.status)
    except urllib.error.HTTPError as error:
        codigo = int(error.code)
        error.close()
        return codigo


def _repo_api(api: ApiCall, path: str, token: str) -> Tuple[int, object]:
    """Una petición GET a la API, sin reintentos (la torre tiene prisa:
    lo que no contesta ahora, se vuelve a mirar con «Actualizar»)."""
    return api("GET", path, token, timeout=API_TIMEOUT, retries=0)


def _unknown_from_code(code: int, web: str) -> CheckResult:
    """Lo que se dice cuando GitHub contesta con un error."""
    if code in (401, 403, 404):
        return CheckResult(UNKNOWN, "Sin acceso",
                           "GitHub no deja ver el repositorio. ¿Es privado "
                           "y falta el token, o ya no existe?", url=web)
    return CheckResult(UNKNOWN, "No se pudo mirar",
                       f"GitHub respondió {code}.", url=web)


def check_pages(project: TowerProject, token: str = "",
                api: Optional[ApiCall] = None,
                probe: Optional[Probe] = None) -> CheckResult:
    """¿Publica una web con GitHub Pages? ¿Responde?

    `api` y `probe` son, si no se dan, `github.api` y `probe_url` (se
    buscan al llamar, no al importar)."""
    api = api or github.api
    probe = probe or probe_url
    owner, repo = project.owner_repo()
    if not owner:
        return CheckResult(NONE, "—", "No es un repositorio de GitHub.")
    if not is_repository(project):
        return CheckResult(NONE, "—", NOT_PUBLISHED_YET)
    web = repo_web_url(project.url)
    base = f"/repos/{_segment(owner)}/{_segment(repo)}"
    try:
        codigo, info = _repo_api(api, base, token)
    except StepError as error:
        return CheckResult(UNKNOWN, "No se pudo mirar", str(error), url=web)
    if codigo != 200 or not isinstance(info, dict):
        return _unknown_from_code(codigo, web)
    if not info.get("has_pages"):
        return CheckResult(NONE, "Sin web",
                           "El repositorio no publica una web con GitHub "
                           "Pages («🌍 Publicar como web» la activa).",
                           url=web)
    direccion = f"https://{owner}.github.io/{repo}/"
    estado = ""
    try:
        codigo, pages = _repo_api(api, base + "/pages", token)
    except StepError:
        codigo, pages = 0, {}
    if codigo == 200 and isinstance(pages, dict):
        direccion = str(pages.get("html_url") or direccion)
        estado = str(pages.get("status") or "").lower()
    if estado == "errored":
        return CheckResult(ERROR, "Falló al publicarse",
                           "GitHub no pudo construir la web la última vez. "
                           "Revisa que haya un index.html en el origen "
                           "elegido.", url=direccion)
    try:
        respuesta = probe(direccion, PROBE_TIMEOUT)
    except (OSError, ValueError) as error:
        return CheckResult(ERROR, "No responde",
                           f"{direccion} no contestó ({type(error).__name__})"
                           ".", url=direccion)
    if 200 <= respuesta < 400:
        if estado == "building":
            return CheckResult(RUNNING, "Publicándose…",
                               f"{direccion} responde; GitHub está "
                               "publicando la versión nueva.",
                               url=direccion)
        return CheckResult(OK, "Responde", f"{direccion} responde.",
                           url=direccion)
    return CheckResult(ERROR, f"No responde ({respuesta})",
                       f"{direccion} contestó con un error {respuesta}.",
                       url=direccion)


def _segment(text: str) -> str:
    """Un tramo de una ruta de la API, escapado (nunca «..» ni «/»)."""
    return urllib.parse.quote(str(text or ""), safe="")


# ------------------------------------------------------------------ #
#  Las pruebas (GitHub Actions)                                       #
# ------------------------------------------------------------------ #
def ago(moment: str, now: Optional[datetime] = None) -> str:
    """«hace 5 min», «hace 3 h», «hace 2 días» desde una fecha de GitHub
    («2026-11-27T10:00:00Z»); "" si no se entiende."""
    try:
        cuando = datetime.strptime(str(moment), "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return ""
    cuando = cuando.replace(tzinfo=timezone.utc)
    ahora = now or datetime.now(timezone.utc)
    minutos = int((ahora - cuando).total_seconds() // 60)
    if minutos < 1:
        return "hace un momento"
    if minutos < 60:
        return f"hace {minutos} min"
    if minutos < 60 * 24:
        return f"hace {minutos // 60} h"
    dias = minutos // (60 * 24)
    return "hace 1 día" if dias == 1 else f"hace {dias} días"


def latest_per_workflow(runs: List[dict]) -> List[dict]:
    """La ejecución más reciente de cada flujo (GitHub las da de la más
    nueva a la más antigua), en ese mismo orden."""
    vistos = set()
    ultimas: List[dict] = []
    for ejecucion in runs:
        if not isinstance(ejecucion, dict):
            continue
        flujo = ejecucion.get("workflow_id") or ejecucion.get("name")
        if flujo in vistos:
            continue
        vistos.add(flujo)
        ultimas.append(ejecucion)
    return ultimas


def _run_name(run: dict) -> str:
    return str(run.get("name") or "sin nombre")


def _run_line(run: dict, now: Optional[datetime]) -> str:
    """«Pruebas» hace 2 h: el nombre de una ejecución y cuándo acabó."""
    cuando = ago(str(run.get("updated_at", "")), now)
    return f"«{_run_name(run)}» {cuando}".strip()


def check_actions(project: TowerProject, token: str = "",
                  api: Optional[ApiCall] = None,
                  now: Optional[datetime] = None) -> CheckResult:
    """¿Cómo acabó lo último de GitHub Actions en la rama?"""
    api = api or github.api
    owner, repo = project.owner_repo()
    if not owner:
        return CheckResult(NONE, "—", "No es un repositorio de GitHub.")
    if not is_repository(project):
        return CheckResult(NONE, "—", NOT_PUBLISHED_YET)
    web = repo_web_url(project.url)
    consulta = urllib.parse.urlencode({"branch": project.branch,
                                       "per_page": 30,
                                       "exclude_pull_requests": "true"})
    ruta = (f"/repos/{_segment(owner)}/{_segment(repo)}/actions/runs?"
            f"{consulta}")
    try:
        codigo, cuerpo = _repo_api(api, ruta, token)
    except StepError as error:
        return CheckResult(UNKNOWN, "No se pudo mirar", str(error), url=web)
    if codigo != 200 or not isinstance(cuerpo, dict):
        return _unknown_from_code(codigo, web)
    ejecuciones = cuerpo.get("workflow_runs")
    ultimas = latest_per_workflow(ejecuciones
                                  if isinstance(ejecuciones, list) else [])
    acciones = f"{web}/actions"
    if not ultimas:
        return CheckResult(NONE, "Sin pruebas",
                           "No hay ejecuciones de GitHub Actions en la rama "
                           f"«{project.branch}».", url=acciones)
    fallidas = [r for r in ultimas if r.get("status") == "completed"
                and r.get("conclusion") in FAILED_CONCLUSIONS]
    en_marcha = [r for r in ultimas if r.get("status") != "completed"]
    dudosas = [r for r in ultimas if r.get("status") == "completed"
               and r.get("conclusion") in DOUBTFUL_CONCLUSIONS]
    if fallidas:
        primera = fallidas[0]
        texto = (f"Falló «{_run_name(primera)}»" if len(fallidas) == 1
                 else f"Fallan {len(fallidas)} de {len(ultimas)}")
        nombres = ", ".join(_run_line(r, now) for r in fallidas)
        return CheckResult(ERROR, texto, f"Falló en GitHub: {nombres}.",
                           url=str(primera.get("html_url") or acciones),
                           count=len(fallidas))
    if en_marcha:
        primera = en_marcha[0]
        return CheckResult(RUNNING, "En marcha…",
                           f"«{_run_name(primera)}» se está ejecutando en "
                           "GitHub.",
                           url=str(primera.get("html_url") or acciones))
    if dudosas:
        primera = dudosas[0]
        return CheckResult(WARN, "Cancelada",
                           f"«{_run_name(primera)}» se canceló antes de "
                           "terminar: no se sabe si pasaba.",
                           url=str(primera.get("html_url") or acciones))
    nombres = ", ".join(f"«{_run_name(r)}»" for r in ultimas)
    cuando = ago(str(ultimas[0].get("updated_at", "")), now)
    return CheckResult(OK, "Pasan",
                       joined((f"Terminaron bien: {nombres}.", cuando)),
                       url=acciones)


# ------------------------------------------------------------------ #
#  Los secretos (la misma revisión que al publicar)                   #
# ------------------------------------------------------------------ #
Scanner = Callable[..., Tuple[List[dict], object]]


def _examples_note(count: int) -> str:
    """La nota de los avisos que solo parecen ejemplos (no cuentan)."""
    if count == 1:
        return "1 aviso parece un ejemplo y no cuenta."
    if count > 1:
        return f"{count} avisos parecen ejemplos y no cuentan."
    return ""


def check_secrets(project: TowerProject, git: Git,
                  scan: Optional[Scanner] = None) -> CheckResult:
    """Lo que la revisión de seguridad marcaría al publicar (`scan` es,
    si no se da, `scan_project`, buscada al llamar)."""
    scan = scan or scan_project
    if not Path(project.folder).is_dir():
        return CheckResult(NONE, "—", "La carpeta no existe.")
    try:
        hallazgos, _ = scan(project.folder, extra_patterns=project.ignore,
                            use_git=True, git=git)
    except (StepError, OSError) as error:
        return CheckResult(UNKNOWN, "No se pudo mirar", str(error))
    secretos = [h for h in hallazgos if h.get("kind") == "secret"
                and h.get("confidence", "alta") != "baja"]
    ejemplos = [h for h in hallazgos if h.get("kind") == "secret"
                and h.get("confidence", "alta") == "baja"]
    enormes = [h for h in hallazgos if h.get("kind") == "huge"]
    grandes = [h for h in hallazgos if h.get("kind") == "big"]
    nota_ejemplos = _examples_note(len(ejemplos))
    if secretos or enormes:
        partes = []
        if secretos:
            partes.append(plural(len(secretos), "posible secreto",
                                 "posibles secretos"))
        if enormes:
            partes.append(plural(len(enormes), "archivo de más de 100 MB",
                                 "archivos de más de 100 MB"))
        nombrados = (secretos + enormes)[:MAX_NAMED]
        lista = "; ".join(f"{h.get('path')} ({h.get('reason')})"
                          for h in nombrados)
        resto = len(secretos) + len(enormes) - len(nombrados)
        if resto > 0:
            lista += f"; y {resto} más"
        return CheckResult(ERROR, joined(partes),
                           joined((f"Al publicar se pararía en: {lista}.",
                                   nota_ejemplos)),
                           count=len(secretos) + len(enormes))
    if grandes:
        return CheckResult(WARN, plural(len(grandes), "archivo grande",
                                        "archivos grandes"),
                           joined(("GitHub avisa con los de más de 50 MB: "
                                   + ", ".join(str(h.get("path"))
                                               for h in grandes[:MAX_NAMED])
                                   + ".", nota_ejemplos)),
                           count=len(grandes))
    return CheckResult(OK, "Sin avisos",
                       nota_ejemplos or "La revisión de seguridad no "
                                        "encuentra nada.")


# ------------------------------------------------------------------ #
#  Todas a la vez                                                     #
# ------------------------------------------------------------------ #
ResultCallback = Callable[[str, str, CheckResult], None]


@dataclass
class TowerRun:
    """Una pasada de la torre: todas las comprobaciones de todos los
    proyectos, en paralelo, avisando de cada resultado según llega.

    `on_result(clave_del_proyecto, comprobación, resultado)` se llama
    desde los hilos de trabajo. `stop()` no deja empezar nada nuevo; lo
    que ya está en marcha acaba solo (cada cosa tiene su tope de tiempo).
    Una comprobación que falla de forma inesperada da «No se pudo mirar»:
    nunca tumba a las demás.
    """
    projects: List[TowerProject]
    token: str = ""
    checks: Tuple[str, ...] = CHECKS
    git: Git = field(default_factory=Git)
    # Si no se dan: `github.api`, `probe_url` y `scan_project`.
    api: Optional[ApiCall] = None
    probe: Optional[Probe] = None
    scan: Optional[Scanner] = None
    workers: int = WORKERS
    _stop: threading.Event = field(default_factory=threading.Event,
                                   init=False, repr=False)
    _scans: threading.BoundedSemaphore = field(
        default_factory=lambda: threading.BoundedSemaphore(SCANS_AT_ONCE),
        init=False, repr=False)

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def tasks(self) -> List[Tuple[TowerProject, str]]:
        """(proyecto, comprobación) en el orden en que se empiezan: lo
        rápido y local primero, luego lo que va por la red y al final la
        revisión de secretos, que es lo que más lee del disco."""
        orden = [c for c in (LOCAL, REMOTE, PAGES, ACTIONS, SECRETS)
                 if c in self.checks]
        return [(proyecto, comprobacion) for comprobacion in orden
                for proyecto in self.projects]

    def check(self, project: TowerProject, which: str) -> CheckResult:
        """Una comprobación de un proyecto (sin capturar nada)."""
        if which == LOCAL:
            return check_local(project, self.git)
        if which == REMOTE:
            return check_remote(project, self.git, self.token)
        if which == PAGES:
            return check_pages(project, self.token, self.api, self.probe)
        if which == ACTIONS:
            return check_actions(project, self.token, self.api)
        if which == SECRETS:
            with self._scans:
                return check_secrets(project, self.git, self.scan)
        raise ValueError(f"comprobación desconocida: {which}")

    def _one(self, project: TowerProject, which: str,
             on_result: ResultCallback) -> None:
        if self.stopped:
            return
        try:
            resultado = self.check(project, which)
        except Exception as error:                          # noqa: BLE001
            resultado = CheckResult(UNKNOWN, "No se pudo mirar",
                                    f"Error inesperado: {error}")
        on_result(project.key, which, resultado)

    def run(self, on_result: ResultCallback) -> None:
        """Ejecuta todo y vuelve cuando acaba (o cuando se detiene y lo
        que estaba en marcha termina). Se llama desde un hilo."""
        tareas = self.tasks()
        if not tareas:
            return
        hilos = max(1, min(self.workers, len(tareas)))
        ejecutor = ThreadPoolExecutor(max_workers=hilos,
                                      thread_name_prefix="torre")
        try:
            for proyecto, comprobacion in tareas:
                ejecutor.submit(self._one, proyecto, comprobacion, on_result)
        finally:
            ejecutor.shutdown(wait=True)


# ------------------------------------------------------------------ #
#  El resumen de arriba                                               #
# ------------------------------------------------------------------ #
@dataclass(frozen=True)
class TowerSummary:
    """Cuántos proyectos tienen cada cosa pendiente."""
    projects: int = 0
    pending: int = 0         # con cambios o commits sin subir
    github_ahead: int = 0    # con GitHub por delante
    web_down: int = 0        # con la web caída o que no se publicó
    tests_failed: int = 0    # con pruebas que fallan en GitHub
    secrets: int = 0         # con posibles secretos o archivos enormes
    broken: int = 0          # carpeta que no existe u operación a medias
    unknown: int = 0         # con algo que no se pudo mirar


Results = Dict[str, Dict[str, CheckResult]]


def summarize(projects: List[TowerProject], results: Results
              ) -> TowerSummary:
    """Cuenta proyectos (no celdas) según lo que ya se sabe de cada uno."""
    cuentas = {"pending": 0, "github_ahead": 0, "web_down": 0,
               "tests_failed": 0, "secrets": 0, "broken": 0, "unknown": 0}
    for proyecto in projects:
        suyo = results.get(proyecto.key, {})
        local = suyo.get(LOCAL)
        remoto = suyo.get(REMOTE)
        if (local and local.has(FLAG_CHANGES)) or \
                (remoto and remoto.has(FLAG_LOCAL_AHEAD)):
            cuentas["pending"] += 1
        if remoto and remoto.has(FLAG_GITHUB_AHEAD):
            cuentas["github_ahead"] += 1
        if suyo.get(PAGES) and suyo[PAGES].level == ERROR:
            cuentas["web_down"] += 1
        if suyo.get(ACTIONS) and suyo[ACTIONS].level == ERROR:
            cuentas["tests_failed"] += 1
        if suyo.get(SECRETS) and suyo[SECRETS].level == ERROR:
            cuentas["secrets"] += 1
        if local and local.level == ERROR:
            cuentas["broken"] += 1
        if any(r.level == UNKNOWN for r in suyo.values()):
            cuentas["unknown"] += 1
    return TowerSummary(projects=len(projects), **cuentas)


def summary_text(summary: TowerSummary) -> str:
    """«4 proyectos · 2 con cambios sin subir · 1 con la web caída», o
    «… · todo al día» si no queda nada pendiente."""
    partes = [plural(summary.projects, "proyecto", "proyectos")]
    frases = (
        (summary.pending, "con cambios sin subir"),
        (summary.github_ahead, "con GitHub por delante"),
        (summary.web_down, "con la web caída"),
        (summary.tests_failed, "con pruebas que fallan"),
        (summary.secrets, "con posibles secretos"),
        (summary.broken, "con un problema en la carpeta"),
        (summary.unknown, "con algo que no se pudo mirar"),
    )
    pendientes = [f"{cuantos} {frase}" for cuantos, frase in frases
                  if cuantos]
    if summary.projects and not pendientes:
        pendientes = ["todo al día"]
    return joined(partes + pendientes)


def worst_level(results: Dict[str, CheckResult]) -> str:
    """El nivel más grave de las comprobaciones de un proyecto (NONE si
    aún no hay ninguna)."""
    peor = NONE
    for resultado in results.values():
        if SEVERITY.get(resultado.level, 0) > SEVERITY[peor]:
            peor = resultado.level
    return peor


def needs_attention(results: Results) -> bool:
    """¿Hay algo que mirar (un aviso o un error en cualquier proyecto)?"""
    return any(r.level in (WARN, ERROR) for suyo in results.values()
               for r in suyo.values())
