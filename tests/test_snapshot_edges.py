# -*- coding: utf-8 -*-
"""Instantáneas: lo que solo se nota cuando algo del camino falla.

Las pruebas de `test_snapshot.py` cuentan lo que hace una descarga. Estas
vigilan los detalles que se podían quitar del código sin que ninguna de
aquellas se enterase: una carpeta que no se crea, un archivo temporal que
se queda, un aviso que dice lo contrario, una comprobación que en Linux
sobra y en Windows no… Cada una apunta a una línea concreta de
`snapshot.py`.
"""

import errno
import io
import os
import shutil
import stat
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple
from unittest import mock

from tests.test_snapshot import PREFIJO, RespuestaFalsa, hacer_tar

from gitpush_studio.core import snapshot

# (nombre dentro del repositorio, contenido). Sin contenido es una carpeta.
Miembro = Tuple[str, Optional[str]]
# Lo que recibe quien abre una URL: (url, cabeceras, espera máxima).
Abridor = Callable[[str, dict, float], RespuestaFalsa]
# Lo que devuelve un intento de descarga (ver `snapshot._intentar`).
Intento = Tuple[str, str, bool, bool, float]

DESTINO_OCUPADO = ("la carpeta de destino dejó de estar vacía mientras se "
                   "descargaba; no la toco")
SIN_ESPACIO = "No hay espacio (o permiso) para guardar la instantánea."
FRENA = "GitHub pidió bajar el ritmo (demasiadas descargas seguidas)."


def archive(destino: Path, miembros: Sequence[Miembro]) -> Path:
    """Un .tar.gz como el de GitHub, también con entradas de carpeta.

    Todo cuelga de la carpeta de arriba que pone GitHub. El miembro de
    nombre vacío es esa misma carpeta.
    """
    with tarfile.open(destino, "w:gz") as tar:
        for nombre, contenido in miembros:
            ruta = f"{PREFIJO}/{nombre}" if nombre else PREFIJO
            info = tarfile.TarInfo(ruta)
            if contenido is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
                continue
            datos = contenido.encode("utf-8")
            info.size = len(datos)
            tar.addfile(info, io.BytesIO(datos))
    return destino


def rename_like_windows(origen: str, destino: str) -> None:
    """`os.rename` portándose como en Windows: si en el destino hay algo,
    se niega aunque sea una carpeta vacía.

    Linux y macOS sustituyen una carpeta vacía sin protestar, así que
    allí no se nota si el código la quitó antes de renombrar o no. Con
    esto se nota en cualquier sistema.
    """
    if os.path.lexists(destino):
        raise FileExistsError(errno.EEXIST, "Ya existe", os.fspath(destino))
    os.rename(origen, destino)


def failure(codigo: int, de_windows: int = 0) -> OSError:
    """Un fallo de disco con ese `errno` y, si se da, con el código propio
    de Windows (que en los demás sistemas no existe)."""
    error = OSError(codigo, os.strerror(codigo))
    if de_windows:
        error.winerror = de_windows
    return error


def answering(*respuestas: object) -> Abridor:
    """Un abridor de URLs que da esas respuestas en orden: los bytes se
    sirven, las excepciones se lanzan."""
    pendientes = list(respuestas)

    def abrir(url: str, cabeceras: dict, espera: float) -> RespuestaFalsa:
        respuesta = pendientes.pop(0)
        if isinstance(respuesta, BaseException):
            raise respuesta
        assert isinstance(respuesta, bytes)
        return RespuestaFalsa(respuesta)
    return abrir


def http_error(codigo: int, cabeceras: Optional[dict] = None,
               cuerpo: Optional[io.BytesIO] = None) -> urllib.error.HTTPError:
    """La respuesta de error que daría GitHub con ese código."""
    return urllib.error.HTTPError("https://ejemplo.invalid/x", codigo,
                                  "error", cabeceras or {}, cuerpo)


class InATemporaryFolder(unittest.TestCase):
    """Una carpeta de trabajo que se borra al acabar, el sitio donde iría
    la instantánea y un repositorio de un solo archivo para bajar."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.destino = self.tmp / "proj"
        self.datos = hacer_tar(self.tmp / "origen.tar.gz",
                               [("a.txt", "A\n")]).read_bytes()

    def abrir(self, url: str, cabeceras: dict, espera: float
              ) -> RespuestaFalsa:
        """La descarga que siempre sale bien."""
        return RespuestaFalsa(self.datos)


# ------------------------------------------------------------------ #
#  Detener                                                            #
# ------------------------------------------------------------------ #
class CountedAnswer(RespuestaFalsa):
    """Una respuesta que apunta cuántas veces se le pidió un trozo."""

    def __init__(self, datos: bytes) -> None:
        super().__init__(datos)
        self.lecturas = 0

    def read(self, cuanto: Optional[int] = -1) -> bytes:
        self.lecturas += 1
        return super().read(cuanto)


class StoppingADownload(InATemporaryFolder):
    """«Detener» corta la descarga en el acto: no se sigue bajando un
    archivo que ya no se quiere."""

    def download(self, respuesta: CountedAnswer,
                 parar: Callable[[], bool]) -> Path:
        guardado = self.tmp / "bajada.tar.gz"
        with self.assertRaises(InterruptedError):
            snapshot.download(
                "https://ejemplo.invalid/x", {}, guardado,
                opener=lambda url, cabeceras, espera: respuesta,
                should_stop=parar)
        return guardado

    def test_stopped_before_starting_not_one_byte_is_read(self) -> None:
        respuesta = CountedAnswer(b"x" * 10)
        guardado = self.download(respuesta, lambda: True)
        self.assertEqual(respuesta.lecturas, 0)
        self.assertEqual(guardado.read_bytes(), b"")

    def test_stopped_halfway_it_ends_with_the_chunk_in_hand(self) -> None:
        respuesta = CountedAnswer(b"x" * (3 * snapshot.CHUNK))
        consultas: List[bool] = []

        def parar_a_la_segunda() -> bool:
            consultas.append(True)
            return len(consultas) >= 2
        guardado = self.download(respuesta, parar_a_la_segunda)
        self.assertEqual(respuesta.lecturas, 1)
        self.assertEqual(guardado.stat().st_size, snapshot.CHUNK)


# ------------------------------------------------------------------ #
#  Extraer                                                            #
# ------------------------------------------------------------------ #
class WhatAnArchiveMayBring(InATemporaryFolder):
    """Carpetas vacías, carpetas sin entrada propia, un repositorio sin
    nada: la extracción deja lo que dice el archivo, ni más ni menos."""

    def test_an_empty_repository_still_gets_its_folder(self) -> None:
        tar = archive(self.tmp / "vacio.tar.gz", [("", None)])
        destino = self.tmp / "no" / "estaban" / "proj"
        self.assertEqual(snapshot.extract(tar, destino), (0, 0))
        self.assertEqual(list(destino.iterdir()), [])

    def test_empty_folders_come_too_in_whatever_order(self) -> None:
        tar = archive(self.tmp / "carpetas.tar.gz", [
            ("", None),
            ("vacia/dentro", None),          # sin entrada para «vacia»
            ("docs/leeme.txt", "L\n"),
            ("docs", None),                  # su entrada llega después
        ])
        self.assertEqual(snapshot.extract(tar, self.destino), (1, 0))
        dentro = self.destino / "vacia" / "dentro"
        self.assertTrue(dentro.is_dir())
        self.assertEqual(list(dentro.iterdir()), [])
        self.assertEqual((self.destino / "docs" / "leeme.txt")
                         .read_text("utf-8"), "L\n")

    def test_a_file_many_folders_deep_needs_no_folder_entries(self) -> None:
        tar = archive(self.tmp / "hondo.tar.gz", [("a/b/c/d.txt", "D\n")])
        self.assertEqual(snapshot.extract(tar, self.destino), (1, 0))
        self.assertEqual((self.destino / "a" / "b" / "c" / "d.txt")
                         .read_text("utf-8"), "D\n")


class NamesThisSystemCannotCreate(unittest.TestCase):
    """Un nombre imposible se salta; un disco que falla, no: una
    instantánea a medias no puede darse por buena."""

    SISTEMAS = ("nt", "posix")
    # El código con el que Windows dice «ese nombre no vale».
    NOMBRE_NO_VALIDO = 123
    ACCESO_DENEGADO = 5

    def is_name_error(self, sistema: str, error: OSError) -> bool:
        with mock.patch.object(snapshot.os, "name", sistema):
            return snapshot._is_name_error(error)

    def test_a_name_problem_is_one_on_every_system(self) -> None:
        del_nombre = (errno.EINVAL, errno.ENAMETOOLONG, errno.EILSEQ,
                      errno.EEXIST, errno.ENOTDIR, errno.EISDIR)
        for sistema in self.SISTEMAS:
            for codigo in del_nombre:
                with self.subTest(sistema=sistema, codigo=codigo):
                    self.assertIs(
                        self.is_name_error(sistema, failure(codigo)), True)

    def test_a_disk_that_fails_is_never_taken_for_a_name(self) -> None:
        del_disco = (errno.ENOSPC, errno.EROFS, errno.EIO, errno.EACCES,
                     errno.ENOENT)
        for sistema in self.SISTEMAS:
            for codigo in del_disco:
                with self.subTest(sistema=sistema, codigo=codigo):
                    self.assertIs(
                        self.is_name_error(sistema, failure(codigo)), False)

    def test_windows_own_code_for_a_bad_name_counts_on_windows(self) -> None:
        error = failure(errno.ENOENT, de_windows=self.NOMBRE_NO_VALIDO)
        self.assertIs(self.is_name_error("nt", error), True)

    def test_that_code_means_nothing_anywhere_else(self) -> None:
        error = failure(errno.ENOENT, de_windows=self.NOMBRE_NO_VALIDO)
        self.assertIs(self.is_name_error("posix", error), False)

    def test_any_other_windows_code_is_not_a_name_problem(self) -> None:
        error = failure(errno.EACCES, de_windows=self.ACCESO_DENEGADO)
        self.assertIs(self.is_name_error("nt", error), False)


# ------------------------------------------------------------------ #
#  Borrar lo temporal y poner en su sitio                             #
# ------------------------------------------------------------------ #
class RemovingOurTemporaryFolder(InATemporaryFolder):
    """La carpeta temporal de una descarga se borra entera, también con
    archivos de solo lectura (así deja git sus paquetes en Windows)."""

    def setUp(self) -> None:
        super().setUp()
        self.carpeta = self.tmp / ".proj.descargando-abc"
        self.carpeta.mkdir()
        self.terco = self.carpeta / "paquete.pack"
        self.terco.write_bytes(b"datos")

    def test_what_resists_is_made_writable_before_the_second_try(self) -> None:
        os.chmod(self.terco, stat.S_IREAD)
        real = os.unlink
        negado: List[bool] = []
        permisos_al_reintentar: List[int] = []

        def unlink(ruta: str, *a: object, **kw: object) -> None:
            if os.path.basename(os.fspath(ruta)) != self.terco.name:
                real(ruta, *a, **kw)
                return
            if not negado:
                negado.append(True)
                raise PermissionError(errno.EACCES, "Acceso denegado")
            permisos_al_reintentar.append(
                stat.S_IMODE(os.stat(self.terco).st_mode))
            real(ruta, *a, **kw)
        with mock.patch.object(os, "unlink", unlink):
            snapshot.remove_tree(self.carpeta)
        self.assertEqual(len(permisos_al_reintentar), 1)
        self.assertTrue(permisos_al_reintentar[0] & stat.S_IWRITE,
                        "se reintentó sin quitarle el «solo lectura»")
        self.assertFalse(self.carpeta.exists())


class PuttingTheFolderInItsPlace(InATemporaryFolder):
    """La carpeta descargada entra en su sitio solo si el sitio está
    libre (o hay una carpeta vacía). Lo que haya allí no se toca."""

    def setUp(self) -> None:
        super().setUp()
        self.nueva = self.tmp / ".proj.descargando-abc"
        self.nueva.mkdir()
        (self.nueva / "a.txt").write_text("A\n", encoding="utf-8")

    def test_an_empty_folder_is_used_even_where_renaming_onto_it_fails(
            self) -> None:
        self.destino.mkdir()
        with mock.patch.object(snapshot, "_rename", rename_like_windows):
            snapshot.put_in_place(self.nueva, self.destino)
        self.assertEqual((self.destino / "a.txt").read_text("utf-8"), "A\n")
        self.assertFalse(self.nueva.exists())

    def test_a_place_taken_during_the_rename_is_reported_as_taken(
            self) -> None:
        def ocupar_y_fallar(origen: str, destino: str) -> None:
            Path(destino).write_text("MÍO\n", encoding="utf-8")
            raise OSError(errno.ENOTDIR, "No es una carpeta")
        with mock.patch.object(snapshot, "_rename", ocupar_y_fallar):
            with self.assertRaises(snapshot.DestinoOcupado):
                snapshot.put_in_place(self.nueva, self.destino)
        self.assertEqual(self.destino.read_text("utf-8"), "MÍO\n")
        self.assertEqual((self.nueva / "a.txt").read_text("utf-8"), "A\n")

    def test_a_link_to_nowhere_also_takes_the_place(self) -> None:
        # Destino relativo: así `readlink` devuelve lo mismo en todos los
        # sistemas (a una ruta absoluta, Windows le pone un prefijo).
        try:
            os.symlink("no-existe", self.destino)
        except (OSError, NotImplementedError):
            self.skipTest("este sistema no deja crear enlaces")
        with self.assertRaises(snapshot.DestinoOcupado):
            snapshot.put_in_place(self.nueva, self.destino)
        self.assertTrue(self.destino.is_symlink())
        self.assertEqual(os.readlink(self.destino), "no-existe")
        self.assertEqual((self.nueva / "a.txt").read_text("utf-8"), "A\n")


# ------------------------------------------------------------------ #
#  El archivo de la descarga                                          #
# ------------------------------------------------------------------ #
class DownloadFile:
    """El archivo temporal donde se guarda una descarga, tal como se
    creó: para comprobar después que se cerró y se borró."""

    def __init__(self, descriptor: int, ruta: str) -> None:
        self.descriptor = descriptor
        self.ruta = ruta
        creado = os.fstat(descriptor)
        self.identidad = (creado.st_dev, creado.st_ino)

    def still_open(self) -> bool:
        """¿Sigue abierto ESE archivo con ese número? Un número ya
        cerrado puede haberse vuelto a usar para otro archivo: no cuenta.
        """
        try:
            ahora = os.fstat(self.descriptor)
        except OSError:
            return False
        return (ahora.st_dev, ahora.st_ino) == self.identidad


class WhereTheDownloadIsKept(InATemporaryFolder):
    """La descarga se guarda en un archivo temporal del sistema y se
    extrae al lado del destino. Acabe como acabe, no queda nada de eso."""

    def download_files_of(self, operar: Callable[[], object]
                          ) -> List[DownloadFile]:
        """Ejecuta `operar` y devuelve los archivos de descarga que creó."""
        real = tempfile.mkstemp
        creados: List[DownloadFile] = []

        def mkstemp(*a: object, **kw: object) -> Tuple[int, str]:
            descriptor, ruta = real(*a, **kw)
            if kw.get("prefix") == "snapshot-":
                creados.append(DownloadFile(descriptor, ruta))
            return descriptor, ruta
        with mock.patch.object(tempfile, "mkstemp", mkstemp):
            operar()
        return creados

    def fetch(self, abrir: Abridor, **opciones: object) -> str:
        estado, _, _ = snapshot.fetch_snapshot(
            "ana", "proj", self.destino, branch="main", opener=abrir,
            sleep=lambda segundos: None, **opciones)
        return estado

    def test_folders_above_the_target_are_created(self) -> None:
        self.destino = self.tmp / "no" / "estaban" / "proj"
        self.assertEqual(self.fetch(self.abrir), "ok")
        self.assertEqual((self.destino / "a.txt").read_text("utf-8"), "A\n")
        self.assertEqual([p.name for p in self.destino.parent.iterdir()],
                         ["proj"])

    def test_the_download_file_is_closed_and_removed_however_it_ends(
            self) -> None:
        finales = {
            "sale bien": lambda: self.fetch(self.abrir),
            "no existe": lambda: self.fetch(
                answering(http_error(404), http_error(404))),
            "llega roto": lambda: self.fetch(
                answering(b"no es un tar.gz", b"tampoco"), retries=0),
            "se detiene": lambda: self.fetch(
                self.abrir, should_stop=lambda: True),
        }
        for final, operar in finales.items():
            with self.subTest(final=final):
                creados = self.download_files_of(operar)
                self.assertEqual(len(creados), 1)
                self.assertFalse(os.path.exists(creados[0].ruta),
                                 "quedó el archivo de la descarga")
                self.assertFalse(creados[0].still_open(),
                                 "quedó abierto el archivo de la descarga")
                shutil.rmtree(self.destino, ignore_errors=True)


# ------------------------------------------------------------------ #
#  Lo que cuenta un intento                                           #
# ------------------------------------------------------------------ #
class WhatAnAttemptReports(InATemporaryFolder):
    """Lo que un intento cuenta a quien decide si repetirlo: (estado,
    mensaje, ¿es un «frena»?, ¿merece otro intento?, espera pedida)."""

    def attempt(self, abrir: Abridor,
                should_stop: Optional[Callable[[], bool]] = None) -> Intento:
        return snapshot._intentar("ana", "proj", self.destino, "main", "",
                                  abrir, 5, None, should_stop)

    # ---- lo que acaba ahí --------------------------------------------------
    def test_a_clean_download_has_nothing_to_add(self) -> None:
        self.assertEqual(self.attempt(self.abrir),
                         ("ok", "", False, False, 0.0))

    def test_what_was_skipped_is_counted_in_the_note(self) -> None:
        ruta = self.tmp / "con-enlace.tar.gz"
        with tarfile.open(ruta, "w:gz") as tar:
            enlace = tarfile.TarInfo(f"{PREFIJO}/atajo")
            enlace.type = tarfile.SYMTYPE
            enlace.linkname = "/etc/passwd"
            tar.addfile(enlace)
        self.datos = ruta.read_bytes()
        self.assertEqual(
            self.attempt(self.abrir),
            ("ok", "1 archivo(s) omitidos (enlaces o nombres que este "
                   "sistema no admite)", False, False, 0.0))

    def test_stopping_is_not_tried_again(self) -> None:
        self.assertEqual(self.attempt(self.abrir, should_stop=lambda: True),
                         ("fail", "descarga detenida", False, False, 0.0))

    def test_a_place_taken_meanwhile_is_not_tried_again(self) -> None:
        self.destino.mkdir()
        (self.destino / "mio.txt").write_text("MÍO\n", encoding="utf-8")
        self.assertEqual(self.attempt(self.abrir),
                         ("fail", DESTINO_OCUPADO, False, False, 0.0))
        self.assertEqual((self.destino / "mio.txt").read_text("utf-8"),
                         "MÍO\n")

    def test_a_disk_with_no_room_is_not_tried_again(self) -> None:
        sin_sitio = [getattr(errno, nombre)
                     for nombre in ("ENOSPC", "EROFS", "EDQUOT")
                     if hasattr(errno, nombre)]
        self.assertIn(errno.ENOSPC, sin_sitio)
        for codigo in sin_sitio:
            with self.subTest(codigo=codigo):
                with mock.patch.object(snapshot, "download",
                                       side_effect=failure(codigo)):
                    self.assertEqual(
                        self.attempt(self.abrir),
                        ("fail", SIN_ESPACIO, False, False, 0.0))

    # ---- lo que merece otro intento ----------------------------------------
    def test_a_network_cut_deserves_another_try_and_is_no_slow_down(
            self) -> None:
        corte = ConnectionResetError(errno.ECONNRESET, "corte")
        estado, mensaje, frena, otra_vez, espera = self.attempt(
            answering(corte, corte))
        self.assertEqual(estado, "fail")
        self.assertIn("ConnectionResetError", mensaje)
        self.assertEqual((frena, otra_vez, espera), (False, True, 0.0))

    def test_a_broken_archive_deserves_another_try_too(self) -> None:
        estado, mensaje, frena, otra_vez, espera = self.attempt(
            answering(b"no es un tar.gz", b"tampoco"))
        self.assertEqual(estado, "fail")
        self.assertTrue(mensaje)
        self.assertEqual((frena, otra_vez, espera), (False, True, 0.0))

    def test_a_slow_down_says_so_and_for_how_long(self) -> None:
        frena = http_error(429, {"Retry-After": "7"})
        otro = http_error(429, {"Retry-After": "7"})
        self.assertEqual(self.attempt(answering(frena, otro)),
                         ("fail", FRENA, True, True, 7.0))

    def test_the_queue_is_only_slowed_by_a_slow_down(self) -> None:
        """Un corte de red se reintenta, pero no frena las demás
        descargas: eso solo lo hace un «429»."""
        corte = ConnectionResetError(errno.ECONNRESET, "corte")
        avisos: List[Tuple[float, bool]] = []
        estado, _, error = snapshot.fetch_snapshot(
            "ana", "proj", self.destino, branch="main",
            opener=answering(corte, corte, self.datos),
            on_retry=lambda espera, frena, error: avisos.append(
                (espera, frena)),
            sleep=lambda segundos: None)
        self.assertEqual(estado, "ok", error)
        self.assertEqual(avisos, [(3, False)])

    # ---- las respuestas de error -------------------------------------------
    def test_an_error_answer_is_closed(self) -> None:
        """Una respuesta de error trae su conexión abierta: hay que
        cerrarla, o se queda así hasta que Python la recoja."""
        cuerpo = io.BytesIO(b"no encontrado")
        respuesta = http_error(404, cuerpo=cuerpo)
        self.attempt(answering(respuesta, http_error(404)))
        self.assertTrue(cuerpo.closed)
        # `respuesta` sigue viva hasta aquí a propósito: si se soltara
        # antes, Python cerraría el cuerpo al recogerla y la prueba no
        # distinguiría quién lo cerró.
        self.assertEqual(respuesta.code, 404)

    def test_every_answer_has_its_explanation(self) -> None:
        sin_acceso = ("GitHub no dio acceso al archivo (¿repositorio "
                      "privado sin token, o token sin permisos?).")
        esperado = {
            401: sin_acceso,
            403: sin_acceso,
            404: "No encontré el repositorio o la rama indicada.",
            429: FRENA,
            500: "GitHub respondió 500.",
            418: "GitHub respondió 418.",
        }
        for codigo, mensaje in esperado.items():
            with self.subTest(codigo=codigo):
                self.assertEqual(snapshot._http_error(codigo), mensaje)


# ------------------------------------------------------------------ #
#  Poner al día                                                       #
# ------------------------------------------------------------------ #
class PuttingThePreviousVersionBack(InATemporaryFolder):
    """Si la versión nueva no llega a bajarse, la anterior vuelve a su
    sitio."""

    def test_an_empty_folder_left_there_meanwhile_does_not_keep_it_out(
            self) -> None:
        estado, _, error = snapshot.fetch_snapshot(
            "ana", "proj", self.destino, branch="main", opener=self.abrir,
            sha="SHA1")
        self.assertEqual(estado, "ok", error)

        def crear_la_carpeta_y_fallar(url: str, cabeceras: dict,
                                      espera: float) -> RespuestaFalsa:
            # La anterior ya está apartada; alguien vuelve a crear la
            # carpeta (vacía) antes de que la descarga falle.
            self.destino.mkdir(exist_ok=True)
            raise http_error(404)
        with mock.patch.object(snapshot, "_rename", rename_like_windows):
            estado, _, mensaje = snapshot.update_snapshot(
                "ana", "proj", self.destino, branch="main",
                sha_remoto="SHA2", opener=crear_la_carpeta_y_fallar)
        self.assertEqual(estado, "fail")
        self.assertEqual(mensaje,
                         "No encontré el repositorio o la rama indicada.")
        self.assertEqual((self.destino / "a.txt").read_text("utf-8"), "A\n")
        self.assertEqual(snapshot.read_marker(self.destino).get("sha"),
                         "SHA1")
        self.assertEqual([p.name for p in self.tmp.iterdir()
                          if ".anterior-" in p.name], [])


if __name__ == "__main__":
    unittest.main()
