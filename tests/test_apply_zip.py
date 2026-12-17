# -*- coding: utf-8 -*-
"""Aplicar un zip como nueva versión: lo que NUNCA puede pasar.

Trabajas con información sensible, así que aquí se defiende sobre todo
lo que no debe ocurrir: borrar algo que no marcaste, tocar lo que
ignoras (tu .env, tus datos), escribir fuera de la carpeta o a través de
un enlace, pisar un archivo sin una copia exacta previa, escribir si
algo cambió entre revisar y aplicar, dejar la carpeta a medias por un zip
dañado o borrar después de un fallo. Casi todas las pruebas comparan la
huella de TODO lo que hay en la carpeta temporal (proyecto, vecinos,
zips y copias) antes y después.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence
from unittest import mock

from tests.gitenv import (HAVE_GIT, commit_all, failing_git, git,
                          git_failing_at, init_repo)
from tests.test_apply_txt import fingerprint
from tests.test_zipsource import Item, build_zip, corrupt_stored_byte, item

from gitpush_studio.core import apply_zip as az
from gitpush_studio.core.apply_zip import (NEVER_PUBLISHED, STATUS_CHANGED,
                                           STATUS_IGNORED, STATUS_MISSING,
                                           STATUS_NEW, STATUS_REJECTED,
                                           STATUS_SAME, UNPUBLISHED, ZipPlan,
                                           ZipResult, apply_zip, describe,
                                           diff_lines, eol_twins, plan_zip)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.fs import fmt_size
from gitpush_studio.core.zipsource import (ZipEntry, ZipListing, ZipReader,
                                           read_listing, zip_signature)

PUEDE_ENLAZAR = hasattr(os, "symlink") and os.name == "posix"


class ZipApplyCase(unittest.TestCase):
    """Una carpeta temporal con el proyecto «app» (un repositorio, salvo
    que GIT sea False), un archivo vecino fuera de él y una carpeta para
    los zips. Nada de lo que se haga puede tocar lo que no es «app»."""

    GIT = True

    def setUp(self) -> None:
        if self.GIT and not HAVE_GIT:
            self.skipTest("git no disponible")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = self.tmp / "app"
        self.project.mkdir()
        if self.GIT:
            init_repo(self.project)
        self.backups = self.tmp / "respaldos"
        self.neighbour = self.tmp / "vecino.txt"
        self.neighbour.write_bytes(b"no me toques\n")
        self.zips = self.tmp / "zips"
        self.zips.mkdir()

    # ---- utilidades ------------------------------------------------
    def put(self, rel: str, data: bytes) -> Path:
        path = self.project.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def read(self, rel: str) -> bytes:
        return self.project.joinpath(*rel.split("/")).read_bytes()

    def exists(self, rel: str) -> bool:
        return os.path.lexists(str(self.project.joinpath(*rel.split("/"))))

    def commit(self) -> None:
        commit_all(self.project, "versión anterior")

    def zip_of(self, files: Dict[str, bytes], name: str = "app_2.0.zip",
               top: str = "app", extra: Sequence[Item] = ()) -> Path:
        items = [item(f"{top}/{rel}" if top else rel, data)
                 for rel, data in files.items()]
        return build_zip(self.zips / name, items + list(extra))

    def plan(self, zip_path: Path, extra: Sequence[str] = ()) -> ZipPlan:
        return plan_zip(str(zip_path), str(self.project), extra)

    def apply(self, plan: ZipPlan, selected: Optional[Iterable[str]] = None,
              delete: Iterable[str] = ()) -> ZipResult:
        elegidos = plan.default_selection() if selected is None \
            else list(selected)
        return apply_zip(plan, elegidos, delete, backup_root=self.backups)

    def statuses(self, plan: ZipPlan) -> Dict[str, str]:
        return {change.path: change.status for change in plan.changes}

    def photo(self, with_git: bool = False,
              with_backups: bool = True) -> Dict[str, str]:
        """Huella de todo lo que hay en la carpeta temporal. Sin «.git»
        salvo que se pida (las copias de seguridad escriben ahí)."""
        out: Dict[str, str] = {}
        for rel, huella in fingerprint(self.tmp).items():
            if not with_git and (rel == "app/.git"
                                 or rel.startswith("app/.git/")):
                continue
            if not with_backups and rel.startswith("respaldos"):
                continue
            out[rel] = huella
        return out

    def changed_between(self, before: Dict[str, str],
                        after: Dict[str, str]) -> List[str]:
        claves = set(before) | set(after)
        return sorted(k for k in claves if before.get(k) != after.get(k))

    def blob(self, ref: str, rel: str) -> bytes:
        return subprocess.run(["git", "show", f"{ref}:{rel}"],
                              cwd=str(self.project), capture_output=True,
                              check=True).stdout

    def branches(self) -> List[str]:
        salida = git(self.project, "branch", "--format=%(refname:short)")
        return sorted(salida.split())


# ------------------------------------------------------------------ #
#  Lo que dice la revisión                                            #
# ------------------------------------------------------------------ #
class WhatTheReviewSays(ZipApplyCase):

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("src/main.py", b"print('uno')\n")
        self.put("src/viejo.py", b"x = 1\n")
        self.put("igual.txt", b"igual\n")
        self.put(".gitignore", b".env\nbuild/\n")
        self.commit()
        self.put(".env", b"CLAVE=secreta\n")

    def test_each_file_gets_what_it_deserves(self):
        zip_path = self.zip_of(
            {"README.md": b"# App 2.0\n", "src/main.py": b"print('uno')\n",
             "src/nuevo.py": b"y = 2\n", "igual.txt": b"igual\n",
             ".gitignore": b".env\nbuild/\n", ".env": b"CLAVE=del zip\n"},
            extra=[item("app/../fuera.txt", b"x")])
        plan = self.plan(zip_path)
        self.assertEqual(plan.root, "app")
        self.assertEqual(self.statuses(plan), {
            "README.md": STATUS_CHANGED, "src/main.py": STATUS_SAME,
            "src/nuevo.py": STATUS_NEW, "igual.txt": STATUS_SAME,
            ".gitignore": STATUS_SAME, ".env": STATUS_IGNORED,
            "app/../fuera.txt": STATUS_REJECTED,
            "src/viejo.py": STATUS_MISSING})
        self.assertEqual(sorted(plan.default_selection()),
                         ["README.md", "src/nuevo.py"])
        self.assertFalse(plan.foreign)
        self.assertTrue(plan.is_git)
        self.assertIn("«app»", plan.notes[0])

    def test_line_endings_alone_are_not_a_change(self):
        self.put("win.txt", b"a\r\nb\r\n")
        self.put("unix.txt", b"a\nb\n")
        plan = self.plan(self.zip_of({"win.txt": b"a\nb\n",
                                      "unix.txt": b"a\r\nb\r\n"}))
        self.assertEqual(plan.find("win.txt").status, STATUS_SAME)
        self.assertEqual(plan.find("unix.txt").status, STATUS_SAME)
        self.assertEqual(plan.eol_only, 2)
        self.assertTrue(any("finales de línea" in nota
                            for nota in plan.notes))

    def test_binaries_are_compared_byte_by_byte(self):
        self.put("dibujo.bin", b"\x00\x01\r\n\x02")
        self.put("igual.bin", b"\x00\x09")
        plan = self.plan(self.zip_of({"dibujo.bin": b"\x00\x01\n\x02",
                                      "igual.bin": b"\x00\x09"}))
        self.assertEqual(plan.find("dibujo.bin").status, STATUS_CHANGED)
        self.assertFalse(plan.find("dibujo.bin").text)
        self.assertEqual(plan.find("igual.bin").status, STATUS_SAME)
        self.assertEqual(plan.eol_only, 0)

    def test_twins_only_by_line_endings_need_text_on_both_sides(self):
        texto = b"linea uno\r\nlinea dos\r\n"
        self.assertTrue(eol_twins(texto, texto.replace(b"\r\n", b"\n")))
        self.assertFalse(eol_twins(b"\x00" + texto, b"\x00" + texto.replace(
            b"\r\n", b"\n")))
        utf16 = "uno\r\ndos\r\n".encode("utf-16")
        self.assertFalse(eol_twins(utf16, "uno\ndos\n".encode("utf-16")))
        self.assertFalse(eol_twins(texto, b"otra cosa\n"))

    def test_lines_are_counted_for_text_only(self):
        self.put("dibujo.bin", b"\x00\x01")
        plan = self.plan(self.zip_of({"README.md": b"# App 2.0\nnueva\n",
                                      "src/nuevo.py": b"a\nb\nc\n",
                                      "dibujo.bin": b"\x00\x02",
                                      "logo.png": b"\x89PNG\x00\x00"}))
        readme = plan.find("README.md")
        self.assertTrue(readme.text)
        self.assertEqual((readme.added, readme.removed), (2, 1))
        nuevo = plan.find("src/nuevo.py")
        self.assertEqual((nuevo.added, nuevo.removed, nuevo.text),
                         (3, 0, True))
        self.assertFalse(plan.find("dibujo.bin").text)
        self.assertFalse(plan.find("logo.png").text)
        self.assertIn("(+2 −1)", describe(readme))
        self.assertIn(f"({fmt_size(2)} → {fmt_size(2)})",
                      describe(plan.find("dibujo.bin")))
        self.assertIn(f"({fmt_size(6)})", describe(plan.find("logo.png")))

    def test_what_you_ignore_is_never_created_nor_overwritten(self):
        exclude = self.project / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("privado.txt\n", encoding="utf-8")
        zip_path = self.zip_of({".env": b"CLAVE=del zip\n",
                                "build/app.js": b"compilado",
                                "privado.txt": b"del zip",
                                "notas/n.txt": b"del zip",
                                "ok.txt": b"ok\n"})
        plan = self.plan(zip_path, extra=["notas/"])
        for rel in (".env", "build/app.js", "privado.txt", "notas/n.txt"):
            with self.subTest(rel=rel):
                self.assertEqual(plan.find(rel).status, STATUS_IGNORED)
        self.assertIn("no lo toco", plan.find(".env").reason)
        self.assertIn("no lo creo", plan.find("build/app.js").reason)
        self.assertEqual(plan.find("ok.txt").status, STATUS_NEW)
        antes = self.photo()
        # Aunque se pida escribirlo y borrarlo todo, lo ignorado no se
        # toca (lo que no viene en el zip no se marca: eso sí se borraría).
        todas = [change.path for change in plan.changes]
        ignoradas = [change.path for change in plan.changes
                     if change.status == STATUS_IGNORED]
        result = apply_zip(plan, todas, ignoradas, backup_root=self.backups)
        self.assertEqual(self.changed_between(antes, self.photo()),
                         ["app/ok.txt"])
        self.assertEqual(result.created, ["ok.txt"])
        self.assertEqual(self.read(".env"), b"CLAVE=secreta\n")

    def test_if_git_cannot_say_what_you_ignore_nothing_is_decided(self):
        """«No lo sé» no es «no se ignora»: si git no contesta, un archivo
        nuevo que caería en lo ignorado no puede darse por bueno."""
        zip_path = self.zip_of({"build/app.js": b"compilado"})
        with failing_git(["check-ignore"], code=128):
            with self.assertRaises(StepError) as caught:
                self.plan(zip_path)
        self.assertIn("qué ignoras", str(caught.exception))

    def test_a_listing_that_lies_cannot_write_into_git_or_outside(self):
        """Aunque la lista del zip dijera que una ruta peligrosa vale, se
        vuelve a comprobar antes de decidir: .git (sus ganchos son código
        que git ejecuta) y lo que se sale de la carpeta, nunca."""
        zip_path = build_zip(self.zips / "mentira.zip",
                             [item("a", b"rm -rf /"), item("b", b"pisado"),
                              item("c", b"pisado"), item("d", b"pisado")])
        real = read_listing(str(zip_path))
        rutas = {"a": ".git/hooks/pre-commit", "b": "../vecino.txt",
                 "c": "sub/../../vecino.txt", "d": "/tmp/fuera.txt"}
        mentira = ZipListing(
            source=real.source, signature=zip_signature(str(zip_path)),
            entries=[ZipEntry(name=e.name, path=rutas[e.name], size=e.size,
                              crc=e.crc) for e in real.entries])
        plan = plan_zip(str(zip_path), str(self.project), listing=mentira)
        for ruta in rutas.values():
            with self.subTest(ruta=ruta):
                self.assertEqual(plan.find(ruta).status, STATUS_REJECTED)
        antes = self.photo(with_git=True)
        peligrosas = list(rutas.values())
        apply_zip(plan, peligrosas, peligrosas, backup_root=self.backups)
        self.assertEqual(self.photo(with_git=True), antes)
        self.assertFalse((self.project / ".git" / "hooks" /
                          "pre-commit").exists())

    def test_git_decides_what_is_yours_not_a_walk_of_the_folder(self):
        """Lo que es del proyecto lo dice git: lo apartado en la lista
        privada (.git/info/exclude) no es del proyecto aunque exista, y
        un archivo rastreado sigue siéndolo aunque un patrón lo ignore."""
        exclude = self.project / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("privado.txt\n", encoding="utf-8")
        self.put("privado.txt", b"solo mio\n")
        self.put(".gitignore", b".env\nbuild/\n*.log\n")
        self.put("importante.log", b"rastreado a mano\n")
        git(self.project, "add", "-f", "importante.log", ".gitignore")
        git(self.project, "commit", "-q", "-m", "log a mano")
        con = self.plan(self.zip_of({"privado.txt": b"del zip\n",
                                     "importante.log": b"nuevo\n"}))
        self.assertEqual(con.find("privado.txt").status, STATUS_IGNORED)
        self.assertEqual(con.find("importante.log").status, STATUS_CHANGED)
        sin = self.plan(self.zip_of({"README.md": b"# App 1.0\n"},
                                    name="b.zip"))
        self.assertIsNone(sin.find("privado.txt"))
        self.assertEqual(sin.find("importante.log").status, STATUS_MISSING)

    def test_the_git_given_is_the_one_used(self):
        from gitpush_studio.core.git import Git

        class GitQueApunta(Git):
            def __init__(self) -> None:
                super().__init__()
                self.ordenes: List[str] = []

            def run(self, args, *rest, **kwargs):
                self.ordenes.append(list(args)[0])
                return super().run(args, *rest, **kwargs)
        propio = GitQueApunta()
        plan = plan_zip(str(self.zip_of({"README.md": b"# App 2.0\n"})),
                        str(self.project), git=propio)
        self.assertIn("ls-files", propio.ordenes)
        self.assertIn("status", propio.ordenes)
        propio.ordenes.clear()
        apply_zip(plan, plan.default_selection(), git=propio)
        self.assertIn("write-tree", propio.ordenes)

    def test_if_git_cannot_say_what_is_unpublished_nothing_is_decided(self):
        """Sin saber qué tienes sin publicar no se puede avisar de lo que
        se pisaría: no se sigue."""
        zip_path = self.zip_of({"README.md": b"# App 2.0\n"})
        with failing_git(["status"], code=128):
            with self.assertRaises(StepError):
                self.plan(zip_path)

    def test_entries_the_zip_cannot_justify_are_rejected_in_the_review(self):
        """Un enlace, un archivo repetido o uno a la vez archivo y
        carpeta, aunque su ruta sea buena, salen como rechazados (con su
        motivo) y la revisión sigue con lo demás."""
        zip_path = build_zip(self.zips / "raro.zip", [
            item("app/enlace", b"/etc/passwd", create_system=3,
                 external_attr=(stat.S_IFLNK | 0o777) << 16),
            item("app/doble.txt", b"uno"), item("app/doble.txt", b"dos"),
            item("app/README.md", b"# App 2.0\n")])
        plan = self.plan(zip_path)
        self.assertIn("enlace simbólico", plan.find("enlace").reason)
        self.assertEqual(plan.find("enlace").status, STATUS_REJECTED)
        dobles = [c for c in plan.changes if c.path == "doble.txt"]
        self.assertEqual([c.status for c in dobles], [STATUS_REJECTED] * 2)
        self.assertEqual(plan.find("README.md").status, STATUS_CHANGED)
        antes = self.photo()
        apply_zip(plan, ["enlace", "doble.txt"], backup_root=self.backups)
        self.assertEqual(self.photo(), antes)

    @unittest.skipUnless(PUEDE_ENLAZAR, "sin enlaces simbólicos")
    def test_links_are_never_offered_for_deletion(self):
        os.symlink("igual.txt", str(self.project / "atajo"))
        plan = self.plan(self.zip_of({"README.md": b"# App 1.0\n"}))
        self.assertIsNone(plan.find("atajo"))

    def test_the_review_lists_changes_then_new_then_missing(self):
        plan = self.plan(self.zip_of({"z.txt": b"nuevo\n",
                                      "igual.txt": b"distinto\n",
                                      "a.txt": b"nuevo\n"}))
        orden = [(c.status, c.path) for c in plan.changes]
        self.assertEqual(orden[:3], [(STATUS_CHANGED, "igual.txt"),
                                     (STATUS_NEW, "a.txt"),
                                     (STATUS_NEW, "z.txt")])
        self.assertEqual([estado for estado, _ in orden[3:]],
                         [STATUS_MISSING] * (len(orden) - 3))

    def test_what_matches_the_box_is_not_a_project_file(self):
        """Lo que el cuadro de ignorar deja fuera de GitHub no es del
        proyecto: ni se pisa ni se ofrece para borrar."""
        self.put("datos/clientes.csv", b"nombre,dni\n")
        self.commit()
        plan = self.plan(self.zip_of({"README.md": b"# App 1.0\n",
                                      "datos/clientes.csv": b"pisado\n"}),
                         extra=["datos/"])
        self.assertEqual(plan.find("datos/clientes.csv").status,
                         STATUS_IGNORED)
        sin_caja = self.plan(self.zip_of({"README.md": b"# App 1.0\n"},
                                         name="b.zip"))
        self.assertEqual(sin_caja.find("datos/clientes.csv").status,
                         STATUS_MISSING)
        con_caja = self.plan(self.zip_of({"README.md": b"# App 1.0\n"},
                                         name="c.zip"), extra=["datos/"])
        self.assertIsNone(con_caja.find("datos/clientes.csv"))

    def test_twins_by_case_or_accents_are_never_created(self):
        plan = self.plan(self.zip_of({"readme.md": b"otro",
                                      "SRC/main.py": b"otro"}))
        for rel, existente in (("readme.md", "README.md"),
                               ("SRC/main.py", "src/main.py")):
            with self.subTest(rel=rel):
                change = plan.find(rel)
                self.assertEqual(change.status, STATUS_REJECTED)
                self.assertIn(f"«{existente}»", change.reason)

    def test_accents_written_the_macos_way_are_the_same_file(self):
        self.put("canción.txt", b"la la\n")
        self.commit()
        plan = self.plan(self.zip_of({"canción.txt": b"la la la\n"}))
        change = plan.find("canción.txt")
        self.assertEqual(change.status, STATUS_CHANGED)
        self.apply(plan)
        self.assertEqual(sorted(p.name for p in self.project.glob("canc*")),
                         ["canción.txt"])
        self.assertEqual(self.read("canción.txt"), b"la la la\n")

    @unittest.skipUnless(PUEDE_ENLAZAR, "sin enlaces simbólicos")
    def test_a_link_in_the_way_is_never_followed(self):
        fuera = self.tmp / "fuera"
        fuera.mkdir()
        (fuera / "x.txt").write_bytes(b"de fuera\n")
        os.symlink(str(fuera), str(self.project / "datos"))
        os.symlink(str(self.neighbour), str(self.project / "atajo.txt"))
        plan = self.plan(self.zip_of({"datos/x.txt": b"pisado",
                                      "datos/nuevo.txt": b"nuevo",
                                      "atajo.txt": b"pisado"}))
        for rel in ("datos/x.txt", "datos/nuevo.txt", "atajo.txt"):
            with self.subTest(rel=rel):
                self.assertEqual(plan.find(rel).status, STATUS_REJECTED)
                self.assertIn("enlace", plan.find(rel).reason)
        antes = self.photo()
        rechazadas = [change.path for change in plan.changes
                      if change.status == STATUS_REJECTED]
        apply_zip(plan, rechazadas, rechazadas, backup_root=self.backups)
        self.assertEqual(self.photo(), antes)

    def test_a_folder_and_a_file_never_swap(self):
        self.put("carpeta/x.txt", b"x\n")
        self.put("archivo", b"a\n")
        self.commit()
        plan = self.plan(self.zip_of({"carpeta": b"ahora soy archivo",
                                      "archivo/dentro.txt": b"x"}))
        self.assertIn("carpeta", plan.find("carpeta").reason)
        self.assertEqual(plan.find("carpeta").status, STATUS_REJECTED)
        self.assertEqual(plan.find("archivo/dentro.txt").status,
                         STATUS_REJECTED)
        self.assertIn("no una carpeta",
                      plan.find("archivo/dentro.txt").reason)

    def test_hard_linked_files_are_not_rewritten(self):
        try:
            os.link(str(self.project / "igual.txt"),
                    str(self.tmp / "enlace-duro.txt"))
        except (OSError, NotImplementedError):
            self.skipTest("sin enlaces duros")
        plan = self.plan(self.zip_of({"igual.txt": b"distinto\n"}))
        self.assertEqual(plan.find("igual.txt").status, STATUS_REJECTED)
        self.assertIn("enlaces duros", plan.find("igual.txt").reason)

    def test_unpublished_work_is_pointed_out(self):
        self.put("src/main.py", b"print('mio')\n")
        self.put("src/viejo.py", b"x = 2\n")
        self.put("borrador.txt", b"sin publicar\n")
        plan = self.plan(self.zip_of({"src/main.py": b"print('dos')\n",
                                      "borrador.txt": b"del zip\n",
                                      "README.md": b"# App 2.0\n"}))
        self.assertEqual(plan.find("src/main.py").warnings, [UNPUBLISHED])
        self.assertEqual(plan.find("borrador.txt").warnings,
                         [NEVER_PUBLISHED])
        self.assertEqual(plan.find("src/viejo.py").warnings, [UNPUBLISHED])
        self.assertEqual(plan.find("README.md").warnings, [])
        self.assertEqual(plan.find("igual.txt").warnings, [])

    def test_only_what_changes_or_goes_gets_a_warning(self):
        self.put("nota.txt", b"igual que en el zip\n")      # sin publicar
        plan = self.plan(self.zip_of({"nota.txt": b"igual que en el zip\n",
                                      "README.md": b"# App 1.0\n"}))
        self.assertEqual(plan.find("nota.txt").status, STATUS_SAME)
        self.assertEqual(plan.find("nota.txt").warnings, [])

    def test_the_lines_of_a_change_can_be_seen(self):
        self.put("dibujo.bin", b"\x00\x01\x02")
        plan = self.plan(self.zip_of({"README.md": b"# App 2.0\n",
                                      "src/nuevo.py": b"y = 2\n",
                                      "igual.txt": b"igual\n",
                                      "dibujo.bin": b"\x00\x09",
                                      "bin.dat": b"\x00\x01"}))
        self.assertEqual(diff_lines(plan, plan.find("README.md")),
                         (["# App 1.0"], ["# App 2.0"], ""))
        self.assertEqual(diff_lines(plan, plan.find("src/nuevo.py")),
                         ([], ["y = 2"], ""))
        nada = ([], [], "No hay nada que comparar.")
        self.assertEqual(diff_lines(plan, plan.find("igual.txt")), nada)
        self.assertEqual(diff_lines(plan, plan.find("src/viejo.py")), nada)
        self.assertEqual(diff_lines(plan, plan.find("bin.dat"))[2],
                         f"Archivo binario: no existía → {fmt_size(2)}. No "
                         "se puede comparar línea a línea.")
        self.assertEqual(diff_lines(plan, plan.find("dibujo.bin"))[2],
                         f"Archivo binario: {fmt_size(3)} → {fmt_size(2)}. "
                         "No se puede comparar línea a línea.")

    def test_a_big_side_is_not_shown(self):
        self.put("README.md", b"# App 1.0 con mucho texto\n")
        plan = self.plan(self.zip_of({"README.md": b"# 2.0\n"}))
        with mock.patch.object(az, "MAX_DIFF_BYTES", 10):
            nota = diff_lines(plan, plan.find("README.md"))[2]
        self.assertEqual(nota, f"Es demasiado grande para compararlo aquí "
                               f"({fmt_size(26)} → {fmt_size(6)}).")


# ------------------------------------------------------------------ #
#  Los bordes de la revisión                                          #
# ------------------------------------------------------------------ #
def failing_lstat(path: Path, error: OSError, caller: str = ""):
    """`os.lstat` que falla con `error` cuando se le pregunta por `path`
    desde la función `caller` (o desde cualquiera, si no se dice). Lo
    demás, de verdad: así falla justo el paso que se quiere probar, y no
    el de antes (`realpath`, `resolve_target`), que también lo usan."""
    real = os.lstat

    def lstat(ruta, *args, **kwargs):
        if os.fspath(ruta) == str(path):
            quien = sys._getframe(1).f_code.co_name
            if not caller or quien == caller:
                raise error
        return real(ruta, *args, **kwargs)
    return mock.patch.object(az.os, "lstat", lstat)


class EdgesOfTheReview(ZipApplyCase):

    GIT = False

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("viejo.txt", b"x\n")

    def test_two_local_files_that_differ_only_in_case(self):
        self.put("Nota.txt", b"una\n")
        self.put("nota.txt", b"otra\n")
        if len(list(self.project.glob("*ota.txt"))) < 2:
            self.skipTest("el sistema de archivos no distingue mayúsculas")
        plan = self.plan(self.zip_of({"nota.txt": b"del zip\n"}))
        self.assertEqual(plan.find("nota.txt").status, STATUS_REJECTED)
        self.assertIn("varios archivos", plan.find("nota.txt").reason)

    def test_big_files_are_compared_in_pieces_and_byte_by_byte(self):
        self.put("igual.bin", b"0123456789")
        self.put("otro.bin", b"0123456789")
        self.put("corto.bin", b"0123456789")
        self.put("win.txt", b"uno\r\ndos\r\n")
        zip_path = self.zip_of({"igual.bin": b"0123456789",
                                "otro.bin": b"0123456780",
                                "corto.bin": b"01234",
                                "win.txt": b"uno\ndos\n"})
        with mock.patch.object(az, "MAX_COMPARE_BYTES", 4), \
                mock.patch.object(az, "_CHUNK", 3), \
                mock.patch("gitpush_studio.core.zipsource.CHUNK_BYTES", 3):
            plan = self.plan(zip_path)
        self.assertEqual(plan.find("igual.bin").status, STATUS_SAME)
        self.assertEqual(plan.find("otro.bin").status, STATUS_CHANGED)
        self.assertEqual(plan.find("corto.bin").status, STATUS_CHANGED)
        # Más allá del límite no se miran los finales de línea.
        self.assertEqual(plan.find("win.txt").status, STATUS_CHANGED)
        self.assertFalse(plan.find("win.txt").text)

    def test_one_big_side_is_enough_to_compare_in_pieces(self):
        """Si uno de los dos lados pasa del límite, se compara byte a
        byte (sin mirar finales de línea) y sin descomprimir nada si los
        tamaños ya son distintos."""
        self.put("win.txt", b"uno\r\ndos\r\n")              # 10 bytes
        zip_path = self.zip_of({"win.txt": b"uno\ndos\n"})     # 8 bytes
        leidas: List[str] = []
        real_chunks = ZipReader.chunks

        def chunks(reader, entry, *args, **kwargs):
            leidas.append(entry.path)
            return real_chunks(reader, entry, *args, **kwargs)
        with mock.patch.object(az, "MAX_COMPARE_BYTES", 9), \
                mock.patch.object(ZipReader, "chunks", chunks):
            plan = self.plan(zip_path)
        self.assertEqual(plan.find("win.txt").status, STATUS_CHANGED)
        self.assertEqual(leidas, [])
        self.put("win.txt", b"uno\ndos\n")
        self.put("otro.txt", b"uno\r\ndos\r\n")
        zip_path = self.zip_of({"win.txt": b"uno\r\ndos\r\n",
                                "otro.txt": b"uno\ndos\n"}, name="b.zip")
        with mock.patch.object(az, "MAX_COMPARE_BYTES", 9):
            plan = self.plan(zip_path)
        self.assertEqual(plan.find("win.txt").status, STATUS_CHANGED)
        self.assertEqual(plan.find("otro.txt").status, STATUS_CHANGED)

    def test_one_big_side_is_enough_not_to_count_lines(self):
        self.put("README.md", b"a\n")
        with mock.patch.object(az, "MAX_DIFF_BYTES", 4):
            plan = self.plan(self.zip_of({"README.md": b"mucho texto\n"}))
        self.assertFalse(plan.find("README.md").text)
        self.put("README.md", b"mucho texto\n")
        with mock.patch.object(az, "MAX_DIFF_BYTES", 4):
            plan = self.plan(self.zip_of({"README.md": b"a\n"},
                                         name="b.zip"))
        self.assertFalse(plan.find("README.md").text)

    def test_big_changes_are_not_counted_line_by_line(self):
        with mock.patch.object(az, "MAX_DIFF_BYTES", 4):
            plan = self.plan(self.zip_of({"README.md": b"# App 2.0\n",
                                          "nuevo.txt": b"mucho texto\n"}))
        for rel in ("README.md", "nuevo.txt"):
            with self.subTest(rel=rel):
                self.assertFalse(plan.find(rel).text)
        self.assertIn(f"{fmt_size(10)} → {fmt_size(10)}",
                      describe(plan.find("README.md")))

    def test_a_file_that_cannot_be_looked_at_is_rejected(self):
        zip_path = self.zip_of({"README.md": b"# App 2.0\n"})
        objetivo = self.project / "README.md"
        with failing_lstat(objetivo, PermissionError(13, "Acceso denegado"),
                           caller="_compare_existing"):
            plan = self.plan(zip_path)
        self.assertEqual(plan.find("README.md").status, STATUS_REJECTED)
        self.assertIn("no pude mirarlo (Acceso denegado)",
                      plan.find("README.md").reason)

    def test_a_file_that_cannot_be_read_is_rejected(self):
        zip_path = self.zip_of({"README.md": b"# App 2.0\n"})
        objetivo = str(self.project / "README.md")
        real_open = open

        def open_denied(ruta, *args, **kwargs):
            if os.fspath(ruta) == objetivo:
                raise PermissionError(13, "En uso por otro programa")
            return real_open(ruta, *args, **kwargs)
        with mock.patch.object(az, "open", open_denied, create=True):
            plan = self.plan(zip_path)
        self.assertIn("no pude leerlo (En uso por otro programa)",
                      plan.find("README.md").reason)

    def test_a_file_that_vanishes_while_reviewing_is_not_offered(self):
        with failing_lstat(self.project / "viejo.txt",
                           FileNotFoundError(2, "No existe"),
                           caller="_missing"):
            plan = self.plan(self.zip_of({"README.md": b"# App 1.0\n"}))
        self.assertIsNone(plan.find("viejo.txt"))

    def test_signatures_tell_absent_from_unreadable(self):
        objetivo = self.project / "README.md"
        self.assertIsNotNone(az._signature(objetivo))
        self.assertIsNone(az._signature(self.project / "no-existe"))
        with failing_lstat(objetivo, PermissionError(13, "no"),
                           caller="_signature"):
            self.assertEqual(az._signature(objetivo), ("ilegible",))

    def test_files_that_cannot_be_compared_are_different(self):
        self.assertIs(az._same_files(self.project / "no-existe",
                                     self.project / "README.md"), False)
        self.assertIs(az._same_files(self.project / "README.md",
                                     self.project / "README.md"), True)

    def test_files_are_compared_to_the_last_byte(self):
        uno = self.put("uno.bin", b"aaXX")
        otro = self.put("otro.bin", b"aaYY")
        corto = self.put("corto.bin", b"aa")
        with mock.patch.object(az, "_CHUNK", 2):
            self.assertIs(az._same_files(uno, otro), False)
            self.assertIs(az._same_files(uno, corto), False)
            self.assertIs(az._same_files(uno, uno), True)

    def test_a_missing_file_says_why_it_cannot_be_shown(self):
        try:
            open(str(self.project / "no-existe"), "rb")
        except OSError as error:
            motivo = error.strerror
        plan = self.plan(self.zip_of({"README.md": b"# App 2.0\n"}))
        (self.project / "README.md").unlink()
        self.assertEqual(diff_lines(plan, plan.find("README.md")),
                         ([], [], f"No pude leerlo ({motivo})."))

    @unittest.skipUnless(PUEDE_ENLAZAR, "sin enlaces simbólicos")
    def test_a_folder_swapped_for_a_link_after_the_review_stops_all(self):
        self.put("src/a.py", b"a\n")
        plan = self.plan(self.zip_of({"src/a.py": b"A\n",
                                      "src/b.py": b"b\n"}))
        fuera = self.tmp / "fuera"
        shutil.move(str(self.project / "src"), str(fuera))
        os.symlink(str(fuera), str(self.project / "src"))
        (fuera / "a.py").write_bytes(b"a, y ademas editado\n")
        antes = self.photo()
        with self.assertRaises(StepError) as caught:
            self.apply(plan)
        self.assertEqual(str(caught.exception).count("«src/a.py»"), 1)
        self.assertEqual(self.photo(), antes)
        self.assertEqual((fuera / "a.py").read_bytes(),
                         b"a, y ademas editado\n")

    def test_every_status_has_its_line(self):
        self.put(".gitignore", b"*.log\n")
        self.put("traza.log", b"x\n")
        plan = self.plan(self.zip_of({"README.md": b"# App 1.0\n",
                                      "traza.log": b"del zip",
                                      "otro.txt": b"nuevo\n"},
                                     extra=[item("app/../x.txt")]))
        self.assertEqual(describe(plan.find("README.md")), "= README.md")
        self.assertEqual(describe(plan.find("traza.log")),
                         "· traza.log: lo ignoras en este proyecto: no lo "
                         "toco")
        self.assertTrue(describe(plan.find("app/../x.txt")).startswith(
            "✖ app/../x.txt: "))
        self.assertTrue(describe(plan.find("viejo.txt")).startswith(
            "? viejo.txt: no viene en el zip"))
        self.assertEqual(describe(plan.find("otro.txt")),
                         "+ otro.txt  (+1 −0)")


# ------------------------------------------------------------------ #
#  Dónde va el zip                                                    #
# ------------------------------------------------------------------ #
class WhereTheZipGoes(ZipApplyCase):

    GIT = False

    def test_the_zip_folder_is_the_project(self):
        self.put("a.txt", b"a\n")
        plan = self.plan(self.zip_of({"a.txt": b"a\n", "b.txt": b"b\n"},
                                     top="otro-nombre"))
        self.assertEqual(plan.root, "otro-nombre")
        self.assertEqual(self.statuses(plan), {"a.txt": STATUS_SAME,
                                               "b.txt": STATUS_NEW})

    def test_a_project_with_a_single_folder_keeps_it(self):
        self.put("src/a.py", b"a\n")
        plan = self.plan(self.zip_of({"src/a.py": b"a\n", "src/b.py": b"b\n"},
                                     top=""))
        self.assertEqual(plan.root, "")
        self.assertEqual(self.statuses(plan), {"src/a.py": STATUS_SAME,
                                               "src/b.py": STATUS_NEW})

    def test_loose_files_go_to_the_root(self):
        self.put("a.txt", b"a\n")
        plan = self.plan(self.zip_of({"a.txt": b"A\n", "sub/b.txt": b"b\n"},
                                     top=""))
        self.assertEqual(plan.root, "")
        self.assertEqual(self.statuses(plan), {"a.txt": STATUS_CHANGED,
                                               "sub/b.txt": STATUS_NEW})

    def test_an_empty_folder_receives_the_contents_of_the_zip_folder(self):
        plan = self.plan(self.zip_of({"a.txt": b"a\n"}))
        self.assertEqual(plan.root, "app")
        self.assertEqual(self.statuses(plan), {"a.txt": STATUS_NEW})
        self.assertFalse(plan.foreign)
        self.assertFalse(plan.is_git)

    def test_a_folder_with_nothing_in_common_is_pointed_out(self):
        self.put("otro-proyecto.txt", b"x\n")
        plan = self.plan(self.zip_of({"a.txt": b"a\n"}))
        self.assertTrue(plan.foreign)
        self.assertTrue(any("¿seguro" in nota for nota in plan.notes))

    def test_an_empty_or_unusable_zip_says_so(self):
        plan = self.plan(self.zip_of({}, extra=[item("../x.txt")]))
        self.assertTrue(any("ningún archivo que se pueda aplicar" in nota
                            for nota in plan.notes))
        self.assertEqual(plan.default_selection(), [])

    def test_macos_leftovers_are_mentioned(self):
        plan = self.plan(self.zip_of({"a.txt": b"a\n"},
                                     extra=[item("__MACOSX/app/._a.txt")]))
        self.assertTrue(any("__MACOSX" in nota for nota in plan.notes))
        self.assertEqual(self.statuses(plan), {"a.txt": STATUS_NEW})

    def test_the_folder_must_exist(self):
        with self.assertRaises(StepError):
            plan_zip(str(self.zip_of({"a.txt": b"a"})),
                     str(self.tmp / "no-existe"))

    def test_a_listing_already_read_is_reused(self):
        from gitpush_studio.core.zipsource import read_listing
        zip_path = self.zip_of({"a.txt": b"a\n"})
        listing = read_listing(str(zip_path))
        plan = plan_zip(str(self.tmp / "no-se-lee.zip"), str(self.project),
                        listing=listing)
        self.assertIs(plan.listing, listing)


# ------------------------------------------------------------------ #
#  Aplicar en un repositorio                                          #
# ------------------------------------------------------------------ #
class ApplyingInARepository(ZipApplyCase):

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("src/main.py", b"print('uno')\n")
        self.put("src/viejo.py", b"x = 1\n")
        self.put("docs/guia.md", b"guia\n")
        self.put(".gitignore", b".env\n")
        self.commit()
        self.put(".env", b"CLAVE=secreta\n")
        self.head = git(self.project, "rev-parse", "HEAD").strip()
        self.zip_path = self.zip_of({"README.md": b"# App 2.0\n",
                                     "src/main.py": b"print('dos')\n",
                                     "src/nuevo/modulo.py": b"z = 3\n",
                                     ".gitignore": b".env\n"})

    def test_only_what_is_marked_is_written(self):
        plan = self.plan(self.zip_path)
        antes = self.photo()
        result = self.apply(plan, selected=["README.md"])
        self.assertEqual(self.changed_between(antes, self.photo()),
                         ["app/README.md"])
        self.assertEqual(result.written, ["README.md"])
        self.assertEqual((result.created, result.deleted), ([], []))
        self.assertEqual(self.read("README.md"), b"# App 2.0\n")

    def test_by_default_nothing_is_deleted(self):
        plan = self.plan(self.zip_path)
        result = self.apply(plan)
        self.assertEqual(sorted(result.written), ["README.md",
                                                  "src/main.py"])
        self.assertEqual(result.created, ["src/nuevo/modulo.py"])
        self.assertEqual(result.deleted, [])
        self.assertTrue(self.exists("src/viejo.py"))
        self.assertTrue(self.exists("docs/guia.md"))
        self.assertEqual(self.read("src/nuevo/modulo.py"), b"z = 3\n")

    def test_marked_files_are_deleted_and_kept_in_the_copy(self):
        plan = self.plan(self.zip_path)
        result = self.apply(plan, delete=["src/viejo.py", "docs/guia.md"])
        self.assertEqual(sorted(result.deleted), ["docs/guia.md",
                                                  "src/viejo.py"])
        self.assertFalse(result.deletions_skipped)
        self.assertEqual(result.kept, [])
        self.assertFalse(self.exists("src/viejo.py"))
        self.assertFalse(self.exists("docs"))        # quedó vacía
        self.assertEqual(result.backup_kind, "rama")
        self.assertIn(result.backup, self.branches())
        self.assertEqual(self.blob(result.backup, "src/viejo.py"),
                         b"x = 1\n")
        self.assertEqual(self.blob(result.backup, "docs/guia.md"),
                         b"guia\n")
        self.assertEqual(self.blob(result.backup, "README.md"),
                         b"# App 1.0\n")

    def test_the_copy_has_exactly_what_was_there_and_moves_nothing(self):
        self.put("README.md", b"# Mi cambio\r\nsin publicar\r\n")
        plan = self.plan(self.zip_path)
        result = self.apply(plan)
        self.assertEqual(self.blob(result.backup, "README.md"),
                         b"# Mi cambio\r\nsin publicar\r\n")
        # La rama actual, su último commit y el índice, intactos.
        self.assertEqual(git(self.project, "rev-parse", "HEAD").strip(),
                         self.head)
        self.assertEqual(git(self.project, "symbolic-ref", "--short",
                             "HEAD").strip(), "main")
        self.assertEqual(git(self.project, "diff", "--cached",
                             "--name-only"), "")

    def test_only_files_missing_from_the_zip_can_be_deleted(self):
        plan = self.plan(self.zip_path)
        antes = self.photo(with_git=True)
        pedidos = ["README.md", "src/nuevo/modulo.py", ".env",
                   "../vecino.txt", ".git/config", "src/main.py",
                   ".gitignore", "no-existe.txt", str(self.neighbour)]
        result = self.apply(plan, selected=[], delete=pedidos)
        self.assertEqual(self.photo(with_git=True), antes)
        self.assertEqual(result, ZipResult())

    def test_applying_again_finds_nothing_left_to_do(self):
        self.apply(self.plan(self.zip_path), delete=["src/viejo.py"])
        otra_vez = self.plan(self.zip_path)
        self.assertEqual(otra_vez.default_selection(), [])
        self.assertEqual(self.statuses(otra_vez)["docs/guia.md"],
                         STATUS_MISSING)
        self.assertNotIn("src/viejo.py", self.statuses(otra_vez))

    @unittest.skipUnless(os.name == "posix", "permisos de Unix")
    def test_permissions_new_executables_and_existing_modes(self):
        script = self.put("run.sh", b"#!/bin/sh\necho 1\n")
        os.chmod(str(script), 0o755)
        self.commit()
        zip_path = build_zip(self.zips / "p.zip", [
            item("app/run.sh", b"#!/bin/sh\necho 2\n",
                 create_system=3, external_attr=(stat.S_IFREG | 0o644) << 16),
            item("app/nuevo.sh", b"#!/bin/sh\n",
                 create_system=3, external_attr=(stat.S_IFREG | 0o755) << 16),
            item("app/nuevo.txt", b"texto\n",
                 create_system=3, external_attr=(stat.S_IFREG | 0o644) << 16)])
        self.apply(self.plan(zip_path))
        modo = stat.S_IMODE(os.stat(str(script)).st_mode)
        self.assertEqual(modo, 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(str(
            self.project / "nuevo.sh")).st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(str(
            self.project / "nuevo.txt")).st_mode), 0o644)

    def test_the_log_tells_where_the_copy_is(self):
        dichos: List[str] = []
        plan = self.plan(self.zip_path)
        apply_zip(plan, plan.default_selection(),
                  log=lambda texto, tag="dim": dichos.append(texto))
        self.assertTrue(any("respaldo-" in texto for texto in dichos))

    def test_with_nothing_chosen_nothing_is_even_read(self):
        plan = self.plan(self.zip_path)
        self.zip_path.unlink()
        self.assertEqual(self.apply(plan, selected=[], delete=[]),
                         ZipResult())

    def test_deleting_alone_also_works_and_keeps_a_copy(self):
        plan = self.plan(self.zip_path)
        result = self.apply(plan, selected=[], delete=["docs/guia.md"])
        self.assertEqual(result.deleted, ["docs/guia.md"])
        self.assertFalse(result.deletions_skipped)
        self.assertEqual((result.written, result.created), ([], []))
        self.assertEqual(self.blob(result.backup, "docs/guia.md"), b"guia\n")
        self.assertFalse(self.exists("docs"))

    def test_only_new_files_need_no_copy(self):
        plan = self.plan(self.zip_path)
        antes = self.branches()
        result = self.apply(plan, selected=["src/nuevo/modulo.py"])
        self.assertEqual(result.created, ["src/nuevo/modulo.py"])
        self.assertEqual((result.backup, result.backup_kind), ("", ""))
        self.assertEqual(self.branches(), antes)


# ------------------------------------------------------------------ #
#  Nada cambia a tus espaldas                                         #
# ------------------------------------------------------------------ #
class NothingChangesBehindYourBack(ZipApplyCase):

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("src/viejo.py", b"x = 1\n")
        self.commit()
        self.zip_path = self.zip_of({"README.md": b"# App 2.0\n",
                                     "src/nuevo.py": b"y = 2\n"})
        self.plan_ = self.plan(self.zip_path)

    def assert_untouched(self, *, delete: Sequence[str] = ("src/viejo.py",),
                         message: str = "") -> StepError:
        antes = self.photo(with_git=True)
        with self.assertRaises(StepError) as caught:
            self.apply(self.plan_, delete=delete)
        self.assertEqual(self.photo(with_git=True), antes)
        if message:
            self.assertIn(message, str(caught.exception))
        return caught.exception

    def test_a_file_edited_after_the_review_stops_everything(self):
        self.put("README.md", b"# Editado justo despues\n")
        self.assert_untouched(message="Cambió algo")

    def test_a_marked_file_edited_after_the_review_stops_everything(self):
        self.put("src/viejo.py", b"x = 1  # editado\n")
        self.assert_untouched(message="src/viejo.py")

    def test_a_file_appearing_where_a_new_one_goes_stops_everything(self):
        self.put("src/nuevo.py", b"lo escribi yo\n")
        self.assert_untouched(message="src/nuevo.py")

    def test_a_zip_changed_after_the_review_stops_everything(self):
        self.zip_of({"README.md": b"# Otra version distinta\n"})
        self.assert_untouched(message="cambió")

    def test_a_zip_damaged_after_the_review_writes_nothing(self):
        build_zip(self.zip_path, [
            item("app/README.md", b"# App 2.0\n"),
            item("app/src/nuevo.py", b"y = 2 y mas cosas\n",
                 compress_type=0)])
        self.plan_ = self.plan(self.zip_path)
        corrupt_stored_byte(self.zip_path, "app/src/nuevo.py")
        self.assert_untouched(message="dañado")

    def test_without_room_on_the_disk_nothing_is_written(self):
        lleno = mock.Mock(return_value=mock.Mock(free=1024))
        with mock.patch.object(az.shutil, "disk_usage", lleno):
            self.assert_untouched(message="No hay sitio")

    def test_if_the_free_room_is_unknown_it_still_applies(self):
        with mock.patch.object(az.shutil, "disk_usage",
                               side_effect=OSError("no se sabe")):
            result = self.apply(self.plan_)
        self.assertEqual(result.written, ["README.md"])

    def test_a_copy_that_fails_writes_nothing(self):
        antes = self.photo()
        with failing_git(["write-tree"]):
            with self.assertRaises(StepError):
                self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertEqual(self.photo(), antes)
        self.assertEqual(self.branches(), ["main"])

    def test_without_a_copy_nothing_is_written(self):
        antes = self.photo()
        with mock.patch.object(az, "git_backup", return_value=""):
            with self.assertRaises(StepError) as caught:
                self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertIn("copia de seguridad", str(caught.exception))
        self.assertEqual(self.photo(), antes)

    def test_a_change_during_the_copy_stops_everything(self):
        real_backup = az._backup

        def backup_and_edit(*args, **kwargs):
            real_backup(*args, **kwargs)
            self.put("README.md", b"# Lo guardo mientras se copia\n")
        antes = self.photo()
        with mock.patch.object(az, "_backup", backup_and_edit):
            with self.assertRaises(StepError) as caught:
                self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertIn("README.md", str(caught.exception))
        despues = self.photo()
        self.assertEqual(self.changed_between(antes, despues),
                         ["app/README.md"])
        self.assertFalse(self.exists("src/nuevo.py"))
        self.assertTrue(self.exists("src/viejo.py"))

    def test_if_a_write_fails_nothing_is_deleted(self):
        falla = OSError(28, "No queda espacio en el disco")
        with mock.patch.object(az, "write_bytes", side_effect=falla):
            result = self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertEqual(result.failed, [("README.md",
                                          "No queda espacio en el disco")])
        self.assertTrue(result.deletions_skipped)
        self.assertFalse(result.ok)
        self.assertEqual(result.deleted, [])
        self.assertTrue(self.exists("src/viejo.py"))
        self.assertEqual(self.read("README.md"), b"# App 1.0\n")
        # Lo demás sí se aplicó, y la copia está.
        self.assertEqual(result.created, ["src/nuevo.py"])
        self.assertIn(result.backup, self.branches())

    def test_a_file_edited_while_writing_is_not_overwritten(self):
        real_read = ZipReader.read

        def read_and_edit(reader, entry):
            if entry.path == "app/README.md":
                self.put("README.md", b"# Lo guardo yo ahora mismo\n")
            return real_read(reader, entry)
        with mock.patch.object(ZipReader, "read", read_and_edit):
            result = self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertEqual(result.failed[0][0], "README.md")
        self.assertIn("cambió mientras se aplicaba", result.failed[0][1])
        self.assertEqual(self.read("README.md"),
                         b"# Lo guardo yo ahora mismo\n")
        self.assertTrue(self.exists("src/viejo.py"))

    def test_a_new_file_that_appears_while_writing_is_not_overwritten(self):
        real_read = ZipReader.read

        def read_and_create(reader, entry):
            if entry.path == "app/src/nuevo.py":
                self.put("src/nuevo.py", b"lo escribi yo\n")
            return real_read(reader, entry)
        with mock.patch.object(ZipReader, "read", read_and_create):
            result = self.apply(self.plan_)
        self.assertEqual(result.failed, [("src/nuevo.py",
                                          "apareció un archivo con ese "
                                          "nombre mientras tanto")])
        self.assertEqual(self.read("src/nuevo.py"), b"lo escribi yo\n")

    def test_a_marked_file_edited_after_the_copy_is_kept(self):
        real_write_all = az._write_all

        def write_and_edit(*args, **kwargs):
            real_write_all(*args, **kwargs)
            self.put("src/viejo.py", b"x = 1  # lo cambio mientras\n")
        with mock.patch.object(az, "_write_all", write_and_edit):
            result = self.apply(self.plan_, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])
        self.assertEqual(result.deleted, [])
        self.assertEqual(self.read("src/viejo.py"),
                         b"x = 1  # lo cambio mientras\n")

    def test_a_write_error_is_reported_not_raised(self):
        for error, esperado in ((StepError("raro"), "raro"),
                                (OSError("sin detalle"), "sin detalle")):
            with self.subTest(error=error):
                with mock.patch.object(az, "create_exclusive",
                                       side_effect=error):
                    result = self.apply(self.plan_,
                                        selected=["src/nuevo.py"])
                self.assertEqual(result.failed, [("src/nuevo.py",
                                                  esperado)])
                # Sin nada que borrar, no hay borrado que «se salte».
                self.assertFalse(result.deletions_skipped)


# ------------------------------------------------------------------ #
#  Cada orden de git puede fallar                                     #
# ------------------------------------------------------------------ #
class EveryGitStepCanFail(unittest.TestCase):
    """Se repite revisar + aplicar haciendo fallar cada vez UNA orden de
    git distinta. Pase lo que pase, nada de lo que había se pierde: o
    sigue igual en la carpeta, o está byte a byte en la copia."""

    ORIGINAL = {"README.md": b"# App 1.0\n", "src/viejo.py": b"x = 1\n",
                "src/main.py": b"print('uno')\n", ".gitignore": b".env\n"}
    SIN_PUBLICAR = {"src/main.py": b"print('mio')\r\n",
                    "borrador.txt": b"sin publicar\n",
                    ".env": b"CLAVE=secreta\n"}

    def setUp(self) -> None:
        if not HAVE_GIT:
            self.skipTest("git no disponible")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.zip_path = build_zip(self.tmp / "app_2.0.zip", [
            item("app/README.md", b"# App 2.0\n"),
            item("app/src/main.py", b"print('dos')\n"),
            item("app/borrador.txt", b"del zip\n"),
            item("app/src/nuevo.py", b"y = 2\n"),
            item("app/.env", b"CLAVE=del zip\n")])

    def scenario(self, number: int) -> Path:
        carpeta = self.tmp / f"caso-{number}" / "app"
        init_repo(carpeta)
        for rel, data in self.ORIGINAL.items():
            ruta = carpeta / rel
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(data)
        commit_all(carpeta, "inicial")
        for rel, data in self.SIN_PUBLICAR.items():
            (carpeta / rel).write_bytes(data)
        return carpeta

    def run_once(self, carpeta: Path) -> None:
        plan = plan_zip(str(self.zip_path), str(carpeta))
        apply_zip(plan, plan.default_selection(), ["src/viejo.py"],
                  backup_root=self.tmp / "respaldos")

    def test_no_git_failure_loses_anything(self):
        pasos: List[tuple] = []
        with git_failing_at(-1, pasos):
            self.run_once(self.scenario(0))
        self.assertGreater(len(pasos), 5)
        antes = dict(self.ORIGINAL)
        antes.update(self.SIN_PUBLICAR)
        for numero in range(len(pasos)):
            with self.subTest(falla=numero, orden=pasos[numero][0][:2]):
                carpeta = self.scenario(numero + 1)
                try:
                    with git_failing_at(numero):
                        self.run_once(carpeta)
                except StepError:
                    pass
                ramas = git(carpeta, "branch",
                            "--format=%(refname:short)").split()
                copias = [r for r in ramas if r.startswith("respaldo-")]
                for rel, data in antes.items():
                    ruta = carpeta / rel
                    if ruta.exists() and ruta.read_bytes() == data:
                        continue
                    self.assertNotEqual(rel, ".env", "lo ignorado se tocó")
                    self.assertTrue(copias, f"«{rel}» cambió sin copia")
                    guardado = subprocess.run(
                        ["git", "show", f"{copias[0]}:{rel}"],
                        cwd=str(carpeta), capture_output=True).stdout
                    self.assertEqual(guardado, data, rel)


# ------------------------------------------------------------------ #
#  Fuera de git                                                       #
# ------------------------------------------------------------------ #
class OutsideGit(ZipApplyCase):

    GIT = False

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("src/viejo.py", b"x = 1\n")
        self.put("sub/.gitignore", b"*.log\n")
        self.put(".gitignore", b"secretos/\n")
        self.zip_path = self.zip_of({"README.md": b"# App 2.0\n",
                                     "src/nuevo.py": b"y = 2\n",
                                     "sub/.gitignore": b"*.log\n",
                                     ".gitignore": b"secretos/\n",
                                     "sub/traza.log": b"del zip",
                                     "secretos/a.txt": b"del zip",
                                     "caja/x.txt": b"del zip"})

    def test_the_copy_is_a_folder_with_the_exact_files(self):
        plan = self.plan(self.zip_path)
        result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.backup_kind, "carpeta")
        copia = Path(result.backup)
        self.assertEqual(copia.parent, self.backups)
        self.assertEqual((copia / "README.md").read_bytes(), b"# App 1.0\n")
        self.assertEqual((copia / "src" / "viejo.py").read_bytes(),
                         b"x = 1\n")
        self.assertIn("app_2.0.zip", (copia / "LEEME.txt").read_text(
            encoding="utf-8"))
        self.assertEqual(result.deleted, ["src/viejo.py"])
        self.assertFalse(self.exists("src/viejo.py"))
        self.assertEqual(self.read("README.md"), b"# App 2.0\n")

    def test_deep_files_are_copied_and_emptied_folders_go(self):
        self.put("docs/guia/uso/basico.md", b"lee esto\n")
        plan = self.plan(self.zip_path)
        result = self.apply(plan, selected=[],
                            delete=["docs/guia/uso/basico.md"])
        self.assertEqual(result.deleted, ["docs/guia/uso/basico.md"])
        copia = Path(result.backup) / "docs" / "guia" / "uso" / "basico.md"
        self.assertEqual(copia.read_bytes(), b"lee esto\n")
        self.assertFalse(self.exists("docs"))

    def test_two_copies_in_the_same_second_do_not_collide(self):
        plan = self.plan(self.zip_path)
        with mock.patch.object(az.time, "strftime", return_value="fijo"):
            primera = self.apply(plan, selected=["README.md"])
            self.put("README.md", b"# App 1.0\n")
            segunda = self.apply(self.plan(self.zip_path),
                                 selected=["README.md"])
        self.assertNotEqual(primera.backup, segunda.backup)
        self.assertTrue(segunda.backup.endswith("-2"))

    def test_an_existing_file_ignored_by_a_subfolder_is_not_yours(self):
        self.put("sub/viejo.log", b"traza mia\n")
        con = self.plan(self.zip_of({"sub/viejo.log": b"del zip\n"},
                                    name="b.zip"))
        self.assertEqual(con.find("sub/viejo.log").status, STATUS_IGNORED)
        sin = self.plan(self.zip_path)
        self.assertIsNone(sin.find("sub/viejo.log"))

    def test_what_you_ignore_is_respected_without_git(self):
        plan = self.plan(self.zip_path, extra=["caja/"])
        for rel in ("sub/traza.log", "secretos/a.txt", "caja/x.txt"):
            with self.subTest(rel=rel):
                self.assertEqual(plan.find(rel).status, STATUS_IGNORED)
        self.assertEqual(plan.find("src/nuevo.py").status, STATUS_NEW)
        self.assertFalse(plan.find("README.md").warnings)

    def test_a_marked_file_edited_after_the_copy_is_kept(self):
        real_write_all = az._write_all

        def write_and_edit(*args, **kwargs):
            real_write_all(*args, **kwargs)
            self.put("src/viejo.py", b"x = 1  # lo cambio mientras\n")
        plan = self.plan(self.zip_path)
        with mock.patch.object(az, "_write_all", write_and_edit):
            result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])
        self.assertEqual(self.read("src/viejo.py"),
                         b"x = 1  # lo cambio mientras\n")

    def test_a_marked_file_that_differs_from_its_copy_is_kept(self):
        """Aunque la fecha y el tamaño no lo delaten, si el contenido no
        es el de la copia, no se borra."""
        plan = self.plan(self.zip_path)
        with mock.patch.object(az, "_same_files",
                               side_effect=[True, True, False]):
            result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])
        self.assertTrue(self.exists("src/viejo.py"))

    @unittest.skipUnless(PUEDE_ENLAZAR, "sin enlaces simbólicos")
    def test_a_marked_file_reached_through_a_new_link_is_kept(self):
        plan = self.plan(self.zip_path)
        real_write_all = az._write_all
        fuera = self.tmp / "fuera"

        def write_and_relink(*args, **kwargs):
            real_write_all(*args, **kwargs)
            shutil.move(str(self.project / "src"), str(fuera))
            os.symlink(str(fuera), str(self.project / "src"))
        with mock.patch.object(az, "_write_all", write_and_relink):
            result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])
        self.assertTrue((fuera / "viejo.py").exists())

    def test_a_marked_file_that_vanished_is_kept_in_the_list(self):
        plan = self.plan(self.zip_path)
        real_write_all = az._write_all

        def write_and_remove(*args, **kwargs):
            real_write_all(*args, **kwargs)
            (self.project / "src" / "viejo.py").unlink()
        with mock.patch.object(az, "_write_all", write_and_remove):
            result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])

    def test_a_copy_that_does_not_come_out_identical_stops_everything(self):
        plan = self.plan(self.zip_path)
        antes = self.photo(with_backups=False)

        def mala_copia(origen: str, destino: str) -> None:
            Path(destino).write_bytes(b"otra cosa")
        with mock.patch.object(az.shutil, "copy2", mala_copia):
            with self.assertRaises(StepError) as caught:
                self.apply(plan, delete=["src/viejo.py"])
        self.assertIn("no salió idéntica", str(caught.exception))
        self.assertEqual(self.photo(with_backups=False), antes)

    def test_a_file_that_cannot_be_unlinked_is_kept(self):
        plan = self.plan(self.zip_path)
        with mock.patch.object(az.os, "unlink",
                               side_effect=PermissionError("en uso")):
            result = self.apply(plan, delete=["src/viejo.py"])
        self.assertEqual(result.kept, ["src/viejo.py"])
        self.assertEqual(result.deleted, [])
        self.assertTrue(self.exists("src/viejo.py"))


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------------ #
#  Desde la terminal                                                  #
# ------------------------------------------------------------------ #
class FromTheCommandLine(ZipApplyCase):

    def setUp(self) -> None:
        super().setUp()
        self.put("README.md", b"# App 1.0\n")
        self.put("src/viejo.py", b"x = 1\n")
        self.commit()
        self.zip_path = build_zip(self.zips / "app_2.0.zip", [
            item("app/README.md", b"# App 2.0\n\n## Novedades de 2.0\n\n"
                                  b"Por fin funciona.\n"),
            item("app/src/nuevo.py", b"y = 2\n")])

    def cli(self, *extra: str, answer: str = "") -> tuple:
        import contextlib
        import io

        from gitpush_studio import cli
        salida, errores = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(salida), \
                contextlib.redirect_stderr(errores), \
                mock.patch("builtins.input", return_value=answer):
            codigo = cli.main(["apply-zip", str(self.project),
                               str(self.zip_path), *extra])
        return codigo, salida.getvalue(), errores.getvalue()

    def test_dry_run_only_tells(self):
        antes = self.photo(with_git=True)
        codigo, salida, _ = self.cli("--dry-run", "--diff")
        self.assertEqual(codigo, 0)
        self.assertEqual(self.photo(with_git=True), antes)
        self.assertIn("~ README.md", salida)
        self.assertIn("+ src/nuevo.py", salida)
        self.assertIn("? src/viejo.py", salida)
        self.assertIn("+## Novedades de 2.0", salida)
        self.assertIn("«Versión 2.0: Por fin funciona.»", salida)
        self.assertIn("no se ha tocado nada", salida)

    def test_yes_applies_and_deletes_only_what_is_asked(self):
        codigo, salida, _ = self.cli("--yes", "--delete", "src/viejo.py")
        self.assertEqual(codigo, 0)
        self.assertIn("1 modificado(s), 1 nuevo(s), 1 borrado(s)", salida)
        self.assertIn("respaldo-", salida)
        self.assertFalse(self.exists("src/viejo.py"))
        self.assertEqual(self.read("src/nuevo.py"), b"y = 2\n")

    def test_only_missing_files_can_be_deleted(self):
        antes = self.photo(with_git=True)
        for pedido in ("README.md", "../vecino.txt", "no-existe.txt"):
            with self.subTest(pedido=pedido):
                codigo, _, errores = self.cli("--yes", "--delete", pedido)
                self.assertEqual(codigo, 2)
                self.assertIn("No borro", errores)
                self.assertEqual(self.photo(with_git=True), antes)

    def test_answering_no_touches_nothing(self):
        antes = self.photo(with_git=True)
        codigo, salida, _ = self.cli(answer="n")
        self.assertEqual(codigo, 1)
        self.assertIn("No se ha tocado nada", salida)
        self.assertEqual(self.photo(with_git=True), antes)

    def test_a_foreign_folder_is_warned_before_asking(self):
        self.zip_path = build_zip(self.zips / "otro.zip",
                                  [item("otro/a.txt")])
        preguntas: List[str] = []
        with mock.patch("builtins.input",
                        side_effect=lambda texto: preguntas.append(texto)
                        or "n"):
            import contextlib
            import io

            from gitpush_studio import cli
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["apply-zip", str(self.project),
                          str(self.zip_path)])
        self.assertIn("Ningún archivo del zip", preguntas[0])

    def test_nothing_to_do(self):
        self.cli("--yes")
        codigo, salida, _ = self.cli("--yes")
        self.assertEqual(codigo, 0)
        self.assertIn("Nada que aplicar", salida)
        self.assertIn("iguales", salida)

    def test_errors_are_explained_not_raised(self):
        self.zip_path = self.zips / "falso.zip"
        self.zip_path.write_bytes(b"no soy un zip")
        codigo, _, errores = self.cli("--yes")
        self.assertEqual(codigo, 2)
        self.assertIn("no es un zip", errores)

    def test_a_failed_write_is_an_error_and_nothing_is_deleted(self):
        with mock.patch.object(az, "write_bytes",
                               side_effect=OSError(13, "Permiso denegado")):
            codigo, salida, errores = self.cli("--yes", "--delete",
                                               "src/viejo.py")
        self.assertEqual(codigo, 1)
        self.assertIn("README.md: Permiso denegado", errores)
        self.assertIn("No se borró nada", errores)
        self.assertTrue(self.exists("src/viejo.py"))

    def test_kept_files_are_reported(self):
        real_write_all = az._write_all

        def write_and_edit(*args, **kwargs):
            real_write_all(*args, **kwargs)
            self.put("src/viejo.py", b"x = 1  # cambiado\n")
        with mock.patch.object(az, "_write_all", write_and_edit):
            codigo, salida, _ = self.cli("--yes", "--delete",
                                         "src/viejo.py")
        self.assertEqual(codigo, 0)
        self.assertIn("src/viejo.py: no se borró", salida)

    def test_binary_diffs_are_described(self):
        self.zip_path = build_zip(self.zips / "bin.zip", [
            item("app/README.md", b"# App 1.0\n"),
            item("app/logo.png", b"\x89PNG\x00\x00")])
        codigo, salida, _ = self.cli("--dry-run", "--diff")
        self.assertEqual(codigo, 0)
        self.assertIn("binario", salida)
