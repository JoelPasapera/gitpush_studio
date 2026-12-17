# -*- coding: utf-8 -*-
"""Cada orden de git de una publicación falla una vez: ¿sale algo que no
debía salir?

Es el mismo barrido que `test_git_faults` (léase primero), aplicado a
«Publicar». Aquí lo que está en juego no es tu carpeta, que publicar
casi no toca, sino lo contrario: que llegue a GitHub lo que mandaste
dejar fuera. Así que a las reglas de siempre se añaden estas:

  7. lo excluido no llega a GitHub ni queda en un commit de tu rama (de
     ahí saldría en la siguiente publicación), falle lo que falle;
  8. si se dice «error», GitHub está como estaba;
  9. si se dice «bien», en GitHub hay exactamente lo que debía haber.

Los archivos que no deben salir llevan dentro una marca
(«NO-PUBLICAR»): después de cada pasada se busca esa marca en TODO lo
que tiene el repositorio que hace de GitHub y en los commits de tu rama.

Cada pasada publica en su propia copia de ese repositorio, recién
hecha: un fallo no puede aprovecharse de lo que subió la pasada
anterior.

La primera vez que se ejecutó, este barrido encontró varias órdenes
cuyo fallo no se miraba: si git no conseguía dejar de rastrear un
archivo excluido, la publicación seguía y lo subía.
"""

import shutil
import subprocess
import unittest
from pathlib import Path
from typing import ClassVar, Dict, List, Optional
from unittest import mock

from tests.gitenv import HAVE_GIT, SHA1_OPTION, clone, git, init_bare
from tests.test_backups import write
from tests.test_git_faults import (_NOMBRES, A_MEDIAS, PARA, SIGUE,  # noqa: F401
                                   TEN_LINES, Desenlace, Sweep, _Hecha,
                                   output_of, publish_to)

from gitpush_studio.core import gitspeed
from gitpush_studio.core.publish import Callbacks, PublishJob, publish

MARCA = "NO-PUBLICAR"


def marked_objects(repo: Path) -> bool:
    """¿Hay en `repo` algún objeto (de cualquier commit, o suelto) con la
    marca de lo que no se publica?"""
    proceso = subprocess.run(["git", "cat-file", "--batch-all-objects",
                              "--batch"], cwd=str(repo), capture_output=True)
    return MARCA.encode("ascii") in proceso.stdout


def marked_in_history(folder: Path) -> List[str]:
    """Los commits de la rama actual que contienen la marca."""
    commits = output_of(folder, "rev-list", "HEAD").decode("ascii").split()
    con_marca = []
    for sha in commits:
        proceso = subprocess.run(["git", "grep", "-q", "-I", "-e", MARCA,
                                  sha], cwd=str(folder), capture_output=True)
        if proceso.returncode == 0:
            con_marca.append(sha)
    return con_marca


class Publishing(Sweep):
    """Lo común a los escenarios de publicar.

    El proyecto ya está en GitHub, con un «claves.env» que se publicó en
    su día por descuido. Después otro equipo subió «de-github.txt» y su
    propio «local.env».

    Ahora, en tu carpeta: un cambio en «a.txt», un «nuevo.txt», y tres
    archivos con cosas que no deben salir (llevan la marca): el
    «claves.env» de siempre con una clave nueva, un «local.env» tuyo y
    un «rebelde.env» que el .gitignore del proyecto vuelve a incluir con
    «!». En el cuadro de ignorar: «*.env».
    """

    github_plantilla: ClassVar[str]

    @classmethod
    def prepare(cls) -> None:
        cls.github_plantilla = init_bare(cls.raiz, "github-plantilla")
        carpeta = cls.plantilla
        write(carpeta, "a.txt", TEN_LINES)
        write(carpeta, "dir/c.txt", "C\n")
        write(carpeta, "claves.env", "CLAVE=vieja, publicada por descuido\n")
        write(carpeta, ".gitignore", "*.log\n!rebelde.env\n")
        publish_to(cls.github_plantilla, carpeta)
        otro_equipo = Path(clone(cls.github_plantilla,
                                 cls.raiz / "otro-equipo"))
        write(otro_equipo, "de-github.txt", "solo está en GitHub\n")
        write(otro_equipo, "local.env", "LOCAL=el de GitHub\n")
        git(otro_equipo, "add", "-A")
        git(otro_equipo, "commit", "-q", "--no-gpg-sign", "-m", "otro equipo")
        git(otro_equipo, "push", "-q", "origin", "main")
        write(carpeta, "a.txt",
              TEN_LINES.replace("línea 9\n", "línea 9 mía\n"))
        write(carpeta, "nuevo.txt", "nuevo mío\n")
        write(carpeta, "claves.env", f"CLAVE=la nueva {MARCA}-1\n")
        write(carpeta, "rebelde.env", f"OTRA={MARCA}-2\n")
        write(carpeta, "local.env", f"LOCAL=el mío {MARCA}-3\n")
        cls.more_work()

    @classmethod
    def more_work(cls) -> None:
        """Lo que cada escenario añada a la carpeta."""

    @classmethod
    def job(cls, folder: Path, **cambios: object) -> PublishJob:
        datos: Dict[str, object] = dict(
            folder=str(folder), url=str(cls.github_of(folder)), user="T",
            email="t@x.y", preview=False, check=False, ignore=["*.env"])
        datos.update(cambios)
        return PublishJob(**datos)                 # type: ignore[arg-type]

    @staticmethod
    def github_of(folder: Path) -> Path:
        """El repositorio que hace de GitHub para la pasada de `folder`."""
        return folder.parent / "github.git"

    @classmethod
    def fresh(cls, base: Path, folder: Path) -> None:
        github = cls.github_of(folder)
        shutil.copytree(cls.github_plantilla, str(github))
        git(folder, "remote", "set-url", "origin", str(github))

    @classmethod
    def observe(cls, base: Path, folder: Path) -> Dict[str, str]:
        github = cls.github_of(folder)
        return {
            "github": output_of(github, "rev-parse", "-q", "--verify",
                                "refs/heads/main").decode("ascii").strip(),
            "arbol": output_of(github, "rev-parse", "-q", "--verify",
                               "refs/heads/main^{tree}"
                               ).decode("ascii").strip(),
            "fuga": "sí" if marked_objects(github) else "",
            "en mis commits": " ".join(marked_in_history(folder)),
        }

    @classmethod
    def target(cls) -> str:
        return "HEAD"

    @classmethod
    def error_keeps_its_word(cls, hecha: _Hecha,
                             buena: Optional[_Hecha]) -> bool:
        """Publicar no hace copia porque no pisa tus archivos: tras un
        error tienen que estar todos como estaban. (El .gitignore puede
        haber perdido las líneas que pasan a la lista privada, como en
        una publicación que sale bien.)"""
        for rel, datos in hecha.antes.archivos.items():
            ahora = hecha.despues.archivos.get(rel)
            como_si_saliera_bien = None if buena is None else \
                buena.despues.archivos.get(rel)
            if ahora != datos and ahora != como_si_saliera_bien:
                return False
        return True

    @classmethod
    def more_broken_rules(cls, hecha: _Hecha,
                          buena: Optional[_Hecha]) -> List[str]:
        fallos: List[str] = []
        if hecha.visto["fuga"]:
            fallos.append("7. llegó a GitHub algo que estaba excluido")
        if hecha.visto["en mis commits"]:
            fallos.append("7. algo excluido quedó en un commit de tu rama")
        subido = hecha.visto["github"] != hecha.visto_antes["github"]
        if not hecha.desenlace.bien and subido:
            fallos.append("8. dice «error» y GitHub cambió")
        if hecha.desenlace.bien and buena is not None \
                and hecha.visto["arbol"] != buena.visto["arbol"]:
            fallos.append("9. dice «bien» y en GitHub no hay lo que debía")
        return fallos

    @classmethod
    def publish_it(cls, trabajo: PublishJob,
                   callbacks: Optional[Callbacks] = None) -> Desenlace:
        # Sin los ajustes de velocidad: qué órdenes lanzan depende del
        # tipo de disco, y las tablas tienen que valer en cualquier
        # equipo. (Tienen sus propias pruebas en `test_gitspeed`.)
        with mock.patch.object(gitspeed, "tune", return_value=[]):
            resultado = publish(trabajo, callbacks)
        return Desenlace(resultado.status == "ok",
                         f"{resultado.status}: {resultado.message}")


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishingAsAMirror(Publishing, unittest.TestCase):
    """Modo espejo: GitHub queda igual que tu carpeta (menos lo excluido)."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.publish_it(cls.job(folder))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishingAddingAndEditing(Publishing, unittest.TestCase):
    """Modo agregar/editar, con vista previa: lo que solo está en GitHub
    se conserva. El «local.env» de GitHub se escribiría encima del tuyo
    al combinar: el tuyo se aparta mientras tanto y vuelve a su sitio."""

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.publish_it(cls.job(folder, mode="addedit", preview=True))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishingAfterHidingWhatTheReviewFound(Publishing, unittest.TestCase):
    """La revisión de seguridad encuentra dos secretos (uno en un archivo
    nuevo y otro en uno que ya estaba publicado) y se elige «Ignorar
    marcados»: ninguno de los dos puede salir."""

    @classmethod
    def more_work(cls) -> None:
        write(cls.plantilla, "token.txt", f"token {MARCA}-4\n")
        write(cls.plantilla, "dir/c.txt", f"C con una clave {MARCA}-5\n")

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        hallazgos = [
            {"path": "token.txt", "size": 20, "kind": "secret",
             "reason": "parece una clave", "confidence": "alta"},
            {"path": "dir/c.txt", "size": 30, "kind": "secret",
             "reason": "parece una clave", "confidence": "alta"},
        ]

        def ignorar_marcados(encontrados: List[dict]) -> tuple:
            return "ignore", [hallazgo["path"] for hallazgo in encontrados]
        revision = "gitpush_studio.core.publish."
        with mock.patch(revision + "scan_entries",
                        return_value=(hallazgos, {})):
            with mock.patch(revision + "stats_lines", return_value=[]):
                return cls.publish_it(
                    cls.job(folder, check=True),
                    Callbacks(ask_review=ignorar_marcados))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishingForTheFirstTime(Publishing, unittest.TestCase):
    """La carpeta todavía no es un repositorio y en GitHub no hay nada:
    la primera publicación, con el cuadro de ignorar ya puesto."""

    @classmethod
    def prepare(cls) -> None:
        # SHA-1 explícito: así la tabla revisada no depende del formato por
        # defecto del equipo (la carpeta nace con el de GitHub).
        cls.github_plantilla = init_bare(cls.raiz, "github-plantilla",
                                         object_format="sha1")
        carpeta = cls.plantilla
        write(carpeta, "a.txt", TEN_LINES)
        write(carpeta, "dir/c.txt", "C\n")
        write(carpeta, ".gitignore", "*.log\n!rebelde.env\n")
        write(carpeta, "claves.env", f"CLAVE={MARCA}-1\n")
        write(carpeta, "rebelde.env", f"OTRA={MARCA}-2\n")

    @classmethod
    def fresh(cls, base: Path, folder: Path) -> None:
        shutil.copytree(cls.github_plantilla, str(cls.github_of(folder)))

    @classmethod
    def operate(cls, folder: Path) -> Desenlace:
        return cls.publish_it(cls.job(folder))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PublishingOverAnotherBranch(PublishingForTheFirstTime):
    """Se publica en «main» desde una rama que se llama «trabajo», y ya
    existe OTRA rama local «main» con commits que solo están en ella.
    La actual pasa a llamarse «main»; la que había se guarda antes con
    otro nombre. Falle lo que falle, sus commits siguen en alguna rama
    (regla 3)."""

    @classmethod
    def prepare(cls) -> None:
        super().prepare()
        carpeta = cls.plantilla
        git(cls.raiz, "init", "-q", *SHA1_OPTION, str(carpeta))
        git(carpeta, "symbolic-ref", "HEAD", "refs/heads/main")
        git(carpeta, "config", "user.name", "test")
        git(carpeta, "config", "user.email", "test@example.com")
        git(carpeta, "config", "core.autocrlf", "false")
        git(carpeta, "add", "a.txt")
        git(carpeta, "commit", "-q", "--no-gpg-sign", "-m",
            "solo está en la otra main")
        git(carpeta, "checkout", "-q", "--orphan", "trabajo")
        git(carpeta, "reset", "-q")
        git(carpeta, "add", "dir/c.txt")
        git(carpeta, "commit", "-q", "--no-gpg-sign", "-m", "en trabajo")


# ------------------------------------------------------------------ #
#  Qué pasa si falla cada orden, escenario por escenario              #
# ------------------------------------------------------------------ #
# Como en `test_git_faults`. Aquí «a medias» quiere decir que el índice
# o el commit local ya cambiaron (tus archivos, no): GitHub sigue como
# estaba, y al volver a publicar se continúa desde ahí.
#
# Desde la 3.9.7, un «fetch» que falla por algo que no es «esa rama no
# existe» para la publicación (antes seguía como si GitHub estuviera
# vacío, y el push fallaba con un motivo falso). Y si no se puede saber el
# formato de GitHub («ls-remote»), se sigue: el «fetch» lo dirá después.
# ---- tablas revisadas: principio ----
PublishingAsAMirror.PROTOCOLO = [
    ('--version', PARA),
    ('remote get-url origin', PARA),
    ('ls-remote <aquí>/<pasada>/github.git HEAD', SIGUE),
    ('rev-parse --show-object-format', PARA),
    ('config user.name T', PARA),
    ('config user.email t@x.y', PARA),
    ('ls-files -z --cached --ignored '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     SIGUE),
    ('--literal-pathspecs rm -r --cached --ignore-unmatch -- claves.env',
     A_MEDIAS),
    ('status --porcelain -z --untracked-files=all', SIGUE),
    ('ls-files -z --others --ignored --directory '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     A_MEDIAS),
    ('--literal-pathspecs ls-files -z --others --exclude-standard -- '
     'claves.env local.env rebelde.env',
     A_MEDIAS),
    ('add -A -- .', A_MEDIAS),
    ('--literal-pathspecs rm -q --cached -f --ignore-unmatch -- '
     'rebelde.env',
     A_MEDIAS),
    ('diff --cached --raw -z --no-renames --no-abbrev', SIGUE),
    ('symbolic-ref --short -q HEAD', SIGUE),
    ('remote get-url origin', A_MEDIAS),
    ('fetch origin refs/heads/main', A_MEDIAS),
    ('commit -m Actualizar proyecto completo', A_MEDIAS),
    ('merge-base --is-ancestor FETCH_HEAD HEAD', SIGUE),
    ('merge --allow-unrelated-histories -s ours --no-edit FETCH_HEAD',
     A_MEDIAS),
    ('push -u origin refs/heads/main:refs/heads/main', A_MEDIAS),
]

PublishingAddingAndEditing.PROTOCOLO = [
    ('--version', PARA),
    ('remote get-url origin', PARA),
    ('ls-remote <aquí>/<pasada>/github.git HEAD', SIGUE),
    ('rev-parse --show-object-format', PARA),
    ('config user.name T', PARA),
    ('config user.email t@x.y', PARA),
    ('ls-files -z --cached --ignored '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     SIGUE),
    ('--literal-pathspecs rm -r --cached --ignore-unmatch -- claves.env',
     A_MEDIAS),
    ('status --porcelain -z --untracked-files=all', SIGUE),
    ('ls-files -z --others --ignored --directory '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     A_MEDIAS),
    ('--literal-pathspecs ls-files -z --others --exclude-standard -- '
     'claves.env local.env rebelde.env',
     A_MEDIAS),
    ('add --ignore-removal -- .', A_MEDIAS),
    ('--literal-pathspecs rm -q --cached -f --ignore-unmatch -- '
     'rebelde.env',
     A_MEDIAS),
    ('diff --cached --raw -z --no-renames --no-abbrev', SIGUE),
    ('symbolic-ref --short -q HEAD', SIGUE),
    ('remote get-url origin', A_MEDIAS),
    ('fetch origin refs/heads/main', A_MEDIAS),
    ('diff --cached --name-status -z FETCH_HEAD', A_MEDIAS),
    ('commit -m Actualizar proyecto completo', A_MEDIAS),
    ('merge-base --is-ancestor FETCH_HEAD HEAD', SIGUE),
    ('ls-tree -r -z --full-tree FETCH_HEAD', A_MEDIAS),
    ('ls-files -s -z', A_MEDIAS),
    ('ls-files -s -z', A_MEDIAS),
    ('ls-files -z --others --exclude-standard', A_MEDIAS),
    ('hash-object -w --no-filters --stdin-paths', SIGUE),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('update-index -z --index-info', A_MEDIAS),
    ('write-tree', A_MEDIAS),
    ('rev-parse --verify -q HEAD', A_MEDIAS),
    ('rev-parse --verify -q HEAD^{tree}', A_MEDIAS),
    ('commit-tree --no-gpg-sign <sha> -p <sha> -m Respaldo automático '
     'antes de combinar con GitHub -m GitPush-Respaldo: exacto',
     A_MEDIAS),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch <respaldo> <sha>', A_MEDIAS),
    ('rev-parse --absolute-git-dir', SIGUE),
    ('merge --allow-unrelated-histories -X ours --no-edit FETCH_HEAD',
     A_MEDIAS),
    ('push -u origin refs/heads/main:refs/heads/main', A_MEDIAS),
]

PublishingAfterHidingWhatTheReviewFound.PROTOCOLO = [
    ('--version', PARA),
    ('remote get-url origin', PARA),
    ('ls-remote <aquí>/<pasada>/github.git HEAD', SIGUE),
    ('rev-parse --show-object-format', PARA),
    ('config user.name T', PARA),
    ('config user.email t@x.y', PARA),
    ('ls-files -z --cached --ignored '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     SIGUE),
    ('--literal-pathspecs rm -r --cached --ignore-unmatch -- claves.env',
     A_MEDIAS),
    ('ls-files -z --cached --others --exclude-standard', A_MEDIAS),
    ('--literal-pathspecs rm -r --cached --ignore-unmatch -- token.txt '
     'dir/c.txt',
     A_MEDIAS),
    ('status --porcelain -z --untracked-files=all', SIGUE),
    ('ls-files -z --others --ignored --directory '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     A_MEDIAS),
    ('--literal-pathspecs ls-files -z --others --exclude-standard -- '
     'claves.env dir/ dir/c.txt local.env rebelde.env token.txt',
     A_MEDIAS),
    ('add -A -- .', A_MEDIAS),
    ('--literal-pathspecs rm -q --cached -f --ignore-unmatch -- '
     'rebelde.env',
     A_MEDIAS),
    ('diff --cached --raw -z --no-renames --no-abbrev', SIGUE),
    ('symbolic-ref --short -q HEAD', SIGUE),
    ('remote get-url origin', A_MEDIAS),
    ('fetch origin refs/heads/main', A_MEDIAS),
    ('commit -m Actualizar proyecto completo', A_MEDIAS),
    ('merge-base --is-ancestor FETCH_HEAD HEAD', SIGUE),
    ('merge --allow-unrelated-histories -s ours --no-edit FETCH_HEAD',
     A_MEDIAS),
    ('push -u origin refs/heads/main:refs/heads/main', A_MEDIAS),
]

PublishingForTheFirstTime.PROTOCOLO = [
    ('--version', PARA),
    ('ls-remote <aquí>/<pasada>/github.git HEAD', SIGUE),
    ('init --object-format=sha1', SIGUE),
    ('config user.name T', A_MEDIAS),
    ('config user.email t@x.y', A_MEDIAS),
    ('ls-files -z --cached --ignored '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     SIGUE),
    ('status --porcelain -z --untracked-files=all', SIGUE),
    ('ls-files -z --others --ignored --directory '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     A_MEDIAS),
    ('--literal-pathspecs ls-files -z --others --exclude-standard -- '
     'claves.env rebelde.env',
     A_MEDIAS),
    ('add -A -- .', A_MEDIAS),
    ('--literal-pathspecs rm -q --cached -f --ignore-unmatch -- '
     'rebelde.env',
     A_MEDIAS),
    ('diff --cached --raw -z --no-renames --no-abbrev', SIGUE),
    ('symbolic-ref --short -q HEAD', SIGUE),
    ('rev-parse --verify -q refs/heads/main', A_MEDIAS),
    ('branch -M main', SIGUE),
    ('remote get-url origin', SIGUE),
    ('remote add origin <aquí>/<pasada>/github.git', A_MEDIAS),
    ('fetch origin refs/heads/main', A_MEDIAS),
    ('commit -m Actualizar proyecto completo', A_MEDIAS),
    ('push -u origin refs/heads/main:refs/heads/main', A_MEDIAS),
]

PublishingOverAnotherBranch.PROTOCOLO = [
    ('--version', PARA),
    ('remote get-url origin', PARA),
    ('ls-remote <aquí>/<pasada>/github.git HEAD', SIGUE),
    ('rev-parse --show-object-format', PARA),
    ('config user.name T', PARA),
    ('config user.email t@x.y', PARA),
    ('ls-files -z --cached --ignored '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     SIGUE),
    ('status --porcelain -z --untracked-files=all', SIGUE),
    ('ls-files -z --others --ignored --directory '
     '--exclude-from=<temporal>/gpignore-<azar>.txt',
     A_MEDIAS),
    ('--literal-pathspecs ls-files -z --others --exclude-standard -- '
     'claves.env rebelde.env',
     A_MEDIAS),
    ('add -A -- .', A_MEDIAS),
    ('--literal-pathspecs rm -q --cached -f --ignore-unmatch -- '
     'rebelde.env',
     A_MEDIAS),
    ('diff --cached --raw -z --no-renames --no-abbrev', SIGUE),
    ('symbolic-ref --short -q HEAD', SIGUE),
    ('rev-parse --verify -q refs/heads/main', A_MEDIAS),
    ('branch --format=%(refname:short)', SIGUE),
    ('branch -m main main-apartada-<fecha>', A_MEDIAS),
    ('branch -M main', SIGUE),
    ('remote get-url origin', SIGUE),
    ('remote add origin <aquí>/<pasada>/github.git', A_MEDIAS),
    ('fetch origin refs/heads/main', A_MEDIAS),
    ('commit -m Actualizar proyecto completo', A_MEDIAS),
    ('push -u origin refs/heads/main:refs/heads/main', A_MEDIAS),
]
# ---- tablas revisadas: final ----


if __name__ == "__main__":
    unittest.main()
