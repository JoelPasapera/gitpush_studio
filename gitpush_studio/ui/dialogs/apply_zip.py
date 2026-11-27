# -*- coding: utf-8 -*-
"""Aplicar un zip como nueva versión del proyecto.

Sueltas (o eliges) el zip con la versión nueva; la ventana propone la
carpeta del proyecto, la revisa sola y enseña archivo a archivo qué
cambia, qué es nuevo, qué ya no viene en el zip y qué no se toca. Nada se
escribe hasta pulsar «Aplicar», que pide confirmación y hace antes una
copia exacta (ver `core.apply_zip`). Después, «Publicar ahora» sube esa
carpeta con el mensaje de la versión, pasando por la vista previa y la
revisión de seguridad de siempre.
"""

from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional, Sequence, Tuple

import customtkinter as ctk

from ... import APP_NAME
from ...core.apply_zip import (STATUS_CHANGED, STATUS_IGNORED,
                               STATUS_MISSING, STATUS_NEW, STATUS_REJECTED,
                               STATUS_SAME, ZipChange, ZipPlan, ZipResult,
                               apply_zip, describe, diff_lines, plan_zip)
from ...core.fs import folder_key, normalize_path
from ...core.ignore import clean_patterns
from ...core.zipproject import (FolderCandidate, FolderMatch, rank_folders,
                                readme_text, remember_key, suggested_message)
from ...core.zipsource import ZipListing, read_listing
from ..base import WorkerDialog
from ..diffview import DiffContent, DiffDialog
from ..theme import (AMBER, BADGE_AMBER_BG, BADGE_AMBER_FG, BADGE_BLUE_BG,
                     BADGE_GREEN_BG, BADGE_RED_BG, BADGE_RED_FG, BLUE,
                     GREEN_T, MUTED, PANEL, RED, TEXT)
from ..widgets import browse_folder_into, button, entry, panel, set_text, \
    shorten

# Filas que se pintan como mucho: un proyecto puede traer miles de
# archivos, y Tk se arrastra con tantas. Lo que pasa de aquí se cuenta.
MAX_ROWS = 300
# Dónde se recuerda, para la próxima vez, la carpeta de cada zip.
REMEMBERED_KEY = "zip_folders"

BADGES = {
    STATUS_CHANGED: (" cambia ", BADGE_BLUE_BG, BLUE),
    STATUS_NEW: (" nuevo ", BADGE_GREEN_BG, GREEN_T),
    STATUS_MISSING: (" no viene ", BADGE_AMBER_BG, BADGE_AMBER_FG),
    STATUS_IGNORED: (" no se toca ", PANEL, MUTED),
    STATUS_REJECTED: (" no se aplica ", BADGE_RED_BG, BADGE_RED_FG),
}
GROUPS = (
    (STATUS_CHANGED, "Cambian"),
    (STATUS_NEW, "Nuevos"),
    (STATUS_MISSING, "Ya no vienen en el zip · no se borran salvo que los "
                     "marques uno a uno"),
    (STATUS_IGNORED, "No se tocan: los ignoras en este proyecto"),
    (STATUS_REJECTED, "No se aplican"),
)
# Cómo se cuenta cada estado en el resumen de la revisión, en singular y
# en plural, y en este orden: «2 cambian · 1 nuevo», nunca «1 nuevos».
SUMMARY_WORDS: Tuple[Tuple[str, str, str], ...] = (
    (STATUS_CHANGED, "cambia", "cambian"),
    (STATUS_NEW, "nuevo", "nuevos"),
    (STATUS_MISSING, "no viene", "no vienen"),
    (STATUS_IGNORED, "no se toca", "no se tocan"),
    (STATUS_REJECTED, "no se aplica", "no se aplican"),
    (STATUS_SAME, "igual", "iguales"),
)


class ApplyZipDialog(WorkerDialog):
    TITLE = "Aplicar un zip"
    SIZE = (900, 800)
    MIN_SIZE = (700, 480)

    def __init__(self, app):
        super().__init__(app)
        f = self.fonts
        self.plan: Optional[ZipPlan] = None
        # El último zip leído (para saber qué se está enseñando).
        self.listing: Optional[ZipListing] = None
        self.message = ""                 # el mensaje para publicar
        self.applied_folder = ""          # dónde se aplicó por última vez
        self.apply_checks: Dict[str, ctk.BooleanVar] = {}
        self.delete_checks: Dict[str, ctk.BooleanVar] = {}

        body, footer = self.scrolling_layout(
            "📦  Aplicar un zip como nueva versión",
            "Suelta en la ventana principal (o elige aquí) el zip con la "
            "versión nueva del proyecto. Antes de tocar nada verás qué "
            "cambia en cada archivo; lo que ignoras no se toca y lo que no "
            "viene en el zip no se borra salvo que lo marques.")

        c1 = panel(body, f, "📦  Zip", padx=12, pady=(0, 10))
        rowz = ctk.CTkFrame(c1, fg_color="transparent")
        rowz.pack(fill="x", padx=16, pady=(6, 12))
        rowz.grid_columnconfigure(0, weight=1)
        self.e_zip = entry(rowz, f, "app_2.0.zip")
        self.e_zip.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        button(rowz, f, "Elegir zip…", self._choose_zip, width=120
               ).grid(row=0, column=1)

        c2 = panel(body, f, "📁  Carpeta del proyecto", padx=12,
                   pady=(0, 10))
        rowp = ctk.CTkFrame(c2, fg_color="transparent")
        rowp.pack(fill="x", padx=16, pady=(6, 0))
        rowp.grid_columnconfigure(0, weight=1)
        self.e_folder = entry(rowp, f, "Carpeta donde aplicarlo")
        self.e_folder.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        button(rowp, f, "Examinar…", self._choose_folder, width=120
               ).grid(row=0, column=1)
        self.lbl_folder = ctk.CTkLabel(c2, text="", font=f.small,
                                       text_color=MUTED, justify="left",
                                       wraplength=780)
        self.lbl_folder.pack(anchor="w", padx=16, pady=(6, 12))

        self.btn_review = button(body, f, "🔍  Revisar", self._review,
                                 kind="primary", height=40)
        self.btn_review.pack(fill="x", padx=12, pady=(0, 6))
        self.results = ctk.CTkFrame(body, fg_color="transparent")
        self.results.pack(fill="both", expand=True, padx=8)

        self.lbl_status = ctk.CTkLabel(footer, text="", font=f.small,
                                       text_color=MUTED, justify="left",
                                       wraplength=820)
        self.lbl_status.pack(anchor="w", pady=(2, 0))
        rowb = ctk.CTkFrame(footer, fg_color="transparent")
        rowb.pack(fill="x", pady=(8, 0))
        rowb.grid_columnconfigure(0, weight=1)
        self.btn_apply = button(rowb, f, "✅  Aplicar los marcados",
                                self._apply, kind="primary", height=42,
                                state="disabled")
        self.btn_apply.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.btn_publish = button(rowb, f, "🚀  Publicar ahora",
                                  self._publish_now, kind="secondary",
                                  width=170, height=42, state="disabled")
        self.btn_publish.grid(row=0, column=1, padx=(0, 10))
        button(rowb, f, "Cerrar", self.close, kind="ghost", width=100,
               height=42).grid(row=0, column=2)

    # ================================================================ #
    #  El zip y la carpeta                                              #
    # ================================================================ #
    def _choose_zip(self) -> None:
        elegido = filedialog.askopenfilename(
            title="Zip con la versión nueva",
            filetypes=[("Zip", "*.zip"), ("Todos", "*.*")])
        if elegido:
            self.use_zip(elegido)

    def use_zip(self, zip_path: str) -> None:
        """Usa este zip: busca su carpeta y, si la encuentra, lo revisa
        (también al soltarlo en la ventana principal)."""
        if self.running:
            self.status("Espera a que termine lo que está haciendo.", AMBER)
            return
        set_text(self.e_zip, str(Path(zip_path)))
        self._clear_results()
        self.running = True
        self._sync_buttons()
        self.status("Leyendo el zip y buscando su carpeta…", MUTED)
        self.run_in_thread(self._locate_worker, str(Path(zip_path)),
                           self._known_folders())

    def _known_folders(self) -> Tuple[Dict[str, str], str,
                                      List[Tuple[str, str]]]:
        """(recordadas, la del formulario, [(perfil, carpeta)]): una copia
        de lo que hace falta para proponer la carpeta, para el hilo."""
        recordadas = self.app.config_data.get(REMEMBERED_KEY)
        if not isinstance(recordadas, dict):
            recordadas = {}
        limpias = {clave: valor for clave, valor in recordadas.items()
                   if isinstance(clave, str) and isinstance(valor, str)}
        perfiles: List[Tuple[str, str]] = []
        for nombre, perfil in sorted(self.app.profiles.items()):
            carpeta = perfil.get("folder") if isinstance(perfil, dict) \
                else None
            if isinstance(carpeta, str) and carpeta.strip():
                perfiles.append((nombre, normalize_path(carpeta)))
        return limpias, normalize_path(self.app.e_folder.get()), perfiles

    def _locate_worker(self, zip_path: str,
                       known: Tuple[Dict[str, str], str,
                                    List[Tuple[str, str]]]) -> None:
        listing = read_listing(zip_path)
        recordadas, formulario, perfiles = known
        candidatas: List[FolderCandidate] = []
        recordada = recordadas.get(remember_key(listing))
        if recordada:
            candidatas.append(FolderCandidate(recordada, remembered=True))
        if formulario:
            candidatas.append(FolderCandidate(formulario,
                                              "la del formulario"))
        for nombre, carpeta in perfiles:
            candidatas.append(FolderCandidate(carpeta, f"perfil «{nombre}»"))
        self.post("located", listing, rank_folders(listing, candidatas))

    def _located(self, listing: ZipListing,
                 matches: Sequence[FolderMatch]) -> None:
        self.running = False
        self.listing = listing
        if not matches:
            self.lbl_folder.configure(text="No sé de qué proyecto es: elige "
                                           "su carpeta con «Examinar…».",
                                      text_color=AMBER)
            self.status(f"«{listing.name}» leído. Elige la carpeta del "
                        "proyecto y pulsa «Revisar».", AMBER)
            self._sync_buttons()
            return
        mejor = matches[0]
        set_text(self.e_folder, mejor.folder)
        self.lbl_folder.configure(text="Propuesta: " + mejor.reason,
                                  text_color=MUTED)
        self._review()

    def _choose_folder(self) -> None:
        if browse_folder_into(self.e_folder, "Carpeta del proyecto"):
            self.lbl_folder.configure(text="Elegida a mano.",
                                      text_color=MUTED)
            if self.e_zip.get().strip():
                self._review()

    def _ignore_for(self, folder: str) -> List[str]:
        """El cuadro de ignorar de esa carpeta: el del formulario si es
        la suya, el de su perfil si tiene uno, o ninguno."""
        clave = folder_key(folder)
        if clave == folder_key(self.app.e_folder.get()):
            return self.app.ignore_lines()
        for perfil in self.app.profiles.values():
            if isinstance(perfil, dict) and \
                    folder_key(perfil.get("folder", "")) == clave:
                cuadro = perfil.get("ignore", "")
                # Un perfil editado a mano puede traer cualquier cosa.
                if isinstance(cuadro, (str, list)):
                    return clean_patterns(cuadro)
                return []
        return []

    # ================================================================ #
    #  Revisar                                                          #
    # ================================================================ #
    def _review(self) -> None:
        if self.running:
            return
        zip_path = normalize_path(self.e_zip.get())
        folder = normalize_path(self.e_folder.get())
        if not zip_path or not Path(zip_path).is_file():
            self.status("Elige primero el zip.", AMBER)
            return
        if not folder or not Path(folder).is_dir():
            self.status("Indica una carpeta de proyecto que exista.", RED)
            return
        self.running = True
        self._clear_results()
        self._sync_buttons()
        self.status("Comparando el zip con la carpeta…", MUTED)
        self.run_in_thread(self._plan_worker, zip_path, folder,
                           self._ignore_for(folder))

    def _plan_worker(self, zip_path: str, folder: str,
                     extra: List[str]) -> None:
        # El zip se vuelve a leer cada vez: si lo cambiaste (otra
        # descarga), se revisa el que hay ahora.
        plan = plan_zip(zip_path, folder, extra)
        mensaje = suggested_message(plan.listing.name,
                                    readme_text(plan.listing, plan.root))
        self.post("plan", plan, mensaje)

    def _clear_results(self) -> None:
        for child in self.results.winfo_children():
            child.destroy()
        self.apply_checks = {}
        self.delete_checks = {}
        self.plan = None

    def _show_plan(self, plan: ZipPlan, message: str) -> None:
        self.running = False
        self.plan = plan
        self.listing = plan.listing
        self.message = message
        f = self.fonts
        for nota in plan.notes:
            color = AMBER if plan.foreign and "¿seguro" in nota else MUTED
            ctk.CTkLabel(self.results, text="ℹ " + nota, font=f.small,
                         text_color=color, justify="left", wraplength=780
                         ).pack(anchor="w", padx=6, pady=(4, 0))
        pintadas = 0
        for estado, titulo in GROUPS:
            grupo = [c for c in plan.changes if c.status == estado]
            if not grupo:
                continue
            ctk.CTkLabel(self.results, text=f"{titulo}  ({len(grupo)})",
                         font=f.small, text_color=TEXT, anchor="w"
                         ).pack(anchor="w", padx=6, pady=(10, 2))
            for change in grupo:
                if pintadas >= MAX_ROWS:
                    break
                self._row(change)
                pintadas += 1
        visibles = sum(1 for c in plan.changes if c.status != STATUS_SAME)
        if visibles > pintadas:
            ctk.CTkLabel(self.results, text=f"… y {visibles - pintadas} más "
                                            "(no se pueden marcar desde "
                                            "aquí)", font=f.small,
                         text_color=MUTED).pack(anchor="w", padx=6,
                                                pady=(4, 0))
        self.status(self._summary(plan), AMBER if plan.foreign else MUTED)
        self._sync_buttons()

    def _summary(self, plan: ZipPlan) -> str:
        """El resumen bajo la lista: cuántos archivos hay en cada estado
        (en singular o en plural, según la cuenta), que aún no se ha
        escrito nada y, si lo hay, el mensaje con el que se publicará."""
        cuentas = plan.counts()
        partes: List[str] = []
        for estado, singular, plural in SUMMARY_WORDS:
            cantidad = cuentas[estado]
            if not cantidad:
                continue
            palabra = singular if cantidad == 1 else plural
            partes.append(f"{cantidad} {palabra}")
        resumen = "Revisado: " + (" · ".join(partes) or "nada que hacer")
        resumen += ". Nada se ha escrito todavía."
        if self.message:
            resumen += f"\nAl publicar: «{self.message}»."
        return resumen

    def _row(self, change: ZipChange) -> None:
        f = self.fonts
        row = ctk.CTkFrame(self.results, fg_color=PANEL, corner_radius=8)
        row.pack(fill="x", padx=4, pady=3)
        row.grid_columnconfigure(1, weight=1)
        texto, fondo, color = BADGES[change.status]
        ctk.CTkLabel(row, text=texto, font=f.small, corner_radius=8,
                     fg_color=fondo, text_color=color, width=104, height=20
                     ).grid(row=0, column=0, sticky="w", padx=(8, 0), pady=6)
        detalle = describe(change)[2:]
        if change.status in (STATUS_MISSING, STATUS_IGNORED,
                             STATUS_REJECTED):
            detalle = change.path
        ctk.CTkLabel(row, text=shorten(detalle, 70), font=f.mono_s,
                     text_color=TEXT, anchor="w"
                     ).grid(row=0, column=1, sticky="ew", padx=(8, 8))
        if change.writable:
            var = ctk.BooleanVar(value=True)
            self.apply_checks[change.path] = var
            ctk.CTkCheckBox(row, text="aplicar", variable=var, font=f.small,
                            text_color=MUTED, checkbox_width=18,
                            checkbox_height=18, command=self._sync_buttons
                            ).grid(row=0, column=2, padx=(0, 6))
            button(row, f, "Ver cambios", lambda c=change: self._show(c),
                   kind="ghost", width=104, height=26, font=f.small
                   ).grid(row=0, column=3, padx=(0, 8))
        elif change.deletable:
            var = ctk.BooleanVar(value=False)
            self.delete_checks[change.path] = var
            ctk.CTkCheckBox(row, text="borrar", variable=var, font=f.small,
                            text_color=MUTED, checkbox_width=18,
                            checkbox_height=18, command=self._sync_buttons
                            ).grid(row=0, column=2, padx=(0, 8))
        notas = list(change.warnings)
        if change.status in (STATUS_IGNORED, STATUS_REJECTED):
            notas.insert(0, change.reason)
        if notas:
            ctk.CTkLabel(row, text=" · ".join(notas), font=f.small,
                         text_color=RED if change.status == STATUS_REJECTED
                         else AMBER, justify="left", wraplength=760,
                         anchor="w").grid(row=1, column=0, columnspan=4,
                                          sticky="w", padx=10, pady=(0, 6))

    def _show(self, change: ZipChange) -> None:
        plan = self.plan

        def loader() -> DiffContent:
            viejas, nuevas, nota = diff_lines(plan, change)
            return DiffContent(old_lines=viejas, new_lines=nuevas, note=nota)
        etiqueta = "archivo nuevo" if change.status == STATUS_NEW else \
            f"del zip «{plan.listing.name}»"
        DiffDialog(self.app, change.path, loader, subtitle=etiqueta)

    def selected_paths(self) -> List[str]:
        return [ruta for ruta, var in self.apply_checks.items() if var.get()]

    def marked_for_deletion(self) -> List[str]:
        return [ruta for ruta, var in self.delete_checks.items()
                if var.get()]

    def _sync_buttons(self) -> None:
        escribir = len(self.selected_paths())
        borrar = len(self.marked_for_deletion())
        estado = "disabled" if self.running else "normal"
        self.btn_review.configure(state=estado)
        if (escribir or borrar) and not self.running:
            texto = f"✅  Aplicar {escribir}"
            if borrar:
                texto += f" y borrar {borrar}"
            self.btn_apply.configure(state="normal", text=texto)
        else:
            self.btn_apply.configure(state="disabled",
                                     text="✅  Aplicar los marcados")
        self.btn_publish.configure(
            state="normal" if self.applied_folder and not self.running
            else "disabled")

    # ================================================================ #
    #  Aplicar                                                          #
    # ================================================================ #
    def _question(self, plan: ZipPlan, escribir: List[str],
                  borrar: List[str]) -> str:
        nuevos = sum(1 for ruta in escribir
                     if plan.find(ruta).status == STATUS_NEW)
        cambian = len(escribir) - nuevos
        pregunta = (f"En «{plan.folder.name}» se modificarán {cambian} "
                    f"archivo(s) y se crearán {nuevos}.")
        if borrar:
            pregunta += (f"\n\nSe BORRARÁN {len(borrar)} archivo(s) que "
                         "marcaste porque ya no vienen en el zip.")
        sin_publicar = sum(1 for ruta in escribir + borrar
                           if plan.find(ruta).warnings)
        if sin_publicar:
            pregunta += (f"\n\n⚠ {sin_publicar} de ellos tienen cambios "
                         "tuyos que nunca se publicaron.")
        pregunta += ("\n\nAntes se guarda una copia exacta de lo que se "
                     "modifica o se borra. ¿Aplicar?")
        if plan.foreign:
            pregunta = ("⚠ Ningún archivo del zip está ya en esta carpeta: "
                        "¿seguro que es la del proyecto?\n\n" + pregunta)
        return pregunta

    def _apply(self) -> None:
        if self.running or self.plan is None:
            return
        escribir = self.selected_paths()
        borrar = self.marked_for_deletion()
        if not escribir and not borrar:
            return
        if not messagebox.askyesno(APP_NAME, self._question(
                self.plan, escribir, borrar), default="no"):
            return
        self.running = True
        self._sync_buttons()
        self.btn_apply.configure(text="Aplicando…")
        self.status("Guardando la copia y aplicando…", MUTED)
        usuario = self.app.e_user.get().strip()
        correo = self.app.e_email.get().strip()
        identidad = (usuario, correo) if usuario and correo else None
        self.run_in_thread(self._apply_worker, self.plan, escribir, borrar,
                           identidad)

    def _apply_worker(self, plan: ZipPlan, escribir: List[str],
                      borrar: List[str],
                      identidad: Optional[Tuple[str, str]]) -> None:
        def log(texto: str, tag: str = "dim") -> None:
            self.post("log", texto, tag)
        resultado = apply_zip(plan, escribir, borrar, identity=identidad,
                              log=log)
        self.post("applied", plan, resultado)

    def _finish_apply(self, plan: ZipPlan, result: ZipResult) -> None:
        self.running = False
        hecho = len(result.written) + len(result.created) + \
            len(result.deleted)
        texto = (f"✔ Aplicado en «{plan.folder.name}»: "
                 f"{len(result.written)} modificados, "
                 f"{len(result.created)} nuevos, "
                 f"{len(result.deleted)} borrados.")
        color = GREEN_T
        if result.backup_kind == "rama":
            texto += (f"\nLa versión anterior está en la rama "
                      f"«{result.backup}» («⏪ Versiones» la recupera).")
        elif result.backup_kind == "carpeta":
            texto += f"\nLa versión anterior está en «{result.backup}»."
        if result.kept:
            color = AMBER
            texto += ("\n⚠ No borré " + ", ".join(
                f"«{ruta}»" for ruta in result.kept[:5])
                + ": cambiaron después de la copia (siguen ahí).")
        if result.failed:
            color = AMBER
            texto += "\n⚠ No se pudieron escribir: " + ", ".join(
                f"«{ruta}» ({por_que})" for ruta, por_que in
                result.failed[:5])
            if result.deletions_skipped:
                texto += ". Por eso no he borrado nada."
            texto += " Vuelve a revisar el zip: solo quedará lo que falta."
        self._log_result(plan, result)
        if hecho:
            self.applied_folder = str(plan.folder)
            self._remember(plan)
            if self.message:
                texto += f"\nPara subirlo: «🚀 Publicar ahora» («{self.message}»)."
            else:
                texto += "\nPara subirlo: «🚀 Publicar ahora»."
        self.status(texto, color)
        # Lo revisado ya no vale: para aplicar más hay que volver a revisar.
        self._clear_results()
        self._sync_buttons()

    def _log_result(self, plan: ZipPlan, result: ZipResult) -> None:
        self.app.log(f"📦 Zip «{plan.listing.name}» aplicado en "
                     f"{plan.folder}.", "ok")
        for ruta in result.written:
            self.app.log(f"  ~ {ruta}", "dim")
        for ruta in result.created:
            self.app.log(f"  + {ruta}", "dim")
        for ruta in result.deleted:
            self.app.log(f"  − {ruta}", "dim")
        for ruta in result.kept:
            self.app.log(f"  ⚠ {ruta}: no se borró (cambió después de la "
                         "copia)", "warn")
        for ruta, por_que in result.failed:
            self.app.log(f"  ✖ {ruta}: {por_que}", "err")

    def _remember(self, plan: ZipPlan) -> None:
        """La próxima vez, este zip propone esta carpeta."""
        recordadas = self.app.config_data.get(REMEMBERED_KEY)
        if not isinstance(recordadas, dict):
            recordadas = {}
        recordadas[remember_key(plan.listing)] = str(plan.folder)
        self.app.config_data[REMEMBERED_KEY] = recordadas
        self.app.save_config()

    # ================================================================ #
    #  Publicar                                                         #
    # ================================================================ #
    def _publish_now(self) -> None:
        if not self.applied_folder or self.running:
            return
        carpeta = self.applied_folder
        mensaje = self.message
        self.dismiss()
        self.app.publish_applied_zip(carpeta, mensaje)

    def handle(self, msg) -> None:
        kind = msg[0]
        if kind == "located":
            self._located(msg[1], msg[2])
        elif kind == "plan":
            self._show_plan(msg[1], msg[2])
        elif kind == "log":
            self.app.log(msg[1], msg[2])
        elif kind == "applied":
            self._finish_apply(msg[1], msg[2])
        elif kind == "err":
            self.running = False
            self.status("✖ " + msg[1], RED)
            self._sync_buttons()
