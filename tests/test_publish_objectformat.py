# -*- coding: utf-8 -*-
"""Publicar cuando el repositorio de GitHub y el de la carpeta usan
formatos distintos (SHA-1 / SHA-256): el fallo que vio el usuario en la
3.9.6, de punta a punta.

Lo que pasó: el repositorio de GitHub se creó con SHA-256 (con solo la
licencia dentro) y el de la carpeta era SHA-1. `git fetch` dijo
«mismatched algorithms», la app lo tomó por «la rama aún no existe»,
intentó subir y explicó el rechazo como «alguien más subió algo mientras
publicabas». Volver a publicar fallaba igual siempre.

Lo que fijan estas pruebas:

  · la app ve la diferencia ANTES de tocar nada, pregunta, y si le dices
    que sí convierte el repositorio de la carpeta y publica (sin pisar lo
    que hay en GitHub: su commit queda en la historia);
  · si dices que no, o no hay nadie para decirlo, no cambia ni un byte;
  · una carpeta nueva nace ya con el formato de GitHub;
  · un `git fetch` que falla por cualquier otra cosa que «esa rama no
    existe» para la publicación con su motivo, antes del commit y sin
    intentar subir;
  · los mensajes de error dicen lo que pasó de verdad.
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fakegithub import token_like
from tests.gitenv import (HAVE_GIT, clone, commit_all, failing_git, git,
                          init_bare, init_repo)
from tests.test_convertformat import files_snapshot, gitdir_snapshot

from gitpush_studio.core import github, history, objectformat, release, sync
from gitpush_studio.core.git import (fetch_error_message, push_error_message,
                                     remote_rejection)
from gitpush_studio.core.objectformat import (SHA1, SHA256, FormatMismatch,
                                              RemoteFormat)
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.publish import (Callbacks, PublishContext,
                                         PublishJob, _remote_format, publish,
                                         step_branch_and_remote, step_push)

# Lo que escribió git al usuario al subir (16/12/2026), tal cual.
USER_PUSH = """To https://github.com/JoelPasapera/AudioTexto.git
 ! [rejected]        main -> main (fetch first)
error: failed to push some refs to 'https://github.com/JoelPasapera/AudioTexto.git'
hint: Updates were rejected because the remote contains work that you do not
hint: have locally. This is usually caused by another repository pushing to
hint: the same ref. If you want to integrate the remote changes, use
hint: 'git pull' before pushing again."""
USER_FETCH = "fatal: mismatched algorithms: client sha1; server sha256"


class Spy:
    """Responde a la pregunta de convertir y apunta cada vez que se hizo."""

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def __call__(self, mismatch):
        self.asked.append(mismatch)
        return self.answer


class PublishCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def github(self, name="AudioTexto", fmt=SHA256, license=True):
        """El repositorio de GitHub: del formato pedido y, como el del
        usuario, con solo la licencia dentro."""
        bare = init_bare(self.tmp, name, object_format=fmt)
        if license:
            semilla = init_repo(self.tmp / f"semilla-{name}",
                                object_format=fmt)
            (Path(semilla) / "LICENSE").write_text("MIT License\n",
                                                   encoding="utf-8")
            commit_all(semilla, "Initial commit")
            git(semilla, "push", "-q", bare, "main")
        return bare

    def folder(self, fmt=SHA1, with_commit=True):
        """La carpeta del usuario: con un commit de un intento anterior
        (la 3.9.6 llegaba a hacerlo antes de fallar al subir)."""
        proj = self.tmp / "AudioTexto"
        init_repo(proj, object_format=fmt)
        (proj / "transcribir.py").write_text("print('audio a texto')\n",
                                             encoding="utf-8")
        (proj / "README.md").write_text("# AudioTexto\n", encoding="utf-8")
        if with_commit:
            commit_all(proj, "Actualizar proyecto completo")
        return proj

    def publish(self, proj, bare, ask=None, **job):
        callbacks = Callbacks(log=lambda t, tag="out": self.log.append(t))
        if ask is not None:
            callbacks.ask_convert = ask
        base = dict(folder=str(proj), url=bare, user="Test", email="t@x.y",
                    check=False, preview=False)
        base.update(job)
        return publish(PublishJob(**base), callbacks)

    def console(self):
        return "\n".join(self.log)

    def remote_refs(self, bare):
        return git(bare, "for-each-ref", "--format=%(refname) %(objectname)")

    def remote_files(self, bare):
        return sorted(git(bare, "ls-tree", "-r", "--name-only", "main"
                          ).split())

    def is_ancestor(self, repo, older, newer):
        return git(repo, "merge-base", "--is-ancestor", older, newer,
                   check=False) == "" and \
            not git(repo, "rev-list", "-1", f"{older}..{newer}",
                    check=False) == "" or older == newer


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class TheUsersCaseTests(PublishCase):

    def test_it_publishes_after_converting(self):
        bare = self.github()
        licencia = git(bare, "rev-parse", "main").strip()
        proj = self.folder()
        archivos = files_snapshot(proj)
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(len(pregunta.asked), 1)
        dudas = pregunta.asked[0]
        self.assertEqual((dudas.local, dudas.remote), (SHA1, SHA256))
        self.assertEqual(dudas.folder, str(proj))
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA256)
        # Subió lo de la carpeta y combinó lo de GitHub, sin pisarlo: el
        # commit de la licencia sigue en la historia.
        self.assertIn("transcribir.py", self.remote_files(bare))
        self.assertEqual(git(bare, "merge-base", "--is-ancestor", licencia,
                             "main", check=False), "")
        self.assertIn(licencia, git(bare, "rev-list", "main"))
        self.assertEqual(files_snapshot(proj), archivos)
        consola = self.console()
        self.assertNotIn("La rama aún no existe", consola)
        self.assertNotIn("alguien más", consola)
        self.assertIn("Convertido", consola)
        self.assertIn(".git", consola)
        self.assertIn("gitpush-respaldo-sha1-", consola)

    def test_saying_no_publishes_nothing_and_changes_nothing(self):
        bare = self.github()
        proj = self.folder()
        remoto = self.remote_refs(bare)
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        r = self.publish(proj, bare, Spy(False))
        self.assertEqual(r.status, "cancelled")
        self.assertIn("No se publicó nada", r.message)
        self.assertIn("Otra salida", r.message)
        self.assertIn("SHA-1", r.message)
        self.assertEqual(self.remote_refs(bare), remoto)
        self.assertEqual(files_snapshot(proj), archivos)
        self.assertEqual(gitdir_snapshot(proj), gd)

    def test_without_anyone_to_ask_nothing_is_converted(self):
        bare = self.github()
        proj = self.folder()
        archivos, gd = files_snapshot(proj), gitdir_snapshot(proj)
        r = self.publish(proj, bare)              # callbacks por defecto
        self.assertEqual(r.status, "cancelled")
        self.assertEqual(gitdir_snapshot(proj), gd)
        self.assertEqual(files_snapshot(proj), archivos)

    def test_automatic_publishing_never_converts(self):
        bare = self.github()
        proj = self.folder()
        remoto = self.remote_refs(bare)
        gd = gitdir_snapshot(proj)
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta, auto=True)
        self.assertEqual(r.status, "blocked")
        self.assertIn("publica una vez a mano", r.message)
        self.assertEqual(pregunta.asked, [])
        self.assertEqual(self.remote_refs(bare), remoto)
        self.assertEqual(gitdir_snapshot(proj), gd)

    def test_a_conversion_that_is_not_safe_says_so_and_offers_the_way_out(self):
        bare = self.github()
        proj = self.folder()
        (proj / ".git" / "index.lock").write_bytes(b"")
        remoto = self.remote_refs(bare)
        r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("index.lock", r.message)
        self.assertIn("Otra salida", r.message)
        self.assertEqual(self.remote_refs(bare), remoto)
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)

    def test_a_conversion_cut_halfway_is_undone_by_the_next_publish(self):
        """Se fue la luz a mitad de convertir: al volver a publicar se deja
        el repositorio como estaba, se vuelve a preguntar y se publica."""
        bare = self.github()
        proj = self.folder()
        crash_halfway(proj)
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("se quedó a medias", self.console())
        self.assertEqual(len(pregunta.asked), 1)
        self.assertIn("transcribir.py", self.remote_files(bare))

    def test_what_was_staged_is_staged_again_from_the_files(self):
        bare = self.github()
        proj = self.folder()
        (proj / "preparado.py").write_text("listo = True\n",
                                           encoding="utf-8")
        git(proj, "add", "preparado.py")
        r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("«git add»", self.console())
        self.assertIn("preparado.py", self.remote_files(bare))

    def test_after_converting_everything_else_works_the_same(self):
        """Convertida, la carpeta es un repositorio SHA-256: traer cambios
        en los dos modos, la copia exacta de antes de pisar nada y volver
        a una versión anterior funcionan igual que siempre."""
        bare = self.github()
        proj = self.folder()
        self.assertEqual(self.publish(proj, bare, Spy(True)).status, "ok")
        primera = history.list_versions(str(proj))[0].sha
        self.assertEqual(len(primera), 64)
        otro = Path(clone(bare, self.tmp / "otro-equipo"))
        (otro / "README.md").write_text("# AudioTexto, de GitHub\n",
                                        encoding="utf-8")
        commit_all(otro, "cambio en GitHub")
        git(otro, "push", "-q", "origin", "main")
        # Combinar: lo de GitHub entra y lo tuyo sin publicar se queda.
        (proj / "notas.txt").write_text("mío, sin publicar\n",
                                        encoding="utf-8")
        hecho = sync.apply(str(proj), bare, "main", mode="merge")
        self.assertEqual(hecho.status, "ok", hecho.message)
        self.assertEqual((proj / "README.md").read_text(encoding="utf-8"),
                         "# AudioTexto, de GitHub\n")
        self.assertTrue((proj / "notas.txt").exists())
        # Espejo: la copia exacta de lo que se pisa, antes de pisarlo.
        (otro / "transcribir.py").write_text("print('de GitHub')\n",
                                             encoding="utf-8")
        commit_all(otro, "otro cambio en GitHub")
        git(otro, "push", "-q", "origin", "main")
        (proj / "transcribir.py").write_text("print('mío')\n",
                                             encoding="utf-8")
        hecho = sync.apply(str(proj), bare, "main", mode="mirror")
        self.assertEqual(hecho.status, "ok", hecho.message)
        self.assertEqual((proj / "transcribir.py").read_text(
            encoding="utf-8"), "print('de GitHub')\n")
        self.assertEqual(git(proj, "show", hecho.backup_branch +
                             ":transcribir.py"), "print('mío')\n")
        # Y volver a la versión que se publicó al convertir.
        vuelta = history.restore_version(str(proj), primera)
        self.assertEqual(vuelta.status, "ok", vuelta.message)
        self.assertEqual((proj / "transcribir.py").read_text(
            encoding="utf-8"), "print('audio a texto')\n")

    def test_publishing_again_asks_nothing_more(self):
        bare = self.github()
        proj = self.folder()
        self.assertEqual(self.publish(proj, bare, Spy(True)).status, "ok")
        (proj / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(pregunta.asked, [])
        self.assertIn("nuevo.py", self.remote_files(bare))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class OtherShapesTests(PublishCase):

    def test_a_new_folder_starts_in_githubs_format(self):
        bare = self.github()
        licencia = git(bare, "rev-parse", "main").strip()
        proj = self.tmp / "nueva"
        proj.mkdir()
        (proj / "a.py").write_text("print(1)\n", encoding="utf-8")
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(pregunta.asked, [])
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA256)
        self.assertIn(licencia, git(bare, "rev-list", "main"))
        self.assertIn("SHA-256", self.console())

    def test_a_git_too_old_for_sha256(self):
        bare = self.github()
        proj = self.tmp / "nueva"
        proj.mkdir()
        (proj / "a.py").write_text("print(1)\n", encoding="utf-8")
        with failing_git(["init", "--object-format=sha256"], code=129,
                         stderr="error: unknown option `object-format'"):
            r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("Actualiza Git", r.message)
        self.assertIn("SHA-256", r.message)

    def test_a_rejected_token_is_dropped_before_asking_github(self):
        """Como al traer y al subir: si GitHub no acepta el token guardado,
        se pregunta otra vez con la sesión de Git de siempre."""
        token = token_like()
        job = PublishJob(folder=str(self.tmp), url="https://github.com/a/b.git",
                         token=token)
        ctx = PublishContext(job, Callbacks(
            log=lambda t, tag="out": self.log.append(t)))
        self.assertTrue(ctx.auth)
        respuestas = [RemoteFormat("", False, "fatal: Authentication failed "
                                   "for 'https://github.com/a/b.git/'"),
                      RemoteFormat(SHA256, True, "")]
        entornos = []

        def sondea(git, url, folder, env=None, timeout=60):
            entornos.append(dict(env or {}))
            return respuestas.pop(0)
        with mock.patch.object(objectformat, "probe_remote", sondea):
            self.assertEqual(_remote_format(ctx), SHA256)
        self.assertTrue(entornos[0])
        self.assertEqual(entornos[1], {})
        self.assertEqual(ctx.auth, {})
        self.assertIn("El token guardado no fue aceptado", self.console())
        self.assertNotIn(token, self.console())

    def test_an_accepted_token_is_kept(self):
        token = token_like()
        job = PublishJob(folder=str(self.tmp), url="https://github.com/a/b.git",
                         token=token)
        ctx = PublishContext(job, Callbacks())
        cabecera = dict(ctx.auth)
        llamadas = []

        def sondea(git, url, folder, env=None, timeout=60):
            llamadas.append(dict(env or {}))
            return RemoteFormat(SHA256, True, "")
        with mock.patch.object(objectformat, "probe_remote", sondea):
            self.assertEqual(_remote_format(ctx), SHA256)
        self.assertEqual(llamadas, [cabecera])
        self.assertEqual(ctx.auth, cabecera)

    def test_an_empty_sha256_repository(self):
        """Sin commits no hay identificadores que medir: el formato lo dice
        lo que anuncia GitHub. (Traer de él da «couldn't find remote ref»
        sin quejarse del formato: solo el push lo vería.)"""
        bare = self.github(license=False)
        proj = self.folder()
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(len(pregunta.asked), 1)
        self.assertIn("transcribir.py", self.remote_files(bare))

    def test_a_new_folder_and_an_empty_sha256_repository(self):
        bare = self.github(license=False)
        proj = self.tmp / "nueva"
        proj.mkdir()
        (proj / "a.py").write_text("print(1)\n", encoding="utf-8")
        r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(self.remote_files(bare), ["a.py"])

    def test_the_other_way_round(self):
        """Una carpeta SHA-256 (lo normal con Git 3) y GitHub en SHA-1."""
        bare = self.github(fmt=SHA1)
        proj = self.folder(fmt=SHA256)
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual((pregunta.asked[0].local, pregunta.asked[0].remote),
                         (SHA256, SHA1))
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)

    def test_the_same_format_asks_nothing(self):
        bare = self.github(fmt=SHA1)
        proj = self.folder()
        pregunta = Spy(True)
        r = self.publish(proj, bare, pregunta)
        self.assertEqual(r.status, "ok", r.message)
        self.assertEqual(pregunta.asked, [])
        self.assertNotIn("SHA-", self.console())


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class HonestFetchTests(PublishCase):
    """`git fetch` falla: solo «esa rama no existe» es una primera
    publicación. Lo demás para antes del commit, y no se sube nada."""

    def assert_stopped_before_committing(self, proj, bare, antes, remoto):
        self.assertEqual(git(proj, "rev-parse", "HEAD").strip(), antes)
        self.assertEqual(self.remote_refs(bare), remoto)

    def test_if_the_format_could_not_be_known_the_fetch_tells(self):
        bare = self.github()
        proj = self.folder()
        antes = git(proj, "rev-parse", "HEAD").strip()
        remoto = self.remote_refs(bare)
        desconocido = RemoteFormat("", False, "sin respuesta")
        with mock.patch.object(objectformat, "probe_remote",
                               lambda *a, **kw: desconocido):
            r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("SHA-256", r.message)
        self.assertIn("Vuelve a publicar", r.message)
        self.assertNotIn("alguien más", r.message)
        self.assertNotIn("La rama aún no existe", self.console())
        self.assert_stopped_before_committing(proj, bare, antes, remoto)

    def test_a_network_failure_while_fetching(self):
        bare = self.github(fmt=SHA1)
        proj = self.folder()
        (proj / "otro.txt").write_text("cambio\n", encoding="utf-8")
        antes = git(proj, "rev-parse", "HEAD").strip()
        remoto = self.remote_refs(bare)
        sin_red = ("fatal: unable to access 'https://github.com/a/b.git/': "
                   "Could not resolve host: github.com")
        with failing_git(["fetch", "origin"], code=128, stderr=sin_red):
            r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("No pude traer de GitHub la rama «main»", r.message)
        self.assertIn("No pude conectar", r.message)
        self.assertNotIn("Crear repositorio nuevo", r.message)
        self.assert_stopped_before_committing(proj, bare, antes, remoto)

    def test_an_unexplained_failure_also_stops(self):
        """Sin saber por qué falló, no se sigue como si GitHub estuviera
        vacío: era justo el fallo de la 3.9.6."""
        bare = self.github(fmt=SHA1)
        proj = self.folder()
        (proj / "otro.txt").write_text("cambio\n", encoding="utf-8")
        antes = git(proj, "rev-parse", "HEAD").strip()
        remoto = self.remote_refs(bare)
        with failing_git(["fetch", "origin"], code=128):
            r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("Revisa la consola", r.message)
        self.assert_stopped_before_committing(proj, bare, antes, remoto)

    def test_either_output_counts(self):
        """git cuenta sus fallos por la salida de error; se mira también la
        normal, por si acaso (como al subir)."""
        from tests.test_auth import context
        for por_donde in ("stderr", "stdout"):
            with self.subTest(el_aviso_sale_por=por_donde):
                ctx = context(token="", failures_on=por_donde, results=[
                    (128, "fatal: couldn't find remote ref refs/heads/main")])
                step_branch_and_remote(ctx)
                self.assertFalse(ctx.remote_exists)
                ctx = context(token="", failures_on=por_donde, results=[
                    (128, "fatal: mismatched algorithms: client sha1; "
                          "server sha256")])
                with self.assertRaises(StepError) as cm:
                    step_branch_and_remote(ctx)
                self.assertIn("GitHub usa SHA-256 y el de tu carpeta SHA-1",
                              str(cm.exception))

    def test_a_branch_that_does_not_exist_is_still_a_first_publication(self):
        bare = self.github(fmt=SHA1, license=False)
        proj = self.folder()
        r = self.publish(proj, bare, Spy(True))
        self.assertEqual(r.status, "ok", r.message)
        self.assertIn("La rama aún no existe en GitHub", self.console())

    def test_a_repository_that_does_not_exist(self):
        proj = self.folder()
        antes = git(proj, "rev-parse", "HEAD").strip()
        # Una ruta suelta que no existe ni siquiera pasa del formulario: con
        # file:// llega a git, como una URL de GitHub mal escrita.
        no_existe = (self.tmp / "no-existe.git").as_uri()
        r = self.publish(proj, no_existe, Spy(True))
        self.assertEqual(r.status, "error")
        self.assertIn("no existe", r.message)
        self.assertIn("Crear repositorio nuevo", r.message)
        self.assertEqual(git(proj, "rev-parse", "HEAD").strip(), antes)


class MessageTests(unittest.TestCase):

    def test_the_users_push_output_is_not_a_format_problem_by_itself(self):
        """Por https, con algo ya en GitHub, git no dice nada del formato:
        solo «fetch first». Con la 3.9.7 ese push ya no llega a intentarse
        (el fetch de antes lo para); si saliera, sería de verdad que alguien
        subió algo entre medias."""
        self.assertIn("alguien más", push_error_message(USER_PUSH.lower()))

    def test_the_push_explanation_counts_from_either_output(self):
        """Como al traer: git cuenta sus fallos por la salida de error, y se
        mira también la normal, por si acaso."""
        from tests.test_auth import context
        for por_donde in ("stderr", "stdout"):
            with self.subTest(el_aviso_sale_por=por_donde):
                ctx = context(token="", failures_on=por_donde,
                              results=[(1, USER_PUSH)])
                ctx.remote_exists = True
                with self.assertRaises(StepError) as cm:
                    step_push(ctx)
                self.assertEqual(str(cm.exception),
                                 push_error_message(USER_PUSH.lower()))

    def test_a_push_refused_for_the_format(self):
        texto = ("fatal: mismatched algorithms: client sha1; server sha256\n"
                 "fatal: the receiving end does not support this "
                 "repository's hash algorithm")
        mensaje = push_error_message(texto)
        self.assertIn("SHA-256", mensaje)
        self.assertIn("convertir", mensaje)
        self.assertNotIn("alguien más", mensaje)

    def test_pushes_refused_by_a_rule_of_the_repository(self):
        casos = {
            "protected branch hook declined": ("protegida",
                                               "remote: error: GH006: "
                                               "Protected branch update "
                                               "failed for refs/heads/main."),
            "push declined due to email privacy restrictions": (
                "correo privado",
                "remote: error: GH007: Your push would publish a private "
                "email address."),
            "push declined due to repository rule violations": (
                "clave o un token",
                "remote: - GITHUB PUSH PROTECTION\nremote: Push cannot "
                "contain secrets"),
        }
        for motivo, (esperado, remoto) in casos.items():
            with self.subTest(motivo=motivo):
                texto = (f"{remoto}\n ! [remote rejected] main -> main "
                         f"({motivo})\nerror: failed to push some refs")
                mensaje = push_error_message(texto.lower())
                self.assertIn(esperado, mensaje)
                self.assertNotIn("alguien más", mensaje)

    def test_any_other_rule_shows_its_reason(self):
        texto = ("remote: error: GH013: Repository rule violations found for "
                 "refs/heads/main.\nremote: - Changes must be made through a "
                 "pull request.\n ! [remote rejected] main -> main (push "
                 "declined due to repository rule violations)")
        mensaje = push_error_message(texto.lower())
        self.assertIn("push declined due to repository rule violations",
                      mensaje)
        self.assertNotIn("clave o un token", mensaje)
        self.assertEqual(remote_rejection(" ! [remote rejected] main -> main "
                                          "(pre-receive hook declined)"),
                         "pre-receive hook declined")
        self.assertEqual(remote_rejection(USER_PUSH.lower()), "")

    def test_fetch_failures(self):
        self.assertEqual(fetch_error_message(
            "fatal: couldn't find remote ref refs/heads/main"), "")
        self.assertIn("GitHub usa SHA-256 y el de tu carpeta SHA-1",
                      fetch_error_message(USER_FETCH))
        self.assertIn("credenciales", fetch_error_message(
            "fatal: authentication failed for 'https://github.com/a/b/'"))
        self.assertIn("no existe", fetch_error_message(
            "remote: repository not found."))
        self.assertIn("conectar", fetch_error_message(
            "fatal: unable to access: could not resolve host: github.com"))
        self.assertIn("ritmo", fetch_error_message(
            "error: the requested url returned error: 429"))
        self.assertIn("Revisa la consola", fetch_error_message(""))


class CommandLineTests(unittest.TestCase):

    def mismatch(self):
        return FormatMismatch(folder="/tmp/p", url="https://github.com/a/b",
                              local=SHA1, remote=SHA256)

    def ask(self, assume_yes, respuesta=""):
        from gitpush_studio import cli
        dichos = []
        with mock.patch.object(cli, "_say",
                               lambda prefijo, texto: dichos.append(texto)), \
                mock.patch("builtins.input", lambda *a: respuesta):
            callbacks = cli._make_callbacks(PublishJob(folder="/tmp/p",
                                                       url="u"),
                                            assume_yes, False)
            return callbacks.ask_convert(self.mismatch()), dichos

    def test_the_terminal_asks_and_explains(self):
        si, dichos = self.ask(False, "s")
        self.assertTrue(si)
        self.assertTrue(any("ningún archivo se toca" in d for d in dichos))
        self.assertFalse(self.ask(False, "")[0])
        self.assertFalse(self.ask(False, "n")[0])

    def test_with_yes_it_converts_and_says_so(self):
        si, dichos = self.ask(True)
        self.assertTrue(si)
        self.assertTrue(any("--yes" in d for d in dichos))


@unittest.skipUnless(HAVE_GIT, "git no disponible")
class PullAndReleaseTests(PublishCase):

    def test_pulling_from_a_repository_of_the_other_format(self):
        bare = self.github()
        proj = self.folder()
        f = sync.fetch_branch(objectformat_git(), str(proj), bare, "main")
        self.assertFalse(f.missing)
        self.assertIn("SHA-256", f.error)
        self.assertIn("Clonar", f.error)
        self.assertEqual(git(proj, "for-each-ref", "refs/gitpush/"), "")

    def test_checking_and_pulling_undo_a_conversion_cut_halfway(self):
        bare = self.github(fmt=SHA1, license=False)
        proj = self.folder()
        git(proj, "push", "-q", bare, "main:main")
        crash_halfway(proj)
        informe = sync.inspect(str(proj), bare, "main")
        self.assertEqual(informe.error, "")
        self.assertEqual(git(proj, "rev-parse", "--show-object-format"
                             ).strip(), SHA1)
        crash_halfway(proj)
        hecho = sync.apply(str(proj), bare, "main")
        self.assertEqual(hecho.status, "ok", hecho.message)
        self.assertEqual(list((proj / ".git").glob("gitpush-formato-*")), [])

    def test_pulling_without_access_does_not_suggest_cloning(self):
        bare = self.github(fmt=SHA1)
        proj = self.folder()
        with failing_git(["fetch"], code=128,
                         stderr="fatal: Authentication failed for 'x'"):
            f = sync.fetch_branch(objectformat_git(), str(proj), bare, "main")
        self.assertIn("credenciales", f.error)
        self.assertNotIn("Clonar", f.error)

    def test_a_release_explains_the_format_instead_of_publish_first(self):
        bare = self.github()
        proj = self.folder()
        git(proj, "remote", "add", "origin", bare)
        llamadas = []

        def api(*args, **kw):
            llamadas.append(args)
            return 201, {}
        with mock.patch.object(github, "api", api):
            r = release.create_release(str(proj), bare, "ana", "proj", "tok",
                                       "v1.0.0")
        self.assertEqual(r.status, "error")
        self.assertIn("SHA-256", r.message)
        self.assertIn("convertir", r.message)
        self.assertEqual(llamadas, [])
        self.assertEqual(release.list_tags(str(proj)), [])

    def test_a_release_without_network_says_so(self):
        bare = self.github(fmt=SHA1, license=False)
        proj = self.folder()
        git(proj, "remote", "add", "origin", bare)
        git(proj, "push", "-q", "origin", "main")
        sin_red = "fatal: unable to access 'x': Could not resolve host: x"
        with failing_git(["fetch", "--no-tags", "origin"], code=128,
                         stderr=sin_red), \
                mock.patch.object(github, "api", lambda *a, **kw: (201, {})):
            r = release.create_release(str(proj), bare, "ana", "proj", "tok",
                                       "v1.0.0")
        self.assertEqual(r.status, "error")
        self.assertIn("No pude conectar", r.message)
        self.assertNotIn("aún no tiene tu última versión", r.message)


def crash_halfway(proj):
    """Deja una conversión a SHA-256 cortada a mitad del cambio de piezas,
    como un corte de luz (nada la deshace)."""
    from gitpush_studio.core import convertformat
    from gitpush_studio.core.git import Git

    class Killed(BaseException):
        pass
    real = convertformat._move
    cuenta = [0]

    def mueve(src, dst):
        cuenta[0] += 1
        if cuenta[0] == 3:
            raise Killed()
        real(src, dst)

    def sin_deshacer(state, gd, journal=None):
        raise Killed()
    with mock.patch.multiple(convertformat, _move=mueve, _undo=sin_deshacer):
        try:
            convertformat.convert(Git(), str(proj), SHA256)
        except Killed:
            return
    raise AssertionError("la conversión no llegó al corte")


def objectformat_git():
    from gitpush_studio.core.git import Git
    return Git()


if __name__ == "__main__":
    unittest.main()
