# -*- coding: utf-8 -*-
"""Cada orden de git falla una vez: ¿se pierde algo?

Las operaciones que cambian tu carpeta (traer cambios, dejarla igual
que GitHub, volver a una versión, recuperar un respaldo, poner al día
lo clonado) hablan con git decenas de veces. Cualquiera de esas órdenes
puede fallar: un antivirus que bloquea un archivo, el disco lleno, otro
programa con el índice abierto. Las pruebas de siempre hacen fallar los
pasos que a alguien se le ocurrieron; aquí se hacen fallar TODOS.

Cada operación se ejecuta tantas veces como órdenes de git lanza, sobre
una carpeta recién copiada, con UNA orden fallando cada vez. Y se
comprueba siempre lo mismo, falle la que falle:

  1. no sale ninguna excepción: el resultado es «bien» o un error dicho;
  2. no se pierde nada: cada archivo que había sigue en su sitio con su
     contenido, o está en una rama de respaldo, o en tu último commit;
  3. los commits de todas tus ramas siguen colgando de alguna rama (la
     tuya, otra o una de respaldo);
  4. un error deja la carpeta, el índice y la rama como estaban, o dice
     en qué rama de respaldo quedó tu copia;
  5. un «bien» es verdad: la rama apunta a lo que debía y cada archivo
     tiene lo que le toca (lo de siempre, o la versión que llegaba);
  6. no quedan temporales, ni en la carpeta ni fuera.

Además, de cada operación está escrito, orden por orden, qué pasa si
falla (`PROTOCOLO`): se sigue, se para sin tocar nada, o se para a
medias con la copia hecha. Es una tabla revisada a mano. Si cambia (una
orden nueva, una que deja de comprobarse, un fallo que antes paraba y
ahora no), la prueba falla y enseña la tabla nueva: hay que leerla y
decidir si cada cambio es el que se quería antes de pegarla aquí. (La
tabla se compara con un git reciente, con la configuración de git de
las pruebas y en Linux o macOS; las seis reglas, siempre.)

Esta prueba encontró, la primera vez que se ejecutó, tres sitios donde
un fallo de git se tomaba por una respuesta («no hay archivos», «no hay
commits») y la copia de seguridad salía incompleta sin avisar.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Dict, List, Optional, Tuple
from unittest import mock

from tests import MODE as GIT_MODE
from tests import MODE_MACHINE
from tests.gitenv import (HAVE_GIT, clone, git, git_failing_at, git_version,
                          init_bare)
from tests.test_backups import backup_branches, commit, write

from gitpush_studio.core import apply_txt, history, integrate, sync
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.git import Git, update_clone
from gitpush_studio.core.publish import PublishJob, publish

# ---- qué pasa cuando falla una orden --------------------------------------
SIGUE = "sigue"            # la operación termina bien
PARA = "para"              # error; carpeta, índice y rama como estaban
A_MEDIAS = "a medias"      # error con algo ya cambiado (y la copia hecha)

Protocolo = List[Tuple[str, str]]

TEN_LINES = "".join(f"línea {i}\n" for i in range(1, 11))
# Las tablas describen la conversación con git en unas condiciones
# concretas. Fuera de ellas las órdenes pueden ser otras (y con razón),
# así que solo se comprueban las reglas, que valen siempre:
#   · un git que sabe combinar en memoria (`merge-tree --write-tree`);
#   · la configuración de git de las pruebas, no la del equipo (el
#     nombre de la rama inicial, por ejemplo, cambia qué hay que hacer);
#   · Linux o macOS (las tablas se revisaron ahí).
PROTOCOLO_COMPARABLE = (git_version() >= (2, 40)
                        and GIT_MODE != MODE_MACHINE
                        and os.name == "posix")

_SHA = re.compile(r"\b[0-9a-f]{40}(?:[0-9a-f]{24})?\b")
_SHA_CORTO = re.compile(r"\b(versión )[0-9a-f]{7}\b")
_RESPALDO = re.compile(r"\brespaldo-\d{4}-\d{2}-\d{2}-\d{4}(?:-\d+)?\b")
_APARTADA = re.compile(r"-apartada-\d{4}-\d{2}-\d{2}-\d{4}(?:-\d+)?\b")
_ENTRANTE = re.compile(r"refs/gitpush/entrante-\d+-\d+")
_AL_AZAR = re.compile(r"\b(gitpush-[a-z-]+?-|gpignore-)[A-Za-z0-9_]{6,}")
_PASADA = re.compile(r"<aquí>/pasada-?\d+/")


@dataclass
class Desenlace:
    """Lo que dice la operación al terminar, sea la que sea."""
    bien: bool
    mensaje: str = ""
    respaldo: str = ""         # la rama de respaldo que nombra, si nombra


@dataclass
class Estado:
    """Lo que se mira de una carpeta antes y después."""
    archivos: Dict[str, bytes]
    cabeza: str                # el commit de la rama
    arbol: str                 # el árbol de ese commit
    indice: str                # el índice y lo que `git status` ve
    respaldos: List[str]
    ramas: Dict[str, str] = field(default_factory=dict)   # rama → commit


@dataclass
class Pasada:
    """Una ejecución de la operación con una orden fallando (o ninguna)."""
    numero: int                # qué orden falló (-1: ninguna)
    orden: str                 # la orden que falló, sin lo que cambia
    desenlace: Desenlace
    efecto: str                # SIGUE, PARA o A_MEDIAS
    incumple: List[str] = field(default_factory=list)


def contents(folder: Path) -> Dict[str, bytes]:
    """{ruta: contenido} de toda la carpeta salvo la interna de git. Un
    enlace cuenta por su destino, sin seguirlo."""
    raiz = os.fspath(folder)
    encontrados: Dict[str, bytes] = {}
    for base, carpetas, archivos in os.walk(raiz):
        carpetas[:] = [nombre for nombre in carpetas if nombre != ".git"]
        for nombre in archivos:
            ruta = os.path.join(base, nombre)
            relativa = os.path.relpath(ruta, raiz).replace(os.sep, "/")
            if os.path.islink(ruta):
                encontrados[relativa] = b"enlace a " + os.fsencode(
                    os.readlink(ruta))
            else:
                with open(ruta, "rb") as archivo:
                    encontrados[relativa] = archivo.read()
    return encontrados


def output_of(folder: Path, *args: str) -> bytes:
    """La salida de una orden de git de consulta ("" si falla)."""
    proceso = subprocess.run(["git", *args], cwd=str(folder),
                             capture_output=True)
    return proceso.stdout if proceso.returncode == 0 else b""


def state_of(folder: Path) -> Estado:
    indice = output_of(folder, "ls-files", "-s", "-z") + b"\n" + output_of(
        folder, "status", "--porcelain", "-z", "--untracked-files=all")
    return Estado(
        archivos=contents(folder),
        cabeza=output_of(folder, "rev-parse", "-q", "--verify",
                         "HEAD").decode("ascii").strip(),
        arbol=output_of(folder, "rev-parse", "-q", "--verify",
                        "HEAD^{tree}").decode("ascii").strip(),
        indice=indice.decode("utf-8", "replace"),
        respaldos=backup_branches(folder),
        ramas=branch_tips(folder))


def branch_tips(folder: Path) -> Dict[str, str]:
    """{rama local: commit al que apunta}."""
    salida = output_of(folder, "for-each-ref",
                       "--format=%(refname:short) %(objectname)",
                       "refs/heads")
    puntas: Dict[str, str] = {}
    for linea in salida.decode("utf-8", "replace").splitlines():
        nombre, _, sha = linea.rpartition(" ")
        if nombre:
            puntas[nombre] = sha
    return puntas


def still_on_a_branch(folder: Path, commit_sha: str) -> bool:
    """¿Cuelga `commit_sha` de alguna rama local?"""
    return bool(output_of(folder, "for-each-ref", "--count=1", "--contains",
                          commit_sha, "refs/heads").strip())


def saved_in(folder: Path, ref: str, rel: str) -> Optional[bytes]:
    """Los bytes exactos de `rel` guardados en `ref` (None si no está)."""
    proceso = subprocess.run(["git", "cat-file", "blob", f"{ref}:{rel}"],
                             cwd=str(folder), capture_output=True)
    return proceso.stdout if proceso.returncode == 0 else None


def as_checked_out(folder: Path, ref: str, rel: str) -> Optional[bytes]:
    """`rel` de `ref` tal como git lo escribiría en la carpeta (con los
    finales de línea que tenga configurados). None si no está."""
    proceso = subprocess.run(["git", "cat-file", "--filters",
                              f"{ref}:{rel}"], cwd=str(folder),
                             capture_output=True)
    return proceso.stdout if proceso.returncode == 0 else None


def publish_to(github: str, folder: Path) -> None:
    """Publica `folder` en el repositorio que hace de GitHub, con la
    propia aplicación."""
    resultado = publish(PublishJob(folder=str(folder), url=github, user="T",
                                   email="t@x.y", preview=False,
                                   check=False))
    assert resultado.status == "ok", resultado.message


def leftovers(folder: Path, temporal: Path) -> List[str]:
    """Temporales olvidados: en la carpeta, en su carpeta interna de git
    o en la carpeta temporal del sistema."""
    restos = [f"temporal del sistema: {entrada.name}"
              for entrada in sorted(temporal.iterdir())]
    for base, carpetas, archivos in os.walk(str(folder)):
        for nombre in carpetas + archivos:
            if nombre.startswith((".gitpush-", "gitpush-")):
                restos.append(os.path.join(base, nombre))
    arboles = folder / ".git" / "worktrees"
    if arboles.is_dir() and any(arboles.iterdir()):
        restos.append("árbol de trabajo temporal sin quitar")
    return restos


def temporary_refs(folder: Path) -> List[str]:
    """Las referencias temporales con las que se descarga de GitHub."""
    salida = output_of(folder, "for-each-ref", "--format=%(refname)",
                       "refs/gitpush")
    return salida.decode("utf-8", "replace").split()


class Sweep:
    """Lo común a todos los escenarios. No es un TestCase: cada escenario
    lo combina con `unittest.TestCase` y dice qué carpeta se prepara
    (`prepare`), qué operación se ejecuta (`operate`) y a qué versión
    lleva (`target`)."""

    PROTOCOLO: ClassVar[Protocolo] = []
    raiz: ClassVar[Path]
    plantilla: ClassVar[Path]
    _pasadas: ClassVar[Optional[List[Pasada]]] = None
    # Cómo está todo antes de operar. Todas las pasadas parten de una
    # copia idéntica, así que se mira una sola vez.
    _partida: ClassVar[Optional[Tuple[Estado, Dict[str, str]]]] = None
    # La pasada sin fallos (con ella se comparan las demás).
    _buena: ClassVar[Optional["_Hecha"]] = None

    # ---- lo que define cada escenario --------------------------------------
    @classmethod
    def prepare(cls) -> None:
        """Deja en `cls.plantilla` la carpeta de partida."""
        raise NotImplementedError

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        raise NotImplementedError

    @classmethod
    def target(cls) -> str:
        """El commit (o la rama) cuyos archivos trae la operación."""
        raise NotImplementedError

    @classmethod
    def fresh(cls, base: Path, folder: Path) -> None:
        """Lo que cada pasada necesita recién hecho además de la carpeta
        (por defecto, nada)."""

    @classmethod
    def observe(cls, base: Path, folder: Path) -> Dict[str, str]:
        """Lo que el escenario quiera mirar además de la carpeta (por
        ejemplo, qué hay en GitHub). Se mira antes y después."""
        return {}

    @classmethod
    def error_keeps_its_word(cls, hecha: "_Hecha",
                             buena: Optional["_Hecha"]) -> bool:
        """Regla 4: tras un error, o todo está como estaba, o se dice en
        qué rama de respaldo (que existe) quedó la copia."""
        if hecha.intacta():
            return True
        respaldo = hecha.desenlace.respaldo
        return bool(respaldo) and respaldo in hecha.despues.respaldos \
            and respaldo in hecha.desenlace.mensaje

    @classmethod
    def more_broken_rules(cls, hecha: "_Hecha",
                          buena: Optional["_Hecha"]) -> List[str]:
        """Las reglas propias del escenario (por defecto, ninguna)."""
        return []

    # ---- el barrido --------------------------------------------------------
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()                      # type: ignore[misc]
        cls.raiz = Path(tempfile.mkdtemp(prefix="barrido-"))
        cls.addClassCleanup(shutil.rmtree, cls.raiz,  # type: ignore[attr-defined]
                            True)
        cls.plantilla = cls.raiz / "plantilla"
        cls._pasadas = None
        cls._partida = None
        cls._buena = None
        cls.prepare()

    @classmethod
    def normalized(cls, args: List[str]) -> str:
        """La orden sin lo que cambia de una ejecución a otra (los
        identificadores, las carpetas temporales, la fecha del respaldo)."""
        texto = " ".join(args)
        for carpeta, nombre in ((Path(tempfile.gettempdir()), "<temporal>"),
                                (cls.raiz, "<aquí>")):
            texto = texto.replace(str(carpeta), nombre)
            texto = texto.replace(carpeta.as_posix(), nombre)
        if os.sep != "/":
            texto = texto.replace(os.sep, "/")
        texto = _PASADA.sub("<aquí>/<pasada>/", texto)
        texto = _SHA.sub("<sha>", texto)
        texto = _SHA_CORTO.sub(r"\1<sha corto>", texto)
        texto = _RESPALDO.sub("<respaldo>", texto)
        texto = _APARTADA.sub("-apartada-<fecha>", texto)
        texto = _ENTRANTE.sub("refs/gitpush/entrante", texto)
        return _AL_AZAR.sub(r"\1<azar>", texto)

    @classmethod
    def run_once(cls, numero: int, buena: Optional["_Hecha"]) -> "_Hecha":
        """Ejecuta la operación en una copia nueva de la plantilla con la
        orden `numero` fallando, y lo deja todo mirado."""
        base = cls.raiz / f"pasada{numero}"
        carpeta = base / "carpeta"
        temporal = base / "temporal"
        temporal.mkdir(parents=True)
        shutil.copytree(str(cls.plantilla), str(carpeta), symlinks=True)
        cls.fresh(base, carpeta)
        # La copia tiene fechas nuevas: que git se ponga al día con ellas
        # antes de empezar, igual en todas las pasadas.
        output_of(carpeta, "status", "--porcelain")
        if cls._partida is None:
            cls._partida = (state_of(carpeta), cls.observe(base, carpeta))
        antes, visto_antes = cls._partida
        ordenes: List[Tuple[List[str], bool]] = []
        excepcion = ""
        desenlace = Desenlace(False)
        with mock.patch.object(tempfile, "tempdir", str(temporal)):
            with git_failing_at(numero, ordenes):
                try:
                    desenlace = cls.operate(carpeta)
                except Exception as error:               # noqa: BLE001
                    excepcion = f"{type(error).__name__}: {error}"
            texto_ordenes = [cls.normalized(args) for args, _ in ordenes]
        despues = state_of(carpeta)
        hecha = _Hecha(numero, carpeta, temporal, desenlace, antes, despues,
                       texto_ordenes, excepcion, visto_antes,
                       cls.observe(base, carpeta))
        hecha.incumple = cls.broken_rules(hecha, buena)
        return hecha

    @classmethod
    def good_run(cls) -> "_Hecha":
        """La operación sin ningún fallo. Se hace una sola vez por
        escenario (su carpeta se queda hasta el final: las demás pasadas
        se comparan con ella)."""
        if cls._buena is None:
            cls._buena = cls.run_once(-1, None)
        return cls._buena

    @classmethod
    def sweep(cls) -> List[Pasada]:
        """La operación con cada una de sus órdenes fallando. Se hace una
        sola vez por escenario."""
        if cls._pasadas is not None:
            return cls._pasadas
        buena = cls.good_run()
        pasadas: List[Pasada] = []
        for numero, orden in enumerate(buena.ordenes):
            hecha = cls.run_once(numero, buena)
            pasadas.append(hecha.summary(orden))
            shutil.rmtree(str(hecha.carpeta.parent), ignore_errors=True)
        cls._pasadas = pasadas
        return pasadas

    # ---- las seis reglas ---------------------------------------------------
    @classmethod
    def broken_rules(cls, hecha: "_Hecha",
                     buena: Optional["_Hecha"]) -> List[str]:
        """Qué reglas incumple una pasada (ninguna, si todo va bien)."""
        fallos: List[str] = []
        antes, despues = hecha.antes, hecha.despues
        if hecha.excepcion:
            fallos.append(f"1. salió una excepción: {hecha.excepcion}")
        lugares = list(despues.respaldos)
        for rama, punta in sorted(antes.ramas.items()):
            if not still_on_a_branch(hecha.carpeta, punta):
                fallos.append(f"3. los commits de tu rama «{rama}» ya no "
                              "cuelgan de ninguna rama")
        if antes.cabeza and still_on_a_branch(hecha.carpeta, antes.cabeza):
            lugares.append(antes.cabeza)
        for rel, datos in sorted(antes.archivos.items()):
            if despues.archivos.get(rel) == datos:
                continue
            if any(saved_in(hecha.carpeta, lugar, rel) == datos
                   for lugar in lugares):
                continue
            fallos.append(f"2. se perdió «{rel}»: ni está como estaba ni "
                          "está en ninguna copia")
        if not hecha.desenlace.bien and \
                not cls.error_keeps_its_word(hecha, buena):
            fallos.append("4. error con algo cambiado y sin decir dónde "
                          "quedó la copia")
        if hecha.desenlace.bien and buena is not None:
            fallos += cls._false_success(hecha, buena)
        fallos += [f"6. quedó un temporal: {resto}"
                   for resto in leftovers(hecha.carpeta, hecha.temporal)]
        # La referencia temporal de la descarga se borra siempre, salvo
        # que lo que falle sea justo la orden que la borra.
        borraba = hecha.numero >= 0 and buena is not None and \
            buena.ordenes[hecha.numero].startswith("update-ref -d ")
        if not borraba:
            fallos += [f"6. quedó una referencia temporal: {ref}"
                       for ref in temporary_refs(hecha.carpeta)]
        return fallos + cls.more_broken_rules(hecha, buena)

    @classmethod
    def _false_success(cls, hecha: "_Hecha", buena: "_Hecha") -> List[str]:
        """Regla 5: lo que hace falta para que un «bien» sea verdad."""
        fallos: List[str] = []
        despues = hecha.despues
        if despues.arbol != buena.despues.arbol:
            fallos.append("5. dice «bien» y la rama no apunta a lo que debía")
        for rel in sorted(buena.despues.archivos):
            if rel not in despues.archivos:
                fallos.append(f"5. dice «bien» y falta «{rel}»")
        destino = cls.target()
        for rel, datos in sorted(despues.archivos.items()):
            admitidos = [buena.despues.archivos.get(rel)]
            que_llega = as_checked_out(hecha.carpeta, destino, rel)
            if que_llega is not None:
                admitidos.append(que_llega)
            else:
                admitidos.append(hecha.antes.archivos.get(rel))
            if datos not in admitidos:
                fallos.append(f"5. dice «bien» y «{rel}» no tiene ni lo "
                              "que le tocaba ni la versión que llegaba")
        return fallos

    # ---- las pruebas -------------------------------------------------------
    # Son dos por escenario, y en este orden (se ejecutan por orden
    # alfabético). La primera es rápida: una sola pasada, sin fallos. La
    # segunda hace el barrido entero y comprueba TODO sobre él, las reglas
    # y la tabla. No se reparte en varias pruebas a propósito: el barrido
    # se hace una vez y se guarda, así que solo la primera prueba que lo
    # pidiera «pasaría» por el código de la operación; las herramientas
    # que eligen qué pruebas ejecutar según por dónde pasan (como
    # `tools/mutaciones_auto.py`) no llegarían a usar las demás.
    def test_a_run_without_failures_does_its_job(self) -> None:
        buena = self.good_run().summary("(ninguna)")
        self.assertEqual(buena.incumple, [])      # type: ignore[attr-defined]
        self.check_good_run(buena)

    def check_good_run(self, buena: Pasada) -> None:
        """Lo que cada escenario quiera comprobar de la pasada sin fallos."""
        self.assertTrue(buena.desenlace.bien,     # type: ignore[attr-defined]
                        buena.desenlace.mensaje)

    def test_any_order_failing_loses_nothing_and_does_what_was_reviewed(
            self) -> None:
        pasadas = self.sweep()
        self.assertGreater(len(pasadas), 5)       # type: ignore[attr-defined]
        for pasada in pasadas:
            with self.subTest(falla=f"{pasada.numero}: "  # type: ignore[attr-defined]
                                    f"{pasada.orden}"):
                self.assertEqual(pasada.incumple, [],  # type: ignore[attr-defined]
                                 pasada.desenlace.mensaje)
        if not PROTOCOLO_COMPARABLE:
            return
        obtenido = [(pasada.orden, pasada.efecto) for pasada in pasadas]
        with self.subTest(tabla="qué pasa si falla cada orden"):  # type: ignore[attr-defined]
            if obtenido != self.PROTOCOLO:
                lineas = [f"        ({orden!r},\n"
                          f"         {_NOMBRES[efecto]}),"
                          for orden, efecto in obtenido]
                self.fail(                        # type: ignore[attr-defined]
                    "Lo que pasa cuando falla cada orden de git ya no es "
                    "lo que estaba revisado. Revisa cada diferencia y, si "
                    "es lo que querías, pon esta tabla en PROTOCOLO:\n"
                    "    PROTOCOLO = [\n" + "\n".join(lineas) + "\n    ]")


_NOMBRES = {SIGUE: "SIGUE", PARA: "PARA", A_MEDIAS: "A_MEDIAS"}


@dataclass
class _Hecha:
    """Una pasada con todo lo necesario para comprobar las reglas (la
    carpeta sigue en el disco hasta que se han comprobado)."""
    numero: int
    carpeta: Path
    temporal: Path
    desenlace: Desenlace
    antes: Estado
    despues: Estado
    ordenes: List[str]
    excepcion: str
    visto_antes: Dict[str, str] = field(default_factory=dict)
    visto: Dict[str, str] = field(default_factory=dict)
    incumple: List[str] = field(default_factory=list)

    def intacta(self) -> bool:
        """¿Están la carpeta, el índice y la rama como estaban?"""
        return (self.despues.archivos == self.antes.archivos
                and self.despues.cabeza == self.antes.cabeza
                and self.despues.indice == self.antes.indice)

    def efecto(self) -> str:
        if self.desenlace.bien:
            return SIGUE
        return PARA if self.intacta() else A_MEDIAS

    def summary(self, orden: str) -> Pasada:
        return Pasada(self.numero, orden, self.desenlace, self.efecto(),
                      list(self.incumple))


# ------------------------------------------------------------------ #
#  Los escenarios                                                     #
# ------------------------------------------------------------------ #
class GitHubMovedOn(Sweep):
    """Lo común a los escenarios en los que GitHub tiene cosas nuevas.

    En GitHub (un repositorio local que hace de GitHub): cambió «a.txt»
    y «bin.dat», se borró «b.txt» y hay tres archivos nuevos, uno de
    ellos «clave.env».

    En tu carpeta, sin publicar: un cambio en otra línea de «a.txt», tu
    propia versión de «bin.dat», un cambio en «dir/c.txt» (que GitHub no
    toca), un archivo nuevo tuyo, otro justo donde GitHub trae uno, y
    dos archivos IGNORADOS: «secreto.env» y un «clave.env» distinto del
    que llega. Ese último es el caso delicado: git lo pisa sin avisar.
    """

    github: ClassVar[str]
    remoto: ClassVar[str]          # el commit que hay en GitHub

    @classmethod
    def prepare(cls) -> None:
        cls.github = init_bare(cls.raiz, "github")
        otro_equipo = cls.raiz / "otro-equipo"
        write(otro_equipo, "a.txt", TEN_LINES)
        write(otro_equipo, "b.txt", "B\n")
        write(otro_equipo, "dir/c.txt", "C\n")
        write(otro_equipo, "bin.dat", b"\x00\x01binario v1\x00")
        publish_to(cls.github, otro_equipo)
        clone(cls.github, cls.plantilla)
        write(otro_equipo, "a.txt",
              TEN_LINES.replace("línea 2\n", "línea 2 de GitHub\n"))
        (otro_equipo / "b.txt").unlink()
        write(otro_equipo, "bin.dat", b"\x00\x01binario v2\x00")
        write(otro_equipo, "nuevo.txt", "nuevo de GitHub\n")
        write(otro_equipo, "otra/n.txt", "otro de GitHub\n")
        write(otro_equipo, "clave.env", "CLAVE=la de GitHub\n")
        publish_to(cls.github, otro_equipo)
        cls.remoto = git(cls.github, "rev-parse", "main").strip()
        cls.commits_of_yours()
        cls.unpublished_work()

    @classmethod
    def commits_of_yours(cls) -> None:
        """Commits tuyos que GitHub no tiene (por defecto, ninguno)."""

    @classmethod
    def unpublished_work(cls) -> None:
        carpeta = cls.plantilla
        write(carpeta, "a.txt",
              TEN_LINES.replace("línea 9\n", "línea 9 mía\n"))
        write(carpeta, "bin.dat", b"\x00\x01binario mio\x00")
        write(carpeta, "dir/c.txt", "C con un cambio mío sin publicar\n")
        write(carpeta, "mio.txt", "nuevo mío, sin rastrear\n")
        write(carpeta, "otra/n.txt", "mío, justo donde llega uno\n")
        excluidos = carpeta / ".git" / "info" / "exclude"
        with open(excluidos, "a", encoding="utf-8") as archivo:
            archivo.write("secreto.env\nclave.env\n")
        write(carpeta, "secreto.env", "SECRETO=1\n")
        write(carpeta, "clave.env", "CLAVE=la mía, ignorada\n")

    @classmethod
    def target(cls) -> str:
        return cls.remoto

    @classmethod
    def pull(cls, folder: Path, mode: str) -> Desenlace:
        resultado = sync.apply(folder, cls.github, mode=mode)
        return Desenlace(resultado.status == "ok", resultado.message,
                         resultado.backup_branch)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BringingChanges(GitHubMovedOn, unittest.TestCase):
    """«Traer cambios» combinando, sin commits tuyos pendientes."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.pull(folder, "merge")

    def check_good_run(self, buena: Pasada) -> None:
        super().check_good_run(buena)
        self.assertEqual(
            buena.desenlace.mensaje,
            "6 archivo(s) actualizados desde GitHub. En 1 se juntaron tus "
            "cambios con los de GitHub (lo tuyo sigue sin publicar). En 3 "
            "ganó la versión de GitHub. Tu versión anterior está en la rama "
            f"«{buena.desenlace.respaldo}».")
        self.assertTrue(buena.desenlace.respaldo.startswith("respaldo-"))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BringingChangesWithCommitsOfYours(GitHubMovedOn, unittest.TestCase):
    """«Traer cambios» cuando tú también tienes commits sin publicar: las
    dos historias se combinan."""

    @classmethod
    def commits_of_yours(cls) -> None:
        write(cls.plantilla, "propio.txt", "con commit, sin publicar\n")
        commit(cls.plantilla, "mío")

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.pull(folder, "merge")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BringingChangesWithAnOldGit(BringingChangesWithCommitsOfYours):
    """Lo mismo con un git que no sabe combinar en memoria: se combina
    en una copia de trabajo temporal, fuera de tu carpeta."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        with mock.patch.object(integrate, "merge_tree", return_value=None):
            return cls.pull(folder, "merge")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BringingChangesThatCollide(GitHubMovedOn, unittest.TestCase):
    """Un choque de verdad: tú cambiaste «b.txt» (con commit) y en GitHub
    se borró. No se puede combinar solo, así que no se toca nada; y
    ningún fallo de git puede hacer que se toque."""

    @classmethod
    def commits_of_yours(cls) -> None:
        write(cls.plantilla, "b.txt", "B con un cambio mío, con commit\n")
        commit(cls.plantilla, "mío")

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.pull(folder, "merge")

    def check_good_run(self, buena: Pasada) -> None:
        self.assertFalse(buena.desenlace.bien)
        self.assertIn("No pude combinar automáticamente 1 archivo(s) — "
                      "«b.txt»", buena.desenlace.mensaje)
        self.assertEqual(buena.efecto, PARA)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class BringingChangesThatCollideWithAnOldGit(BringingChangesThatCollide):
    """El mismo choque con un git que combina en una copia temporal."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        with mock.patch.object(integrate, "merge_tree", return_value=None):
            return cls.pull(folder, "merge")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class MirroringGitHub(BringingChangesWithCommitsOfYours):
    """«Espejo de GitHub» con trabajo sin publicar y commits tuyos: todo
    lo tuyo se cambia por lo de GitHub, así que todo tiene que quedar en
    la copia."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.pull(folder, "mirror")

    def check_good_run(self, buena: Pasada) -> None:
        self.assertTrue(buena.desenlace.bien, buena.desenlace.mensaje)
        self.assertEqual(
            buena.desenlace.mensaje,
            "7 archivo(s) actualizados desde GitHub. Tu versión anterior "
            f"está en la rama «{buena.desenlace.respaldo}».")
        self.assertTrue(buena.desenlace.respaldo.startswith("respaldo-"))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class MirroringGitHubWithOnlyCommitsOfYours(GitHubMovedOn,
                                            unittest.TestCase):
    """«Espejo de GitHub» con la carpeta limpia pero con commits tuyos
    que GitHub no tiene: lo único que hay que guardar son esos commits."""

    @classmethod
    def commits_of_yours(cls) -> None:
        write(cls.plantilla, "propio.txt", "con commit, sin publicar\n")
        commit(cls.plantilla, "mío")
        write(cls.plantilla, "propio.txt", "segunda vuelta\n")
        commit(cls.plantilla, "mío otra vez")

    @classmethod
    def unpublished_work(cls) -> None:
        """Nada: la carpeta está limpia."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.pull(folder, "mirror")


class OldVersions(Sweep):
    """Lo común a volver a una versión y recuperar un respaldo.

    La primera versión tiene «a.txt», «b.txt» y «dir/c.txt». Luego se
    hizo un respaldo con un borrador sin publicar dentro, y después una
    segunda versión (la actual) sin «b.txt» y con «nuevo.txt».

    Ahora, sin publicar: un cambio en «a.txt», un archivo nuevo tuyo y
    dos IGNORADOS justo donde lo antiguo escribe: «b.txt» (lo trae la
    primera versión) y «borrador.txt» (lo trae el respaldo).
    """

    primera: ClassVar[str]
    respaldo: ClassVar[str]

    @classmethod
    def prepare(cls) -> None:
        carpeta = cls.plantilla
        git(cls.raiz, "init", "-q", str(carpeta))
        git(carpeta, "symbolic-ref", "HEAD", "refs/heads/main")
        git(carpeta, "config", "user.name", "test")
        git(carpeta, "config", "user.email", "test@example.com")
        git(carpeta, "config", "core.autocrlf", "false")
        write(carpeta, "a.txt", TEN_LINES)
        write(carpeta, "b.txt", "B\n")
        write(carpeta, "dir/c.txt", "C\n")
        cls.primera = commit(carpeta, "primera")
        write(carpeta, "borrador.txt", "borrador que guardó el respaldo\n")
        write(carpeta, "dir/c.txt", "C como estaba al hacer el respaldo\n")
        # Con una fecha antigua en el nombre: el respaldo que haga la
        # operación nunca se llamará igual (los nombres llevan el minuto).
        cls.respaldo = "respaldo-2020-01-01-0000"
        git(carpeta, "branch", "-m", Git().backup(carpeta), cls.respaldo)
        os.unlink(carpeta / "borrador.txt")
        git(carpeta, "rm", "-q", "b.txt")
        write(carpeta, "nuevo.txt", "N\n")
        write(carpeta, "dir/c.txt", "C de la segunda versión\n")
        commit(carpeta, "segunda")
        write(carpeta, "a.txt",
              TEN_LINES.replace("línea 9\n", "línea 9 mía\n"))
        write(carpeta, "mio.txt", "nuevo mío, sin rastrear\n")
        excluidos = carpeta / ".git" / "info" / "exclude"
        with open(excluidos, "a", encoding="utf-8") as archivo:
            archivo.write("b.txt\nborrador.txt\n")
        write(carpeta, "b.txt", "mío, ignorado, donde la primera tiene uno\n")
        write(carpeta, "borrador.txt", "mío, ignorado, otro borrador\n")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class GoingBackToAVersion(OldVersions, unittest.TestCase):

    @classmethod
    def target(cls) -> str:
        return cls.primera

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        resultado = history.restore_version(folder, cls.primera)
        return Desenlace(resultado.status == "ok", resultado.message,
                         resultado.backup_branch)

    def check_good_run(self, buena: Pasada) -> None:
        self.assertTrue(buena.desenlace.bien, buena.desenlace.mensaje)
        self.assertEqual(
            buena.desenlace.mensaje,
            f"Carpeta restaurada a la versión {self.primera[:7]}. Pulsa "
            "«Publicar» para que GitHub también vuelva a ella. Lo que "
            "tenías antes está completo en la rama "
            f"«{buena.desenlace.respaldo}».")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class RecoveringABackup(OldVersions, unittest.TestCase):

    @classmethod
    def target(cls) -> str:
        return cls.respaldo

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        resultado = history.restore(folder, cls.respaldo)
        return Desenlace(resultado.status == "ok", resultado.message,
                         resultado.backup_branch)

    def check_good_run(self, buena: Pasada) -> None:
        self.assertTrue(buena.desenlace.bien, buena.desenlace.mensaje)
        self.assertEqual(
            buena.desenlace.mensaje,
            f"Recuperados 4 archivo(s) de «{self.respaldo}». Están en tu "
            "carpeta sin publicar: GitHub no cambia hasta que publiques, y "
            "antes pasarán por la vista previa y la revisión. Lo que tenías "
            f"antes está completo en la rama «{buena.desenlace.respaldo}».")


class ClonedCopy(Sweep):
    """Lo común a poner al día una copia clonada (lo que hace «Clonar
    varios» con lo que ya estaba descargado). Aquí no hay copia de
    seguridad: si algo tuyo corre peligro, la copia NO se toca."""

    github: ClassVar[str]
    remoto: ClassVar[str]

    @classmethod
    def prepare(cls) -> None:
        cls.github = init_bare(cls.raiz, "github")
        otro_equipo = cls.raiz / "otro-equipo"
        write(otro_equipo, "a.txt", "A\n")
        write(otro_equipo, "b.txt", "B\n")
        publish_to(cls.github, otro_equipo)
        clone(cls.github, cls.plantilla)
        write(otro_equipo, "a.txt", "A de GitHub\n")
        (otro_equipo / "b.txt").unlink()
        write(otro_equipo, "clave.env", "CLAVE=la de GitHub\n")
        publish_to(cls.github, otro_equipo)
        cls.remoto = git(cls.github, "rev-parse", "main").strip()
        excluidos = cls.plantilla / ".git" / "info" / "exclude"
        with open(excluidos, "a", encoding="utf-8") as archivo:
            archivo.write("secreto.env\nclave.env\n")
        write(cls.plantilla, "secreto.env", "SECRETO=1\n")
        cls.something_of_yours()

    @classmethod
    def something_of_yours(cls) -> None:
        """Lo que haya tuyo en la copia además de «secreto.env»."""

    @classmethod
    def target(cls) -> str:
        return cls.remoto

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        estado, _segundos, mensaje = update_clone(Git(), folder)
        return Desenlace(estado == "ok", f"{estado}: {mensaje}")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class UpdatingAClonedCopy(ClonedCopy, unittest.TestCase):
    """Nada tuyo en medio: la copia se pone al día."""

    def check_good_run(self, buena: Pasada) -> None:
        self.assertEqual(buena.desenlace.mensaje, "ok: actualizado")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class UpdatingAClonedCopyWithAFileOfYoursInTheWay(ClonedCopy,
                                                  unittest.TestCase):
    """Un archivo tuyo ignorado justo donde la versión nueva trae uno: la
    copia no se toca. Y ningún fallo de git puede hacer que se toque."""

    @classmethod
    def something_of_yours(cls) -> None:
        write(cls.plantilla, "clave.env", "CLAVE=la mía, ignorada\n")

    def check_good_run(self, buena: Pasada) -> None:
        self.assertFalse(buena.desenlace.bien)
        self.assertIn("sobrescribiría «clave.env»", buena.desenlace.mensaje)
        self.assertEqual(buena.efecto, PARA)


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class ApplyingATxt(Sweep, unittest.TestCase):
    """«Aplicar un TXT» en una carpeta que es un repositorio: se cambia
    un archivo que tenías modificado sin publicar y se crea otro. Antes
    de escribir se guarda una copia exacta en una rama de respaldo; si
    git no deja hacerla, no se escribe nada."""

    TEXTO: ClassVar[str] = (
        "MODULO: a.txt\n```\nlínea 1\nUNA LÍNEA NUEVA\nlínea 2\n```\n\n"
        "MODULO: dir/nuevo.txt\n```\nrecién creado\n```\n\n")

    @classmethod
    def prepare(cls) -> None:
        carpeta = cls.plantilla
        git(cls.raiz, "init", "-q", str(carpeta))
        git(carpeta, "symbolic-ref", "HEAD", "refs/heads/main")
        git(carpeta, "config", "user.name", "test")
        git(carpeta, "config", "user.email", "test@example.com")
        git(carpeta, "config", "core.autocrlf", "false")
        write(carpeta, "a.txt", "línea 1\nlínea 2\n")
        write(carpeta, "b.txt", "B\n")
        commit(carpeta, "primera")
        write(carpeta, "a.txt", "línea 1\nlínea 2\ncon algo mío sin publicar\n")
        write(carpeta, "mio.txt", "nuevo mío, sin rastrear\n")

    @classmethod
    def target(cls) -> str:
        return "HEAD"

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        plan = apply_txt.plan_apply(str(folder), cls.TEXTO)
        elegidos = [cambio.path for cambio in plan.changes
                    if cambio.applicable]
        assert sorted(elegidos) == ["a.txt", "dir/nuevo.txt"], elegidos
        try:
            resultado = apply_txt.apply_plan(plan, elegidos)
        except StepError as error:
            return Desenlace(False, str(error))
        mensaje = f"escritos {sorted(resultado.written)}, creados " \
                  f"{sorted(resultado.created)}, fallidos {resultado.failed}"
        respaldo = resultado.backup if resultado.backup_kind == "rama" else ""
        return Desenlace(not resultado.failed, mensaje, respaldo)

    def check_good_run(self, buena: Pasada) -> None:
        self.assertEqual(buena.desenlace.mensaje,
                         "escritos ['a.txt'], creados ['dir/nuevo.txt'], "
                         "fallidos []")
        self.assertTrue(buena.desenlace.respaldo.startswith("respaldo-"))

    @classmethod
    def more_broken_rules(cls, hecha: "_Hecha",
                          buena: Optional["_Hecha"]) -> List[str]:
        """Aquí «no se pierde nada» no basta: si no se pudo hacer la
        copia, no se puede haber escrito NADA."""
        if hecha.desenlace.respaldo or hecha.despues.respaldos:
            return []
        if hecha.despues.archivos != hecha.antes.archivos:
            return ["4. se escribió algo sin haber hecho la copia"]
        return []


# ------------------------------------------------------------------ #
#  Qué pasa si falla cada orden, escenario por escenario              #
# ------------------------------------------------------------------ #
# Cada fila: la orden de git (sin lo que cambia de una vez a otra) y lo
# que pasa si falla. Están revisadas una a una. Lo que se ha decidido,
# para leerlas:
#
#   · Una PREGUNTA de la que depende qué se guarda o qué se pisa (qué
#     hay en el índice, qué hay sin rastrear, qué trae la otra versión,
#     cuál es tu commit) PARA si git no contesta: «no lo sé» no se toma
#     nunca por «no hay nada».
#   · `merge-base --is-ancestor` sí se toma por un «no»: en todos los
#     sitios donde se pregunta, el «no» es el lado prudente (se hace
#     copia, o no se toca la carpeta).
#   · Lo que tiene otro camino SIGUE por él: guardar los archivos uno a
#     uno si falla el lote, combinar en una copia temporal si falla
#     hacerlo en memoria, dar por buena la versión de GitHub si un
#     archivo no se puede combinar (la tuya queda en el respaldo).
#   · La limpieza (referencias y carpetas temporales, refrescar el
#     índice) y quitar lo que sobra al final SIGUEN: lo importante ya
#     está hecho, y lo que no se pudo quitar se queda donde estaba.
#   · A partir de la primera escritura, un fallo deja la operación A
#     MEDIAS: se dice, y se dice en qué rama está tu copia.
# ---- tablas revisadas: principio ----
BringingChanges.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', SIGUE),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('rev-parse --verify -q <sha>^{tree}', PARA),
    ('diff-tree -r -z --no-renames <sha> <sha>', PARA),
    ('status --porcelain -z --untracked-files=all --no-renames', PARA),
    ('hash-object --stdin-paths', SIGUE),
    ('hash-object -w --stdin-paths', SIGUE),
    ('check-attr -z --stdin merge', SIGUE),
    ('merge-file -p --theirs <temporal>/gitpush-mezcla-<azar>/0-mio '
     '<temporal>/gitpush-mezcla-<azar>/0-base '
     '<temporal>/gitpush-mezcla-<azar>/0-suyo',
     SIGUE),
    ('hash-object -w --no-filters --stdin', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de traer cambios de GitHub -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -u -f -z --stdin', A_MEDIAS),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -f -z --stdin', A_MEDIAS),
    ('update-ref -m GitPush Studio: traer cambios de GitHub HEAD <sha> '
     '<sha>',
     A_MEDIAS),
    ('update-index -q --refresh', SIGUE),
]

BringingChangesWithCommitsOfYours.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', SIGUE),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('merge-tree --write-tree --name-only --no-messages -z -X theirs '
     '--allow-unrelated-histories <sha> <sha>',
     SIGUE),
    ('diff-tree -r -z --no-renames <sha> <sha>', PARA),
    ('status --porcelain -z --untracked-files=all --no-renames', PARA),
    ('hash-object --stdin-paths', SIGUE),
    ('hash-object -w --stdin-paths', SIGUE),
    ('check-attr -z --stdin merge', SIGUE),
    ('merge-file -p --theirs <temporal>/gitpush-mezcla-<azar>/0-mio '
     '<temporal>/gitpush-mezcla-<azar>/0-base '
     '<temporal>/gitpush-mezcla-<azar>/0-suyo',
     SIGUE),
    ('hash-object -w --no-filters --stdin', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de traer cambios de GitHub -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('config --bool commit.gpgsign', SIGUE),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -p <sha> -m Combinación '
     'con lo que había en GitHub',
     PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -u -f -z --stdin', A_MEDIAS),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -f -z --stdin', A_MEDIAS),
    ('update-ref -m GitPush Studio: traer cambios de GitHub HEAD <sha> '
     '<sha>',
     A_MEDIAS),
    ('update-index -q --refresh', SIGUE),
]

BringingChangesWithAnOldGit.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', SIGUE),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('-c core.hooksPath=<temporal>/gitpush-sin-hooks-<azar> worktree '
     'add --detach <temporal>/gitpush-combinar-<azar>/w <sha>',
     PARA),
    ('-c core.hooksPath=<temporal>/gitpush-sin-hooks-<azar> merge '
     '--no-edit --no-ff -X theirs --allow-unrelated-histories -m '
     'Combinación con lo que había en GitHub <sha>',
     PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('worktree remove --force <temporal>/gitpush-combinar-<azar>/w', SIGUE),
    ('worktree prune', SIGUE),
    ('rev-parse --verify -q <sha>^{tree}', PARA),
    ('diff-tree -r -z --no-renames <sha> <sha>', PARA),
    ('status --porcelain -z --untracked-files=all --no-renames', PARA),
    ('hash-object --stdin-paths', SIGUE),
    ('hash-object -w --stdin-paths', SIGUE),
    ('check-attr -z --stdin merge', SIGUE),
    ('merge-file -p --theirs <temporal>/gitpush-mezcla-<azar>/0-mio '
     '<temporal>/gitpush-mezcla-<azar>/0-base '
     '<temporal>/gitpush-mezcla-<azar>/0-suyo',
     SIGUE),
    ('hash-object -w --no-filters --stdin', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de traer cambios de GitHub -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -u -f -z --stdin', A_MEDIAS),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', A_MEDIAS),
    ('checkout-index -f -z --stdin', A_MEDIAS),
    ('update-ref -m GitPush Studio: traer cambios de GitHub HEAD <sha> '
     '<sha>',
     A_MEDIAS),
    ('update-index -q --refresh', SIGUE),
]

BringingChangesThatCollide.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', PARA),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('merge-base --is-ancestor <sha> <sha>', PARA),
    ('merge-base --is-ancestor <sha> <sha>', PARA),
    ('merge-tree --write-tree --name-only --no-messages -z -X theirs '
     '--allow-unrelated-histories <sha> <sha>',
     PARA),
]

BringingChangesThatCollideWithAnOldGit.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', PARA),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('merge-base --is-ancestor <sha> <sha>', PARA),
    ('merge-base --is-ancestor <sha> <sha>', PARA),
    ('-c core.hooksPath=<temporal>/gitpush-sin-hooks-<azar> worktree '
     'add --detach <temporal>/gitpush-combinar-<azar>/w <sha>',
     PARA),
    ('-c core.hooksPath=<temporal>/gitpush-sin-hooks-<azar> merge '
     '--no-edit --no-ff -X theirs --allow-unrelated-histories -m '
     'Combinación con lo que había en GitHub <sha>',
     PARA),
    ('diff --name-only --diff-filter=U -z', PARA),
    ('merge --abort', PARA),
    ('worktree remove --force <temporal>/gitpush-combinar-<azar>/w', PARA),
    ('worktree prune', PARA),
]

MirroringGitHub.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', SIGUE),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('diff-tree -r -z --no-renames <sha> <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de traer cambios de GitHub -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('reset --hard -q <sha>', PARA),
    ('ls-files -z --others --exclude-standard', SIGUE),
    ('ls-tree -r -z --full-tree <respaldo>', SIGUE),
]

MirroringGitHubWithOnlyCommitsOfYours.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('fetch --no-tags --no-recurse-submodules <aquí>/github.git '
     '+refs/heads/main:refs/gitpush/entrante',
     PARA),
    ('rev-parse --verify -q refs/gitpush/entrante^{commit}', PARA),
    ('update-ref -d refs/gitpush/entrante', SIGUE),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('diff-tree -r -z --no-renames <sha> <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('merge-base --is-ancestor <sha> <sha>', SIGUE),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('reset --hard -q <sha>', PARA),
    ('ls-files -z --others --exclude-standard', SIGUE),
]

GoingBackToAVersion.PROTOCOLO = [
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q --end-of-options <sha>^{commit}', SIGUE),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q <sha>^{tree}', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -s -z', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('config --bool commit.gpgsign', SIGUE),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Restaurar versión '
     '<sha corto>',
     PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de restaurar una versión -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('read-tree --reset -u <sha>', PARA),
    ('ls-files -z --others --exclude-standard', SIGUE),
    ('ls-tree -r -z --full-tree <respaldo>', SIGUE),
    ('update-ref -m GitPush Studio: restaurar versión <sha corto> HEAD '
     '<sha> <sha>',
     A_MEDIAS),
    ('update-index -q --refresh', SIGUE),
]

RecoveringABackup.PROTOCOLO = [
    ('rev-parse --verify -q refs/heads/<respaldo>', PARA),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('rev-parse --verify -q --end-of-options <respaldo>^{commit}', SIGUE),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de recuperar un respaldo -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
    ('status --porcelain -z --untracked-files=no --no-renames', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('cat-file commit <sha>', SIGUE),
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('ls-tree -r -z --full-tree <respaldo>', SIGUE),
]

UpdatingAClonedCopy.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', SIGUE),
    ('ls-files -u -z', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('remote get-url origin', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q refs/remotes/origin/main', PARA),
    ('rev-parse --is-shallow-repository', SIGUE),
    ('fetch <aquí>/github.git refs/heads/main', PARA),
    ('rev-parse --verify -q FETCH_HEAD^{commit}', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
    ('reset --hard -q <sha>', PARA),
    ('update-ref refs/remotes/origin/main <sha>', SIGUE),
]

UpdatingAClonedCopyWithAFileOfYoursInTheWay.PROTOCOLO = [
    ('rev-parse --absolute-git-dir', PARA),
    ('ls-files -u -z', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('symbolic-ref --short -q HEAD', PARA),
    ('remote get-url origin', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q refs/remotes/origin/main', PARA),
    ('rev-parse --is-shallow-repository', PARA),
    ('fetch <aquí>/github.git refs/heads/main', PARA),
    ('rev-parse --verify -q FETCH_HEAD^{commit}', PARA),
    ('status --porcelain -z --untracked-files=all', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('ls-tree -r -z --full-tree <sha>', PARA),
    ('ls-files -s -z', PARA),
]

ApplyingATxt.PROTOCOLO = [
    ('ls-files -s -z', PARA),
    ('ls-files -z --others --exclude-standard', PARA),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', PARA),
    ('write-tree', PARA),
    ('rev-parse --verify -q HEAD', PARA),
    ('rev-parse --verify -q HEAD^{tree}', PARA),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de aplicar un TXT -m GitPush-Respaldo: exacto',
     PARA),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', PARA),
]
# ---- tablas revisadas: final ----


if __name__ == "__main__":
    unittest.main()
