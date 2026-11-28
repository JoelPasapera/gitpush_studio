# -*- coding: utf-8 -*-
"""Torre de control: todos tus proyectos en una sola pantalla.

Una fila por proyecto (los perfiles guardados y las carpetas de «Publicar
varias carpetas») y una columna por comprobación: lo que tienes sin subir,
si GitHub va por delante, si tu web de GitHub Pages responde, cómo
acabaron las pruebas en GitHub y si la revisión de seguridad encontraría
algo. Las comprobaciones van en hilos (`core.tower.TowerRun`) y cada celda
se rellena en cuanto llega su resultado; arriba, el resumen de todo.

Pulsar una celda enseña abajo su explicación y, si lo hay, el enlace para
verlo (la web, las pruebas, el repositorio). «Abrir» carga ese proyecto en
el formulario. Nada de esto cambia ningún archivo, ni en GitHub.
"""

import os
import webbrowser
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import customtkinter as ctk

from ...core import tower
from ...core.git import Git
from ...core.tower import (CHECK_TITLES, CHECKS, LEVEL_ICONS, PENDING_RESULT,
                           CheckResult, TowerProject, TowerRun)
from ..base import WorkerDialog
from ..theme import (AMBER, BLUE, FAINT, GREEN_T, MUTED, PANEL, PANEL2, RED,
                     TEXT)
from ..widgets import button, scrollable, set_text, shorten

# El color del texto de una celda según su nivel.
LEVEL_COLORS = {tower.OK: GREEN_T, tower.NONE: MUTED, tower.PENDING: MUTED,
                tower.RUNNING: BLUE, tower.UNKNOWN: MUTED,
                tower.WARN: AMBER, tower.ERROR: RED}
# Anchos (en las unidades de customtkinter, que los escala con la
# pantalla) de cada celda y del botón «Abrir». La cabecera usa widgets de
# esos mismos anchos: los «minsize» de una rejilla de Tk no se escalan, y
# con ellos la cabecera quedaba descolocada en pantallas ampliadas. El
# nombre del proyecto se queda con lo que sobra.
CELL_WIDTH = 146
ACTION_WIDTH = 66
# Cuántos caracteres caben en una celda, y en la ruta de la carpeta, antes
# de recortarse con «…».
CELL_CHARS = 19
FOLDER_CHARS = 34
# Lo que se dice abajo mientras no hay ninguna celda elegida.
DETAIL_HINT = ("Pulsa una celda para ver qué pasa y qué hacer. Solo se "
               "mira: no se cambia nada, ni en tus carpetas ni en GitHub.")


class _ProjectRow:
    """La fila de un proyecto: su nombre y su carpeta, una celda por
    comprobación y el botón «Abrir»."""

    def __init__(self, dialog: "ControlTowerDialog", parent: ctk.CTkFrame,
                 project: TowerProject) -> None:
        self.project = project
        f = dialog.fonts
        self.frame = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=8)
        self.frame.pack(fill="x", padx=4, pady=3)
        configure_columns(self.frame)

        nombre = ctk.CTkFrame(self.frame, fg_color="transparent")
        nombre.grid(row=0, column=0, sticky="ew", padx=(12, 6), pady=6)
        ctk.CTkLabel(nombre, text=shorten(project.name, 30), font=f.body,
                     text_color=TEXT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(nombre, text=short_folder(project.folder),
                     font=f.small, text_color=MUTED, anchor="w"
                     ).pack(anchor="w")

        self.cells: Dict[str, ctk.CTkButton] = {}
        for columna, comprobacion in enumerate(CHECKS, start=1):
            celda = cell_button(
                self.frame, f, command=lambda c=comprobacion: dialog.select(
                    project.key, c))
            celda.grid(row=0, column=columna, sticky="w", padx=4)
            self.cells[comprobacion] = celda
            self.show(comprobacion, PENDING_RESULT)
        button(self.frame, f, "Abrir", lambda: dialog.open_project(project),
               kind="ghost", width=ACTION_WIDTH, height=28,
               font=f.small).grid(row=0, column=len(CHECKS) + 1,
                                  padx=(4, 10))

    def show(self, which: str, result: CheckResult) -> None:
        """Pinta en su celda el resultado de una comprobación (lo que no
        aplica, solo con su raya)."""
        icono = LEVEL_ICONS.get(result.level, "?")
        texto = icono if result.text in ("", icono) else \
            f"{icono}  {shorten(result.text, CELL_CHARS)}"
        self.cells[which].configure(
            text=texto, text_color=LEVEL_COLORS.get(result.level, MUTED))

    def highlight(self, which: Optional[str]) -> None:
        """Marca la celda elegida (None: ninguna de esta fila)."""
        for comprobacion, celda in self.cells.items():
            celda.configure(fg_color=PANEL2 if comprobacion == which
                            else "transparent")


def configure_columns(frame: ctk.CTkFrame) -> None:
    """Las mismas columnas en la cabecera y en cada fila: solo la del
    proyecto se estira, y las demás miden lo que sus widgets (iguales en
    la cabecera y en las filas). Así quedan alineadas sin ser una sola
    rejilla."""
    frame.grid_columnconfigure(0, weight=1)
    for columna in range(1, len(CHECKS) + 2):
        frame.grid_columnconfigure(columna, weight=0)


def cell_button(parent: ctk.CTkFrame, fonts, command=None, text: str = "",
                enabled: bool = True) -> ctk.CTkButton:
    """Una celda de la tabla. Los títulos de las columnas son celdas
    apagadas: así su texto empieza exactamente donde el de las de abajo."""
    return ctk.CTkButton(
        parent, text=text, font=fonts.small, anchor="w",
        fg_color="transparent", hover_color=PANEL2, text_color=MUTED,
        text_color_disabled=MUTED, width=CELL_WIDTH, height=30,
        corner_radius=6, command=command,
        state="normal" if enabled else "disabled")


def short_folder(folder: str) -> str:
    """La carpeta como se lee mejor en una línea: la carpeta personal como
    «~» y, si aún es larga, recortada por delante."""
    casa = os.path.expanduser("~")
    if casa and casa != "~" and (folder == casa or
                                 folder.startswith(casa + os.sep)):
        folder = "~" + folder[len(casa):]
    return shorten(folder, FOLDER_CHARS)


class ControlTowerDialog(WorkerDialog):
    TITLE = "Torre de control"
    SIZE = (1160, 660)
    MIN_SIZE = (900, 460)

    def __init__(self, app):
        super().__init__(app)
        f = self.fonts
        self.projects: List[TowerProject] = []
        self.rows: Dict[str, _ProjectRow] = {}
        self.results: tower.Results = {}
        self.run: Optional[TowerRun] = None
        self.selected: Optional[Tuple[str, str]] = None
        self.finished_at = ""
        # La tabla se hace la primera vez y cada vez que cambia la lista.
        self.table_built = False

        cabecera = ctk.CTkFrame(self, fg_color="transparent")
        cabecera.pack(fill="x", padx=22, pady=(16, 0))
        ctk.CTkLabel(cabecera, text="🗼  Torre de control", font=f.title,
                     text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(cabecera, text="Todos tus proyectos de un vistazo: lo "
                                    "que tienes sin subir, si GitHub va por "
                                    "delante, si tu web responde, cómo "
                                    "acabaron las pruebas en GitHub y si "
                                    "hay posibles secretos.",
                     font=f.small, text_color=MUTED, justify="left",
                     wraplength=self.SIZE[0] - 80).pack(anchor="w",
                                                        pady=(2, 6))
        self.lbl_summary = ctk.CTkLabel(cabecera, text="", font=f.body,
                                        text_color=TEXT, justify="left",
                                        wraplength=self.SIZE[0] - 80)
        self.lbl_summary.pack(anchor="w", pady=(0, 6))

        # El pie, antes que el cuerpo: así nunca queda fuera de la vista.
        pie = ctk.CTkFrame(self, fg_color="transparent")
        pie.pack(side="bottom", fill="x", padx=22, pady=(6, 14))
        self.lbl_detail = ctk.CTkLabel(pie, text=DETAIL_HINT, font=f.small,
                                       text_color=MUTED, justify="left",
                                       anchor="w",
                                       wraplength=self.SIZE[0] - 80)
        self.lbl_detail.pack(fill="x", pady=(0, 8))
        botones = ctk.CTkFrame(pie, fg_color="transparent")
        botones.pack(fill="x")
        botones.grid_columnconfigure(0, weight=1)
        self.btn_link = button(botones, f, "🔗  Ver en el navegador",
                               self.open_link, kind="ghost", width=190,
                               height=36, state="disabled",
                               text_color=BLUE, text_color_disabled=FAINT)
        self.btn_link.grid(row=0, column=0, sticky="w")
        self.btn_refresh = button(botones, f, "🔄  Actualizar", self.start,
                                  kind="primary", width=150, height=36)
        self.btn_refresh.grid(row=0, column=1, padx=(0, 8))
        self.btn_stop = button(botones, f, "Detener", self.stop,
                               kind="ghost", width=100, height=36,
                               text_color=AMBER, state="disabled",
                               text_color_disabled=FAINT)
        self.btn_stop.grid(row=0, column=2, padx=(0, 8))
        button(botones, f, "Cerrar", self.close, kind="ghost", width=100,
               height=36).grid(row=0, column=3)

        self.table = scrollable(self)
        self.table.pack(fill="both", expand=True, padx=(10, 6))
        self.start()

    # ---- la tabla ----------------------------------------------------
    def _build_rows(self, projects: List[TowerProject]) -> None:
        """Vuelve a hacer la tabla con estos proyectos."""
        f = self.fonts
        for hijo in list(self.table.winfo_children()):
            hijo.destroy()
        self.projects = list(projects)
        self.rows = {}
        self.table_built = True
        if not self.projects:
            ctk.CTkLabel(self.table, text="Aún no hay proyectos que mirar. "
                                          "Guarda uno con «💾 Guardar perfil "
                                          "actual» o añade carpetas en "
                                          "«🚀🚀 Publicar varias carpetas».",
                         font=f.body, text_color=MUTED, justify="left",
                         wraplength=self.SIZE[0] - 120
                         ).pack(anchor="w", padx=12, pady=20)
            return
        titulos = ctk.CTkFrame(self.table, fg_color="transparent")
        titulos.pack(fill="x", padx=4, pady=(4, 0))
        configure_columns(titulos)
        ctk.CTkLabel(titulos, text="PROYECTO", font=f.small,
                     text_color=MUTED).grid(row=0, column=0, sticky="w",
                                            padx=(12, 6))
        for columna, comprobacion in enumerate(CHECKS, start=1):
            cell_button(titulos, f, enabled=False,
                        text=CHECK_TITLES[comprobacion].upper()
                        ).grid(row=0, column=columna, sticky="w", padx=4)
        # Lo que ocupa «Abrir» en las filas, vacío.
        ctk.CTkFrame(titulos, fg_color="transparent", width=ACTION_WIDTH,
                     height=1).grid(row=0, column=len(CHECKS) + 1,
                                    padx=(4, 10))
        for proyecto in self.projects:
            self.rows[proyecto.key] = _ProjectRow(self, self.table, proyecto)

    # ---- comprobar ---------------------------------------------------
    def start(self) -> None:
        """Mira otra vez todos los proyectos (relee la lista: si cambió
        algún perfil, la tabla se rehace)."""
        if self.running:
            return
        proyectos = tower.projects_from_config(self.app.config_data)
        if not self.table_built or proyectos != self.projects:
            self._build_rows(proyectos)
        else:
            for fila in self.rows.values():
                for comprobacion in CHECKS:
                    fila.show(comprobacion, PENDING_RESULT)
        self.results = {}
        self.selected = None
        self._show_detail()
        if not self.projects:
            self._refresh_summary()
            return
        self.run = TowerRun(self.projects, token=self.app.saved_token(),
                            git=Git())
        self.running = True
        self.btn_refresh.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self._refresh_summary()
        self.run_in_thread(self._work, self.run)

    def _work(self, run: TowerRun) -> None:
        """En un hilo: todas las comprobaciones, cada una a la cola según
        acaba, y al final «done»."""
        run.run(lambda clave, comprobacion, resultado: self.post(
            "result", clave, comprobacion, resultado))
        self.post("done", run.stopped)

    def stop(self) -> None:
        """No empieza nada más; lo que está en marcha acaba solo."""
        if self.run is not None and self.running:
            self.run.stop()
            self.btn_stop.configure(state="disabled")
            self.lbl_summary.configure(text="Deteniendo…")

    def handle(self, msg) -> None:
        tipo = msg[0]
        if tipo == "result":
            _, clave, comprobacion, resultado = msg
            self.results.setdefault(clave, {})[comprobacion] = resultado
            fila = self.rows.get(clave)
            if fila is not None:
                fila.show(comprobacion, resultado)
            if self.selected == (clave, comprobacion):
                self._show_detail()
            self._refresh_summary()
        elif tipo == "done":
            self.running = False
            self.finished_at = datetime.now().strftime("%H:%M")
            self.btn_refresh.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            self._refresh_summary(stopped=bool(msg[1]))
        elif tipo == "err":
            self.running = False
            self.btn_refresh.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            self.lbl_detail.configure(text=f"✖ {msg[1]}")

    def _refresh_summary(self, stopped: bool = False) -> None:
        """El resumen de arriba, con lo que se sabe hasta ahora."""
        texto = tower.summary_text(tower.summarize(self.projects,
                                                   self.results))
        if self.running:
            hechas = sum(len(suyo) for suyo in self.results.values())
            total = len(self.projects) * len(CHECKS)
            texto += f"  ·  mirando… {hechas} de {total}"
        elif stopped:
            texto += "  ·  detenido: lo que falta sale con «…»"
        elif self.finished_at:
            texto += f"  ·  mirado a las {self.finished_at}"
        self.lbl_summary.configure(text=texto)

    # ---- elegir una celda -------------------------------------------
    def select(self, project_key: str, which: str) -> None:
        """Elige una celda: se marca y abajo sale su explicación."""
        self.selected = (project_key, which)
        for clave, fila in self.rows.items():
            fila.highlight(which if clave == project_key else None)
        self._show_detail()

    def selected_result(self) -> Optional[CheckResult]:
        """El resultado de la celda elegida (None si no hay o aún no
        llegó)."""
        if self.selected is None:
            return None
        clave, comprobacion = self.selected
        return self.results.get(clave, {}).get(comprobacion)

    def _show_detail(self) -> None:
        resultado = self.selected_result()
        if self.selected is None:
            self.lbl_detail.configure(text=DETAIL_HINT)
            self.btn_link.configure(state="disabled")
            return
        clave, comprobacion = self.selected
        fila = self.rows.get(clave)
        nombre = fila.project.name if fila is not None else ""
        titulo = f"{nombre} · {CHECK_TITLES[comprobacion]}"
        if resultado is None:
            self.lbl_detail.configure(text=f"{titulo}: aún se está "
                                           "mirando…")
            self.btn_link.configure(state="disabled")
            return
        explicacion = resultado.detail or resultado.text
        self.lbl_detail.configure(text=f"{titulo}: {explicacion}")
        self.btn_link.configure(state="normal" if resultado.url
                                else "disabled")

    def open_link(self) -> None:
        """Abre en el navegador el enlace de la celda elegida."""
        resultado = self.selected_result()
        if resultado is not None and resultado.url:
            webbrowser.open(resultado.url)

    # ---- llevar un proyecto al formulario -----------------------------
    def open_project(self, project: TowerProject) -> None:
        """Carga el proyecto en el formulario de la ventana principal: su
        perfil, si lo tiene; si no, su carpeta, su repositorio y su rama
        (el resto del formulario se queda como estaba)."""
        app = self.app
        if project.profile and project.profile in app.profiles:
            app.select_profile(project.profile)
        else:
            set_text(app.e_folder, project.folder)
            if project.url:
                set_text(app.e_url, project.url)
            set_text(app.e_branch, project.branch)
            app.folder_changed()
            app.log(f"🗼 «{project.name}» cargado en el formulario desde la "
                    "torre de control.", "dim")
        app.lift()

    def close(self) -> None:
        self.stop()
        super().close()
