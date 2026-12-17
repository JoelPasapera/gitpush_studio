# -*- coding: utf-8 -*-
"""GitHub y la carpeta usan formatos distintos (SHA-1 / SHA-256): ¿convierto?

Pausa la publicación hasta decidir (ver `core.objectformat` y
`core.convertformat`). Responde True (convertir el repositorio de la
carpeta y seguir publicando) o False (no publicar nada; también al
cerrar la ventana).

La pregunta explica qué cambia y qué no antes de tocar nada: los archivos
no se tocan, el historial se conserva entero con otros identificadores y
el repositorio anterior queda guardado. Y da la salida que no convierte
nada: otro repositorio en GitHub con el formato de la carpeta.
"""

from pathlib import Path

import customtkinter as ctk

from ...core.objectformat import FormatMismatch, describe
from ..base import DecisionDialog
from ..theme import AMBER, BORDER, MUTED, PANEL, TEXT
from ..widgets import button, shorten

_URL_WIDTH = 64
_WRAP = 570


class FormatDialog(DecisionDialog):
    TITLE = "GitHub usa otro formato de repositorio"
    SIZE = (620, 470)
    MIN_SIZE = (540, 420)
    CLOSE_RESULT = False

    def __init__(self, app, mismatch: FormatMismatch, on_done,
                 label: str = ""):
        self.mismatch = mismatch
        super().__init__(app, on_done)
        f = self.fonts
        self.grid_columnconfigure(0, weight=1)
        local = describe(mismatch.local)
        remoto = describe(mismatch.remote)

        title = f"🔐  El repositorio de GitHub usa {remoto}"
        if label:
            title += f"  ·  {label}"
        ctk.CTkLabel(self, text=title, font=f.title, text_color=TEXT,
                     anchor="w").grid(row=0, column=0, sticky="ew",
                                      padx=22, pady=(18, 4))
        carpeta = Path(mismatch.folder).name or mismatch.folder
        ctk.CTkLabel(self, text=f"{shorten(mismatch.web, _URL_WIDTH)} usa "
                                f"{remoto} y el repositorio de la carpeta "
                                f"«{carpeta}» usa {local}. Son dos formas "
                                "distintas de nombrar los commits: git no "
                                "puede pasar commits de una a otra, así que "
                                "tal como está no se puede publicar.",
                     font=f.small, text_color=MUTED, justify="left",
                     wraplength=_WRAP, anchor="w"
                     ).grid(row=1, column=0, sticky="ew", padx=22)

        box = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=12,
                           border_width=1, border_color=BORDER)
        box.grid(row=2, column=0, sticky="ew", padx=22, pady=(12, 0))
        box.grid_columnconfigure(0, weight=1)
        puntos = (
            f"Para publicar, la app convierte el repositorio de la carpeta "
            f"a {remoto}:",
            "•  ningún archivo de la carpeta se toca;",
            "•  el historial se conserva entero: el mismo contenido, autores, "
            "fechas y mensajes. Cambian los identificadores de los commits y "
            "se quitan las firmas, si las había;",
            "•  el repositorio anterior queda guardado entero dentro de .git "
            "(«gitpush-respaldo-…»), por si lo necesitas.",
        )
        for fila, texto in enumerate(puntos):
            ctk.CTkLabel(box, text=texto, font=f.small,
                         text_color=TEXT if fila == 0 else MUTED,
                         justify="left", wraplength=_WRAP - 40, anchor="w"
                         ).grid(row=fila, column=0, sticky="ew", padx=14,
                                pady=(10 if fila == 0 else 2,
                                      10 if fila == len(puntos) - 1 else 2))

        ctk.CTkLabel(self, text="Otra salida, sin convertir nada: crea otro "
                                f"repositorio en GitHub con el formato "
                                f"{local} y publica en él.",
                     font=f.small, text_color=AMBER, justify="left",
                     wraplength=_WRAP, anchor="w"
                     ).grid(row=3, column=0, sticky="ew", padx=22,
                            pady=(12, 0))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="ew", padx=22, pady=(14, 16))
        foot.grid_columnconfigure(0, weight=1)
        self.btn_convert = button(
            foot, f, f"Convertir a {remoto} y publicar",
            lambda: self.finish(True), kind="primary", height=40)
        self.btn_convert.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        button(foot, f, "No publicar", self.close, kind="ghost", width=130,
               height=40).grid(row=0, column=1)
