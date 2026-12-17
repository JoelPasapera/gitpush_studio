# -*- coding: utf-8 -*-
"""Entorno git para las pruebas, independiente del equipo.

Las pruebas no pueden depender de la configuración global de quien las
ejecute. Dos ajustes cambian de una instalación a otra y rompían los
resultados:

  · `init.defaultBranch` — sin él, `git init` crea «master». Los
    repositorios «bare» que hacen de GitHub se quedaban con HEAD
    apuntando a una rama inexistente, así que clonarlos no sacaba
    ningún archivo («remote HEAD refers to nonexistent ref») y media
    docena de pruebas comparaba contra una carpeta vacía.
  · `core.autocrlf` — activado por defecto en Windows, convierte los
    finales de línea al sacar los archivos, así que el mismo contenido
    da hashes distintos según el equipo.

Aquí se fijan los dos explícitamente en cada repositorio que crean las
pruebas. La aplicación no toca ninguno: se limita a renombrar la rama
local a la que pidas (`git branch -M`), por eso funciona igual con
«master» o con «main».
"""

import contextlib
import functools
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HAVE_GIT = shutil.which("git") is not None
BRANCH = "main"
# Identidad y finales de línea fijos: mismo resultado en cualquier equipo.
IDENT = ["-c", "user.name=test", "-c", "user.email=test@example.com",
         "-c", "core.autocrlf=false"]


def git_version():
    """(mayor, menor) del git instalado; (0, 0) si no se pudo saber."""
    if not HAVE_GIT:
        return (0, 0)
    texto = subprocess.run(["git", "--version"], capture_output=True,
                           text=True, encoding="utf-8").stdout
    numeros = [parte for parte in texto.replace(".", " ").split()
               if parte.isdigit()]
    if len(numeros) < 2:
        return (0, 0)
    return (int(numeros[0]), int(numeros[1]))


# `GIT_CONFIG_GLOBAL` existe desde git 2.32: sin él, una prueba que
# escriba en la configuración global tocaría la de verdad.
OWN_GLOBAL_CONFIG = git_version() >= (2, 32)

# `--object-format` existe desde git 2.29 (antes, todo es SHA-1). Las
# pruebas que dan por hecho SHA-1 lo piden así, para no depender del
# formato por defecto del equipo (`init.defaultObjectFormat`,
# `GIT_DEFAULT_HASH`; Git 3 pasará a SHA-256).
KNOWS_OBJECT_FORMAT = git_version() >= (2, 29)
SHA1_OPTION = ["--object-format=sha1"] if KNOWS_OBJECT_FORMAT else []


def _format_option(object_format):
    """La opción de `git init` para `object_format` ("" = el del equipo).
    Con un git que no sabe de formatos, SHA-1 es lo único que hay y SHA-256
    no se puede: esa prueba se salta."""
    if not object_format:
        return []
    if KNOWS_OBJECT_FORMAT:
        return [f"--object-format={object_format}"]
    if object_format == "sha1":
        return []
    import unittest
    raise unittest.SkipTest("este git no sabe crear repositorios SHA-256")


@functools.lru_cache(maxsize=None)
def converts_line_endings():
    """¿Convierte git los finales de línea al sacar los archivos en una
    copia nueva? Es lo que hace `core.autocrlf=true`, lo normal en
    Windows (y lo que se imita con `GITPUSH_PRUEBAS_GIT=windows`)."""
    if not HAVE_GIT:
        return False
    # Fuera de cualquier repositorio: solo cuenta la configuración con la
    # que la aplicación crea los suyos.
    valor = subprocess.run(["git", "config", "--get", "core.autocrlf"],
                           cwd=tempfile.gettempdir(), capture_output=True,
                           text=True, encoding="utf-8").stdout
    return valor.strip().lower() == "true"


def as_git_writes(texto):
    """Los bytes de `texto` (escrito con «\\n») tal como los deja git al
    sacarlo en una copia que ha hecho la APLICACIÓN (clonando, o creando
    ella el repositorio): con la configuración de Git para Windows, cada
    final de línea sale como «\\r\\n».

    Las copias que preparan las pruebas con `init_repo` y `clone` no lo
    necesitan: ahí esa conversión se desactiva.
    """
    if converts_line_endings():
        texto = texto.replace("\r\n", "\n").replace("\n", "\r\n")
    return texto.encode("utf-8")


@contextlib.contextmanager
def failing_git(fragment, code=1, stdout="", stderr="", seen=None):
    """Mientras dura, las órdenes de git que EMPIEZAN por `fragment` fallan
    como falla git de verdad: devuelven ese código y, si quien llama pidió
    `check` (lo normal), lanzan StepError. Las demás son git de verdad.

    `fragment` también puede ser una función `(argumentos, opciones) ->
    bool` para elegir órdenes que no se distinguen por cómo empiezan (la
    que lleva una carpeta temporal delante, la que usa otro índice).

    Sirve para lo que más cuesta provocar: que git falle justo en un paso.
    Y distingue lo que una prueba con «siempre lanza» no puede: si el
    código comprueba el resultado o sigue adelante como si nada.
    `seen`, si se pasa, recibe los argumentos de cada orden interceptada.
    """
    from unittest import mock

    from gitpush_studio.core.errors import StepError
    from gitpush_studio.core.git import Git
    real = Git.run
    if callable(fragment):
        elegida = fragment
    else:
        principio = list(fragment)

        def elegida(args, opciones):
            return list(args[:len(principio)]) == principio

    def run(gself, args, *a, **kw):
        if not elegida(list(args), kw):
            return real(gself, args, *a, **kw)
        if seen is not None:
            seen.append(list(args))
        if kw.get("check", True):
            raise StepError("Falló: git " + " ".join(args))
        if kw.get("binary"):
            return subprocess.CompletedProcess(
                args, code, stdout.encode("utf-8"), stderr.encode("utf-8"))
        return subprocess.CompletedProcess(args, code, stdout, stderr)
    with mock.patch.object(Git, "run", run):
        yield


# El código con el que git sale cuando algo va mal de verdad («fatal:»).
# No es el 1: ese lo usan varias órdenes para contestar «no» a una
# pregunta (`rev-parse --verify -q`, `merge-base --is-ancestor`).
GIT_FATAL = 128


@contextlib.contextmanager
def git_failing_at(number, steps=None):
    """Mientras dura, la orden de git número `number` (la primera es la 0)
    falla como falla git de verdad: código 128 y sin salida; si quien la
    lanzó pidió `check` (lo normal), StepError. Las demás son git de
    verdad. Con -1 no falla ninguna: solo se apuntan.

    `steps`, si se pasa, recibe (argumentos, check) de cada orden, en el
    orden en que se lanzan.

    Sirve para recorrer una operación entera haciendo fallar un paso
    cada vez, sin tener que saber de antemano cuáles son.
    """
    from unittest import mock

    from gitpush_studio.core.errors import StepError
    from gitpush_studio.core.git import Git
    real = Git.run
    lanzadas = [0]

    def run(gself, args, *a, **kw):
        indice = lanzadas[0]
        lanzadas[0] += 1
        con_check = kw.get("check", True)
        if steps is not None:
            steps.append((list(args), con_check))
        if indice != number:
            return real(gself, args, *a, **kw)
        if con_check:
            raise StepError("Falló: git " + " ".join(args))
        vacio = b"" if kw.get("binary") else ""
        return subprocess.CompletedProcess(args, GIT_FATAL, vacio, vacio)
    with mock.patch.object(Git, "run", run):
        yield


def links_in_git():
    """¿Saca git los enlaces simbólicos como enlaces? Con
    `core.symlinks=false` (lo normal en Windows) los saca como archivos de
    texto con el destino dentro, y las pruebas de enlaces no aplican."""
    if os.name != "posix" or not hasattr(os, "symlink"):
        return False
    valor = subprocess.run(["git", "config", "--get", "core.symlinks"],
                           capture_output=True, text=True, encoding="utf-8").stdout.strip()
    return valor.lower() not in ("false", "no", "off", "0")


def git(cwd, *args, check=True):
    """Ejecuta git en `cwd` y devuelve su salida estándar."""
    return subprocess.run(["git", *IDENT, *args], cwd=str(cwd), check=check,
                          capture_output=True, text=True,
                          encoding="utf-8").stdout


def _configure(path):
    git(path, "config", "user.name", "test")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "core.autocrlf", "false")


def init_repo(folder, branch=BRANCH, object_format=""):
    """Repositorio de trabajo con la rama y la identidad fijadas.
    `object_format`: "sha256" para uno de los nuevos (por defecto, el de
    git: SHA-1)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", *_format_option(object_format))
    git(folder, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    _configure(folder)
    return str(folder)


def init_bare(where, name="remote", branch=BRANCH, object_format=""):
    """Repositorio «bare» que hace de GitHub.

    GitHub apunta su HEAD a la rama por defecto en cuanto recibe el
    primer push; aquí se hace explícito para que clonarlo saque los
    archivos en cualquier equipo. `object_format`: "sha256" para imitar
    un repositorio de GitHub creado con SHA-256.
    """
    path = Path(where) / f"{name}.git"
    git(Path(where), "init", "--bare", "-q", *_format_option(object_format),
        str(path))
    git(path, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    return str(path)


def clone(source, dest, configure=True):
    """Clona sin que la configuración del equipo altere el contenido."""
    dest = Path(dest)
    subprocess.run(["git", *IDENT, "clone", "-q", str(source), str(dest)],
                   check=True, capture_output=True, text=True, encoding="utf-8")
    if configure:
        _configure(dest)
    return str(dest)


def commit_all(folder, message="commit"):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", message)
