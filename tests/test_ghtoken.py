# -*- coding: utf-8 -*-
"""El token de GitHub: su forma, lo que contesta GitHub y qué se guarda.

`core.ghtoken` decide una sola cosa —«un token nuevo se guarda, salvo que
GitHub diga que no vale»— y aquí se comprueba caso por caso. Ningún
archivo de pruebas lleva un token escrito: se arman al ejecutar, con la
forma justa, para que la revisión de secretos no los confunda con uno de
verdad.
"""

import dataclasses
import string
import unittest
from typing import List, Tuple

import tests
from gitpush_studio.core import ghtoken, secrets
from gitpush_studio.core.errors import StepError
from gitpush_studio.core.ghtoken import (ACCEPTED, REJECTED, UNKNOWN,
                                         TokenCheck, check, looks_like_token,
                                         to_remember)

ALFANUMERICOS = string.ascii_letters + string.digits


def fake_token(seed: int = 1, prefix: str = "ghp_", length: int = 36) -> str:
    """Un texto con la forma de un token clásico, distinto según `seed`."""
    cuerpo = "".join(ALFANUMERICOS[(i * 7 + seed) % len(ALFANUMERICOS)]
                     for i in range(length))
    return prefix + cuerpo


def fine_grained_token(seed: int = 1) -> str:
    """Con la forma de un token de permisos detallados (github_pat_…)."""
    return ("github_pat_" + fake_token(seed, prefix="", length=22) + "_"
            + fake_token(seed + 1, prefix="", length=59))


def legacy_token(seed: int = 1) -> str:
    """Con la forma de los antiguos: 40 hexadecimales."""
    return "".join("0123456789abcdef"[(i * 5 + seed) % 16]
                   for i in range(40))


# ------------------------------------------------------------------ #
#  La forma                                                           #
# ------------------------------------------------------------------ #
class WhatLooksLikeAToken(unittest.TestCase):

    def test_the_kinds_github_gives_out(self):
        for prefijo in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_"):
            with self.subTest(prefijo=prefijo):
                self.assertTrue(looks_like_token(fake_token(prefix=prefijo)))
        self.assertTrue(looks_like_token(fine_grained_token()))
        self.assertTrue(looks_like_token(legacy_token()))

    def test_a_longer_token_still_counts(self):
        """GitHub avisa de que sus tokens pueden crecer."""
        self.assertTrue(looks_like_token(fake_token(length=80)))

    def test_what_is_pasted_by_mistake_does_not(self):
        """Un usuario, una URL, una contraseña: ni se comprueban con
        GitHub ni se guardan sin comprobar."""
        no_son = ["", "JoelPasapera", "https://github.com/ana/app.git",
                  "MiClave-2024!", "ghp_corto", "ghp_" + "a" * 20,
                  fake_token() + " ", " " + fake_token(),
                  fake_token()[:20] + " " + fake_token()[20:],
                  fake_token(prefix="ghx_"), legacy_token().upper(),
                  legacy_token()[:39], "github_pat_corto"]
        for texto in no_son:
            with self.subTest(texto=texto):
                self.assertFalse(looks_like_token(texto))

    def test_nothing_at_all_is_not_a_token(self):
        self.assertFalse(looks_like_token(None))


# ------------------------------------------------------------------ #
#  Lo que contesta GitHub                                             #
# ------------------------------------------------------------------ #
class AskingGitHub(unittest.TestCase):
    """`check` separa «no vale» de «no he podido preguntar»."""

    def answering(self, codigo: int, cuerpo: object,
                  pedidas: List[Tuple[str, str, str]]) -> object:
        def api(metodo: str, ruta: str, token: str = "",
                **resto: object) -> Tuple[int, object]:
            pedidas.append((metodo, ruta, token))
            return codigo, cuerpo
        return api

    def test_a_token_github_accepts_says_whose_it_is(self):
        pedidas: List[Tuple[str, str, str]] = []
        token = fake_token()
        respuesta = check(token, api=self.answering(
            200, {"login": "JoelPasapera"}, pedidas))
        self.assertEqual(respuesta, TokenCheck(ACCEPTED, login="JoelPasapera"))
        self.assertEqual(pedidas, [("GET", "/user", token)])

    def test_a_token_github_rejects_is_rejected(self):
        respuesta = check(fake_token(), api=self.answering(
            401, {"message": "Bad credentials"}, []))
        self.assertEqual(respuesta, TokenCheck(REJECTED))

    def test_any_other_answer_is_not_knowing(self):
        casos = [(403, {"message": "Forbidden"}),
                 (500, {}),
                 (200, {}),                   # sin cuenta
                 (200, {"login": ""}),
                 (200, {"login": 7}),
                 (200, ["no", "es", "un", "objeto"])]
        for codigo, cuerpo in casos:
            with self.subTest(codigo=codigo, cuerpo=cuerpo):
                respuesta = check(fake_token(),
                                  api=self.answering(codigo, cuerpo, []))
                self.assertEqual(respuesta.verdict, UNKNOWN)
                self.assertEqual(respuesta.login, "")
                self.assertEqual(respuesta.reason,
                                 f"GitHub respondió {codigo}.")

    def test_without_connection_it_is_not_knowing_and_says_why(self):
        sin_red = "No pude conectar con GitHub (URLError). Revisa tu conexión."

        def api(*args: object, **kwargs: object) -> Tuple[int, object]:
            raise StepError(sin_red)
        respuesta = check(fake_token(), api=api)
        self.assertEqual(respuesta, TokenCheck(UNKNOWN, reason=sin_red))

    def test_an_answer_cannot_be_changed_afterwards(self):
        """La ventana guarda lo que contestó GitHub para no volver a
        preguntar. Nadie puede convertir después un «rechazado» en un
        «aceptado» (y que se guarde un token que no vale)."""
        respuesta = check(fake_token(), api=self.answering(401, {}, []))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            respuesta.verdict = ACCEPTED
        with self.assertRaises(dataclasses.FrozenInstanceError):
            respuesta.login = "otra-cuenta"
        self.assertEqual(respuesta, TokenCheck(REJECTED))

    def test_by_default_it_asks_the_real_api_looked_up_when_called(self):
        """Se busca `github.api` al llamar (no al importar): así una
        prueba, o un cambio de servidor, la puede sustituir."""
        pedidas: List[Tuple[str, str, str]] = []
        original = ghtoken.github.api
        ghtoken.github.api = self.answering(200, {"login": "ana"}, pedidas)
        try:
            self.assertEqual(check(fake_token()).login, "ana")
        finally:
            ghtoken.github.api = original
        self.assertEqual(len(pedidas), 1)


# ------------------------------------------------------------------ #
#  Qué se guarda                                                      #
# ------------------------------------------------------------------ #
class WhatGetsRemembered(unittest.TestCase):

    def setUp(self) -> None:
        self.viejo = fake_token(1)
        self.nuevo = fake_token(2)

    def test_an_empty_field_never_erases_the_saved_token(self):
        for vacio in ("", "   ", None):
            with self.subTest(vacio=vacio):
                self.assertEqual(to_remember(self.viejo, vacio, None), "")
                self.assertEqual(to_remember(
                    self.viejo, vacio, TokenCheck(ACCEPTED, "ana")), "")

    def test_the_same_token_is_not_saved_again(self):
        self.assertEqual(to_remember(self.viejo, self.viejo, None), "")
        self.assertEqual(to_remember(self.viejo, f"  {self.viejo}\n",
                                     TokenCheck(ACCEPTED, "ana")), "")
        self.assertEqual(to_remember(f"{self.viejo}\n", self.viejo, None),
                         "")

    def test_a_new_token_github_accepts_is_saved(self):
        self.assertEqual(to_remember(self.viejo, self.nuevo,
                                     TokenCheck(ACCEPTED, "ana")), self.nuevo)
        self.assertEqual(to_remember("", self.nuevo,
                                     TokenCheck(ACCEPTED, "ana")), self.nuevo)

    def test_spaces_around_what_was_pasted_are_not_saved(self):
        self.assertEqual(to_remember(self.viejo, f"\t{self.nuevo} \n",
                                     TokenCheck(ACCEPTED, "ana")), self.nuevo)

    def test_what_github_rejects_is_never_saved(self):
        self.assertEqual(to_remember(self.viejo, self.nuevo,
                                     TokenCheck(REJECTED)), "")
        self.assertEqual(to_remember("", self.nuevo, TokenCheck(REJECTED)),
                         "")

    def test_not_knowing_is_not_a_no_for_something_shaped_like_a_token(self):
        for respuesta in (None, TokenCheck(UNKNOWN, reason="sin conexión")):
            with self.subTest(respuesta=respuesta):
                self.assertEqual(
                    to_remember(self.viejo, self.nuevo, respuesta),
                    self.nuevo)

    def test_unchecked_text_without_the_shape_is_not_saved(self):
        for texto in ("JoelPasapera", "MiClave-2024!", "ghp_corto"):
            for respuesta in (None, TokenCheck(UNKNOWN)):
                with self.subTest(texto=texto, respuesta=respuesta):
                    self.assertEqual(
                        to_remember(self.viejo, texto, respuesta), "")

    def test_what_github_accepts_counts_whatever_its_shape(self):
        """GitHub manda: si acepta algo con una forma que aún no conocemos
        (un token de un tipo nuevo), se guarda."""
        raro = "tokendeuntiponuevo"
        self.assertEqual(to_remember(self.viejo, raro,
                                     TokenCheck(ACCEPTED, "ana")), raro)


# ------------------------------------------------------------------ #
#  Las pruebas no tocan el llavero de verdad                          #
# ------------------------------------------------------------------ #
class TheTestsNeverTouchTheRealKeychain(unittest.TestCase):

    def test_tokens_saved_by_the_tests_go_to_an_entry_of_their_own(self):
        """En macOS y Linux el token vive en el llavero del sistema bajo
        un nombre fijo: si las pruebas guardaran ahí, el token de quien
        las ejecuta quedaría sustituido por uno falso."""
        self.assertEqual(tests.REAL_KEYCHAIN_SERVICE, "GitPush Studio")
        self.assertNotEqual(secrets.SERVICE, tests.REAL_KEYCHAIN_SERVICE)
        self.assertIn("pruebas", secrets.SERVICE)


if __name__ == "__main__":
    unittest.main()
