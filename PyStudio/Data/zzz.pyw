import io
import json
import os
import re
import shutil
import site
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog
from tkinter import font as tkfont


KEYWORDS_ORANGE = {
    "import",
    "from",
    "as",
    "def",
    "class",
    "return",
    "if",
    "elif",
    "else",
    "for",
    "while",
    "break",
    "continue",
    "pass",
    "try",
    "except",
    "finally",
    "raise",
    "with",
    "in",
    "not",
    "and",
    "or",
    "is",
    "lambda",
    "yield",
    "async",
    "await",
    "True",
    "False",
    "None",
}

TOKEN_PATTERN = re.compile(
    r"(?P<comment>#[^\n]*)"
    r"|(?P<string>\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    r"|(?P<word>\b[A-Za-z_][A-Za-z0-9_]*\b)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
)

DEFAULT_SETTINGS = {
    "auto_update_libs": True,
    "update_mode": "all",  # "all" або "selected"
    "selected_libs": [],
    "force_reinstall": True,
}


class SplitPythonIDLE:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("PyStudio IDLE — Tkinter")
        self.root.geometry("1120x680")
        self.root.minsize(780, 460)

        self.colors = {
            "bg_main": "#181825",
            "bg_editor": "#1e1e2e",
            "bg_output": "#14141f",
            "bg_panel": "#11111b",
            "bg_input": "#252536",
            "fg_text": "#cdd6f4",
            "fg_muted": "#a6adc8",
            "accent": "#89b4fa",
            "green": "#a6e3a1",
            "red": "#f38ba8",
            "yellow": "#f9e2af",
            "mauve": "#cba6f7",
            "orange": "#fab387",
            "peach": "#f5c2e7",
            "comment": "#6c7086",
            "border": "#313244",
            "btn_hover": "#313244",
        }

        self.root.configure(bg=self.colors["bg_panel"])

        self.code_font = tkfont.Font(family="Consolas", size=11)
        if self.code_font.actual("family") != "Consolas":
            self.code_font.configure(family="DejaVu Sans Mono", size=11)

        self.settings_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pyconsole_settings.json")
        self.settings = self._load_settings()

        self.current_file: str | None = None
        self.is_installing: bool = False
        self._highlight_job: str | None = None
        self._settings_win: tk.Toplevel | None = None
        self.namespace: dict = {
            "__name__": "__main__",
            "__doc__": None,
        }

        self._build_ui()
        self._build_context_menu()
        self._bind_events()
        self._insert_starter_code()
        self._append_output(
            f"Готово до роботи | Python {sys.version.split()[0]}\n"
            "Вставка: Ctrl+V, Shift+Insert або ПКМ -> Вставити. Запуск: F5.\n\n",
            "info",
        )
        if self.settings.get("auto_update_libs", True):
            self.root.after(250, self.upgrade_packages_on_startup)

    def _load_settings(self) -> dict:
        data = dict(DEFAULT_SETTINGS)
        data["selected_libs"] = list(DEFAULT_SETTINGS["selected_libs"])
        try:
            if os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data["auto_update_libs"] = bool(loaded.get("auto_update_libs", True))
                    mode = loaded.get("update_mode", "all")
                    data["update_mode"] = mode if mode in ("all", "selected") else "all"
                    raw_libs = loaded.get("selected_libs", [])
                    if isinstance(raw_libs, list):
                        data["selected_libs"] = [str(x).strip() for x in raw_libs if str(x).strip()]
                    elif isinstance(raw_libs, str):
                        data["selected_libs"] = [p.strip() for p in re.split(r"[,\s]+", raw_libs) if p.strip()]
                    data["force_reinstall"] = bool(loaded.get("force_reinstall", True))
        except Exception:
            pass
        return data

    def _save_settings(self):
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            self._append_output(f"⚠ Не вдалося зберегти налаштування: {exc}\n\n", "warning")

    def _cleanup_broken_dist_dirs(self, pkg_name: str):
        """Видаляє завислі папки '~...' або '*-...' у site-packages, якщо pip лишив старі файли."""
        norm = pkg_name.lower().replace("-", "_")
        search_dirs = []
        for p in sys.path:
            if p and "site-packages" in p.lower() and os.path.isdir(p):
                search_dirs.append(p)
        try:
            for sp in site.getsitepackages():
                if os.path.isdir(sp) and sp not in search_dirs:
                    search_dirs.append(sp)
        except Exception:
            pass

        for sp in search_dirs:
            try:
                for entry in os.listdir(sp):
                    low = entry.lower()
                    if low.startswith("~") and (norm in low.replace("-", "_")):
                        full = os.path.join(sp, entry)
                        shutil.rmtree(full, ignore_errors=True)
            except Exception:
                pass

    def open_settings(self):
        if self._widget_alive(self._settings_win):
            self._settings_win.lift()
            self._settings_win.focus_set()
            return

        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title("Налаштування та бібліотеки")
        win.geometry("500x410")
        win.minsize(440, 380)
        win.configure(bg=self.colors["bg_main"])
        win.transient(self.root)

        auto_var = tk.BooleanVar(value=bool(self.settings.get("auto_update_libs", True)))
        force_var = tk.BooleanVar(value=bool(self.settings.get("force_reinstall", True)))
        mode_var = tk.StringVar(value=self.settings.get("update_mode", "all"))
        libs_text_init = ", ".join(self.settings.get("selected_libs", []))

        wrap = tk.Frame(win, bg=self.colors["bg_main"], padx=16, pady=14)
        wrap.pack(fill="both", expand=True)

        tk.Checkbutton(
            wrap,
            text="Оновлювати бібліотеки при запуску",
            variable=auto_var,
            bg=self.colors["bg_main"],
            fg=self.colors["fg_text"],
            selectcolor=self.colors["bg_input"],
            activebackground=self.colors["bg_main"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        tk.Checkbutton(
            wrap,
            text="Примусово перезаписувати старі файли (--force-reinstall --no-cache-dir)",
            variable=force_var,
            bg=self.colors["bg_main"],
            fg=self.colors["fg_muted"],
            selectcolor=self.colors["bg_input"],
            activebackground=self.colors["bg_main"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(0, 12))

        tk.Label(
            wrap,
            text="Які бібліотеки оновлювати:",
            bg=self.colors["bg_main"],
            fg=self.colors["accent"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        tk.Radiobutton(
            wrap,
            text="Усі бібліотеки",
            variable=mode_var,
            value="all",
            bg=self.colors["bg_main"],
            fg=self.colors["fg_text"],
            selectcolor=self.colors["bg_input"],
            activebackground=self.colors["bg_main"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x")

        tk.Radiobutton(
            wrap,
            text="Лише вказані бібліотеки (через кому або пробіл):",
            variable=mode_var,
            value="selected",
            bg=self.colors["bg_main"],
            fg=self.colors["fg_text"],
            selectcolor=self.colors["bg_input"],
            activebackground=self.colors["bg_main"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 6))

        libs_entry = tk.Entry(
            wrap,
            bg=self.colors["bg_input"],
            fg=self.colors["fg_text"],
            insertbackground=self.colors["accent"],
            font=("Segoe UI", 10),
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.colors["border"],
            highlightcolor=self.colors["accent"],
        )
        libs_entry.pack(fill="x", ipady=6, pady=(0, 14))
        libs_entry.insert(0, libs_text_init)

        def _toggle_entry(*_):
            libs_entry.config(state="normal" if mode_var.get() == "selected" else "disabled")

        mode_var.trace_add("write", _toggle_entry)
        _toggle_entry()

        # Секція завантаження бібліотек прямо в налаштуваннях
        dl_box = tk.Frame(wrap, bg=self.colors["bg_panel"], padx=10, pady=10, highlightthickness=1, highlightbackground=self.colors["border"])
        dl_box.pack(fill="x", pady=(0, 14))

        tk.Label(
            dl_box,
            text="Скачати / встановити бібліотеки (pip):",
            bg=self.colors["bg_panel"],
            fg=self.colors["mauve"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        dl_row = tk.Frame(dl_box, bg=self.colors["bg_panel"])
        dl_row.pack(fill="x")

        dl_entry = tk.Entry(
            dl_row,
            bg=self.colors["bg_input"],
            fg=self.colors["fg_text"],
            insertbackground=self.colors["accent"],
            font=("Segoe UI", 10),
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.colors["border"],
            highlightcolor=self.colors["accent"],
        )
        dl_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        dl_entry.insert(0, libs_text_init)

        def _download_from_settings():
            pkgs = [p.strip() for p in re.split(r"[,\s]+", dl_entry.get()) if p.strip()]
            if not pkgs:
                self._append_output("⚠ Введіть назву бібліотеки для завантаження.\n\n", "warning")
                return
            self.settings["force_reinstall"] = bool(force_var.get())
            self._save_settings()
            self.install_packages_list(pkgs, upgrade=True)

        dl_entry.bind("<Return>", lambda e: _download_from_settings())

        tk.Button(
            dl_row,
            text="⬇ Завантажити",
            command=_download_from_settings,
            bg=self.colors["mauve"],
            fg="#11111b",
            activebackground="#dcc6fa",
            activeforeground="#11111b",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=5,
        ).pack(side="right")

        def _apply(run_now: bool):
            parsed = [p.strip() for p in re.split(r"[,\s]+", libs_entry.get()) if p.strip()]
            self.settings["auto_update_libs"] = bool(auto_var.get())
            self.settings["force_reinstall"] = bool(force_var.get())
            self.settings["update_mode"] = mode_var.get()
            self.settings["selected_libs"] = parsed
            self._save_settings()
            win.destroy()
            if run_now:
                self.upgrade_packages_on_startup(force=True)

        btns = tk.Frame(wrap, bg=self.colors["bg_main"])
        btns.pack(fill="x", side="bottom")

        tk.Button(
            btns,
            text="Зберегти",
            command=lambda: _apply(False),
            bg=self.colors["accent"],
            fg="#11111b",
            activebackground="#b4befe",
            activeforeground="#11111b",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            btns,
            text="Зберегти й оновити зараз",
            command=lambda: _apply(True),
            bg=self.colors["green"],
            fg="#11111b",
            activebackground="#b8efb4",
            activeforeground="#11111b",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
        ).pack(side="right")

    def _build_ui(self):
        topbar = tk.Frame(self.root, bg=self.colors["bg_panel"], height=48)
        topbar.pack(fill="x", side="top")
        topbar.pack_propagate(False)

        self.run_btn = tk.Button(
            topbar,
            text="▶ Запустити (F5)",
            command=self.run_code,
            bg=self.colors["green"],
            fg="#11111b",
            activebackground="#b8efb4",
            activeforeground="#11111b",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=5,
        )
        self.run_btn.pack(side="left", padx=(10, 6), pady=8)

        save_btn = self._make_button(topbar, "💾 Зберегти (Ctrl+S)", self.save_file)
        save_btn.pack(side="left", padx=4, pady=8)

        save_as_btn = self._make_button(topbar, "Зберегти як", self.save_file_as)
        save_as_btn.pack(side="left", padx=4, pady=8)

        reset_btn = self._make_button(topbar, "↻ Скинути пам'ять", self.reset_namespace)
        reset_btn.pack(side="left", padx=4, pady=8)

        settings_btn = self._make_button(topbar, "⚙ Налаштування", self.open_settings)
        settings_btn.pack(side="left", padx=4, pady=8)

        pip_frame = tk.Frame(topbar, bg=self.colors["bg_panel"])
        pip_frame.pack(side="right", padx=(6, 10), pady=8)

        pip_lbl = tk.Label(
            pip_frame,
            text="Бібліотека:",
            bg=self.colors["bg_panel"],
            fg=self.colors["fg_muted"],
            font=("Segoe UI", 9),
        )
        pip_lbl.pack(side="left", padx=(0, 6))

        self.pip_entry = tk.Entry(
            pip_frame,
            bg=self.colors["bg_input"],
            fg=self.colors["fg_text"],
            insertbackground=self.colors["accent"],
            font=("Segoe UI", 9),
            relief="flat",
            width=18,
            highlightthickness=1,
            highlightbackground=self.colors["border"],
            highlightcolor=self.colors["accent"],
        )
        self.pip_entry.pack(side="left", ipady=4, padx=(0, 6))
        self.pip_entry.bind("<Return>", lambda e: self.install_package())

        self.install_btn = tk.Button(
            pip_frame,
            text="+ Встановити",
            command=self.install_package,
            bg=self.colors["accent"],
            fg="#11111b",
            activebackground="#b4befe",
            activeforeground="#11111b",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=4,
        )
        self.install_btn.pack(side="left")

        status_bar = tk.Frame(self.root, bg=self.colors["bg_input"], height=26)
        status_bar.pack(fill="x", side="top")
        status_bar.pack_propagate(False)

        self.file_label = tk.Label(
            status_bar,
            text="Файл: незбережений скрипт (untitled.py)",
            bg=self.colors["bg_input"],
            fg=self.colors["fg_muted"],
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.file_label.pack(side="left", padx=12)

        paned = tk.PanedWindow(
            self.root,
            orient="horizontal",
            sashwidth=6,
            sashrelief="flat",
            bg=self.colors["border"],
            bd=0,
        )
        paned.pack(fill="both", expand=True, padx=8, pady=8)

        # Ліва панель — Редактор коду
        editor_container = tk.Frame(paned, bg=self.colors["bg_editor"])
        paned.add(editor_container, minsize=340, stretch="always")

        editor_header = tk.Frame(editor_container, bg=self.colors["bg_panel"], height=32)
        editor_header.pack(fill="x")
        editor_header.pack_propagate(False)

        tk.Label(
            editor_header,
            text="КОД (РЕДАКТОР)",
            bg=self.colors["bg_panel"],
            fg=self.colors["accent"],
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=10)

        code_body = tk.Frame(editor_container, bg=self.colors["bg_editor"])
        code_body.pack(fill="both", expand=True)

        self.line_numbers = tk.Text(
            code_body,
            width=4,
            bg=self.colors["bg_panel"],
            fg="#6c7086",
            font=self.code_font,
            relief="flat",
            borderwidth=0,
            padx=6,
            pady=8,
            state="disabled",
            takefocus=0,
            cursor="arrow",
        )
        self.line_numbers.pack(side="left", fill="y")

        code_scroll_y = tk.Scrollbar(code_body, bg=self.colors["bg_panel"], troughcolor=self.colors["bg_editor"])
        code_scroll_y.pack(side="right", fill="y")

        self.editor = tk.Text(
            code_body,
            bg=self.colors["bg_editor"],
            fg=self.colors["fg_text"],
            insertbackground=self.colors["accent"],
            selectbackground="#45475a",
            font=self.code_font,
            wrap="none",
            relief="flat",
            borderwidth=0,
            padx=8,
            pady=8,
            undo=True,
            state="normal",
            yscrollcommand=self._on_editor_scroll,
        )
        self.editor.pack(side="left", fill="both", expand=True)
        code_scroll_y.config(command=self._sync_editor_yview)

        self.editor.tag_config("kw_orange", foreground=self.colors["orange"], font=("Consolas", 11, "bold"))
        self.editor.tag_config("string", foreground=self.colors["green"])
        self.editor.tag_config("comment", foreground=self.colors["comment"])
        self.editor.tag_config("number", foreground=self.colors["peach"])

        # Права панель — Аутпут
        output_container = tk.Frame(paned, bg=self.colors["bg_output"])
        paned.add(output_container, minsize=300, stretch="always")

        output_header = tk.Frame(output_container, bg=self.colors["bg_panel"], height=32)
        output_header.pack(fill="x")
        output_header.pack_propagate(False)

        tk.Label(
            output_header,
            text="АУТПУТ (КОНСОЛЬ)",
            bg=self.colors["bg_panel"],
            fg=self.colors["green"],
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=10)

        clear_out_btn = tk.Button(
            output_header,
            text="🗑 Очистити аутпут",
            command=self.clear_output,
            bg=self.colors["bg_input"],
            fg=self.colors["fg_text"],
            activebackground=self.colors["btn_hover"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            cursor="hand2",
            padx=8,
            pady=3,
        )
        clear_out_btn.pack(side="right", padx=8, pady=4)

        out_body = tk.Frame(output_container, bg=self.colors["bg_output"])
        out_body.pack(fill="both", expand=True)

        out_scroll_y = tk.Scrollbar(out_body, bg=self.colors["bg_panel"], troughcolor=self.colors["bg_output"])
        out_scroll_y.pack(side="right", fill="y")

        self.output = tk.Text(
            out_body,
            bg=self.colors["bg_output"],
            fg=self.colors["fg_text"],
            insertbackground=self.colors["accent"],
            selectbackground="#45475a",
            font=self.code_font,
            wrap="word",
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=8,
            state="disabled",
            yscrollcommand=out_scroll_y.set,
        )
        self.output.pack(side="left", fill="both", expand=True)
        out_scroll_y.config(command=self.output.yview)

        self.output.tag_config("stdout", foreground=self.colors["fg_text"])
        self.output.tag_config("stderr", foreground=self.colors["red"])
        self.output.tag_config("info", foreground=self.colors["accent"])
        self.output.tag_config("success", foreground=self.colors["green"])
        self.output.tag_config("warning", foreground=self.colors["yellow"])
        self.output.tag_config("pip", foreground=self.colors["mauve"])

    def _widget_alive(self, widget) -> bool:
        try:
            return bool(widget is not None and widget.winfo_exists())
        except tk.TclError:
            return False

    def _build_context_menu(self):
        self.editor_menu = tk.Menu(self.editor, tearoff=0, bg=self.colors["bg_input"], fg=self.colors["fg_text"])
        self.editor_menu.add_command(label="Вставити", command=self.paste_into_editor)
        self.editor_menu.add_command(label="Копіювати", command=lambda: self.editor.event_generate("<<Copy>>"))
        self.editor_menu.add_command(label="Вирізати", command=lambda: self.editor.event_generate("<<Cut>>"))
        self.editor_menu.add_separator()
        self.editor_menu.add_command(label="Виділити все", command=self.select_all_editor)

        self.output_menu = tk.Menu(self.output, tearoff=0, bg=self.colors["bg_input"], fg=self.colors["fg_text"])
        self.output_menu.add_command(label="Копіювати вивід", command=lambda: self.output.event_generate("<<Copy>>"))
        self.output_menu.add_command(label="Очистити аутпут", command=self.clear_output)

    def _bind_events(self):
        self.editor.bind("<Button-3>", self._show_editor_menu)
        self.output.bind("<Button-3>", self._show_output_menu)

        self.editor.bind("<KeyRelease>", self._on_editor_key_release)
        self.editor.bind("<MouseWheel>", lambda e: self.root.after_idle(self._update_line_numbers))
        self.editor.bind("<Tab>", self._handle_tab)
        self.editor.bind("<KeyPress>", self._handle_ctrl_keys)

        self.root.bind("<F5>", lambda e: self.run_code())
        self.root.bind("<Control-s>", lambda e: self.save_file())
        self.root.bind("<Control-S>", lambda e: self.save_file())
        self.root.bind("<Control-Shift-S>", lambda e: self.save_file_as())

    def _on_editor_key_release(self, event=None):
        self._update_line_numbers()
        self._schedule_highlight()

    def _schedule_highlight(self):
        if not self._widget_alive(self.root):
            return
        if self._highlight_job is not None:
            try:
                self.root.after_cancel(self._highlight_job)
            except tk.TclError:
                pass
        self._highlight_job = self.root.after(25, self._apply_syntax_highlight)

    def _apply_syntax_highlight(self):
        self._highlight_job = None
        if not self._widget_alive(self.editor):
            return
        try:
            text = self.editor.get("1.0", "end-1c")
            for tag in ("kw_orange", "string", "comment", "number"):
                self.editor.tag_remove(tag, "1.0", "end")

            for match in TOKEN_PATTERN.finditer(text):
                kind = match.lastgroup
                if not kind:
                    continue
                start_idx = f"1.0 + {match.start()} chars"
                end_idx = f"1.0 + {match.end()} chars"

                if kind == "word" and match.group(kind) in KEYWORDS_ORANGE:
                    self.editor.tag_add("kw_orange", start_idx, end_idx)
                elif kind == "string":
                    self.editor.tag_add("string", start_idx, end_idx)
                elif kind == "comment":
                    self.editor.tag_add("comment", start_idx, end_idx)
                elif kind == "number":
                    self.editor.tag_add("number", start_idx, end_idx)
        except tk.TclError:
            pass

    def _handle_ctrl_keys(self, event):
        if not (event.state & 0x4):
            return None

        key_lower = (event.char or "").lower()
        if event.keycode == 86 or key_lower in ("v", "ц"):
            self.paste_into_editor()
            return "break"
        if event.keycode == 67 or key_lower in ("c", "с"):
            self.editor.event_generate("<<Copy>>")
            return "break"
        if event.keycode == 88 or key_lower in ("x", "х"):
            self.editor.event_generate("<<Cut>>")
            return "break"
        if event.keycode == 65 or key_lower in ("a", "ф"):
            self.select_all_editor()
            return "break"
        return None

    def _show_editor_menu(self, event):
        if self._widget_alive(self.editor):
            self.editor.focus_set()
            self.editor_menu.tk_popup(event.x_root, event.y_root)

    def _show_output_menu(self, event):
        if self._widget_alive(self.output):
            self.output_menu.tk_popup(event.x_root, event.y_root)

    def select_all_editor(self):
        if not self._widget_alive(self.editor):
            return
        self.editor.tag_add("sel", "1.0", "end-1c")
        self.editor.mark_set("insert", "end-1c")
        self.editor.see("insert")

    def paste_into_editor(self):
        if not self._widget_alive(self.editor):
            return
        self.editor.config(state="normal")
        self.editor.focus_set()
        try:
            clip_text = self.root.clipboard_get()
        except tk.TclError:
            return

        try:
            if self.editor.tag_ranges("sel"):
                self.editor.delete("sel.first", "sel.last")
        except tk.TclError:
            pass

        self.editor.insert("insert", clip_text)
        self.editor.see("insert")
        if self._widget_alive(self.root):
            self.root.after_idle(self._update_line_numbers)
            self._schedule_highlight()

    def _make_button(self, parent, text: str, command) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=self.colors["bg_input"],
            fg=self.colors["fg_text"],
            activebackground=self.colors["btn_hover"],
            activeforeground=self.colors["fg_text"],
            font=("Segoe UI", 9),
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
        )
        btn.bind("<Enter>", lambda e: btn.config(bg=self.colors["btn_hover"]))
        btn.bind("<Leave>", lambda e: btn.config(bg=self.colors["bg_input"]))
        return btn

    def _insert_starter_code(self):
        sample = (
            "import math\n\n"
            "def greet(name: str) -> str:\n"
            '    return f"Привіт, {name}! √25 = {math.sqrt(25):.0f}"\n\n'
            'print(greet("Саша"))\n'
        )
        self.editor.insert("1.0", sample)
        self._update_line_numbers()
        self._apply_syntax_highlight()

    def _on_editor_scroll(self, first, last):
        if self._widget_alive(self.line_numbers):
            try:
                self.line_numbers.yview_moveto(first)
            except tk.TclError:
                pass

    def _sync_editor_yview(self, *args):
        if self._widget_alive(self.editor):
            self.editor.yview(*args)
        if self._widget_alive(self.line_numbers):
            self.line_numbers.yview(*args)

    def _update_line_numbers(self):
        if not self._widget_alive(self.editor) or not self._widget_alive(self.line_numbers):
            return
        try:
            line_count = int(self.editor.index("end-1c").split(".")[0])
            numbers_text = "\n".join(str(i) for i in range(1, max(line_count, 1) + 1))
            self.line_numbers.config(state="normal")
            self.line_numbers.delete("1.0", "end")
            self.line_numbers.insert("1.0", numbers_text)
            self.line_numbers.yview_moveto(self.editor.yview()[0])
            self.line_numbers.config(state="disabled")
        except tk.TclError:
            pass

    def _handle_tab(self, event):
        self.editor.insert("insert", "    ")
        self._update_line_numbers()
        self._schedule_highlight()
        return "break"

    def _append_output(self, text: str, tag: str = "stdout"):
        if not self._widget_alive(self.output):
            return
        try:
            self.output.config(state="normal")
            self.output.insert("end", text, tag)
            self.output.see("end")
            self.output.config(state="disabled")
        except tk.TclError:
            pass

    def clear_output(self):
        if not self._widget_alive(self.output):
            return
        try:
            self.output.config(state="normal")
            self.output.delete("1.0", "end")
            self.output.yview_moveto(0.0)
            self.output.config(state="disabled")
        except tk.TclError:
            pass

    def reset_namespace(self):
        self.namespace.clear()
        self.namespace.update({"__name__": "__main__", "__doc__": None})
        self._append_output("↻ Простір змінних та імпортів скинуто.\n\n", "warning")

    def save_file(self):
        if not self.current_file:
            return self.save_file_as()
        try:
            content = self.editor.get("1.0", "end-1c")
            with open(self.current_file, "w", encoding="utf-8") as f:
                f.write(content)
            self._append_output(f"💾 Збережено: {self.current_file}\n\n", "success")
            return True
        except Exception as exc:
            self._append_output(f"❌ Помилка збереження: {exc}\n\n", "stderr")
            return False

    def save_file_as(self):
        initial_dir = os.path.dirname(self.current_file) if self.current_file else os.getcwd()
        path = filedialog.asksaveasfilename(
            initialdir=initial_dir,
            initialfile="script.py",
            defaultextension=".py",
            filetypes=[("Python files", "*.py"), ("All files", "*.*")],
        )
        if not path:
            return False
        self.current_file = path
        if self._widget_alive(self.file_label):
            self.file_label.config(text=f"Файл: {self.current_file}", fg=self.colors["green"])
        if self._widget_alive(self.root):
            self.root.title(f"PyStudio IDLE — {os.path.basename(self.current_file)}")
        return self.save_file()

    def run_code(self):
        if not self._widget_alive(self.editor) or not self._widget_alive(self.output):
            return

        code = self.editor.get("1.0", "end-1c")
        if not code.strip():
            self._append_output("⚠ Редактор порожній — нічого запускати.\n\n", "warning")
            return

        self._append_output("▶ Запуск скрипта...\n", "info")

        idle_ref = self
        had_error = False

        class _LiveStdout:
            def write(self, s):
                if not s:
                    return
                if any(code_seq in s for code_seq in ("\033[2J", "\033[H", "\x1b[2J", "\x1b[H")):
                    if idle_ref._widget_alive(idle_ref.root):
                        idle_ref.root.after(0, idle_ref.clear_output)
                    return
                if idle_ref._widget_alive(idle_ref.root):
                    idle_ref.root.after(0, idle_ref._append_output, s, "stdout")

            def flush(self):
                pass

        stderr_buf = io.StringIO()
        stdin_buf = io.StringIO("")
        live_out = _LiveStdout()

        old_stdout, old_stderr, old_stdin = sys.stdout, sys.stderr, sys.stdin
        old_os_system = os.system

        def _patched_os_system(cmd):
            if isinstance(cmd, str) and cmd.strip().lower() in ("cls", "clear"):
                if idle_ref._widget_alive(idle_ref.root):
                    idle_ref.root.after(0, idle_ref.clear_output)
                return 0
            return old_os_system(cmd)

        sys.stdout, sys.stderr, sys.stdin = live_out, stderr_buf, stdin_buf
        os.system = _patched_os_system

        try:
            compiled = compile(code, self.current_file or "<editor>", "exec")
            exec(compiled, self.namespace)
        except Exception:
            had_error = True
            traceback.print_exc(file=stderr_buf)
        finally:
            os.system = old_os_system
            sys.stdout, sys.stderr, sys.stdin = old_stdout, old_stderr, old_stdin

        if not self._widget_alive(self.root) or not self._widget_alive(self.output):
            return

        err_val = stderr_buf.getvalue()
        if err_val:
            self._append_output(err_val, "stderr")

        if had_error:
            self._append_output("\n", "stdout")
        else:
            self._append_output("✓ Завершено успішно.\n\n", "success")

    def upgrade_packages_on_startup(self, force: bool = False):
        if not force and not self.settings.get("auto_update_libs", True):
            return
        if self.is_installing:
            return

        mode = self.settings.get("update_mode", "all")
        selected = [p.strip() for p in self.settings.get("selected_libs", []) if str(p).strip()]

        if mode == "selected" and not selected:
            self._append_output(
                "⚠ Обрано оновлення вибраних бібліотек, але список порожній (⚙ Налаштування).\n\n",
                "warning",
            )
            return

        self.is_installing = True
        if self._widget_alive(self.install_btn):
            self.install_btn.config(state="disabled", text="Оновлення...")
        self._append_output("🔄 Перевірка оновлень бібліотек...\n", "pip")
        threading.Thread(target=self._upgrade_worker, args=(mode, selected), daemon=True).start()

    def _upgrade_worker(self, mode: str, selected: list[str]):
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        force_reinstall = bool(self.settings.get("force_reinstall", True))
        try:
            if mode == "selected":
                pkg_names = selected
            else:
                check_proc = subprocess.run(
                    [sys.executable, "-m", "pip", "list", "--outdated", "--format=json"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creation_flags,
                )
                outdated = json.loads(check_proc.stdout or "[]")
                pkg_names = [item["name"] for item in outdated if isinstance(item, dict) and item.get("name")]

            if not pkg_names:
                if self._widget_alive(self.root):
                    self.root.after(0, self._append_output, "✅ Усі бібліотеки вже актуальні.\n\n", "success")
                return

            if self._widget_alive(self.root):
                self.root.after(
                    0,
                    self._append_output,
                    f"📦 Бібліотеки до оновлення ({len(pkg_names)}): {', '.join(pkg_names)}\n",
                    "pip",
                )

            for pkg in pkg_names:
                if not self._widget_alive(self.root):
                    break
                self._cleanup_broken_dist_dirs(pkg)
                self.root.after(0, self._append_output, f"⬆ Оновлення '{pkg}'...\n", "pip")
                cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--no-cache-dir"]
                if force_reinstall:
                    cmd.append("--force-reinstall")
                cmd.append(pkg)

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creation_flags,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._widget_alive(self.root):
                        self.root.after(0, self._append_output, line, "pip")
                proc.wait()

            if self._widget_alive(self.root):
                self.root.after(
                    0,
                    self._append_output,
                    "✅ Оновлення бібліотек завершено! (Якщо імпортували їх раніше — натисніть '↻ Скинути пам'ять' або перезапустіть IDLE)\n\n",
                    "success",
                )
        except Exception as exc:
            if self._widget_alive(self.root):
                self.root.after(0, self._append_output, f"⚠ Помилка оновлення бібліотек: {exc}\n\n", "warning")
        finally:
            if self._widget_alive(self.root):
                self.root.after(0, self._finish_pip_ui)

    def install_package(self):
        pkg = self.pip_entry.get().strip()
        if not pkg:
            self._append_output("⚠ Введіть назву бібліотеки у поле праворуч зверху.\n\n", "warning")
            return
        self.install_packages_list([pkg], upgrade=True)

    def install_packages_list(self, pkgs: list[str], upgrade: bool = False):
        if self.is_installing:
            self._append_output("⏳ Встановлення або оновлення вже триває, зачекайте...\n", "warning")
            return

        self.is_installing = True
        if self._widget_alive(self.install_btn):
            self.install_btn.config(state="disabled", text="Завантаження...")
        self._append_output(f"⬇ Завантаження бібліотек: {', '.join(pkgs)}...\n", "pip")

        thread = threading.Thread(target=self._pip_worker, args=(pkgs, upgrade), daemon=True)
        thread.start()

    def _pip_worker(self, pkgs: list[str], upgrade: bool):
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        force_reinstall = bool(self.settings.get("force_reinstall", True))
        try:
            for pkg in pkgs:
                if not self._widget_alive(self.root):
                    break
                self._cleanup_broken_dist_dirs(pkg)
                cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir"]
                if upgrade:
                    cmd.append("--upgrade")
                if force_reinstall:
                    cmd.append("--force-reinstall")
                cmd.append(pkg)

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creation_flags,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._widget_alive(self.root):
                        self.root.after(0, self._append_output, line, "pip")
                proc.wait()
                if self._widget_alive(self.root):
                    if proc.returncode == 0:
                        self.root.after(0, self._append_output, f"✅ Бібліотеку '{pkg}' готово!\n", "success")
                    else:
                        self.root.after(
                            0,
                            self._append_output,
                            f"❌ Не вдалося обробити '{pkg}' (код виходу {proc.returncode}).\n",
                            "stderr",
                        )
            if self._widget_alive(self.root):
                self.root.after(0, self._append_output, "\n", "pip")
        except Exception as exc:
            if self._widget_alive(self.root):
                self.root.after(0, self._append_output, f"❌ Помилка pip: {exc}\n\n", "stderr")
        finally:
            if self._widget_alive(self.root):
                self.root.after(0, self._finish_pip_ui)

    def _finish_pip_ui(self):
        self.is_installing = False
        if self._widget_alive(self.install_btn):
            self.install_btn.config(state="normal", text="+ Встановити")


if __name__ == "__main__":
    root = tk.Tk()
    app = SplitPythonIDLE(root)
    root.mainloop()