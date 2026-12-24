"""Interfaz de escritorio del programador/lector NOR (firmware C)."""

from __future__ import annotations

import math
import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk

import device

BG = "#0d1017"
SURFACE = "#151a23"
SURFACE_2 = "#1d2431"
SURFACE_3 = "#252e3d"
BORDER = "#2a3445"
TEXT = "#e7ecf5"
MUTED = "#8b96a9"
ACCENT = "#4f8cff"
ACCENT_HOVER = "#6ba0ff"
SUCCESS = "#2dd4a7"
WARNING = "#f5b84b"
DANGER = "#ff5d6c"
LOW = "#94a3b8"

PIN_LABELS = {
    0: "DQ0", 1: "DQ1", 2: "DQ2", 3: "DQ3",
    4: "DQ4", 5: "DQ5", 6: "DQ6", 7: "DQ7",
    10: "CE#", 11: "OE#", 12: "WE#", 13: "RESET#",
    14: "BYTE#", 15: "RY/BY#",
    18: "SHCP", 19: "DS", 20: "STCP",
}

SAFE_VALUES = {
    0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0,
    10: 1, 11: 1, 12: 1, 13: 1, 14: 0,
    18: 0, 19: 0, 20: 0,
}

ADDRESS_TEST_PATTERNS = (
    "Bit a 1 · A-1 → A22",
    "Bit a 0 · A-1 → A22",
    "Alternado · 555555 ↔ AAAAAA",
    "Extremos · 000000 ↔ FFFFFF",
)
ADDRESS_OUTPUT_NAMES = ("A-1",) + tuple("A{}".format(bit) for bit in range(23))
ADDRESS_PULSE_TARGETS = ("Una salida", "Todas A-1…A22")

MODE_TO_LABEL = {"in": "Entrada", "out": "Salida"}
LABEL_TO_MODE = {label: mode for mode, label in MODE_TO_LABEL.items()}

BOARD_SLUGS = {
    "Raspberry Pi Pico": "pico",
    "Raspberry Pi Pico W": "pico_w",
    "Raspberry Pi Pico 2": "pico2",
    "Raspberry Pi Pico 2 W": "pico2_w",
}


def address_test_values(pattern):
    if pattern == ADDRESS_TEST_PATTERNS[0]:
        return tuple(1 << bit for bit in range(24))
    if pattern == ADDRESS_TEST_PATTERNS[1]:
        return tuple(0xFFFFFF ^ (1 << bit) for bit in range(24))
    if pattern == ADDRESS_TEST_PATTERNS[2]:
        return (0x555555, 0xAAAAAA)
    if pattern == ADDRESS_TEST_PATTERNS[3]:
        return (0x000000, 0xFFFFFF)
    raise ValueError("Patrón de prueba de direcciones desconocido.")


def address_output_bit(output_name):
    if output_name == "A-1":
        return 0
    if output_name.startswith("A"):
        address_bit = int(output_name[1:])
        if 0 <= address_bit <= 22:
            return address_bit + 1
    raise ValueError("Salida de dirección desconocida.")


def address_pulse_mask(target, output_name):
    if target == ADDRESS_PULSE_TARGETS[1]:
        return 0xFFFFFF
    if target == ADDRESS_PULSE_TARGETS[0]:
        return 1 << address_output_bit(output_name)
    raise ValueError("Objetivo de pulso desconocido.")


def address_pulse_frequency_hz(half_period_ms):
    if not math.isfinite(half_period_ms) or half_period_ms <= 0:
        raise ValueError("El semiperiodo debe ser positivo y finito.")
    return 500.0 / half_period_ms


def compare_logic_level(expected_high, measured, vil, vih):
    if expected_high and measured >= vih:
        return "CORRECTO"
    if not expected_high and measured <= vil:
        return "CORRECTO"
    if measured <= vil or measured >= vih:
        return "DIFERENTE"
    return "INDETERMINADO"


def _pick_font(root, candidates, fallback):
    available = set(tkfont.families(root))
    for candidate in candidates:
        if candidate in available:
            return candidate
    return fallback


class StatusPill(tk.Frame):
    def __init__(self, parent, text, color, bg=SURFACE, font=None):
        super().__init__(parent, bg=bg)
        self._canvas = tk.Canvas(self, width=12, height=12, bg=bg, highlightthickness=0)
        self._canvas.pack(side="left")
        self._dot = self._canvas.create_oval(2, 2, 10, 10, fill=color, outline="")
        self._label = tk.Label(
            self, text=text, bg=bg, fg=color,
            font=font or ("TkDefaultFont", 9, "bold"),
        )
        self._label.pack(side="left", padx=(6, 0))

    def set(self, text, color):
        self._label.configure(text=text, fg=color)
        self._canvas.itemconfigure(self._dot, fill=color)


class NavButton(tk.Frame):
    def __init__(self, parent, text, command, font, bg=SURFACE, hover=SURFACE_2,
                 active_bg=SURFACE_2, accent=ACCENT, muted=MUTED, text_color=TEXT):
        super().__init__(parent, bg=bg, cursor="hand2")
        self._bg = bg
        self._hover = hover
        self._active_bg = active_bg
        self._accent = accent
        self._muted = muted
        self._text = text_color
        self._active = False
        self._bar = tk.Frame(self, bg=bg, width=3)
        self._bar.pack(side="left", fill="y")
        self._label = tk.Label(
            self, text=text, bg=bg, fg=muted, font=font,
            anchor="w", padx=14, pady=9,
        )
        self._label.pack(side="left", fill="both", expand=True)
        for widget in (self, self._label):
            widget.bind("<Button-1>", lambda _event: command())
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)

    def _on_enter(self, _event):
        if not self._active:
            self.configure(bg=self._hover)
            self._label.configure(bg=self._hover, fg=self._text)

    def _on_leave(self, _event):
        if not self._active:
            self.configure(bg=self._bg)
            self._label.configure(bg=self._bg, fg=self._muted)

    def set_active(self, active):
        self._active = active
        bg = self._active_bg if active else self._bg
        fg = self._text if active else self._muted
        self.configure(bg=bg)
        self._label.configure(bg=bg, fg=fg)
        self._bar.configure(bg=self._accent if active else bg)


class PicoNorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("NOR Programmer · Pico + 74HC595")
        self.root.configure(bg=BG)
        self.root.minsize(1080, 700)

        self._closing = False
        self.connected = False
        self.connecting = False
        self.nor_busy = False
        self.dump_busy = False
        self.mode_busy = False
        self.operation_mode = "test"
        self.connection_profile_var = tk.StringVar(value="none")
        self.fw_busy = False
        self.address_after = None
        self.address_command_busy = False
        self.address_test_busy = False
        self.address_test_stop = None
        self.address_pulse_active = False
        self.address_pulse_command_busy = False
        self.address_pulse_base = 0
        self.address_pulse_mask = 0
        self._suppress_address = False
        self.address_value = 0
        self.last_status = {}
        self.pin_controls = {}
        self.address_vars = []
        self._address_widgets = []
        self.address_preset_buttons = []
        self.boot_drives = []
        self.mp_drives = []
        self.log_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.link = device.SerialLink(log=self._queue_log)
        self.ui_font = _pick_font(
            self.root,
            ("Inter", "Segoe UI", "Ubuntu", "Cantarell", "DejaVu Sans"),
            "TkDefaultFont",
        )
        self.mono_font = _pick_font(
            self.root,
            ("JetBrains Mono", "Cascadia Mono", "Fira Code", "Consolas", "DejaVu Sans Mono"),
            "TkFixedFont",
        )
        self.firmware_path_var = tk.StringVar(value=str(device.default_firmware_path()))

        self._build_styles()
        self._build_ui()
        self.refresh_all()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(80, self._poll_queues)
        self._center_window()

    def _build_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", background=BG, foreground=TEXT,
                        font=(self.ui_font, 10), borderwidth=0, focusthickness=0)
        style.configure("TFrame", background=BG)
        style.configure("Surface.TFrame", background=SURFACE)
        style.configure("TLabel", background=BG, foreground=TEXT, font=(self.ui_font, 10))
        style.configure("Surface.TLabel", background=SURFACE, foreground=TEXT)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=(self.ui_font, 9))
        style.configure("SurfaceMuted.TLabel", background=SURFACE, foreground=MUTED,
                        font=(self.ui_font, 9))

        style.configure("TButton", background=SURFACE_2, foreground=TEXT,
                        padding=(12, 8), borderwidth=0, focusthickness=0, relief="flat")
        style.map("TButton",
                  background=[("active", SURFACE_3), ("disabled", SURFACE)],
                  foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#08111f",
                        font=(self.ui_font, 10, "bold"), padding=(14, 8))
        style.map("Accent.TButton",
                  background=[("active", ACCENT_HOVER), ("disabled", SURFACE_2)],
                  foreground=[("disabled", MUTED)])
        style.configure("Danger.TButton", background="#2a1a20", foreground=DANGER,
                        padding=(12, 8))
        style.map("Danger.TButton",
                  background=[("active", "#3a2029"), ("disabled", SURFACE)],
                  foreground=[("disabled", MUTED)])
        style.configure("Ghost.TButton", background=SURFACE, foreground=MUTED,
                        padding=(10, 6))
        style.map("Ghost.TButton",
                  background=[("active", SURFACE_2)],
                  foreground=[("active", TEXT)])
        style.configure("Small.TButton", background=SURFACE_2, foreground=TEXT,
                        padding=(8, 4), font=(self.ui_font, 9))
        style.map("Small.TButton",
                  background=[("active", SURFACE_3), ("disabled", SURFACE)],
                  foreground=[("disabled", MUTED)])

        style.configure("Card.TCheckbutton", background=SURFACE, foreground=TEXT,
                        font=(self.ui_font, 9), padding=(0, 2))
        style.map("Card.TCheckbutton",
                  background=[("active", SURFACE)],
                  indicatorcolor=[("selected", ACCENT), ("!selected", SURFACE_2)])
        style.configure("Card.TRadiobutton", background=SURFACE, foreground=TEXT,
                        font=(self.ui_font, 10), padding=(0, 3))
        style.map("Card.TRadiobutton",
                  background=[("active", SURFACE)],
                  foreground=[("disabled", MUTED)],
                  indicatorcolor=[("selected", ACCENT), ("!selected", SURFACE_2)])
        style.configure("AddressBit.TCheckbutton", background=SURFACE_2,
                        foreground=TEXT, font=(self.ui_font, 9), padding=(0, 1))
        style.map("AddressBit.TCheckbutton",
                  background=[("active", SURFACE_2)],
                  indicatorcolor=[("selected", ACCENT), ("!selected", SURFACE_3)])
        style.configure("TEntry", fieldbackground=SURFACE_2, foreground=TEXT,
                        insertcolor=TEXT, bordercolor=BORDER, lightcolor=BORDER,
                        darkcolor=BORDER, padding=(8, 6), font=(self.mono_font, 10))
        style.map("TEntry", fieldbackground=[("readonly", SURFACE)],
                  foreground=[("disabled", MUTED)])
        style.configure("TCombobox", fieldbackground=SURFACE_2, background=SURFACE_2,
                        foreground=TEXT, arrowcolor=MUTED, bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, padding=(8, 5))
        style.map("TCombobox",
                  fieldbackground=[("readonly", SURFACE_2)],
                  selectbackground=[("readonly", SURFACE_2)],
                  selectforeground=[("readonly", TEXT)],
                  foreground=[("disabled", MUTED)])
        style.configure("TProgressbar", troughcolor=SURFACE_2, background=ACCENT,
                        bordercolor=SURFACE_2, lightcolor=ACCENT, darkcolor=ACCENT,
                        thickness=6)
        style.configure("Address.TCombobox", fieldbackground=SURFACE_2,
                        background=SURFACE_2, foreground=TEXT,
                        arrowcolor=ACCENT, bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, padding=(8, 6))
        style.map("Address.TCombobox",
                  fieldbackground=[("readonly", SURFACE_2)],
                  selectbackground=[("readonly", SURFACE_2)],
                  selectforeground=[("readonly", TEXT)])
        style.configure(
            "Scope.Treeview", background=SURFACE_2, fieldbackground=SURFACE_2,
            foreground=TEXT, rowheight=22, borderwidth=0,
            font=(self.mono_font, 8),
        )
        style.configure(
            "Scope.Treeview.Heading", background=SURFACE_3, foreground=TEXT,
            font=(self.ui_font, 8, "bold"), relief="flat",
        )
        style.map(
            "Scope.Treeview",
            background=[("selected", ACCENT)],
            foreground=[("selected", "#08111f")],
        )
        style.configure("TScrollbar", background=SURFACE_2, troughcolor=BG,
                        bordercolor=BG, arrowcolor=MUTED,
                        lightcolor=SURFACE_2, darkcolor=SURFACE_2)

    def _build_ui(self):
        self._build_header()
        self._build_mode_strip()
        self._build_statusbar()
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)
        self._build_sidebar(body)
        content = tk.Frame(body, bg=BG, padx=22, pady=18)
        content.pack(side="left", fill="both", expand=True)
        self.page_container = tk.Frame(content, bg=BG)
        self.page_container.pack(fill="both", expand=True)
        self.pages = {}
        for key in ("connection", "pins", "address", "nor", "firmware", "monitor"):
            self.pages[key] = tk.Frame(self.page_container, bg=BG)
        self._build_connection_page(self.pages["connection"])
        self._build_pins_page(self.pages["pins"])
        self._build_address_page(self.pages["address"])
        self._build_nor_page(self.pages["nor"])
        self._build_firmware_page(self.pages["firmware"])
        self._build_monitor_page(self.pages["monitor"])
        self.show_page("connection")
        self._update_states()

    def _build_header(self):
        header = tk.Frame(self.root, bg=SURFACE, height=68)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)

        left = tk.Frame(header, bg=SURFACE)
        left.pack(side="left", padx=20, pady=12)
        badge = tk.Canvas(left, width=38, height=38, bg=SURFACE, highlightthickness=0)
        badge.pack(side="left")
        badge.create_oval(2, 2, 36, 36, fill=ACCENT, outline="")
        badge.create_text(19, 19, text="N", fill="#08111f",
                          font=(self.ui_font, 16, "bold"))
        titles = tk.Frame(left, bg=SURFACE)
        titles.pack(side="left", padx=(12, 0))
        tk.Label(titles, text="NOR Programmer", bg=SURFACE, fg=TEXT,
                 font=(self.ui_font, 15, "bold"), anchor="w").pack(anchor="w")
        tk.Label(titles, text="Pico · 74HC595 · MX29GL128F", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), anchor="w").pack(anchor="w")

        right = tk.Frame(header, bg=SURFACE)
        right.pack(side="right", padx=20)
        self.header_pill = StatusPill(right, "Desconectado", MUTED, bg=SURFACE,
                                      font=(self.ui_font, 9, "bold"))
        self.header_pill.pack(side="left", padx=(0, 12))
        self.mode_btn = ttk.Button(
            right, text="Cambiar modo", style="Small.TButton",
            command=self._switch_mode,
        )
        self.mode_btn.pack(side="left", padx=(0, 8))
        ttk.Button(right, text="Actualizar", style="Ghost.TButton",
                   command=self.refresh_all).pack(side="left")

    def _build_mode_strip(self):
        """Franja siempre visible con el modo real y su estado fisico."""
        self.mode_strip = tk.Frame(self.root, bg=SURFACE_2, height=38)
        self.mode_strip.pack(side="top", fill="x")
        self.mode_strip.pack_propagate(False)

        inner = tk.Frame(self.mode_strip, bg=SURFACE_2)
        inner.pack(side="left", fill="y", padx=20)

        self.mode_strip_dot_canvas = tk.Canvas(
            inner, width=14, height=14, bg=SURFACE_2, highlightthickness=0
        )
        self.mode_strip_dot_canvas.pack(side="left", pady=12)
        self.mode_strip_dot = self.mode_strip_dot_canvas.create_oval(
            2, 2, 12, 12, fill=MUTED, outline=""
        )

        self.mode_strip_title = tk.Label(
            inner, text="SIN CONEXIÓN", bg=SURFACE_2, fg=MUTED,
            font=(self.ui_font, 9, "bold"),
        )
        self.mode_strip_title.pack(side="left", padx=(8, 12))
        self.mode_strip_detail = tk.Label(
            inner, text="", bg=SURFACE_2, fg=MUTED,
            font=(self.ui_font, 9),
        )
        self.mode_strip_detail.pack(side="left")

        self.mode_strip_action = ttk.Button(
            self.mode_strip, text="Configurar conexión",
            style="Small.TButton", command=self._on_mode_strip_action,
        )
        self.mode_strip_action.pack(side="right", padx=20, pady=6)

        self.mode_strip_inner = inner
        self._update_mode_strip()

    def _on_mode_strip_action(self):
        if self.connected:
            self._switch_mode()
        else:
            self.show_page("connection")

    def _update_mode_strip(self):
        if not hasattr(self, "mode_strip"):
            return

        if self.connecting:
            bg, color = SURFACE_2, ACCENT
            title = "CONECTANDO…"
            detail = "Abriendo el puerto y aplicando el modo seguro"
            action = "Configurar conexión"
        elif self.connected and self.operation_mode == "read":
            bg, color = "#0e2f27", SUCCESS
            title = "MODO LECTURA"
            detail = ("NOR conectada y alimentada · solo ID, lectura de bytes "
                      "y volcado")
            action = "Cambiar a pruebas"
        elif self.connected:
            bg, color = "#3a2a10", WARNING
            title = "MODO PRUEBAS"
            detail = ("NOR desconectada · solo GPIO, direcciones y 74HC595")
            action = "Cambiar a lectura"
        else:
            selected = self.connection_profile_var.get()
            if selected == "read":
                profile = "LECTURA (NOR conectada)"
            elif selected == "test":
                profile = "PRUEBAS (NOR desconectada)"
            else:
                profile = ""
            if profile:
                bg, color = SURFACE_2, MUTED
                title = "SIN CONEXIÓN"
                detail = "Perfil elegido: modo {} · conecta la Pico".format(profile)
                action = "Configurar conexión"
            else:
                bg, color = SURFACE_2, WARNING
                title = "SIN MODO SELECCIONADO"
                detail = ("Elige «Leer NOR» o «Pruebas de pines»; la app no "
                          "tocará la Pico hasta entonces")
                action = "Elegir modo"

        self.mode_strip.configure(bg=bg)
        for widget in (
            self.mode_strip_inner,
            self.mode_strip_dot_canvas,
            self.mode_strip_title,
            self.mode_strip_detail,
        ):
            widget.configure(bg=bg)
        self.mode_strip_dot_canvas.itemconfigure(self.mode_strip_dot, fill=color)
        self.mode_strip_title.configure(text=title, fg=color)
        self.mode_strip_detail.configure(text=detail)
        if self.connected:
            can_switch = (
                not self.mode_busy and not self.nor_busy
                and not self.dump_busy and not self.address_test_busy
                and not self.address_command_busy
                and not self.address_pulse_command_busy
            )
            action_state = "normal" if can_switch else "disabled"
        else:
            action_state = "normal"
        self.mode_strip_action.configure(text=action, state=action_state)

        # Refuerza el mismo estado en el lector NOR.
        if hasattr(self, "nor_banner"):
            if self.connecting:
                banner_bg, banner_fg = "#142235", ACCENT
                banner_text = "Conectando y aplicando el modo seguro…"
            elif self.connected and self.operation_mode == "read":
                banner_bg, banner_fg = "#0e2f27", SUCCESS
                banner_text = (
                    "Modo lectura activo · NOR conectada y alimentada a 3,3 V. "
                    "Solo ID, lectura de bytes y volcado; este firmware no "
                    "borra ni programa."
                )
            elif self.connected:
                banner_bg, banner_fg = "#3a2a10", WARNING
                banner_text = (
                    "Estás en modo pruebas · la NOR debe estar desconectada de "
                    "todas las señales. Cambia a lectura desde la franja superior "
                    "para identificarla."
                )
            else:
                banner_bg, banner_fg = "#2a1a20", DANGER
                banner_text = (
                    "Sin conexión · elige «Leer NOR» para una memoria conectada "
                    "o «Pruebas de pines» para una memoria desconectada."
                )
            self.nor_banner.configure(
                bg=banner_bg, highlightbackground=banner_bg
            )
            self.nor_banner_label.configure(
                text=banner_text, bg=banner_bg, fg=banner_fg
            )

    def _build_sidebar(self, body):
        sidebar = tk.Frame(body, bg=SURFACE, width=210)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        nav = tk.Frame(sidebar, bg=SURFACE)
        nav.pack(fill="x", pady=(18, 0))
        self.nav_buttons = {}
        for key, label in (
            ("connection", "Conexión"),
            ("pins", "Pines"),
            ("address", "Direcciones"),
            ("nor", "Lector NOR"),
            ("firmware", "Firmware"),
            ("monitor", "Monitor"),
        ):
            button = NavButton(nav, label, lambda k=key: self.show_page(k),
                               font=(self.ui_font, 10))
            button.pack(fill="x", pady=1)
            self.nav_buttons[key] = button

        bottom = tk.Frame(sidebar, bg=SURFACE)
        bottom.pack(side="bottom", fill="x", padx=16, pady=16)
        tk.Label(bottom, text="FIRMWARE C", bg=SURFACE, fg=ACCENT,
                 font=(self.ui_font, 8, "bold"), anchor="w").pack(anchor="w")
        tk.Label(bottom, text="Protocolo de texto\nCRC32 en volcados\nInterbloqueo SAFE",
                 bg=SURFACE, fg=MUTED, font=(self.ui_font, 8),
                 justify="left", anchor="w").pack(anchor="w", pady=(4, 0))

    def _build_statusbar(self):
        bar = tk.Frame(self.root, bg=SURFACE, height=30)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        self.statusbar_var = tk.StringVar(value="Listo.")
        tk.Label(bar, textvariable=self.statusbar_var, bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), anchor="w").pack(side="left", padx=16)
        self.statusbar_right_var = tk.StringVar(value="NOR Programmer v3.7")
        tk.Label(bar, textvariable=self.statusbar_right_var, bg=SURFACE, fg=MUTED,
                 font=(self.mono_font, 8), anchor="e").pack(side="right", padx=16)

    def _center_window(self):
        self.root.update_idletasks()
        width, height = 1220, 820
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry("{}x{}+{}+{}".format(width, height, x, y))

    def show_page(self, key):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        for name, button in self.nav_buttons.items():
            button.set_active(name == key)
        self.current_page = key
        if key == "firmware":
            self.refresh_drives()

    def _card(self, parent, title=None, subtitle=None):
        outer = tk.Frame(parent, bg=SURFACE, highlightbackground=BORDER,
                         highlightthickness=1, bd=0)
        inner = tk.Frame(outer, bg=SURFACE, padx=16, pady=14)
        inner.pack(fill="both", expand=True)
        if title:
            header = tk.Frame(inner, bg=SURFACE)
            header.pack(fill="x", pady=(0, 10))
            tk.Label(header, text=title, bg=SURFACE, fg=TEXT,
                     font=(self.ui_font, 11, "bold"), anchor="w").pack(side="left")
            if subtitle:
                tk.Label(header, text=subtitle, bg=SURFACE, fg=MUTED,
                         font=(self.ui_font, 9), anchor="w").pack(side="left", padx=(10, 0))
        return outer, inner

    def _info_row(self, parent, label, variable, mono=False):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=3)
        tk.Label(row, text=label, bg=SURFACE, fg=MUTED, font=(self.ui_font, 9),
                 width=17, anchor="w").pack(side="left")
        tk.Label(row, textvariable=variable, bg=SURFACE, fg=TEXT,
                 font=(self.mono_font, 9) if mono else (self.ui_font, 9),
                 anchor="w").pack(side="left", fill="x", expand=True)

    def _set_status(self, text):
        self.statusbar_var.set(text)
        if hasattr(self, "info_last"):
            self.info_last.set(text)

    def _post_log(self, kind, text):
        self.log_queue.put((kind, text))

    def _queue_log(self, kind, text):
        self.log_queue.put((kind, text))

    def _build_connection_page(self, page):
        page.columnconfigure(0, weight=3)
        page.columnconfigure(1, weight=2)
        page.rowconfigure(0, weight=0)
        page.rowconfigure(1, weight=1)

        session_card, session = self._card(
            page, "Modo de trabajo", "elige antes de conectar"
        )
        session_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14), pady=(0, 14))
        self.profile_read_btn = ttk.Radiobutton(
            session,
            text="Leer NOR · ID, bytes y volcado   (NOR conectada y alimentada)",
            value="read",
            variable=self.connection_profile_var,
            command=self._on_connection_profile_changed,
            style="Card.TRadiobutton",
        )
        self.profile_read_btn.pack(anchor="w")
        self.profile_test_btn = ttk.Radiobutton(
            session,
            text="Pruebas de pines · GPIO y 74HC595   (NOR desconectada)",
            value="test",
            variable=self.connection_profile_var,
            command=self._on_connection_profile_changed,
            style="Card.TRadiobutton",
        )
        self.profile_test_btn.pack(anchor="w", pady=(4, 0))

        self.safety_var = tk.BooleanVar(value=False)
        self.safety_check = ttk.Checkbutton(
            session,
            text="Confirmo que la NOR está conectada y alimentada a 3,3 V",
            variable=self.safety_var,
            command=self._on_safety_changed,
            style="Card.TCheckbutton",
        )
        self.safety_check.pack(anchor="w", pady=(10, 0))
        self.safety_warning_var = tk.StringVar()
        self.safety_warning_label = tk.Label(
            session,
            textvariable=self.safety_warning_var,
            bg=SURFACE, fg=WARNING, font=(self.ui_font, 9), justify="left",
            wraplength=560,
        )
        self.safety_warning_label.pack(anchor="w", pady=(8, 0))

        connection_card, connection = self._card(page, "Conexión USB")
        connection_card.grid(row=1, column=0, sticky="nsew", padx=(0, 14))

        port_row = tk.Frame(connection, bg=SURFACE)
        port_row.pack(fill="x")
        tk.Label(port_row, text="Puerto", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).pack(side="left")
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(port_row, textvariable=self.port_var,
                                       state="readonly", width=34)
        self.port_combo.pack(side="left", padx=8, fill="x", expand=True)
        self.refresh_ports_btn = ttk.Button(port_row, text="Actualizar",
                                            style="Small.TButton",
                                            command=self.refresh_ports)
        self.refresh_ports_btn.pack(side="left")

        buttons = tk.Frame(connection, bg=SURFACE)
        buttons.pack(fill="x", pady=(12, 0))
        self.connect_btn = ttk.Button(buttons, text="Conectar y leer ID",
                                      style="Accent.TButton",
                                      command=self._connect_from_ui)
        self.connect_btn.pack(side="left")
        self.disconnect_btn = ttk.Button(
            buttons, text="Estado seguro y desconectar", style="Danger.TButton",
            command=lambda: self.disconnect(safe=True), state="disabled",
        )
        self.disconnect_btn.pack(side="left", padx=(8, 0))

        self.connection_status_var = tk.StringVar(
            value="Elige el modo, confirma el estado del montaje y pulsa conectar."
        )
        tk.Label(connection, textvariable=self.connection_status_var, bg=SURFACE,
                 fg=MUTED, font=(self.ui_font, 9), wraplength=560,
                 justify="left").pack(anchor="w", pady=(10, 0))

        info_card, info = self._card(page, "Sesión")
        info_card.grid(row=0, column=1, rowspan=2, sticky="nsew")
        self.info_state = tk.StringVar(value="Desconectado")
        self.info_port = tk.StringVar(value="—")
        self.info_version = tk.StringVar(value="—")
        self.info_platform = tk.StringVar(value="—")
        self.info_address = tk.StringVar(value="0x000000")
        self.info_last = tk.StringVar(value="—")
        self._info_row(info, "Estado", self.info_state)
        self._info_row(info, "Puerto", self.info_port, mono=True)
        self._info_row(info, "Firmware", self.info_version, mono=True)
        self._info_row(info, "Placa", self.info_platform, mono=True)
        self._info_row(info, "Dirección", self.info_address, mono=True)
        self._info_row(info, "Último evento", self.info_last)

        tk.Frame(info, bg=BORDER, height=1).pack(fill="x", pady=14)
        tk.Label(info, text="Flujo recomendado", bg=SURFACE, fg=TEXT,
                 font=(self.ui_font, 9, "bold"), anchor="w").pack(anchor="w")
        tk.Label(
            info,
            text="1. Verifica pines y direcciones con la NOR desconectada.\n"
                 "2. Compila e instala el firmware C.\n"
                 "3. Conecta la NOR y lee el ID.\n"
                 "4. Haz el volcado y comprueba el CRC32.",
            bg=SURFACE, fg=MUTED, font=(self.ui_font, 9), justify="left",
        ).pack(anchor="w", pady=(6, 0))
        ttk.Button(info, text="Ir al lector NOR", style="Small.TButton",
                   command=lambda: self.show_page("nor")).pack(anchor="w", pady=(16, 0))
        self._update_connection_profile()

    def _on_connection_profile_changed(self):
        if self.connected or self.connecting:
            return
        self.safety_var.set(False)
        self._update_connection_profile()
        self._update_states()

    def _update_connection_profile(self):
        if not hasattr(self, "safety_check"):
            return
        profile = self.connection_profile_var.get()
        if profile not in ("read", "test"):
            self.safety_var.set(False)
            self.safety_check.configure(
                text="Primero elige un modo de trabajo",
                state="disabled",
            )
            self.safety_warning_var.set(
                "Sin modo seleccionado. La app no abrirá el puerto ni enviará "
                "ningún comando de modo hasta que elijas Pruebas de pines o "
                "Leer NOR."
            )
            self.safety_warning_label.configure(fg=MUTED)
            if hasattr(self, "connect_btn"):
                self.connect_btn.configure(text="Elige un modo primero")
            return

        reading = profile == "read"
        if reading:
            self.safety_check.configure(
                text="Confirmo que la NOR está conectada y alimentada a 3,3 V",
                state="normal",
            )
            self.safety_warning_var.set(
                "Modo lectura: la NOR debe estar cableada, con GND común y "
                "alimentada a 3,3 V. No conectes ni desconectes cables con la "
                "alimentación puesta. Al conectar, el firmware cambia a modo "
                "lectura y la app abre el lector NOR."
            )
            self.safety_warning_label.configure(fg=WARNING)
            if hasattr(self, "connect_btn"):
                self.connect_btn.configure(text="Conectar y leer ID")
        else:
            self.safety_check.configure(
                text="Confirmo que la NOR está desconectada de todas las señales",
                state="normal",
            )
            self.safety_warning_var.set(
                "Modo pruebas: la NOR debe estar apagada y desconectada de todas "
                "las señales. No basta con levantar VCC/VCCQ. Este interbloqueo "
                "es de software: no detecta el cableado real."
            )
            self.safety_warning_label.configure(fg=DANGER)
            if hasattr(self, "connect_btn"):
                self.connect_btn.configure(text="Conectar en modo pruebas")

    def _build_pins_page(self, page):
        page.columnconfigure(0, weight=1)
        page.columnconfigure(1, weight=1)
        page.rowconfigure(0, weight=1)

        left = tk.Frame(page, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right = tk.Frame(page, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")

        data_card, data = self._card(left, "Bus de datos", "DQ0–DQ7 · GP0–GP7")
        data_card.pack(fill="both", expand=True)
        self._build_pin_table(data, [0, 1, 2, 3, 4, 5, 6, 7])

        control_card, control = self._card(
            right, "Control", "CE#, OE#, WE#, RESET#, BYTE#, RY/BY#"
        )
        control_card.pack(fill="both", expand=True, pady=(0, 14))
        self._build_pin_table(control, [10, 11, 12, 13, 14, 15])

        shift_card, shift = self._card(right, "74HC595", "SHCP, DS, STCP")
        shift_card.pack(fill="both", expand=True)
        self._build_pin_table(shift, [18, 19, 20])

    def _build_pin_table(self, parent, gpios):
        table = tk.Frame(parent, bg=SURFACE)
        table.pack(fill="both", expand=True)
        table.columnconfigure(1, weight=1)
        for column, heading in enumerate(("GPIO", "Señal", "Modo", "Nivel", "")):
            tk.Label(table, text=heading, bg=SURFACE, fg=MUTED,
                     font=(self.ui_font, 8, "bold"), anchor="w").grid(
                row=0, column=column, sticky="w", padx=(0, 8), pady=(0, 8)
            )

        for row, gpio in enumerate(gpios, start=1):
            tk.Label(table, text="GP{}".format(gpio), bg=SURFACE_2, fg=ACCENT,
                     font=(self.mono_font, 8, "bold"), padx=6, pady=2).grid(
                row=row, column=0, sticky="w", pady=3
            )
            tk.Label(table, text=PIN_LABELS[gpio], bg=SURFACE, fg=TEXT,
                     font=(self.ui_font, 9), anchor="w").grid(
                row=row, column=1, sticky="w", padx=(0, 8), pady=3
            )

            fixed_input = gpio == 15
            mode_var = tk.StringVar(value="Entrada")
            combo = ttk.Combobox(
                table, textvariable=mode_var,
                values=("Entrada",) if fixed_input else ("Entrada", "Salida"),
                state="readonly", width=9,
            )
            combo.grid(row=row, column=2, sticky="w", padx=(0, 8), pady=3)

            value_label = tk.Label(table, text="● —", bg=SURFACE, fg=MUTED,
                                   font=(self.ui_font, 9), anchor="w", width=8)
            value_label.grid(row=row, column=3, sticky="w", padx=(0, 8), pady=3)

            action = ttk.Button(table, text="Leer", style="Small.TButton", width=9)
            action.grid(row=row, column=4, sticky="e", pady=3)

            self.pin_controls[gpio] = {
                "mode": mode_var,
                "combo": combo,
                "value": value_label,
                "button": action,
                "current": 0,
                "fixed_input": fixed_input,
            }
            combo.bind("<<ComboboxSelected>>",
                       lambda _event, g=gpio: self._on_pin_mode_changed(g))
            action.configure(command=lambda g=gpio: self._on_pin_action(g))
            self._update_pin_row(gpio)

    def _ready(self):
        return bool(self.safety_var.get()) and self.connected and not self.connecting

    def _test_ready(self):
        return (self._ready() and self.operation_mode == "test"
                and not self.mode_busy and not self.nor_busy and not self.dump_busy
                and not self.address_test_busy and not self.address_command_busy
                and not self.address_pulse_active
                and not self.address_pulse_command_busy)

    def _reader_ready(self):
        return (self._ready() and self.operation_mode == "read"
                and not self.mode_busy and not self.nor_busy and not self.dump_busy)

    def _update_pin_row(self, gpio):
        controls = self.pin_controls[gpio]
        ready = self._test_ready()
        mode = controls["mode"].get()
        controls["combo"].configure(
            state="disabled" if controls["fixed_input"] or not ready else "readonly"
        )
        controls["button"].configure(
            text="Leer" if mode == "Entrada" else "Alternar",
            state="normal" if ready else "disabled",
        )

    def _set_pin_value(self, gpio, value):
        controls = self.pin_controls.get(gpio)
        if controls is None:
            return
        if value is None:
            controls["value"].configure(text="● —", fg=MUTED)
            return
        value = int(value)
        controls["current"] = value
        controls["value"].configure(
            text="● HIGH" if value else "● LOW",
            fg=SUCCESS if value else LOW,
        )

    def _apply_pin_response(self, gpio, tokens):
        if len(tokens) < 4:
            return
        try:
            mode = tokens[2]
            value = int(tokens[3])
        except (IndexError, ValueError):
            return
        controls = self.pin_controls.get(gpio)
        if controls is None:
            return
        controls["mode"].set(MODE_TO_LABEL.get(mode, "Entrada"))
        self._set_pin_value(gpio, value)
        self._update_pin_row(gpio)

    def _on_pin_mode_changed(self, gpio):
        controls = self.pin_controls[gpio]
        if controls["fixed_input"] or not self._test_ready():
            return
        mode = LABEL_TO_MODE.get(controls["mode"].get(), "in")
        value = SAFE_VALUES.get(gpio, 0)
        self._run_async(
            lambda: self.link.command("SETPIN {} {} {}".format(gpio, mode, value)),
            on_success=lambda response, g=gpio: self._apply_pin_response(g, response),
            on_error=self._show_error,
        )

    def _on_pin_action(self, gpio):
        if not self._test_ready():
            return
        controls = self.pin_controls[gpio]
        mode = LABEL_TO_MODE.get(controls["mode"].get(), "in")
        if mode == "in":
            command = "READPIN {}".format(gpio)
        else:
            value = 0 if controls["current"] else 1
            command = "SETPIN {} out {}".format(gpio, value)
        self._run_async(
            lambda: self.link.command(command),
            on_success=lambda response, g=gpio: self._apply_pin_response(g, response),
            on_error=self._show_error,
        )

    def _build_address_page(self, page):
        canvas = tk.Canvas(page, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        content = tk.Frame(canvas, bg=BG)
        content_id = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(content_id, width=event.width),
        )
        page = content
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        manual_card, manual = self._card(
            page, "Dirección estática", "24 bits · A-1 … A22"
        )
        manual_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        entry_row = tk.Frame(manual, bg=SURFACE)
        entry_row.pack(fill="x")
        tk.Label(entry_row, text="HEX", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_entry_var = tk.StringVar(value="000000")
        self.address_entry = ttk.Entry(
            entry_row, textvariable=self.address_entry_var, width=9
        )
        self.address_entry.pack(side="left", padx=(8, 6))
        self.address_entry.bind("<Return>", lambda _event: self._apply_address_entry())
        self.apply_address_btn = ttk.Button(
            entry_row, text="Aplicar", style="Accent.TButton",
            command=self._apply_address_entry,
        )
        self.apply_address_btn.pack(side="left", padx=(0, 14))

        for label, value in (
            ("CERO", 0x000000),
            ("TODO 1", 0xFFFFFF),
            ("555555", 0x555555),
            ("AAAAAA", 0xAAAAAA),
        ):
            button = ttk.Button(
                entry_row, text=label, style="Small.TButton",
                command=lambda v=value: self._apply_address_value(v),
            )
            button.pack(side="left", padx=(0, 6))
            self.address_preset_buttons.append(button)

        display_row = tk.Frame(manual, bg=SURFACE_2, padx=12, pady=8)
        display_row.pack(fill="x", pady=(12, 0))
        self.address_display_var = tk.StringVar(value="0x000000")
        tk.Label(
            display_row, textvariable=self.address_display_var, bg=SURFACE_2,
            fg=ACCENT, font=(self.mono_font, 23, "bold"),
        ).pack(side="left")
        self.address_binary_var = tk.StringVar(
            value="0000 0000 0000 0000 0000 0000"
        )
        tk.Label(
            display_row, textvariable=self.address_binary_var, bg=SURFACE_2,
            fg=MUTED, font=(self.mono_font, 9),
        ).pack(side="left", padx=(18, 0))
        tk.Label(
            display_row, text="SALIDA A LOS 74HC595", bg=SURFACE_2,
            fg=MUTED, font=(self.ui_font, 8, "bold"),
        ).pack(side="right")

        pulse_card, pulse = self._card(
            page, "Oscilador para osciloscopio",
            "Temporizador en la Pico · sin cambios continuos por USB"
        )
        pulse_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        pulse_row = tk.Frame(pulse, bg=SURFACE)
        pulse_row.pack(fill="x")

        tk.Label(pulse_row, text="SALIDAS", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_pulse_target_var = tk.StringVar(value=ADDRESS_PULSE_TARGETS[0])
        self.address_pulse_target = ttk.Combobox(
            pulse_row, textvariable=self.address_pulse_target_var,
            values=ADDRESS_PULSE_TARGETS, state="readonly", width=18,
            style="Address.TCombobox",
        )
        self.address_pulse_target.pack(side="left", padx=(8, 10))
        self.address_pulse_target.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._on_address_pulse_target_changed(),
        )

        self.address_pulse_output_var = tk.StringVar(value="A0")
        self.address_pulse_output = ttk.Combobox(
            pulse_row, textvariable=self.address_pulse_output_var,
            values=ADDRESS_OUTPUT_NAMES, state="readonly", width=6,
            style="Address.TCombobox",
        )
        self.address_pulse_output.pack(side="left", padx=(0, 14))

        tk.Label(pulse_row, text="BASE HEX", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_pulse_base_var = tk.StringVar(value="000000")
        self.address_pulse_base_entry = ttk.Entry(
            pulse_row, textvariable=self.address_pulse_base_var, width=8,
        )
        self.address_pulse_base_entry.pack(side="left", padx=(8, 14))

        pulse_timing_row = tk.Frame(pulse, bg=SURFACE)
        pulse_timing_row.pack(fill="x", pady=(10, 0))
        tk.Label(pulse_timing_row, text="SEMIPERIODO", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_pulse_half_period_var = tk.StringVar(value="250")
        self.address_pulse_half_period = ttk.Spinbox(
            pulse_timing_row, textvariable=self.address_pulse_half_period_var,
            from_=1, to=10000, increment=1, width=7,
        )
        self.address_pulse_half_period.pack(side="left", padx=(8, 4))
        tk.Label(pulse_timing_row, text="ms", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).pack(side="left")
        self.address_pulse_frequency_var = tk.StringVar(value="2.00 Hz")
        tk.Label(
            pulse_timing_row, textvariable=self.address_pulse_frequency_var,
            bg=SURFACE, fg=ACCENT, font=(self.mono_font, 9, "bold"),
        ).pack(side="left", padx=(8, 14))
        self.address_pulse_half_period_var.trace_add(
            "write", self._update_address_pulse_frequency
        )

        self.address_pulse_start_btn = ttk.Button(
            pulse_timing_row, text="▶  Oscilar", style="Accent.TButton",
            command=self._start_address_pulse,
        )
        self.address_pulse_start_btn.pack(side="left")
        self.address_pulse_stop_btn = ttk.Button(
            pulse_timing_row, text="■  Parar", style="Danger.TButton",
            command=self._stop_address_pulse,
        )
        self.address_pulse_stop_btn.pack(side="left", padx=(8, 0))

        self.address_pulse_status_var = tk.StringVar(
            value="Detenido · usa la NOR desconectada y confirma la onda con el osciloscopio."
        )
        tk.Label(
            pulse, textvariable=self.address_pulse_status_var, bg=SURFACE,
            fg=SUCCESS, font=(self.mono_font, 9), anchor="w",
            wraplength=950, justify="left",
        ).pack(fill="x", pady=(10, 0))
        tk.Label(
            pulse,
            text="Individual: solo conmuta la salida elegida; las demás conservan la base. "
                 "Todas: conmuta A-1…A22 en el mismo flanco de latch. La representación "
                 "LED no está sincronizada durante la oscilación; verifica la señal real.",
            bg=SURFACE, fg=MUTED, font=(self.ui_font, 8), anchor="w",
            wraplength=950, justify="left",
        ).pack(fill="x", pady=(4, 0))

        scan_card, scan = self._card(
            page, "Barrido para osciloscopio",
            "Secuencia repetitiva · detener conserva la última dirección"
        )
        scan_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))

        scan_row = tk.Frame(scan, bg=SURFACE)
        scan_row.pack(fill="x")
        tk.Label(scan_row, text="PATRÓN", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_pattern_var = tk.StringVar(value=ADDRESS_TEST_PATTERNS[0])
        self.address_pattern_combo = ttk.Combobox(
            scan_row, textvariable=self.address_pattern_var,
            values=ADDRESS_TEST_PATTERNS, state="readonly", width=33,
            style="Address.TCombobox",
        )
        self.address_pattern_combo.pack(side="left", padx=(8, 16))

        tk.Label(scan_row, text="ESPERA", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8, "bold")).pack(side="left")
        self.address_interval_var = tk.StringVar(value="500")
        self.address_interval = ttk.Spinbox(
            scan_row, textvariable=self.address_interval_var,
            from_=50, to=10000, increment=50, width=7,
        )
        self.address_interval.pack(side="left", padx=(8, 4))
        tk.Label(scan_row, text="ms + tiempo USB", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).pack(side="left", padx=(0, 14))

        self.address_scan_start_btn = ttk.Button(
            scan_row, text="▶  Iniciar barrido", style="Accent.TButton",
            command=self._start_address_test,
        )
        self.address_scan_start_btn.pack(side="left")
        self.address_scan_stop_btn = ttk.Button(
            scan_row, text="■  Detener", style="Danger.TButton",
            command=self._stop_address_test, state="disabled",
        )
        self.address_scan_stop_btn.pack(side="left", padx=(8, 0))

        compare_row = tk.Frame(scan, bg=SURFACE)
        compare_row.pack(fill="x", pady=(12, 0))
        tk.Frame(compare_row, bg=BORDER, height=1).pack(fill="x", pady=(0, 10))
        tk.Label(
            compare_row, text="COMPARAR CON EL OSCILOSCOPIO",
            bg=SURFACE, fg=TEXT, font=(self.ui_font, 8, "bold"),
        ).pack(side="left")

        self.address_compare_pin_var = tk.StringVar(value="A-1")
        self.address_compare_pin = ttk.Combobox(
            compare_row, textvariable=self.address_compare_pin_var,
            values=ADDRESS_OUTPUT_NAMES, state="readonly", width=6,
            style="Address.TCombobox",
        )
        self.address_compare_pin.pack(side="left", padx=(10, 4))
        self.address_compare_pin.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._update_address_comparison_expected(),
        )

        tk.Label(compare_row, text="Medido (V)", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8)).pack(side="left", padx=(6, 4))
        self.address_measured_var = tk.StringVar(value="")
        self.address_measured_entry = ttk.Entry(
            compare_row, textvariable=self.address_measured_var, width=7,
        )
        self.address_measured_entry.pack(side="left", padx=(0, 10))
        self.address_measured_entry.bind(
            "<Return>", lambda _event: self._compare_address_measurement()
        )

        tk.Label(compare_row, text="LOW ≤", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8)).pack(side="left", padx=(0, 4))
        self.address_vil_var = tk.StringVar(value="1.0")
        self.address_vil_entry = ttk.Entry(
            compare_row, textvariable=self.address_vil_var, width=5,
        )
        self.address_vil_entry.pack(side="left", padx=(0, 10))

        tk.Label(compare_row, text="HIGH ≥", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 8)).pack(side="left", padx=(0, 4))
        self.address_vih_var = tk.StringVar(value="2.3")
        self.address_vih_entry = ttk.Entry(
            compare_row, textvariable=self.address_vih_var, width=5,
        )
        self.address_vih_entry.pack(side="left", padx=(0, 10))
        self.address_compare_btn = ttk.Button(
            compare_row, text="Comparar", style="Small.TButton",
            command=self._compare_address_measurement,
        )
        self.address_compare_btn.pack(side="left")
        self.address_expected_var = tk.StringVar(value="Esperado: LOW")
        tk.Label(
            compare_row, textvariable=self.address_expected_var,
            bg=SURFACE, fg=ACCENT, font=(self.mono_font, 9, "bold"),
        ).pack(side="right", padx=(8, 0))
        self.address_compare_result_var = tk.StringVar(
            value="Ingresa la lectura medida."
        )
        self.address_compare_result = tk.Label(
            scan, textvariable=self.address_compare_result_var, bg=SURFACE,
            fg=MUTED, font=(self.ui_font, 8), anchor="w",
        )
        self.address_compare_result.pack(fill="x", pady=(6, 0))

        history_toolbar = tk.Frame(scan, bg=SURFACE)
        history_toolbar.pack(fill="x", pady=(8, 4))
        tk.Label(
            history_toolbar, text="Historial de comparación",
            bg=SURFACE, fg=MUTED, font=(self.ui_font, 8, "bold"),
        ).pack(side="left")
        ttk.Button(
            history_toolbar, text="Limpiar", style="Small.TButton",
            command=self._clear_address_comparisons,
        ).pack(side="right")
        history_frame = tk.Frame(scan, bg=SURFACE)
        history_frame.pack(fill="x")
        columns = ("time", "address", "output", "expected", "measured", "result")
        self.address_comparison_history = ttk.Treeview(
            history_frame, columns=columns, show="headings", height=3,
            style="Scope.Treeview",
        )
        for column, heading, width in (
            ("time", "Hora", 65),
            ("address", "Dirección", 90),
            ("output", "Salida", 65),
            ("expected", "Esperado", 80),
            ("measured", "Medido", 80),
            ("result", "Comparación", 130),
        ):
            self.address_comparison_history.heading(column, text=heading)
            self.address_comparison_history.column(
                column, width=width, minwidth=width, anchor="center",
                stretch=column == "result",
            )
        self.address_comparison_history.tag_configure(
            "CORRECTO", foreground=SUCCESS
        )
        self.address_comparison_history.tag_configure(
            "DIFERENTE", foreground=DANGER
        )
        self.address_comparison_history.tag_configure(
            "INDETERMINADO", foreground=WARNING
        )
        history_scroll = ttk.Scrollbar(
            history_frame, orient="vertical",
            command=self.address_comparison_history.yview,
        )
        self.address_comparison_history.configure(
            yscrollcommand=history_scroll.set
        )
        self.address_comparison_history.pack(side="left", fill="x", expand=True)
        history_scroll.pack(side="right", fill="y")
        tk.Label(
            scan,
            text="Ajusta LOW/HIGH según la tensión real y la hoja de datos del 74HC595. "
                 "La aplicación no captura el osciloscopio automáticamente.",
            bg=SURFACE, fg=MUTED, font=(self.ui_font, 8), anchor="w",
        ).pack(fill="x", pady=(6, 0))

        self.address_test_status_var = tk.StringVar(
            value="Conecta la sonda a una salida A y GND común."
        )
        tk.Label(
            scan, textvariable=self.address_test_status_var, bg=SURFACE,
            fg=SUCCESS, font=(self.mono_font, 9), anchor="w",
        ).pack(fill="x", pady=(10, 0))
        tk.Label(
            scan,
            text="El intervalo es aproximado: la comunicación USB añade latencia y "
                 "jitter. Prueba con la NOR apagada y desconectada.",
            bg=SURFACE, fg=MUTED, font=(self.ui_font, 8), anchor="w",
        ).pack(fill="x", pady=(4, 0))

        reg_card, regs = self._card(
            page, "Mapa visual de salidas", "LED encendido = nivel lógico alto"
        )
        reg_card.grid(row=3, column=0, sticky="nsew")
        grid_frame = tk.Frame(regs, bg=SURFACE)
        grid_frame.pack(fill="both", expand=True)
        self.address_indicators = []
        register_titles = (
            ("U1 · BYTE BAJO", "Q0→A-1  ·  Q7→A6"),
            ("U2 · BYTE MEDIO", "Q0→A7   ·  Q7→A14"),
            ("U3 · BYTE ALTO", "Q0→A15  ·  Q7→A22"),
        )
        for reg_index, (title, map_label) in enumerate(register_titles):
            grid_frame.columnconfigure(reg_index, weight=1)
            column = tk.Frame(
                grid_frame, bg=SURFACE_2, highlightbackground=BORDER,
                highlightthickness=1, padx=12, pady=8,
            )
            column.grid(
                row=0, column=reg_index, sticky="nsew",
                padx=(0 if reg_index == 0 else 10, 0),
            )
            tk.Label(
                column, text=title, bg=SURFACE_2, fg=ACCENT,
                font=(self.ui_font, 9, "bold"),
            ).pack(anchor="w")
            tk.Label(
                column, text=map_label, bg=SURFACE_2, fg=MUTED,
                font=(self.mono_font, 8),
            ).pack(anchor="w", pady=(2, 6))
            for bit_in_register in range(8):
                bit = reg_index * 8 + bit_in_register
                name = "A-1" if bit == 0 else "A{}".format(bit - 1)
                row = tk.Frame(column, bg=SURFACE_2)
                row.pack(fill="x", pady=1)
                indicator = tk.Canvas(
                    row, width=12, height=12, bg=SURFACE_2,
                    highlightthickness=0,
                )
                indicator.pack(side="left", padx=(0, 8))
                dot = indicator.create_oval(
                    2, 2, 10, 10, fill=SURFACE_3, outline="",
                )
                self.address_indicators.append((indicator, dot))
                variable = tk.IntVar(value=0)
                checkbutton = ttk.Checkbutton(
                    row, text="Q{}   {}".format(bit_in_register, name),
                    variable=variable, command=self._on_address_changed,
                    style="AddressBit.TCheckbutton",
                )
                checkbutton.pack(side="left", anchor="w")
                self.address_vars.append(variable)
                self._address_widgets.append(checkbutton)
        self._update_address_indicators(0)

    def _set_address_widgets(self, enabled):
        state = "normal" if enabled else "disabled"
        for widget in self._address_widgets:
            widget.configure(state=state)

    def _address_from_bits(self):
        value = 0
        for bit, variable in enumerate(self.address_vars):
            if variable.get():
                value |= 1 << bit
        return value

    def _set_address_bits(self, value):
        self._suppress_address = True
        for bit, variable in enumerate(self.address_vars):
            variable.set((value >> bit) & 1)
        self._suppress_address = False

    def _update_address_display(self, value):
        value &= 0xFFFFFF
        self.address_value = value
        self.address_display_var.set("0x{:06X}".format(value))
        binary = "{:024b}".format(value)
        self.address_binary_var.set(" ".join(
            binary[index:index + 4] for index in range(0, 24, 4)
        ))
        self.address_entry_var.set("{:06X}".format(value))
        if hasattr(self, "info_address"):
            self.info_address.set("0x{:06X}".format(value))
        self._update_address_indicators(value)
        self._update_address_comparison_expected()

    def _update_address_indicators(self, value):
        indicators = getattr(self, "address_indicators", ())
        for bit, (canvas, dot) in enumerate(indicators):
            canvas.itemconfigure(
                dot, fill=ACCENT if value & (1 << bit) else SURFACE_3
            )

    def _update_address_comparison_expected(self):
        if not hasattr(self, "address_expected_var"):
            return
        bit = address_output_bit(self.address_compare_pin_var.get())
        level = "HIGH" if self.address_value & (1 << bit) else "LOW"
        self.address_expected_var.set("Esperado: {}".format(level))
        self.address_compare_result_var.set(
            "Ingresa una lectura nueva para comparar."
        )
        self.address_compare_result.configure(fg=MUTED)

    def _compare_address_measurement(self):
        if not self._test_ready():
            return
        try:
            measured = float(
                self.address_measured_var.get().strip().replace(",", ".")
            )
            vil = float(self.address_vil_var.get().strip().replace(",", "."))
            vih = float(self.address_vih_var.get().strip().replace(",", "."))
            bit = address_output_bit(self.address_compare_pin_var.get())
        except ValueError as error:
            self._show_error(
                device.DeviceError(str(error) or "Ingresa tensiones válidas."),
                title="Comparación de osciloscopio",
            )
            return
        if not all(math.isfinite(value) for value in (measured, vil, vih)):
            self._show_error(
                device.DeviceError("Las tensiones deben ser valores finitos."),
                title="Comparación de osciloscopio",
            )
            return
        if measured < 0 or vil < 0 or vih < 0 or vil >= vih:
            self._show_error(
                device.DeviceError(
                    "Usa tensiones no negativas y un límite LOW menor que HIGH."
                ),
                title="Comparación de osciloscopio",
            )
            return

        expected_high = bool(self.address_value & (1 << bit))
        result = compare_logic_level(expected_high, measured, vil, vih)
        color = {
            "CORRECTO": SUCCESS,
            "DIFERENTE": DANGER,
            "INDETERMINADO": WARNING,
        }[result]

        output = self.address_compare_pin_var.get()
        expected = "HIGH" if expected_high else "LOW"
        self.address_compare_result_var.set(
            "{} · esperado {} · leído {:.3f} V".format(
                result, expected, measured
            )
        )
        self.address_compare_result.configure(fg=color)
        self.address_comparison_history.insert(
            "", 0,
            values=(
                time.strftime("%H:%M:%S"),
                "{:06X}".format(self.address_value),
                output,
                expected,
                "{:.3f} V".format(measured),
                result,
            ),
            tags=(result,),
        )
        rows = self.address_comparison_history.get_children()
        for item in rows[50:]:
            self.address_comparison_history.delete(item)
        self._set_status(
            "{} · {} en 0x{:06X}".format(result, output, self.address_value)
        )

    def _clear_address_comparisons(self):
        for item in self.address_comparison_history.get_children():
            self.address_comparison_history.delete(item)
        self.address_compare_result_var.set("Historial limpiado.")
        self.address_compare_result.configure(fg=MUTED)

    def _on_address_pulse_target_changed(self):
        if self.address_pulse_target_var.get() == ADDRESS_PULSE_TARGETS[1]:
            self.address_pulse_output.configure(state="disabled")
        else:
            self.address_pulse_output.configure(
                state="readonly" if self._test_ready() else "disabled"
            )

    def _update_address_pulse_frequency(self, *_args):
        try:
            half_period_ms = float(
                self.address_pulse_half_period_var.get().strip()
            )
        except ValueError:
            self.address_pulse_frequency_var.set("— Hz")
            return
        if not math.isfinite(half_period_ms) or half_period_ms <= 0:
            self.address_pulse_frequency_var.set("— Hz")
            return
        frequency = address_pulse_frequency_hz(half_period_ms)
        self.address_pulse_frequency_var.set("{:.2f} Hz".format(frequency))

    def _start_address_pulse(self):
        if not self._test_ready():
            return
        try:
            base_text = (
                self.address_pulse_base_var.get().strip().lower().replace("0x", "")
            )
            base = int(base_text, 16)
            half_period_ms = int(self.address_pulse_half_period_var.get().strip())
            mask = address_pulse_mask(
                self.address_pulse_target_var.get(),
                self.address_pulse_output_var.get(),
            )
        except ValueError as error:
            self._show_error(
                device.DeviceError(str(error) or "Parámetros de pulso no válidos."),
                title="Oscilador de direcciones",
            )
            return
        if not 0 <= base <= 0xFFFFFF:
            self._show_error(
                device.DeviceError("La base debe estar entre 000000 y FFFFFF."),
                title="Oscilador de direcciones",
            )
            return
        if not 1 <= half_period_ms <= 10000:
            self._show_error(
                device.DeviceError(
                    "El semiperiodo debe estar entre 1 y 10000 ms."
                ),
                title="Oscilador de direcciones",
            )
            return

        self.address_pulse_command_busy = True
        self.address_pulse_status_var.set("Iniciando temporizador en la Pico…")
        self._update_states()

        def done(tokens):
            self.address_pulse_command_busy = False
            if len(tokens) < 2 or tokens[:2] != ["PULSE", "RUNNING"]:
                self._update_states()
                self._show_error(
                    device.DeviceError("La Pico no confirmó el inicio del pulso.")
                )
                return
            self.address_pulse_active = True
            self.address_pulse_base = base
            self.address_pulse_mask = mask
            self._set_address_bits(base)
            self._update_address_display(base)
            target = (
                "todas las salidas"
                if mask == 0xFFFFFF else self.address_pulse_output_var.get()
            )
            self.address_pulse_status_var.set(
                "OSCILANDO · {} · base 0x{:06X} · semiperiodo {} ms · {:.2f} Hz"
                .format(
                    target, base, half_period_ms,
                    address_pulse_frequency_hz(half_period_ms),
                )
            )
            self._set_status("Oscilador activo: {}".format(target))
            self._post_log(
                "info",
                "PULSE iniciado · {} · base {:06X} · {} ms".format(
                    target, base, half_period_ms
                ),
            )
            self._update_states()

        def error(exc):
            self.address_pulse_command_busy = False
            self.address_pulse_status_var.set("No se pudo iniciar el oscilador.")
            self._update_states()
            self._show_error(exc, title="Error al iniciar el pulso")

        command = "PULSE {:06X} {:06X} {}".format(
            base, mask, half_period_ms * 1000
        )
        self._run_async(
            lambda: self.link.command(command, timeout=5),
            done, error,
        )

    def _stop_address_pulse(self):
        if (not self._ready() or not self.address_pulse_active
                or self.address_pulse_command_busy or self.mode_busy):
            return
        self.address_pulse_command_busy = True
        self.address_pulse_status_var.set("Deteniendo y restaurando la base…")
        self._update_states()

        def done(tokens):
            self.address_pulse_command_busy = False
            if len(tokens) < 2 or tokens[0] != "PULSE":
                self._update_states()
                self._show_error(
                    device.DeviceError("La Pico no confirmó la parada del pulso.")
                )
                return
            self.address_pulse_active = False
            self._set_address_bits(self.address_pulse_base)
            self._update_address_display(self.address_pulse_base)
            self.address_pulse_status_var.set(
                "Detenido · base 0x{:06X} restaurada.".format(
                    self.address_pulse_base
                )
            )
            self._set_status("Oscilador detenido; dirección base restaurada.")
            self._post_log("info", "PULSE detenido")
            self._update_states()

        def error(exc):
            self.address_pulse_command_busy = False
            self._update_states()
            self._show_error(exc, title="Error al detener el pulso")

        self._run_async(
            lambda: self.link.command("STOPPULSE", timeout=5),
            done, error,
        )

    def _on_address_changed(self):
        if self._suppress_address:
            return
        value = self._address_from_bits()
        self._update_address_display(value)
        self._schedule_address_send(value)

    def _schedule_address_send(self, value):
        if self.address_after is not None:
            self.root.after_cancel(self.address_after)
        self.address_after = self.root.after(60, lambda: self._send_address(value))

    def _send_address(self, value):
        self.address_after = None
        if not self._test_ready():
            return
        value &= 0xFFFFFF

        self.address_command_busy = True
        self._update_states()

        def done(response):
            self.address_command_busy = False
            self._on_address_sent(value, response)
            self._update_states()

        def error(exc):
            self.address_command_busy = False
            self._update_states()
            self._show_error(exc)

        self._run_async(
            lambda: self.link.command("SETADDR {:06X}".format(value)),
            on_success=done,
            on_error=error,
        )

    def _on_address_sent(self, value, tokens):
        sent = value
        if len(tokens) >= 2:
            try:
                sent = int(tokens[1], 16)
            except ValueError:
                pass
        self._set_address_bits(sent)
        self._update_address_display(sent)
        for gpio, level in ((18, 0), (19, sent & 1), (20, 0)):
            controls = self.pin_controls.get(gpio)
            if controls is not None:
                controls["mode"].set("Salida")
                controls["current"] = level
                self._set_pin_value(gpio, level)
                self._update_pin_row(gpio)
        self._set_status("Dirección 0x{:06X} aplicada.".format(sent))

    def _start_address_test(self):
        if not self._test_ready():
            return
        try:
            interval_ms = int(self.address_interval_var.get().strip())
            sequence = address_test_values(self.address_pattern_var.get())
        except ValueError as error:
            self._show_error(
                device.DeviceError(str(error) or "Intervalo no válido."),
                title="Prueba de direcciones",
            )
            return
        if not 50 <= interval_ms <= 10000:
            self._show_error(
                device.DeviceError("La espera debe estar entre 50 y 10000 ms."),
                title="Prueba de direcciones",
            )
            return

        if self.address_after is not None:
            self.root.after_cancel(self.address_after)
            self.address_after = None

        stop_event = threading.Event()
        self.address_test_stop = stop_event
        self.address_test_busy = True
        self.address_test_status_var.set("Iniciando barrido…")
        self._set_status("Barrido de direcciones: {}".format(
            self.address_pattern_var.get()
        ))
        self._post_log(
            "info", "Barrido iniciado · {} · espera {} ms".format(
                self.address_pattern_var.get(), interval_ms
            )
        )
        self._update_states()
        interval = interval_ms / 1000.0
        pattern_name = self.address_pattern_var.get()

        def work():
            step = 0
            try:
                while True:
                    if stop_event.is_set():
                        break
                    value = sequence[step % len(sequence)]
                    response = self.link.command(
                        "SETADDR {:06X}".format(value), timeout=5, log=False
                    )
                    if (len(response) < 2 or response[0] != "ADDR"
                            or int(response[1], 16) != value):
                        raise device.DeviceError(
                            "La Pico no confirmó la dirección {:06X}.".format(value)
                        )
                    step += 1
                    cycle = (step - 1) // len(sequence) + 1
                    position = (step - 1) % len(sequence) + 1
                    self.ui_queue.put((
                        "call",
                        lambda v=value, s=position, c=cycle: (
                            self._on_address_test_step(
                                pattern_name, v, s, len(sequence), c
                            )
                        ),
                    ))
                    if stop_event.wait(interval):
                        break
            except Exception as error:
                self.ui_queue.put((
                    "call", lambda e=error: self._finish_address_test(e)
                ))
            else:
                self.ui_queue.put((
                    "call", lambda: self._finish_address_test(None)
                ))

        threading.Thread(target=work, daemon=True).start()

    def _on_address_test_step(self, pattern, value, step, count, cycle):
        self._set_address_bits(value)
        self._update_address_display(value)
        self.address_test_status_var.set(
            "{}  ·  paso {:02d}/{}  ·  ciclo {}  ·  0x{:06X}".format(
                pattern, step, count, cycle, value
            )
        )

    def _stop_address_test(self):
        if self.address_test_stop is None:
            return
        self.address_test_stop.set()
        self.address_test_status_var.set(
            "Deteniendo tras la orden serie en curso…"
        )
        self._post_log("info", "Solicitud de parada del barrido de direcciones")
        self.address_scan_stop_btn.configure(state="disabled")

    def _finish_address_test(self, error):
        self.address_test_busy = False
        self.address_test_stop = None
        if error is None:
            self.address_test_status_var.set(
                "Barrido detenido. La última dirección permanece aplicada."
            )
            self._set_status("Barrido de direcciones detenido.")
            self._post_log("info", "Barrido de direcciones detenido")
        else:
            self.address_test_status_var.set("Error durante el barrido.")
            self._show_error(error, title="Error en prueba de direcciones")
        self._update_states()

    def _apply_address_entry(self):
        text = self.address_entry_var.get().strip().lower().replace("0x", "")
        try:
            value = int(text, 16)
        except ValueError:
            self._show_error(device.DeviceError("Dirección hexadecimal no válida."))
            return
        if not 0 <= value <= 0xFFFFFF:
            self._show_error(device.DeviceError(
                "La dirección debe estar entre 000000 y FFFFFF."
            ))
            return
        self._apply_address_value(value)

    def _apply_address_value(self, value):
        if not self._test_ready():
            return
        value &= 0xFFFFFF
        self._set_address_bits(value)
        self._update_address_display(value)
        self._send_address(value)

    def _build_nor_page(self, page):
        page.columnconfigure(0, weight=1)
        page.columnconfigure(1, weight=1)
        page.rowconfigure(1, weight=1)

        self.nor_banner = tk.Frame(
            page, bg="#2a1a20", highlightbackground="#2a1a20",
            highlightthickness=1,
        )
        self.nor_banner.grid(row=0, column=0, columnspan=2, sticky="ew",
                             pady=(0, 14))
        self.nor_banner_label = tk.Label(
            self.nor_banner,
            text="Sin conexión · elige el modo en Conexión.",
            bg="#2a1a20", fg=DANGER, font=(self.ui_font, 9),
            anchor="w", padx=12, pady=8, justify="left", wraplength=1000,
        )
        self.nor_banner_label.pack(fill="x")

        id_card, ident = self._card(page, "Identificación", "Autoselect AMD · 8 bits")
        id_card.grid(row=1, column=0, sticky="nsew", padx=(0, 14))

        buttons = tk.Frame(ident, bg=SURFACE)
        buttons.pack(fill="x")
        self.read_id_btn = ttk.Button(buttons, text="Leer ID",
                                      style="Accent.TButton", command=self._read_id)
        self.read_id_btn.pack(side="left")
        self.safe_btn = ttk.Button(buttons, text="Estado seguro",
                                   style="Danger.TButton", command=self._send_safe)
        self.safe_btn.pack(side="left", padx=(8, 0))

        results = tk.Frame(ident, bg=SURFACE)
        results.pack(fill="x", pady=(16, 0))
        self.nor_mfr_var = tk.StringVar(value="—")
        self.nor_dev_var = tk.StringVar(value="—")
        self._result_row(results, "Fabricante", self.nor_mfr_var)
        self._result_row(results, "Dispositivo", self.nor_dev_var)

        tk.Label(ident, text="Leer byte", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9, "bold")).pack(anchor="w", pady=(18, 6))
        byte_row = tk.Frame(ident, bg=SURFACE)
        byte_row.pack(fill="x")
        self.nor_read_addr_var = tk.StringVar(value="000000")
        self.nor_read_entry = ttk.Entry(byte_row, textvariable=self.nor_read_addr_var,
                                        width=10)
        self.nor_read_entry.pack(side="left")
        self.nor_read_btn = ttk.Button(byte_row, text="Leer",
                                       style="Small.TButton",
                                       command=self._read_nor_byte)
        self.nor_read_btn.pack(side="left", padx=8)
        self.nor_byte_var = tk.StringVar(value="—")
        tk.Label(byte_row, textvariable=self.nor_byte_var, bg=SURFACE, fg=ACCENT,
                 font=(self.mono_font, 12, "bold")).pack(side="left", padx=8)

        self.nor_message_var = tk.StringVar(
            value="Selecciona «Leer NOR» en Conexión y pulsa «Conectar y leer ID»."
        )
        tk.Label(ident, textvariable=self.nor_message_var, bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), wraplength=430,
                 justify="left").pack(anchor="w", pady=(16, 0))

        dump_card, dump = self._card(page, "Volcado", "16 MB · CRC32")
        dump_card.grid(row=1, column=1, sticky="nsew")
        form = tk.Frame(dump, bg=SURFACE)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        tk.Label(form, text="Inicio", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).grid(row=0, column=0, sticky="w", pady=3)
        self.dump_start_var = tk.StringVar(value="000000")
        self.dump_start_entry = ttk.Entry(form, textvariable=self.dump_start_var,
                                          width=10)
        self.dump_start_entry.grid(row=0, column=1, sticky="w", padx=8)
        tk.Label(form, text="Longitud", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).grid(row=1, column=0, sticky="w", pady=3)
        self.dump_length_var = tk.StringVar(value="16777216")
        self.dump_length_entry = ttk.Entry(form, textvariable=self.dump_length_var,
                                           width=10)
        self.dump_length_entry.grid(row=1, column=1, sticky="w", padx=8)
        tk.Label(form, text="bytes", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).grid(row=1, column=2, sticky="w")
        tk.Label(form, text="Archivo", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).grid(row=2, column=0, sticky="w", pady=3)
        default_dump = Path.cwd() / "dumps" / (
            "nor_" + time.strftime("%Y%m%d_%H%M%S") + ".bin"
        )
        self.dump_path_var = tk.StringVar(value=str(default_dump))
        self.dump_path_entry = ttk.Entry(form, textvariable=self.dump_path_var)
        self.dump_path_entry.grid(row=2, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Button(form, text="Elegir…", style="Small.TButton",
                   command=self._choose_dump_path).grid(
            row=2, column=3, sticky="e"
        )

        actions = tk.Frame(dump, bg=SURFACE)
        actions.pack(fill="x", pady=(14, 0))
        self.dump_btn = ttk.Button(actions, text="Iniciar volcado",
                                   style="Accent.TButton", command=self._start_dump)
        self.dump_btn.pack(side="left")

        self.dump_progress = ttk.Progressbar(dump, style="TProgressbar", maximum=100)
        self.dump_progress.pack(fill="x", pady=(14, 6))
        self.dump_status_var = tk.StringVar(value="Listo para volcar.")
        tk.Label(dump, textvariable=self.dump_status_var, bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), justify="left",
                 wraplength=440).pack(anchor="w")

    def _result_row(self, parent, label, variable):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=4)
        tk.Label(row, text=label, bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), width=13, anchor="w").pack(side="left")
        tk.Label(row, textvariable=variable, bg=SURFACE, fg=TEXT,
                 font=(self.mono_font, 12), anchor="w").pack(side="left")

    def _read_id(self):
        if not self._reader_ready():
            return
        self.nor_busy = True
        self._update_states()
        self.nor_message_var.set("Leyendo ID…")

        def done(tokens):
            self.nor_busy = False
            self._update_states()
            if len(tokens) < 3:
                self._show_error(device.DeviceError("Respuesta de ID no válida."))
                return
            try:
                manufacturer = int(tokens[1], 16)
                device_id = int(tokens[2], 16)
            except ValueError:
                self._show_error(device.DeviceError("ID no válido."))
                return
            self.nor_mfr_var.set("0x{:02X}".format(manufacturer))
            self.nor_dev_var.set("0x{:02X}".format(device_id))
            no_answer = (manufacturer in (0x00, 0xFF)
                         and device_id in (0x00, 0xFF))
            if no_answer:
                vendor = "sin respuesta"
                self.nor_message_var.set(
                    "La NOR no responde · revisa VCC (43), VCCQ (29), "
                    "GND (33/52) y CE# (32) / OE# (34)"
                )
                self._set_status(
                    "Sin respuesta de la NOR · ID {:02X} {:02X}".format(
                        manufacturer, device_id
                    )
                )
                self._post_log(
                    "error",
                    "ID sin respuesta ({:02X} {:02X}); la NOR no está "
                    "conduciendo DQ".format(manufacturer, device_id),
                )
            else:
                if manufacturer == 0xC2 and device_id == 0x7E:
                    vendor = "Macronix MX29GL128F"
                elif manufacturer == 0xC2:
                    vendor = "Macronix (variante 0x{:02X})".format(device_id)
                else:
                    vendor = "Desconocido"
                self.nor_message_var.set("ID leído · {}".format(vendor))
                self._set_status(
                    "ID: {:02X} {:02X}".format(manufacturer, device_id)
                )
                self._post_log(
                    "info",
                    "ID leído: fabricante=0x{:02X} "
                    "dispositivo=0x{:02X}".format(manufacturer, device_id),
                )
            if no_answer:
                messagebox.showwarning(
                    "ID no válido",
                    "El ID es 0x00/0xFF, lo que indica que la NOR no está "
                    "conduciendo el bus de datos.\n\n"
                    "Comprueba, con el circuito apagado:\n"
                    "• VCC pin 43 y VCCQ pin 29 a 3,3 V\n"
                    "• GND de la NOR (33/52) unido al GND de la Pico\n"
                    "• Continuidad de CE# (32) y OE# (34) hasta los GPIO\n"
                    "• Que la NOR no siga cargada por la placa PS3 apagada\n\n"
                    "Con el circuito encendido, CE# y OE# deben bajar a 0 V "
                    "mientras se lee.",
                )

        def error(exc):
            self.nor_busy = False
            self._update_states()
            self.nor_message_var.set("Error al leer el ID.")
            self._show_error(exc, title="Error al leer ID")

        self._run_async(lambda: self.link.command("ID", timeout=8), done, error)

    def _read_nor_byte(self):
        if not self._reader_ready():
            return
        text = self.nor_read_addr_var.get().strip().lower().replace("0x", "")
        try:
            address = int(text, 16)
        except ValueError:
            self._show_error(device.DeviceError("Dirección hexadecimal no válida."))
            return
        if not 0 <= address <= 0xFFFFFF:
            self._show_error(device.DeviceError(
                "La dirección debe estar entre 000000 y FFFFFF."
            ))
            return
        self.nor_busy = True
        self._update_states()
        self.nor_message_var.set("Leyendo 0x{:06X}…".format(address))

        def done(tokens):
            self.nor_busy = False
            self._update_states()
            try:
                value = int(tokens[1], 16)
            except (IndexError, ValueError):
                self._show_error(device.DeviceError("Respuesta de lectura no válida."))
                return
            self.nor_byte_var.set("0x{:02X}".format(value))
            self.nor_message_var.set("Byte en 0x{:06X}: 0x{:02X}".format(address, value))
            self._post_log("info", "READ 0x{:06X} = 0x{:02X}".format(address, value))

        def error(exc):
            self.nor_busy = False
            self._update_states()
            self.nor_message_var.set("Error de lectura.")
            self._show_error(exc, title="Error de lectura NOR")

        self._run_async(
            lambda: self.link.command("READ {:06X}".format(address), timeout=5),
            done, error,
        )

    def _send_safe(self):
        if (not self._ready() or self.address_test_busy
                or self.address_command_busy or self.address_pulse_command_busy):
            return

        def done(_tokens):
            self._set_status("Estado seguro aplicado.")
            self._post_log("info", "SAFE aplicado")
            self._run_async(
                lambda: self.link.command("STATUS"),
                on_success=lambda response: self._apply_status(
                    device.parse_status(response)
                ),
                on_error=self._show_error,
            )

        self._run_async(lambda: self.link.command("SAFE"), done, self._show_error)

    def _switch_mode(self):
        if (not self._ready() or self.mode_busy or self.nor_busy
                or self.dump_busy or self.address_test_busy
                or self.address_command_busy or self.address_pulse_command_busy):
            return

        target_mode = "test" if self.operation_mode == "read" else "read"
        if target_mode == "test" and not messagebox.askyesno(
            "Volver al modo de pruebas",
            "Desconecta la alimentación y todas las señales de la NOR antes "
            "de activar las pruebas de pines. ¿La NOR está completamente "
            "desconectada?",
            parent=self.root,
        ):
            return
        if target_mode == "read" and not messagebox.askyesno(
            "Activar modo lectura",
            "La NOR debe estar conectada, con GND común y alimentada a 3,3 V. "
            "Este modo solo lee; no borra ni programa.\n\n"
            "¿La NOR está conectada y alimentada?",
            parent=self.root,
        ):
            return

        if self.address_after is not None:
            self.root.after_cancel(self.address_after)
            self.address_after = None

        self.mode_busy = True
        self._update_states()

        def done(tokens):
            self.mode_busy = False
            if len(tokens) < 2 or tokens[1] != target_mode.upper():
                self._update_states()
                self._show_error(
                    device.DeviceError("Respuesta de cambio de modo no válida.")
                )
                return
            self.operation_mode = target_mode
            self.address_pulse_active = False
            self.address_pulse_base = 0
            self.address_pulse_mask = 0
            self.address_pulse_base_var.set("000000")
            self.address_pulse_status_var.set(
                "Detenido · cambio de modo; salidas en estado seguro."
            )
            for gpio, controls in self.pin_controls.items():
                if gpio < 8 or gpio == 15:
                    controls["mode"].set("Entrada")
                    self._set_pin_value(gpio, None)
                else:
                    controls["mode"].set("Salida")
                    self._set_pin_value(gpio, SAFE_VALUES[gpio])
            self._set_address_bits(0)
            self._update_address_display(0)
            self._set_status(
                "Modo {} activado.".format(
                    "lectura" if target_mode == "read" else "pruebas"
                )
            )
            self._post_log("info", "Modo {} activado".format(target_mode))
            self.connection_profile_var.set(target_mode)
            self._update_connection_profile()
            if target_mode == "read":
                self.show_page("nor")
            self._update_states()

        def error(exc):
            self.mode_busy = False
            self._update_states()
            self._show_error(exc, title="Error al cambiar de modo")

        self._run_async(
            lambda: self.link.command("MODE {}".format(target_mode.upper())),
            done, error,
        )

    def _choose_dump_path(self):
        current = Path(self.dump_path_var.get()).expanduser()
        initial = current.parent if current.parent.exists() else Path.home()
        path = filedialog.asksaveasfilename(
            title="Guardar volcado NOR",
            defaultextension=".bin",
            filetypes=[("Binario", "*.bin"), ("Todos", "*.*")],
            initialdir=str(initial),
            initialfile=current.name,
        )
        if path:
            self.dump_path_var.set(path)

    def _start_dump(self):
        if not self._reader_ready():
            return
        try:
            start = int(
                self.dump_start_var.get().strip().lower().replace("0x", ""), 16
            )
            length = int(self.dump_length_var.get().strip())
        except ValueError:
            self._show_error(device.DeviceError("Inicio o longitud no válidos."))
            return
        if start < 0 or length <= 0 or start + length > 0x1000000:
            self._show_error(device.DeviceError("Rango fuera de la memoria de 16 MB."))
            return
        path = Path(self.dump_path_var.get()).expanduser()
        if not path.suffix:
            path = path.with_suffix(".bin")
        if path.exists():
            if not messagebox.askyesno(
                "Sobrescribir", "{} ya existe. ¿Sobrescribir?".format(path)
            ):
                return
        self.dump_busy = True
        self.dump_progress["value"] = 0
        self.dump_status_var.set("Volcando…")
        self._update_states()

        def work():
            return self.link.dump(
                start, length, destination=path,
                progress=self._progress_callback("dump"),
            )

        def done(result):
            self.dump_busy = False
            self._update_states()
            crc, _data = result
            self.dump_progress["value"] = 100
            self.dump_status_var.set(
                "Completado · CRC32 0x{:08X} · {}".format(crc, path.name)
            )
            self._set_status("Volcado guardado: {}".format(path))
            self._post_log(
                "info",
                "Volcado completado: {} · CRC32 0x{:08X}".format(path, crc),
            )

        def error(exc):
            self.dump_busy = False
            self._update_states()
            self.dump_status_var.set("Error en el volcado.")
            self._show_error(exc, title="Error de volcado")

        self._run_async(work, done, error)

    def _build_firmware_page(self, page):
        page.rowconfigure(1, weight=1)

        fw_card, fw = self._card(page, "Firmware C · nor_reader.uf2",
                                 "Pico SDK · sin MicroPython")
        fw_card.pack(fill="x", pady=(0, 14))

        top = tk.Frame(fw, bg=SURFACE)
        top.pack(fill="x")
        tk.Label(top, text="Placa", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).pack(side="left")
        self.board_var = tk.StringVar(value="Raspberry Pi Pico")
        ttk.Combobox(top, textvariable=self.board_var, values=list(BOARD_SLUGS),
                     state="readonly", width=24).pack(side="left", padx=8)
        self.build_btn = ttk.Button(top, text="Compilar", style="Accent.TButton",
                                    command=self._build_firmware)
        self.build_btn.pack(side="left", padx=(8, 0))
        self.choose_uf2_btn = ttk.Button(top, text="Elegir UF2…",
                                         style="Small.TButton",
                                         command=self._choose_uf2)
        self.choose_uf2_btn.pack(side="left", padx=8)
        self.install_btn = ttk.Button(top, text="Instalar firmware",
                                      style="Accent.TButton",
                                      command=self._install_firmware)
        self.install_btn.pack(side="left")
        self.bootsel_btn = ttk.Button(top, text="Reiniciar en BOOTSEL",
                                      style="Ghost.TButton",
                                      command=self._request_bootsel)
        self.bootsel_btn.pack(side="left", padx=8)
        ttk.Button(top, text="Monitor", style="Ghost.TButton",
                   command=lambda: self.show_page("monitor")).pack(side="left")

        path_row = tk.Frame(fw, bg=SURFACE)
        path_row.pack(fill="x", pady=(12, 0))
        tk.Label(path_row, text="UF2", bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9)).pack(side="left")
        tk.Label(path_row, textvariable=self.firmware_path_var, bg=SURFACE,
                 fg=MUTED, font=(self.mono_font, 8), anchor="w").pack(
            side="left", padx=8, fill="x", expand=True
        )

        status_row = tk.Frame(fw, bg=SURFACE)
        status_row.pack(fill="x", pady=(12, 0))
        self.boot_pill = StatusPill(status_row, "Sin unidad BOOTSEL", MUTED,
                                    bg=SURFACE, font=(self.ui_font, 9, "bold"))
        self.boot_pill.pack(side="left")

        self.fw_message_var = tk.StringVar(
            value="Mantén BOOTSEL mientras conectas la Pico, o usa "
                  "'Reiniciar en BOOTSEL'."
        )
        tk.Label(fw, textvariable=self.fw_message_var, bg=SURFACE, fg=MUTED,
                 font=(self.ui_font, 9), justify="left",
                 wraplength=900).pack(anchor="w", pady=(8, 0))
        self.fw_progress = ttk.Progressbar(fw, style="TProgressbar", maximum=100)
        self.fw_progress.pack(fill="x", pady=(12, 0))

        diag_card, diag = self._card(page, "Diagnóstico")
        diag_card.pack(fill="both", expand=True)
        self.diag_text = tk.Text(
            diag, height=8, bg="#0a0d13", fg=TEXT,
            font=(self.mono_font, 8), relief="flat", bd=0,
            padx=10, pady=8, state="disabled", wrap="word",
        )
        self.diag_text.pack(fill="both", expand=True)

    def _build_firmware(self):
        if self.fw_busy:
            return
        script = Path(__file__).resolve().parent / "firmware" / "build.sh"
        if not script.is_file():
            self._show_error(device.DeviceError(
                "No se encontró {}".format(script)
            ))
            return
        env = os.environ.copy()
        if not env.get("PICO_SDK_PATH"):
            candidate = Path.home() / "pico-sdk"
            if candidate.is_dir():
                env["PICO_SDK_PATH"] = str(candidate)
        if not env.get("PICO_SDK_PATH"):
            self._show_error(device.DeviceError(
                "PICO_SDK_PATH no está definido.\n\n"
                "En Arch:\n"
                "  git clone https://github.com/raspberrypi/pico-sdk "
                "~/pico-sdk --recurse-submodules\n"
                "  export PICO_SDK_PATH=$HOME/pico-sdk\n\n"
                "Instala también cmake, ninja y arm-none-eabi-gcc."
            ), title="Pico SDK no configurado")
            return
        missing = [tool for tool in ("cmake", "ninja", "arm-none-eabi-gcc")
                   if shutil.which(tool) is None]
        if missing:
            self._show_error(device.DeviceError(
                "Faltan herramientas: {}\n\nEn Arch:\n"
                "  sudo pacman -S --needed base-devel cmake ninja "
                "arm-none-eabi-gcc arm-none-eabi-newlib".format(
                    ", ".join(missing)
                )
            ), title="Toolchain incompleto")
            return

        board = BOARD_SLUGS.get(self.board_var.get(), "pico")
        env["PICO_BOARD"] = board
        self.fw_busy = True
        self._update_states()
        self.fw_message_var.set("Compilando para {}…".format(self.board_var.get()))
        self.fw_progress["value"] = 0
        self._post_log("info", "Compilando firmware para {}…".format(board))

        def work():
            return subprocess.run(
                ["bash", str(script)], cwd=str(script.parent), env=env,
                capture_output=True, text=True,
            )

        def done(result):
            self.fw_busy = False
            self._update_states()
            output = (result.stdout or "").strip()
            errors = (result.stderr or "").strip()
            if output:
                self._post_log("info", output)
            if errors:
                self._post_log("warn", errors)
            if result.returncode != 0:
                self.fw_message_var.set("La compilación falló. Revisa el monitor.")
                self._show_error(device.DeviceError(
                    "La compilación falló. Revisa el monitor para más detalles."
                ), title="Error de compilación")
                return
            uf2 = device.default_firmware_path()
            self.firmware_path_var.set(str(uf2))
            self.fw_message_var.set(
                "Compilación completada. Conecta la Pico en BOOTSEL e instala."
            )
            self.fw_progress["value"] = 100
            self._set_status("Firmware compilado.")
            self._post_log("info", "Firmware listo: {}".format(uf2))

        self._run_async(work, done, self._firmware_error)

    def _choose_uf2(self):
        current = Path(self.firmware_path_var.get()).expanduser()
        initial = current.parent if current.parent.exists() else Path.home()
        path = filedialog.askopenfilename(
            title="Seleccionar firmware UF2",
            filetypes=[("UF2", "*.uf2"), ("Todos", "*.*")],
            initialdir=str(initial),
        )
        if path:
            self.firmware_path_var.set(path)
            self.fw_message_var.set(
                "UF2 seleccionado. Instálalo con la Pico en BOOTSEL."
            )

    def _request_bootsel(self):
        if not self.connected:
            self._show_error(device.DeviceError(
                "La Pico no está conectada por serie. Mantén pulsado BOOTSEL "
                "mientras conectas el USB."
            ), title="BOOTSEL manual")
            return
        self._set_status("Reiniciando en BOOTSEL…")

        def work():
            try:
                self.link.command("BOOTSEL", timeout=2)
            except Exception:
                pass
            try:
                self.link.close()
            except Exception:
                pass
            return True

        def done(_result):
            self.connected = False
            self._update_states()
            self.header_pill.set("Desconectado", MUTED)
            self.fw_message_var.set(
                "La Pico se está reiniciando en BOOTSEL. "
                "Espera a que aparezca la unidad."
            )
            self._set_status("Pico en BOOTSEL.")
            self.root.after(2500, self.refresh_all)

        self._run_async(work, done, self._firmware_error)

    def _install_firmware(self):
        if self.fw_busy:
            return
        uf2 = Path(self.firmware_path_var.get()).expanduser()
        if not uf2.is_file():
            self._show_error(device.DeviceError(
                "No se encontró el UF2:\n{}\n\nCompila el firmware o elige un archivo.".format(uf2)
            ), title="UF2 no encontrado")
            return
        try:
            device.validate_uf2(uf2)
        except device.DeviceError as error:
            self._show_error(error, title="UF2 no válido")
            return

        self.fw_busy = True
        self._update_states()
        self.fw_progress["value"] = 0
        self.fw_message_var.set("Preparando instalación…")
        self._set_status("Instalando firmware…")

        def work():
            if self.link.is_open:
                try:
                    self.link.command("BOOTSEL", timeout=2)
                except Exception:
                    pass
                try:
                    self.link.close()
                except Exception:
                    pass
            deadline = time.monotonic() + 25
            drive = None
            while time.monotonic() < deadline:
                boot_drives = [
                    item for item in device.find_drives()
                    if item.kind == "bootsel"
                ]
                if boot_drives:
                    drive = boot_drives[0]
                    break
                time.sleep(0.5)
            if drive is None:
                raise device.DeviceError(
                    "No se detectó la unidad BOOTSEL.\n\n"
                    "Mantén pulsado BOOTSEL mientras conectas la Pico "
                    "por USB y vuelve a intentarlo."
                )
            device.install_uf2(
                uf2, drive, progress=self._progress_callback("firmware")
            )
            return drive

        def done(drive):
            self.fw_busy = False
            self.connected = False
            self._update_states()
            self.header_pill.set("Desconectado", MUTED)
            self.fw_progress["value"] = 100
            self.fw_message_var.set(
                "Firmware instalado. La Pico se reiniciará; "
                "espera el nuevo puerto serie."
            )
            self._set_status("Firmware instalado.")
            self._post_log("info", "UF2 copiado a {}".format(drive.path))
            self.root.after(3000, self.refresh_all)

        def error(exc):
            self.fw_busy = False
            self._update_states()
            self.fw_message_var.set("No se pudo instalar el firmware.")
            self._show_error(exc, title="Error de instalación")

        self._run_async(work, done, error)

    def _firmware_error(self, error):
        self.fw_busy = False
        self._update_states()
        self.fw_message_var.set("Error de firmware.")
        self._show_error(error, title="Error de firmware")

    def _build_monitor_page(self, page):
        toolbar = tk.Frame(page, bg=BG)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Button(toolbar, text="Limpiar", style="Small.TButton",
                   command=self._clear_monitor).pack(side="left")
        ttk.Button(toolbar, text="Copiar", style="Small.TButton",
                   command=self._copy_monitor).pack(side="left", padx=6)
        self.autoscroll_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            toolbar, text="Auto-scroll", variable=self.autoscroll_var,
            bg=BG, fg=MUTED, selectcolor=SURFACE_2, activebackground=BG,
            activeforeground=TEXT, font=(self.ui_font, 9), bd=0,
            highlightthickness=0,
        ).pack(side="left", padx=12)

        frame = tk.Frame(page, bg=SURFACE, highlightbackground=BORDER,
                         highlightthickness=1)
        frame.pack(fill="both", expand=True)
        self.monitor = tk.Text(
            frame, bg="#0a0d13", fg=TEXT, insertbackground=TEXT,
            font=(self.mono_font, 9), relief="flat", bd=0,
            padx=12, pady=10, wrap="word", state="disabled",
        )
        scrollbar = ttk.Scrollbar(frame, orient="vertical",
                                  command=self.monitor.yview)
        self.monitor.configure(yscrollcommand=scrollbar.set)
        self.monitor.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.monitor.tag_configure("time", foreground="#5b6578")
        self.monitor.tag_configure("info", foreground=MUTED)
        self.monitor.tag_configure("tx", foreground=ACCENT)
        self.monitor.tag_configure("rx", foreground=SUCCESS)
        self.monitor.tag_configure("warn", foreground=WARNING)
        self.monitor.tag_configure("error", foreground=DANGER)

    def _append_monitor(self, kind, text):
        if not hasattr(self, "monitor"):
            return
        self.monitor.configure(state="normal")
        self.monitor.insert("end", time.strftime("%H:%M:%S "), "time")
        prefix = {"tx": "→ ", "rx": "← ", "error": "✖ ",
                  "warn": "⚠ ", "info": "• "}.get(kind, "")
        self.monitor.insert("end", prefix + str(text) + "\n", kind)
        self.monitor.configure(state="disabled")
        if hasattr(self, "autoscroll_var") and self.autoscroll_var.get():
            self.monitor.see("end")

    def _clear_monitor(self):
        if not hasattr(self, "monitor"):
            return
        self.monitor.configure(state="normal")
        self.monitor.delete("1.0", "end")
        self.monitor.configure(state="disabled")

    def _copy_monitor(self):
        if not hasattr(self, "monitor"):
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.monitor.get("1.0", "end-1c"))
            self._set_status("Monitor copiado al portapapeles.")
        except tk.TclError as error:
            self._show_error(error)

    def _poll_queues(self):
        try:
            while True:
                kind, text = self.log_queue.get_nowait()
                self._append_monitor(kind, text)
        except queue.Empty:
            pass
        try:
            while True:
                item = self.ui_queue.get_nowait()
                if item[0] == "call":
                    item[1]()
                elif item[0] == "progress":
                    self._update_progress(item[1], item[2], item[3])
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(80, self._poll_queues)

    def _run_async(self, function, on_success=None, on_error=None):
        def worker():
            try:
                result = function()
            except Exception as error:
                callback = on_error or self._show_error
                self.ui_queue.put(("call", lambda e=error: callback(e)))
            else:
                if on_success is not None:
                    self.ui_queue.put(("call", lambda r=result: on_success(r)))

        threading.Thread(target=worker, daemon=True).start()

    def _progress_callback(self, kind):
        def callback(done, total):
            self.ui_queue.put(("progress", kind, done, total))
        return callback

    def _update_progress(self, kind, done, total):
        percent = (done * 100.0 / total) if total else 0
        if kind == "dump":
            self.dump_progress["value"] = percent
            if done < total:
                self.dump_status_var.set(
                    "{:,} / {:,} bytes · {:.0f}%".format(done, total, percent)
                )
        elif kind == "firmware":
            self.fw_progress["value"] = percent
            if done < total:
                self.fw_message_var.set(
                    "Copiando firmware · {:,} / {:,} bytes".format(done, total)
                )

    def refresh_all(self):
        self.refresh_ports()
        self.refresh_drives()
        self._update_states()

    def refresh_ports(self):
        ports = device.list_serial_ports()
        self._port_devices = [port.device for port in ports]
        values = ["{}  ·  {}".format(port.device, port.description)
                  for port in ports]
        current = self.port_combo.get()
        self.port_combo["values"] = values
        if not values:
            self.port_var.set("")
            self._set_status("No se detectaron puertos serie.")
            return
        preferred = 0
        for index, port in enumerate(ports):
            description = (port.description or "").lower()
            if ("pico" in description or "micropython" in description
                    or "board" in description):
                preferred = index
                break
        if current in values:
            self.port_combo.current(values.index(current))
        else:
            self.port_combo.current(preferred)
        self._set_status("{} puerto(s) detectado(s).".format(len(ports)))

    def _selected_port(self):
        index = self.port_combo.current()
        if index < 0 or index >= len(getattr(self, "_port_devices", [])):
            raise ValueError("Selecciona el puerto USB de la Pico.")
        return self._port_devices[index]

    def refresh_drives(self):
        drives = device.find_drives()
        self.boot_drives = [drive for drive in drives if drive.kind == "bootsel"]
        self.mp_drives = [drive for drive in drives if drive.kind == "micropython"]
        if hasattr(self, "boot_pill"):
            if self.boot_drives:
                self.boot_pill.set(
                    "BOOTSEL: {}".format(self.boot_drives[0].label), SUCCESS
                )
            else:
                self.boot_pill.set("Sin unidad BOOTSEL", MUTED)
        if hasattr(self, "diag_text"):
            lines = ["Puertos serie:"]
            ports = device.list_serial_ports()
            if ports:
                for port in ports:
                    lines.append("  {} · {}".format(port.device, port.description))
            else:
                lines.append("  (ninguno)")
            lines.append("")
            lines.append("Unidades USB:")
            if drives:
                for drive in drives:
                    lines.append("  {}: {}".format(drive.kind, drive.display))
            else:
                lines.append("  (ninguna)")
            self.diag_text.configure(state="normal")
            self.diag_text.delete("1.0", "end")
            self.diag_text.insert("1.0", "\n".join(lines))
            self.diag_text.configure(state="disabled")

    def _on_safety_changed(self):
        self._update_states()

    def _connect_from_ui(self):
        self.connect(auto_read=self.connection_profile_var.get() == "read")

    def connect(self, auto_read=False):
        if self.connected or self.connecting:
            return
        profile = self.connection_profile_var.get()
        if profile not in ("read", "test"):
            self._show_error(device.DeviceError(
                "Elige primero «Leer NOR» o «Pruebas de pines». Hasta "
                "entonces la app no envía ningún comando a la Pico."
            ), title="Selecciona un modo")
            return
        reading = profile == "read"
        if not self.safety_var.get():
            if reading:
                message = (
                    "Confirma primero que la NOR está conectada y alimentada "
                    "a 3,3 V con GND común."
                )
            else:
                message = (
                    "Confirma primero que la NOR está desconectada de todas "
                    "las señales."
                )
            self._show_error(device.DeviceError(message),
                             title="Confirmación de seguridad")
            return
        try:
            port = self._selected_port()
        except ValueError as error:
            self._show_error(error, title="Selecciona un puerto")
            return

        self.connecting = True
        self.connection_status_var.set("Abriendo {}…".format(port))
        self._set_status("Conectando con {}…".format(port))
        self._update_states()

        def work():
            self.link.open(port)
            try:
                tokens = self.link.command("STATUS", timeout=5)
                target = "READ" if reading else "TEST"
                current = device.parse_status(tokens).get("mode", "TEST")
                if current != target:
                    self.link.command("MODE " + target, timeout=5)
                    tokens = self.link.command("STATUS", timeout=5)
                return tokens
            except Exception:
                self.link.close()
                raise

        def done(tokens):
            self.connecting = False
            self.connected = True
            self.info_port.set(port)
            status = device.parse_status(tokens)
            self._apply_status(status)
            mode_text = "lectura" if status.get("mode") == "READ" else "pruebas"
            self.connection_status_var.set(
                "Conectado en modo {}.".format(mode_text)
            )
            self._set_status("Conectado a {} · modo {}.".format(port, mode_text))
            self._post_log(
                "info", "Conectado a {} · modo {}".format(port, mode_text)
            )
            if reading and self.operation_mode == "read":
                self.show_page("nor")
                self.nor_message_var.set(
                    "Conectado en modo lectura. Leyendo ID…"
                )
                if auto_read:
                    self.root.after(250, self._read_id)

        def error(exc):
            self.connecting = False
            self.connected = False
            if reading:
                self.connection_status_var.set(
                    "No se pudo conectar en modo lectura. Revisa el firmware, "
                    "el puerto y la alimentación de la NOR."
                )
            else:
                self.connection_status_var.set(
                    "No se pudo conectar. Comprueba el firmware C y el puerto."
                )
            self._update_states()
            self._show_error(exc, title="Error de conexión")

        self._run_async(work, done, error)

    def disconnect(self, safe=True):
        if not self.connected and not self.connecting:
            return
        if self.address_test_stop is not None:
            self._stop_address_test()

        def work():
            if safe and self.link.is_open:
                try:
                    self.link.command("SAFE", timeout=3)
                except Exception:
                    pass
            try:
                self.link.close()
            except Exception:
                pass
            return True

        def done(_result):
            self.connected = False
            self.connecting = False
            self.address_pulse_active = False
            self.address_pulse_command_busy = False
            self.connection_status_var.set(
                "Desconectado. La Pico queda en estado seguro."
            )
            self.info_state.set("Desconectado")
            self.info_port.set("—")
            self.header_pill.set("Desconectado", MUTED)
            self.safety_var.set(False)
            self.nor_message_var.set(
                "Selecciona «Leer NOR» en Conexión y pulsa «Conectar y leer ID»."
            )
            self.operation_mode = "test"
            self._update_connection_profile()
            self._set_status("Desconectado.")
            self._post_log("info", "Puerto cerrado.")
            self._update_states()

        self._run_async(work, done, self._show_error)

    def _apply_status(self, status):
        self.last_status = status
        self.operation_mode = (
            "read" if status.get("mode") == "READ" else "test"
        )
        self.address_pulse_active = status.get("pulse") == "ON"
        try:
            self.address_pulse_base = int(status.get("pulse_base", "0"), 16)
            self.address_pulse_mask = int(status.get("pulse_mask", "0"), 16)
            half_period_us = int(status.get("pulse_half_period_us", "0"))
        except ValueError as error:
            self._show_error(
                device.DeviceError("Estado del oscilador recibido no válido: {}"
                                   .format(error))
            )
            self.address_pulse_active = False
            self.address_pulse_base = 0
            self.address_pulse_mask = 0
            half_period_us = 0
        if self.address_pulse_active:
            self.address_pulse_base_var.set(
                "{:06X}".format(self.address_pulse_base)
            )
            if half_period_us > 0:
                half_period_ms = max(1, round(half_period_us / 1000))
                self.address_pulse_half_period_var.set(str(half_period_ms))
            if self.address_pulse_mask == 0xFFFFFF:
                self.address_pulse_target_var.set(ADDRESS_PULSE_TARGETS[1])
            elif (self.address_pulse_mask
                  and (self.address_pulse_mask
                       & (self.address_pulse_mask - 1)) == 0):
                output_bit = self.address_pulse_mask.bit_length() - 1
                self.address_pulse_target_var.set(ADDRESS_PULSE_TARGETS[0])
                self.address_pulse_output_var.set(
                    ADDRESS_OUTPUT_NAMES[output_bit]
                )
            self.address_pulse_status_var.set(
                "OSCILANDO · base 0x{:06X} · máscara 0x{:06X}".format(
                    self.address_pulse_base, self.address_pulse_mask
                )
            )
        else:
            self.address_pulse_status_var.set("Detenido · oscilador inactivo.")
        version = status.get("version", "—")
        self.info_version.set(version)
        self.info_platform.set(
            status.get("board", status.get("platform", "Pico"))
        )
        self.info_state.set("Conectado")
        self.header_pill.set("Conectado · v{}".format(version), SUCCESS)
        self.connection_status_var.set(
            "Conectado. Firmware {} activo.".format(version)
        )

        modes = status.get("modes", {})
        values = status.get("values", {})
        for gpio, controls in self.pin_controls.items():
            mode = modes.get(gpio)
            if mode is not None:
                controls["mode"].set(MODE_TO_LABEL.get(mode, "Entrada"))
            if gpio in values:
                self._set_pin_value(gpio, values[gpio])
            elif mode == "in":
                self._set_pin_value(gpio, None)

        if "address" in status:
            value = status["address"] & 0xFFFFFF
            self._set_address_bits(value)
            self._update_address_display(value)

        self._update_states()

    def _update_states(self):
        if self._closing:
            return
        ready = self._ready()
        issue = self.connected and not self.connecting

        profile_selected = self.connection_profile_var.get() in ("read", "test")
        if hasattr(self, "connect_btn"):
            self.connect_btn.configure(
                state="normal" if (not self.connected and not self.connecting
                                   and profile_selected) else "disabled"
            )
        if hasattr(self, "disconnect_btn"):
            self.disconnect_btn.configure(
                state="normal" if self.connected or self.connecting
                else "disabled"
            )
        if hasattr(self, "safety_check"):
            self.safety_check.configure(
                state="disabled" if (issue or self.connecting
                                     or not profile_selected) else "normal"
            )
        for name in ("profile_read_btn", "profile_test_btn"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(
                    state="disabled" if issue or self.connecting else "normal"
                )
        if hasattr(self, "port_combo"):
            state = "disabled" if issue or self.connecting else "readonly"
            self.port_combo.configure(state=state)
        if hasattr(self, "refresh_ports_btn"):
            self.refresh_ports_btn.configure(
                state="disabled" if issue or self.connecting else "normal"
            )

        for gpio in self.pin_controls:
            self._update_pin_row(gpio)

        if hasattr(self, "_address_widgets"):
            self._set_address_widgets(self._test_ready())
        for widget in (
            getattr(self, "address_entry", None),
            getattr(self, "apply_address_btn", None),
            *getattr(self, "address_preset_buttons", []),
        ):
            if widget is not None:
                widget.configure(
                    state="normal" if self._test_ready() else "disabled"
                )

        idle = (ready and not self.mode_busy and not self.nor_busy
                and not self.dump_busy and not self.address_test_busy
                and not self.address_command_busy
                and not self.address_pulse_command_busy)
        if hasattr(self, "safe_btn"):
            self.safe_btn.configure(state="normal" if idle else "disabled")
        for name in ("read_id_btn", "nor_read_btn"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(
                    state="normal" if self._reader_ready() else "disabled"
                )
        if hasattr(self, "dump_btn"):
            self.dump_btn.configure(
                state="normal" if self._reader_ready() else "disabled"
            )
        if hasattr(self, "address_scan_start_btn"):
            test_ready = self._test_ready()
            self.address_scan_start_btn.configure(
                state="normal" if test_ready else "disabled"
            )
            self.address_pattern_combo.configure(
                state="readonly" if test_ready else "disabled"
            )
            self.address_interval.configure(
                state="normal" if test_ready else "disabled"
            )
            self.address_scan_stop_btn.configure(
                state="normal" if self.address_test_busy else "disabled"
            )
            for widget in (
                self.address_compare_pin,
                self.address_measured_entry,
                self.address_vil_entry,
                self.address_vih_entry,
                self.address_compare_btn,
            ):
                widget.configure(state="normal" if test_ready else "disabled")
        if hasattr(self, "address_pulse_start_btn"):
            pulse_ready = self._test_ready()
            self.address_pulse_start_btn.configure(
                state="normal" if pulse_ready else "disabled"
            )
            self.address_pulse_target.configure(
                state="readonly" if pulse_ready else "disabled"
            )
            self.address_pulse_output.configure(
                state=("readonly" if pulse_ready and
                       self.address_pulse_target_var.get()
                       == ADDRESS_PULSE_TARGETS[0] else "disabled")
            )
            self.address_pulse_base_entry.configure(
                state="normal" if pulse_ready else "disabled"
            )
            self.address_pulse_half_period.configure(
                state="normal" if pulse_ready else "disabled"
            )
            self.address_pulse_stop_btn.configure(
                state=("normal" if ready and self.address_pulse_active
                       and not self.address_pulse_command_busy
                       and not self.mode_busy else "disabled")
            )
        if hasattr(self, "mode_btn"):
            can_switch = (
                ready and not self.mode_busy and not self.nor_busy
                and not self.dump_busy and not self.address_test_busy
                and not self.address_command_busy
                and not self.address_pulse_command_busy
            )
            self.mode_btn.configure(
                text="Cambiar modo",
                state="normal" if can_switch else "disabled",
            )

        if hasattr(self, "build_btn"):
            fw_state = "disabled" if self.fw_busy else "normal"
            for name in ("build_btn", "choose_uf2_btn", "install_btn"):
                widget = getattr(self, name, None)
                if widget is not None:
                    widget.configure(state=fw_state)
            if hasattr(self, "bootsel_btn"):
                self.bootsel_btn.configure(
                    state="normal" if self.connected and not self.fw_busy
                    else "disabled"
                )

        if hasattr(self, "info_state"):
            if self.connecting:
                self.info_state.set("Conectando…")
            elif self.connected:
                self.info_state.set("Conectado")
            else:
                self.info_state.set("Desconectado")

        self._update_mode_strip()

    def _show_error(self, error, title="Error"):
        if self._closing:
            return
        text = str(error) or error.__class__.__name__
        self._post_log("error", text)
        self._set_status(text.splitlines()[0])
        try:
            messagebox.showerror(title, text, parent=self.root)
        except tk.TclError:
            pass

    def close(self):
        if self._closing:
            return
        if self.address_test_stop is not None:
            self.address_test_stop.set()
        self._closing = True
        try:
            if self.link.is_open:
                try:
                    self.link.command("SAFE", timeout=2)
                except Exception:
                    pass
                self.link.close()
        finally:
            self.root.destroy()


def main():
    root = tk.Tk()
    PicoNorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()



