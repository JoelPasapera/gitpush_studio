# -*- coding: utf-8 -*-
"""Ningún widget nuestro puede tapar un nombre de tkinter.

La consola dejó de abrirse porque `Console._bind` tapaba
`tkinter.Misc._bind(what, sequence, func, add)`, un método privado que
tkinter llama por dentro con cuatro argumentos: «_bind() takes 3
positional arguments but 5 were given». El mismo riesgo tenía
`QueuePanel.update`, que tapaba `Misc.update()`.

Lo mismo pasa con los nombres privados de customtkinter: una lista que
heredaba de `CTkFrame` y tenía su propio `_draw` (para dibujar sus filas)
rompía la ventana al abrirla, porque `CTkFrame.__init__` llama a
`self._draw(no_color_updates=True)`.

Este archivo revisa el código fuente (no hace falta tkinter instalado) y
falla si alguna clase que herede de un widget define un método o un
atributo con un nombre reservado. Así el fallo no puede volver por otra
puerta.
"""

import ast
import glob
import unittest
from pathlib import Path

# Nombres que tkinter define en Misc, Text, Frame, Toplevel y Wm, y que
# por tanto heredan todos los widgets de customtkinter.
TKINTER_NAMES = frozenset("""
after after_cancel after_idle anchor aspect attributes bbox bell bind
bindtags bind_all bind_class cget children clipboard_append
clipboard_clear clipboard_get colormodel columnconfigure compare config
configure count debug deiconify delete deletecommand destroy dlineinfo
dump edit edit_modified edit_redo edit_reset edit_separator edit_undo
event_add event_delete event_generate event_info focus focus_displayof
focus_force focus_get focus_lastfor focus_set forget frame geometry get
getboolean getdouble getint getvar grab_current grab_release grab_set
grab_set_global grab_status grid grid_anchor grid_bbox grid_columnconfigure
grid_configure grid_forget grid_info grid_location grid_propagate
grid_remove grid_rowconfigure grid_size grid_slaves group iconbitmap
iconify iconmask iconname iconphoto iconposition iconwindow image_cget
image_configure image_create image_names image_types index info insert
keys lift location lower mainloop manage mark_gravity mark_names
mark_next mark_previous mark_set mark_unset master maxsize minsize
nametowidget option_add option_clear option_get option_readfile
overrideredirect pack pack_configure pack_forget pack_info pack_propagate
pack_slaves peer_create peer_names place place_configure place_forget
place_info place_slaves positionfrom propagate protocol quit register
replace resizable rowconfigure scan_dragto scan_mark search see
selection_clear selection_get selection_handle selection_own
selection_own_get send setvar size sizefrom slaves state tag_add tag_bind
tag_cget tag_config tag_configure tag_delete tag_lower tag_names
tag_nextrange tag_prevrange tag_raise tag_ranges tag_remove tag_unbind
title tk tkraise transient unbind unbind_all unbind_class update
update_idletasks wait_variable wait_visibility wait_window waitvar
window_cget window_configure window_create window_names winfo_children
winfo_exists winfo_height winfo_width winfo_x winfo_y withdraw xview
xview_moveto xview_scroll yview yview_moveto yview_pickplace yview_scroll
_bind _configure _displayof _getboolean _getconfigure _getconfigure1
_getdoubles _getints _grid_configure _gridconvvalue _last_child_ids
_nametowidget _options _register _report_exception _root _substitute
_subst_format _subst_format_str _w _windowingsystem
""".split())

# Nombres privados de las clases base de customtkinter 5.2 (CTkBaseClass,
# sus clases de escalado y de modo claro/oscuro, CTkFrame, CTk,
# CTkToplevel, CTkScrollableFrame y CTkTextbox), sacados de su código
# fuente: métodos y atributos que esas clases usan por dentro.
CUSTOMTKINTER_NAMES = frozenset("""
_apply_appearance_mode _apply_argument_scaling _apply_font_scaling
_apply_geometry_scaling _apply_widget_scaling _apply_window_scaling
_background_corner_colors _bg_color _block_update_dimensions_event
_border_color _border_spacing _border_width _canvas _check_color_type
_check_font_type _check_if_scrollbars_needed _check_image_type
_corner_radius _create_grid _create_grid_for_text_and_scrollbars
_create_window_id _current_height _current_width _desired_height
_desired_width _detect_color_of_master _disable_macos_dark_title_bar _draw
_draw_engine _enable_macos_dark_title_bar _fg_color
_fit_frame_dimensions_to_canvas _focus_in_event _font
_get_appearance_mode _get_widget_scaling _get_window_scaling
_hide_x_scrollbar _hide_y_scrollbar _iconbitmap_method_called
_iconify_called_after_windows_set_titlebar_color
_iconify_called_before_window_exists _keyboard_shift_press_all
_keyboard_shift_release_all _label _label_text _last_geometry_manager_call
_last_resizable_args _max_height _max_width _min_height _min_width
_mouse_wheel_all _orientation _overwrite_preferred_drawing_method
_parent_canvas _parent_frame _parse_geometry_string
_reverse_geometry_scaling _reverse_widget_scaling _reverse_window_scaling
_revert_withdraw_after_windows_set_titlebar_color _scrollbar
_scrollbar_button_color _scrollbar_button_hover_color
_scrollbars_activated _set_appearance_mode _set_dimensions
_set_scaled_min_max _set_scaling _set_scroll_increments _shift_pressed
_state_before_windows_set_titlebar_color _text_color _textbox
_update_dimensions_event _update_font _window_exists
_windows_set_titlebar_color _windows_set_titlebar_color_called
_windows_set_titlebar_icon _withdraw_called_after_windows_set_titlebar_color
_withdraw_called_before_window_exists _x_scrollbar _y_scrollbar
""".split())

RESERVED_NAMES = TKINTER_NAMES | CUSTOMTKINTER_NAMES

# Clases base de las que heredan nuestros widgets (por nombre, porque
# customtkinter puede no estar instalado al ejecutar las pruebas).
WIDGET_BASES = ("ctk.CTk", "ctk.CTkToplevel", "ctk.CTkFrame",
                "ctk.CTkTextbox", "ctk.CTkScrollableFrame",
                "BaseDialog", "DecisionDialog", "WorkerDialog",
                "GitPushStudio", "Console", "QueuePanel")


def base_names(node):
    out = []
    for b in node.bases:
        if isinstance(b, ast.Name):
            out.append(b.id)
        elif isinstance(b, ast.Attribute) and isinstance(b.value, ast.Name):
            out.append(f"{b.value.id}.{b.attr}")
    return out


def own_names(node):
    """Métodos y atributos de instancia que define la clase."""
    names = set()
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(item.name)
            for sub in ast.walk(item):
                if isinstance(sub, ast.Attribute) and \
                        isinstance(sub.value, ast.Name) and \
                        sub.value.id == "self" and \
                        isinstance(sub.ctx, ast.Store):
                    names.add(sub.attr)
        elif isinstance(item, ast.Assign):
            for t in item.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
    return names


class TkinterNameCollisions(unittest.TestCase):

    def test_no_ui_class_shadows_a_tkinter_name(self):
        problemas = []
        for path in sorted(glob.glob("gitpush_studio/ui/**/*.py",
                                     recursive=True)):
            tree = ast.parse(Path(path).read_text(encoding="utf-8"), path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                if not any(b in WIDGET_BASES for b in base_names(node)):
                    continue
                for name in sorted(own_names(node) & RESERVED_NAMES):
                    problemas.append(f"{path}: {node.name}.{name} tapa un "
                                     "nombre de tkinter o de customtkinter")
        self.assertEqual(problemas, [], "\n" + "\n".join(problemas))

    def test_the_checker_actually_detects_a_collision(self):
        """La prueba anterior solo vale si sabe encontrar el fallo."""
        codigo = ("import customtkinter as ctk\n"
                  "class X(ctk.CTkTextbox):\n"
                  "    def _bind(self, a, b):\n        pass\n")
        tree = ast.parse(codigo)
        clase = next(n for n in ast.walk(tree)
                     if isinstance(n, ast.ClassDef))
        self.assertIn("ctk.CTkTextbox", base_names(clase))
        self.assertIn("_bind", own_names(clase) & RESERVED_NAMES)

    def test_a_private_name_of_customtkinter_is_detected_too(self):
        """El caso que rompió la lista: su propio `_draw` en un marco."""
        codigo = ("import customtkinter as ctk\n"
                  "class Lista(ctk.CTkFrame):\n"
                  "    def __init__(self, master):\n"
                  "        self._max_height = 400\n"
                  "    def _draw(self, indice):\n        pass\n")
        tree = ast.parse(codigo)
        clase = next(n for n in ast.walk(tree)
                     if isinstance(n, ast.ClassDef))
        self.assertEqual(sorted(own_names(clase) & RESERVED_NAMES),
                         ["_draw", "_max_height"])


if __name__ == "__main__":
    unittest.main()
