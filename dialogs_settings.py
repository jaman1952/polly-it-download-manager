"""Configuration, Scheduler, Queue, Category, Speed Limiter, and Column dialogs."""

from __future__ import annotations

import copy
import os
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable

from app_config import (
    ALL_COLUMNS,
    APP_NAME,
    CONNECTION_TYPES,
    DEFAULT_FILE_TYPES,
    DEFAULT_VISIBLE_COLUMNS,
    EXTENSION_DIR,
    TEMP_DIR,
    format_size,
    get_all_categories,
    is_windows_startup_enabled,
    set_windows_startup,
)
from downloader import get_dialup_connections
from storage import DownloadItem


def center_window(win: tk.Misc, parent: tk.Misc | None = None) -> None:
    """Center a Tk/Toplevel window over its parent window (or screen)."""
    import sys

    win.update_idletasks()
    w = win.winfo_width()
    if w <= 1:
        w = win.winfo_reqwidth()
    h = win.winfo_height()
    if h <= 1:
        h = win.winfo_reqheight()
    if parent is not None and parent.winfo_ismapped():
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
    else:
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
    x = max(0, min(x, win.winfo_screenwidth() - w))
    y = max(0, min(y, win.winfo_screenheight() - h))
    win.geometry(f"{w}x{h}+{x}+{y}")
    if sys.platform == "win32":
        try:
            if win.overrideredirect():
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
                # SWP_NOSIZE=1 | SWP_NOZORDER=4 | SWP_NOACTIVATE=16
                user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
        except Exception:
            pass


def bring_to_front(win: tk.Toplevel, center_on_screen: bool = False, keep_topmost: bool = False) -> None:
    """Safely raise a popup dialog on top of Chrome/other windows without blocking input queues."""
    import sys

    if center_on_screen:
        center_window(win, None)
    else:
        win.update_idletasks()
    win.deiconify()
    win.attributes("-topmost", True)
    win.lift()

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.ShowWindowAsync.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL

            hwnd = user32.GetParent(wintypes.HWND(win.winfo_id())) or wintypes.HWND(win.winfo_id())
            HWND_TOPMOST = wintypes.HWND(-1)
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040
            SWP_ASYNCWINDOWPOS = 0x4000
            # Never call AttachThreadInput across processes (can deadlock Chrome/Edge & Tk dialogs).
            user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
            user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS,
            )
        except Exception:
            pass

    if not keep_topmost:
        def _release_topmost() -> None:
            if win.winfo_exists():
                try:
                    win.attributes("-topmost", False)
                    win.lift()
                except Exception:
                    pass

        win.after(350, _release_topmost)


class KeysDialog(tk.Toplevel):
    """IDM 'Using special keys' dialog (Force / Prevent download modifier keys)."""

    KEYS = ["None", "Alt", "Ctrl", "Shift", "Insert"]

    def __init__(self, parent: tk.Misc, settings: dict, on_apply: Callable[[str, str], None]) -> None:
        super().__init__(parent)
        self.title("Using Special Keys")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="Hold down a special key when clicking a link in your browser to override automatic capture:",
            wraplength=360,
        ).pack(anchor="w", pady=(0, 10))

        self.force_var = tk.StringVar(value=settings.get("force_download_key", "Alt"))
        self.prevent_var = tk.StringVar(value=settings.get("prevent_download_key", "Ctrl"))

        r1 = ttk.Frame(frame)
        r1.pack(fill="x", pady=4)
        ttk.Label(r1, text="Force download with IDM key:", width=28).pack(side="left")
        ttk.Combobox(r1, textvariable=self.force_var, values=self.KEYS, state="readonly", width=12).pack(side="right")

        r2 = ttk.Frame(frame)
        r2.pack(fill="x", pady=4)
        ttk.Label(r2, text="Prevent downloading with IDM key:", width=28).pack(side="left")
        ttk.Combobox(r2, textvariable=self.prevent_var, values=self.KEYS, state="readonly", width=12).pack(side="right")

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _ok(self) -> None:
        self.on_apply(self.force_var.get(), self.prevent_var.get())
        self.destroy()


class PanelCustomizeDialog(tk.Toplevel):
    """IDM 'Customize IDM Download Panels in Browsers' dialog."""

    def __init__(self, parent: tk.Misc, settings: dict, on_apply: Callable[[dict], None]) -> None:
        super().__init__(parent)
        self.title("Customize Download Panel in Browsers")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        self.en_var = tk.BooleanVar(value=bool(settings.get("panel_enabled", True)))
        ttk.Checkbutton(
            frame,
            text="Show floating 'Download this video / audio' panel in web browsers",
            variable=self.en_var,
        ).pack(anchor="w", pady=(0, 8))

        sz_row = ttk.Frame(frame)
        sz_row.pack(fill="x", pady=4)
        ttk.Label(sz_row, text="Minimum media size to show panel (KB):").pack(side="left")
        self.min_kb_var = tk.IntVar(value=int(settings.get("panel_min_size_kb", 100)))
        ttk.Spinbox(sz_row, from_=0, to=100000, textvariable=self.min_kb_var, width=8).pack(side="right")

        ttk.Label(frame, text="Media file extensions for panel:").pack(anchor="w", pady=(8, 2))
        self.ext_var = tk.StringVar(value=settings.get("panel_extensions", "MP4 MKV WEBM FLV AVI MOV MP3 M4A"))
        ttk.Entry(frame, textvariable=self.ext_var, width=48).pack(fill="x", pady=(0, 8))

        ttk.Label(frame, text="Exceptions — do NOT show panel on these sites (one per line):").pack(anchor="w")
        self.excl_txt = tk.Text(frame, height=6, width=48, font=("Consolas", 9))
        self.excl_txt.pack(fill="both", expand=True, pady=(4, 10))
        self.excl_txt.insert("1.0", settings.get("panel_excluded_sites", ""))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _ok(self) -> None:
        self.on_apply({
            "panel_enabled": bool(self.en_var.get()),
            "panel_min_size_kb": max(0, int(self.min_kb_var.get() or 0)),
            "panel_extensions": self.ext_var.get().strip(),
            "panel_excluded_sites": self.excl_txt.get("1.0", "end").strip(),
        })
        self.destroy()


class SiteRulesDialog(tk.Toplevel):
    """IDM 'Site Rules / Exceptions' dialog for per-domain max connection caps."""

    def __init__(self, parent: tk.Misc, rules: list[dict], on_apply: Callable[[list[dict]], None]) -> None:
        super().__init__(parent)
        self.title("Connection Site Rules (Exceptions)")
        self.geometry("430x320")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.rules = [dict(r) for r in rules]
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Limit maximum connections per server/domain:").pack(anchor="w", pady=(0, 6))
        self.tree = ttk.Treeview(frame, columns=("domain", "conns"), show="headings", height=8)
        self.tree.heading("domain", text="Domain / Host")
        self.tree.heading("conns", text="Max Connections")
        self.tree.column("domain", width=250)
        self.tree.column("conns", width=110, anchor="center")
        self.tree.pack(fill="both", expand=True, pady=(0, 8))

        for r in self.rules:
            self.tree.insert("", "end", values=(r.get("domain", ""), r.get("max_connections", 4)))

        form = ttk.Frame(frame)
        form.pack(fill="x", pady=(0, 8))
        self.dom_var = tk.StringVar()
        self.conn_var = tk.IntVar(value=4)
        ttk.Entry(form, textvariable=self.dom_var, width=26).pack(side="left", padx=(0, 6))
        ttk.Spinbox(form, from_=1, to=32, textvariable=self.conn_var, width=5).pack(side="left", padx=(0, 6))
        ttk.Button(form, text="Add", command=self._add).pack(side="left", padx=(0, 4))
        ttk.Button(form, text="Remove", command=self._remove).pack(side="left")

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _add(self) -> None:
        d = self.dom_var.get().strip().lower()
        c = max(1, min(32, int(self.conn_var.get() or 4)))
        if d:
            self.rules.append({"domain": d, "max_connections": c})
            self.tree.insert("", "end", values=(d, c))
            self.dom_var.set("")

    def _remove(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        self.tree.delete(sel[0])
        if 0 <= idx < len(self.rules):
            self.rules.pop(idx)

    def _ok(self) -> None:
        self.on_apply(self.rules)
        self.destroy()


class OptionsDialog(tk.Toplevel):
    """Complete 9-tab IDM Configuration dialog: General, File types, Save to, Downloads, Connection, Proxy/Socks, Sites Logins, Dial-Up, Sounds."""

    BROWSER_LIST = [
        "Google Chrome",
        "Microsoft Edge",
        "Brave",
        "Mozilla Firefox",
        "Opera",
        "Vivaldi",
        "Apple Safari",
        "Internet Explorer",
    ]

    def __init__(
        self,
        parent: tk.Misc,
        settings: dict,
        on_save: Callable[[dict], None],
        on_open_browser_setup: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"{APP_NAME} Configuration")
        self.geometry("560x585")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.settings = copy.deepcopy(settings)
        self.on_save = on_save
        self.on_open_browser_setup = on_open_browser_setup

        nb = ttk.Notebook(self, padding=10)
        nb.pack(fill="both", expand=True)

        self._build_general_tab(nb)
        self._build_filetypes_tab(nb)
        self._build_saveto_tab(nb)
        self._build_downloads_tab(nb)
        self._build_connection_tab(nb)
        self._build_proxy_tab(nb)
        self._build_logins_tab(nb)
        self._build_dialup_tab(nb)
        self._build_sounds_tab(nb)

        btn_row = ttk.Frame(self, padding=(10, 0, 10, 10))
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Cancel", command=self.destroy, width=10).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="OK", command=self._save, width=10).pack(side="right")
        center_window(self, parent)

    # 1. General
    def _build_general_tab(self, nb: ttk.Notebook) -> None:
        gen = ttk.Frame(nb, padding=10)
        nb.add(gen, text="General")

        bridge_row = ttk.Frame(gen)
        bridge_row.pack(fill="x", pady=(0, 6))
        self.bridge_var = tk.BooleanVar(value=bool(self.settings.get("bridge_enabled", True)))
        ttk.Checkbutton(
            bridge_row, text="Use advanced browser integration", variable=self.bridge_var
        ).pack(side="left")
        ttk.Button(
            bridge_row,
            text="Setup...",
            width=10,
            command=lambda: self.on_open_browser_setup() if self.on_open_browser_setup else None,
        ).pack(side="right")

        import sys
        startup_default = is_windows_startup_enabled() if sys.platform == "win32" else bool(self.settings.get("launch_on_startup", True))
        self.startup_var = tk.BooleanVar(value=startup_default)
        ttk.Checkbutton(gen, text=f"Launch {APP_NAME} on Windows startup", variable=self.startup_var).pack(anchor="w", pady=1)

        tray_row = ttk.Frame(gen)
        tray_row.pack(fill="x", pady=1)
        self.start_min_var = tk.BooleanVar(value=bool(self.settings.get("start_minimized", False)))
        ttk.Checkbutton(tray_row, text="Start minimized to tray", variable=self.start_min_var).pack(side="left")
        self.min_tray_var = tk.BooleanVar(value=bool(self.settings.get("minimize_to_tray", True)))
        ttk.Checkbutton(tray_row, text="Minimize to tray", variable=self.min_tray_var).pack(side="left", padx=(12, 0))
        self.close_tray_var = tk.BooleanVar(value=bool(self.settings.get("close_to_tray", True)))
        ttk.Checkbutton(tray_row, text="Close to tray", variable=self.close_tray_var).pack(side="left", padx=(12, 0))

        self.clip_var = tk.BooleanVar(value=bool(self.settings.get("clipboard_monitor", False)))
        ttk.Checkbutton(
            gen, text="Monitor URL clipboard for download links", variable=self.clip_var
        ).pack(anchor="w", pady=(2, 2))

        self.first_priority_var = tk.BooleanVar(value=bool(self.settings.get("first_priority_capture", True)))
        ttk.Checkbutton(
            gen,
            text="1st Priority Download Capture (intercept links before IDM / other downloaders)",
            variable=self.first_priority_var,
        ).pack(anchor="w", pady=(0, 2))

        self.auto_update_var = tk.BooleanVar(value=bool(self.settings.get("auto_check_updates", True)))
        ttk.Checkbutton(
            gen,
            text="Automatically check for application updates once a day",
            variable=self.auto_update_var,
        ).pack(anchor="w", pady=(0, 6))

        cap_box = ttk.LabelFrame(gen, text="Capture downloads from the following browsers:", padding=8)
        cap_box.pack(fill="both", expand=True, pady=(0, 6))

        saved_browsers = set(self.settings.get("captured_browsers", self.BROWSER_LIST[:5]))
        self.custom_browsers = list(self.settings.get("custom_browsers") or [])
        all_browsers = list(self.BROWSER_LIST) + [b for b in self.custom_browsers if b not in self.BROWSER_LIST]
        self.browser_vars: dict[str, tk.BooleanVar] = {}

        b_grid = ttk.Frame(cap_box)
        b_grid.pack(fill="both", expand=True)
        self._b_grid = b_grid
        for idx, bname in enumerate(all_browsers):
            var = tk.BooleanVar(value=bname in saved_browsers)
            self.browser_vars[bname] = var
            ttk.Checkbutton(b_grid, text=bname, variable=var).grid(row=idx // 2, column=idx % 2, sticky="w", padx=8, pady=2)

        b_btns = ttk.Frame(cap_box)
        b_btns.pack(fill="x", pady=(6, 0))
        ttk.Button(b_btns, text="Add Browser...", command=self._add_browser).pack(side="left")
        ttk.Button(
            b_btns,
            text="Extension Folder...",
            command=lambda: os.path.isdir(EXTENSION_DIR) and os.startfile(str(EXTENSION_DIR)),
        ).pack(side="right")

        sub_row = ttk.Frame(gen)
        sub_row.pack(fill="x", pady=(4, 0))
        ttk.Button(sub_row, text="Keys...", width=12, command=self._open_keys).pack(side="left", padx=(0, 8))
        ttk.Label(sub_row, text="Customize IDM Download Panels in browsers:").pack(side="left")
        ttk.Button(sub_row, text="Edit...", width=10, command=self._open_panel_edit).pack(side="right")

    def _add_browser(self) -> None:
        exe = filedialog.askopenfilename(
            parent=self, title="Select Browser Executable", filetypes=[("Executable files", "*.exe"), ("All files", "*.*")]
        )
        if not exe:
            return
        name = os.path.splitext(os.path.basename(exe))[0]
        if name not in self.browser_vars:
            self.custom_browsers.append(name)
            var = tk.BooleanVar(value=True)
            self.browser_vars[name] = var
            idx = len(self.browser_vars) - 1
            ttk.Checkbutton(self._b_grid, text=name, variable=var).grid(
                row=idx // 2, column=idx % 2, sticky="w", padx=8, pady=2
            )

    def _open_keys(self) -> None:
        def apply_keys(fk: str, pk: str) -> None:
            self.settings["force_download_key"] = fk
            self.settings["prevent_download_key"] = pk

        KeysDialog(self, self.settings, apply_keys)

    def _open_panel_edit(self) -> None:
        def apply_panel(data: dict) -> None:
            self.settings.update(data)

        PanelCustomizeDialog(self, self.settings, apply_panel)

    # 2. File types
    def _build_filetypes_tab(self, nb: ttk.Notebook) -> None:
        ft = ttk.Frame(nb, padding=10)
        nb.add(ft, text="File types")

        self.intercept_all_var = tk.BooleanVar(value=bool(self.settings.get("intercept_all_downloads", True)))
        ttk.Checkbutton(
            ft,
            text="Intercept ALL browser downloads automatically (any file type / unknown size)",
            variable=self.intercept_all_var,
        ).pack(anchor="w", pady=(0, 8))

        hdr = ttk.Frame(ft)
        hdr.pack(fill="x")
        ttk.Label(hdr, text="Automatically start downloading the following file types:").pack(side="left")
        ttk.Button(hdr, text="Default", width=9, command=self._reset_filetypes).pack(side="right")

        self.ft_text = tk.Text(ft, height=6, wrap="word", font=("Consolas", 9))
        self.ft_text.pack(fill="x", pady=(4, 10))
        self.ft_text.insert("1.0", self.settings.get("file_types", ""))

        ttk.Label(ft, text="Don't start downloading automatically from the following sites (one per line):").pack(anchor="w")
        self.excl_text = tk.Text(ft, height=8, wrap="word", font=("Consolas", 9))
        self.excl_text.pack(fill="both", expand=True, pady=(4, 0))
        self.excl_text.insert("1.0", self.settings.get("excluded_sites", ""))

    def _reset_filetypes(self) -> None:
        self.ft_text.delete("1.0", "end")
        self.ft_text.insert("1.0", DEFAULT_FILE_TYPES)

    # 3. Save to
    def _build_saveto_tab(self, nb: ttk.Notebook) -> None:
        save_tab = ttk.Frame(nb, padding=10)
        nb.add(save_tab, text="Save to")

        ttk.Label(save_tab, text="Default Download Directory (General):").pack(anchor="w", pady=(0, 3))
        dir_row = ttk.Frame(save_tab)
        dir_row.pack(fill="x", pady=(0, 8))
        self.dir_var = tk.StringVar(value=self.settings.get("download_dir", ""))
        ttk.Entry(dir_row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True)
        ttk.Button(dir_row, text="Browse...", command=self._browse_default).pack(side="left", padx=(6, 0))

        self.remember_last_var = tk.BooleanVar(value=bool(self.settings.get("remember_last_path", True)))
        ttk.Checkbutton(
            save_tab, text="Remember last save path for each category", variable=self.remember_last_var
        ).pack(anchor="w", pady=(0, 8))

        ttk.Label(save_tab, text="Category default directories:").pack(anchor="w", pady=(0, 3))
        self.cat_dirs = dict(self.settings.get("category_dirs") or {})
        cat_box = ttk.Frame(save_tab)
        cat_box.pack(fill="both", expand=True, pady=(0, 8))

        self.cat_tree = ttk.Treeview(cat_box, columns=("cat", "dir"), show="headings", height=6)
        self.cat_tree.heading("cat", text="Category")
        self.cat_tree.heading("dir", text="Default Directory")
        self.cat_tree.column("cat", width=110)
        self.cat_tree.column("dir", width=360)
        self.cat_tree.pack(side="left", fill="both", expand=True)
        for cat in get_all_categories(self.settings):
            self.cat_tree.insert("", "end", iid=cat["name"], values=(cat["name"], cat["save_dir"]))

        cat_btns = ttk.Frame(save_tab)
        cat_btns.pack(fill="x", pady=(0, 8))
        ttk.Button(cat_btns, text="Change Category Folder...", command=self._change_cat_dir).pack(side="left")

        ttk.Label(save_tab, text="Temporary Directory (for segmented parts):").pack(anchor="w", pady=(2, 2))
        t_row = ttk.Frame(save_tab)
        t_row.pack(fill="x")
        self.temp_var = tk.StringVar(value=self.settings.get("temp_dir") or str(TEMP_DIR))
        ttk.Entry(t_row, textvariable=self.temp_var).pack(side="left", fill="x", expand=True)
        ttk.Button(t_row, text="Browse...", command=self._browse_temp).pack(side="left", padx=(6, 0))

    def _browse_default(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _browse_temp(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.temp_var.get())
        if chosen:
            self.temp_var.set(chosen)

    def _change_cat_dir(self) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            messagebox.showinfo("Select Category", "Please select a category row first.", parent=self)
            return
        cname = sel[0]
        cur = self.cat_tree.item(cname, "values")[1]
        chosen = filedialog.askdirectory(initialdir=cur if os.path.isdir(cur) else self.dir_var.get())
        if chosen:
            self.cat_dirs[cname] = chosen
            self.cat_tree.item(cname, values=(cname, chosen))

    # 4. Downloads
    def _build_downloads_tab(self, nb: ttk.Notebook) -> None:
        dl_tab = ttk.Frame(nb, padding=10)
        nb.add(dl_tab, text="Downloads")

        self.start_dlg_var = tk.BooleanVar(value=bool(self.settings.get("show_start_dialog", True)))
        ttk.Checkbutton(dl_tab, text="Show start download dialog (Download File Info)", variable=self.start_dlg_var).pack(anchor="w", pady=2)

        self.complete_dlg_var = tk.BooleanVar(value=bool(self.settings.get("show_complete_dialog", True)))
        ttk.Checkbutton(dl_tab, text="Show 'Download complete' dialog", variable=self.complete_dlg_var).pack(anchor="w", pady=2)

        self.prog_var = tk.BooleanVar(value=bool(self.settings.get("show_progress_window", True)))
        ttk.Checkbutton(dl_tab, text="Show download progress window when starting a download", variable=self.prog_var).pack(anchor="w", pady=2)

        self.min_prog_var = tk.BooleanVar(value=bool(self.settings.get("minimize_progress_on_start", False)))
        ttk.Checkbutton(dl_tab, text="Minimize download progress dialog when starting", variable=self.min_prog_var).pack(anchor="w", pady=2)

        self.auto_close_prog_var = tk.BooleanVar(value=bool(self.settings.get("auto_close_progress", True)))
        ttk.Checkbutton(dl_tab, text="Automatically close progress dialog when download completes", variable=self.auto_close_prog_var).pack(anchor="w", pady=2)

        self.auto_resume_var = tk.BooleanVar(value=bool(self.settings.get("auto_resume_on_startup", False)))
        ttk.Checkbutton(dl_tab, text="Auto-resume unfinished downloads on startup", variable=self.auto_resume_var).pack(anchor="w", pady=2)

        ttk.Separator(dl_tab, orient="horizontal").pack(fill="x", pady=6)

        q_row = ttk.Frame(dl_tab)
        q_row.pack(fill="x", pady=3)
        ttk.Label(q_row, text="Max simultaneous downloads in Queue (1-16):").pack(side="left")
        self.queue_var = tk.IntVar(value=int(self.settings.get("max_concurrent_queue", 3)))
        ttk.Spinbox(q_row, from_=1, to=16, textvariable=self.queue_var, width=8).pack(side="right")

        r_row = ttk.Frame(dl_tab)
        r_row.pack(fill="x", pady=3)
        ttk.Label(r_row, text="Auto-retry attempts on error / delay (sec):").pack(side="left")
        self.retry_delay_var = tk.IntVar(value=int(self.settings.get("retry_delay", 5)))
        ttk.Spinbox(r_row, from_=1, to=120, textvariable=self.retry_delay_var, width=6).pack(side="right")
        self.retries_var = tk.IntVar(value=int(self.settings.get("max_retries", 3)))
        ttk.Spinbox(r_row, from_=0, to=20, textvariable=self.retries_var, width=6).pack(side="right", padx=(0, 6))

        s_row = ttk.Frame(dl_tab)
        s_row.pack(fill="x", pady=3)
        self.speed_en_var = tk.BooleanVar(value=bool(self.settings.get("speed_limiter_enabled", False)))
        ttk.Checkbutton(s_row, text="Enable Speed Limiter (KB/s, 0 = Unlimited):", variable=self.speed_en_var).pack(side="left")
        self.speed_var = tk.IntVar(value=int(self.settings.get("speed_limit_kbps", 0)))
        ttk.Spinbox(s_row, from_=0, to=1000000, increment=100, textvariable=self.speed_var, width=8).pack(side="right")

        av_box = ttk.LabelFrame(dl_tab, text="Virus Checking", padding=8)
        av_box.pack(fill="x", pady=(8, 0))
        self.av_var = tk.BooleanVar(value=bool(self.settings.get("av_scan_enabled", False)))
        ttk.Checkbutton(av_box, text="Scan downloaded files with antivirus on completion", variable=self.av_var).pack(anchor="w")

        av_p = ttk.Frame(av_box)
        av_p.pack(fill="x", pady=(4, 2))
        ttk.Label(av_p, text="Scanner:", width=10).pack(side="left")
        self.av_path_var = tk.StringVar(value=self.settings.get("av_scanner_path", ""))
        ttk.Entry(av_p, textvariable=self.av_path_var).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(av_p, text="Browse...", command=self._browse_av).pack(side="right")

        av_a = ttk.Frame(av_box)
        av_a.pack(fill="x")
        ttk.Label(av_a, text="Params:", width=10).pack(side="left")
        self.av_args_var = tk.StringVar(value=self.settings.get("av_scanner_args", '-Scan -ScanType 3 -File "%1"'))
        ttk.Entry(av_a, textvariable=self.av_args_var).pack(side="left", fill="x", expand=True)

    def _browse_av(self) -> None:
        p = filedialog.askopenfilename(parent=self, title="Select Antivirus Executable", filetypes=[("Executables", "*.exe"), ("All files", "*.*")])
        if p:
            self.av_path_var.set(p)

    # 5. Connection
    def _build_connection_tab(self, nb: ttk.Notebook) -> None:
        conn = ttk.Frame(nb, padding=10)
        nb.add(conn, text="Connection")

        ct_row = ttk.Frame(conn)
        ct_row.pack(fill="x", pady=4)
        ttk.Label(ct_row, text="Connection type / speed:").pack(side="left")
        self.conn_type_var = tk.StringVar(value=self.settings.get("connection_type", CONNECTION_TYPES[-1]))
        ttk.Combobox(ct_row, textvariable=self.conn_type_var, values=CONNECTION_TYPES, state="readonly", width=34).pack(side="right")

        c_row = ttk.Frame(conn)
        c_row.pack(fill="x", pady=4)
        ttk.Label(c_row, text="Default max. connection number (1-32):").pack(side="left")
        self.conns_var = tk.IntVar(value=int(self.settings.get("max_connections", 8)))
        ttk.Spinbox(c_row, from_=1, to=32, textvariable=self.conns_var, width=8).pack(side="right")

        self.perm_conn_var = tk.BooleanVar(value=bool(self.settings.get("permanent_connection", True)))
        ttk.Checkbutton(conn, text="Use permanent HTTP connection (Keep-Alive)", variable=self.perm_conn_var).pack(anchor="w", pady=3)

        to_row = ttk.Frame(conn)
        to_row.pack(fill="x", pady=3)
        ttk.Label(to_row, text="Connection timeout (seconds):").pack(side="left")
        self.timeout_var = tk.IntVar(value=int(self.settings.get("connection_timeout", 30)))
        ttk.Spinbox(to_row, from_=5, to=300, textvariable=self.timeout_var, width=8).pack(side="right")

        ua_row = ttk.Frame(conn)
        ua_row.pack(fill="x", pady=4)
        ttk.Label(ua_row, text="Custom User-Agent (optional):").pack(anchor="w")
        self.ua_var = tk.StringVar(value=self.settings.get("custom_user_agent", ""))
        ttk.Entry(ua_row, textvariable=self.ua_var).pack(fill="x", pady=2)

        q_box = ttk.LabelFrame(conn, text="Download Limits (Data Quota)", padding=8)
        q_box.pack(fill="x", pady=(8, 6))
        self.quota_en_var = tk.BooleanVar(value=bool(self.settings.get("quota_enabled", False)))
        ttk.Checkbutton(q_box, text="Enable download data transfer limit", variable=self.quota_en_var).pack(anchor="w")
        qf = ttk.Frame(q_box)
        qf.pack(fill="x", pady=(4, 0))
        ttk.Label(qf, text="Max data (MB):").pack(side="left")
        self.quota_mb_var = tk.IntVar(value=int(self.settings.get("quota_mb", 5000)))
        ttk.Spinbox(qf, from_=10, to=10000000, textvariable=self.quota_mb_var, width=9).pack(side="left", padx=(4, 14))
        ttk.Label(qf, text="Per hours:").pack(side="left")
        self.quota_hrs_var = tk.IntVar(value=int(self.settings.get("quota_hours", 24)))
        ttk.Spinbox(qf, from_=1, to=720, textvariable=self.quota_hrs_var, width=6).pack(side="left", padx=(4, 0))

        self.site_rules = list(self.settings.get("site_rules") or [])
        ttk.Button(conn, text="Exceptions / Site Rules...", command=self._open_site_rules).pack(anchor="e", pady=(6, 0))

    def _open_site_rules(self) -> None:
        def apply_rules(rules: list[dict]) -> None:
            self.site_rules = rules

        SiteRulesDialog(self, self.site_rules, apply_rules)

    # 6. Proxy / Socks
    def _build_proxy_tab(self, nb: ttk.Notebook) -> None:
        proxy_tab = ttk.Frame(nb, padding=10)
        nb.add(proxy_tab, text="Proxy / Socks")

        mode_default = self.settings.get("proxy_mode") or ("manual" if self.settings.get("proxy_enabled") else "none")
        self.proxy_mode_var = tk.StringVar(value=mode_default)
        ttk.Radiobutton(proxy_tab, text="Direct connection without proxy", variable=self.proxy_mode_var, value="none").pack(anchor="w", pady=2)
        ttk.Radiobutton(proxy_tab, text="Use system proxy settings", variable=self.proxy_mode_var, value="system").pack(anchor="w", pady=2)
        ttk.Radiobutton(proxy_tab, text="Manual proxy configuration", variable=self.proxy_mode_var, value="manual").pack(anchor="w", pady=(2, 6))

        grid = ttk.LabelFrame(proxy_tab, text="Servers", padding=8)
        grid.pack(fill="x", pady=(0, 6))

        self.p_http_h = tk.StringVar(value=self.settings.get("proxy_http_host", ""))
        self.p_http_p = tk.StringVar(value=self.settings.get("proxy_http_port", ""))
        self.p_https_h = tk.StringVar(value=self.settings.get("proxy_https_host", ""))
        self.p_https_p = tk.StringVar(value=self.settings.get("proxy_https_port", ""))
        self.p_socks_h = tk.StringVar(value=self.settings.get("proxy_socks_host", ""))
        self.p_socks_p = tk.StringVar(value=self.settings.get("proxy_socks_port", ""))
        self.p_socks_t = tk.StringVar(value=self.settings.get("proxy_socks_type", "socks5"))

        for r, (lbl, hv, pv) in enumerate([
            ("HTTP Proxy:", self.p_http_h, self.p_http_p),
            ("HTTPS Proxy:", self.p_https_h, self.p_https_p),
            ("SOCKS Proxy:", self.p_socks_h, self.p_socks_p),
        ]):
            ttk.Label(grid, text=lbl, width=13).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Entry(grid, textvariable=hv, width=28).grid(row=r, column=1, sticky="ew", padx=4, pady=2)
            ttk.Label(grid, text="Port:").grid(row=r, column=2, padx=(4, 2))
            ttk.Entry(grid, textvariable=pv, width=7).grid(row=r, column=3, pady=2)

        socks_row = ttk.Frame(grid)
        socks_row.grid(row=3, column=1, columnspan=3, sticky="w", pady=(2, 0))
        ttk.Radiobutton(socks_row, text="SOCKS4", variable=self.p_socks_t, value="socks4").pack(side="left", padx=(0, 12))
        ttk.Radiobutton(socks_row, text="SOCKS5", variable=self.p_socks_t, value="socks5").pack(side="left")
        grid.columnconfigure(1, weight=1)

        auth_box = ttk.LabelFrame(proxy_tab, text="Proxy Authorization", padding=8)
        auth_box.pack(fill="x", pady=(0, 6))
        self.p_auth_var = tk.BooleanVar(value=bool(self.settings.get("proxy_auth_enabled", False)))
        ttk.Checkbutton(auth_box, text="Use proxy authorization", variable=self.p_auth_var).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(auth_box, text="Username:").grid(row=1, column=0, sticky="w", pady=3)
        self.p_user_var = tk.StringVar(value=self.settings.get("proxy_user", ""))
        ttk.Entry(auth_box, textvariable=self.p_user_var, width=18).grid(row=1, column=1, padx=4)
        ttk.Label(auth_box, text="Password:").grid(row=1, column=2, sticky="w", padx=(8, 0))
        self.p_pass_var = tk.StringVar(value=self.settings.get("proxy_pass", ""))
        ttk.Entry(auth_box, textvariable=self.p_pass_var, show="*", width=18).grid(row=1, column=3, padx=4)

        self.p_bypass_var = tk.BooleanVar(value=bool(self.settings.get("proxy_bypass_local", True)))
        ttk.Checkbutton(proxy_tab, text="Bypass proxy server for local addresses", variable=self.p_bypass_var).pack(anchor="w")
        ttk.Label(proxy_tab, text="No proxy for (comma-separated domains):").pack(anchor="w", pady=(4, 2))
        self.p_exc_var = tk.StringVar(value=self.settings.get("proxy_exceptions", "localhost, 127.0.0.1"))
        ttk.Entry(proxy_tab, textvariable=self.p_exc_var).pack(fill="x")

    # 7. Sites Logins
    def _build_logins_tab(self, nb: ttk.Notebook) -> None:
        logins_tab = ttk.Frame(nb, padding=10)
        nb.add(logins_tab, text="Sites Logins")
        ttk.Label(logins_tab, text="Saved HTTP/FTP site credentials:").pack(anchor="w", pady=(0, 4))

        self.logins_tree = ttk.Treeview(logins_tab, columns=("site", "user", "pass"), show="headings", height=10)
        self.logins_tree.heading("site", text="Site / Server")
        self.logins_tree.heading("user", text="Login / Username")
        self.logins_tree.heading("pass", text="Password")
        self.logins_tree.column("site", width=210)
        self.logins_tree.column("user", width=140)
        self.logins_tree.column("pass", width=110)
        self.logins_tree.pack(fill="both", expand=True, pady=(0, 6))

        self._site_logins = [dict(x) for x in self.settings.get("site_logins", [])]
        for entry in self._site_logins:
            pw_mask = "••••••" if entry.get("password") else ""
            self.logins_tree.insert("", "end", values=(entry.get("site", ""), entry.get("user", ""), pw_mask))

        l_form = ttk.Frame(logins_tab)
        l_form.pack(fill="x", pady=4)
        self._l_site = tk.StringVar()
        self._l_user = tk.StringVar()
        self._l_pass = tk.StringVar()
        ttk.Label(l_form, text="Site:").pack(side="left")
        ttk.Entry(l_form, textvariable=self._l_site, width=16).pack(side="left", padx=(2, 6))
        ttk.Label(l_form, text="User:").pack(side="left")
        ttk.Entry(l_form, textvariable=self._l_user, width=12).pack(side="left", padx=(2, 6))
        ttk.Label(l_form, text="Pass:").pack(side="left")
        ttk.Entry(l_form, textvariable=self._l_pass, show="*", width=10).pack(side="left", padx=(2, 6))
        ttk.Button(l_form, text="Add", width=6, command=self._add_login).pack(side="left", padx=(0, 4))
        ttk.Button(l_form, text="Delete", width=7, command=self._del_login).pack(side="left")

    def _add_login(self) -> None:
        s, u, p = self._l_site.get().strip(), self._l_user.get().strip(), self._l_pass.get()
        if s and u:
            self._site_logins.append({"site": s, "user": u, "password": p})
            self.logins_tree.insert("", "end", values=(s, u, "••••••" if p else ""))
            self._l_site.set("")
            self._l_user.set("")
            self._l_pass.set("")

    def _del_login(self) -> None:
        sel = self.logins_tree.selection()
        if sel:
            idx = self.logins_tree.index(sel[0])
            self.logins_tree.delete(sel[0])
            if 0 <= idx < len(self._site_logins):
                self._site_logins.pop(idx)

    # 8. Dial-Up / Network
    def _build_dialup_tab(self, nb: ttk.Notebook) -> None:
        du = ttk.Frame(nb, padding=10)
        nb.add(du, text="Dial-Up")

        self.du_en_var = tk.BooleanVar(value=bool(self.settings.get("dialup_enabled", False)))
        ttk.Checkbutton(du, text="Use Dial-Up / VPN connection to the Internet", variable=self.du_en_var).pack(anchor="w", pady=(0, 8))

        conns = get_dialup_connections()
        r1 = ttk.Frame(du)
        r1.pack(fill="x", pady=4)
        ttk.Label(r1, text="Connection:", width=18).pack(side="left")
        self.du_conn_var = tk.StringVar(value=self.settings.get("dialup_connection", conns[0] if conns else ""))
        ttk.Combobox(r1, textvariable=self.du_conn_var, values=conns, width=32).pack(side="left", fill="x", expand=True)

        r2 = ttk.Frame(du)
        r2.pack(fill="x", pady=4)
        ttk.Label(r2, text="Username:", width=18).pack(side="left")
        self.du_user_var = tk.StringVar(value=self.settings.get("dialup_user", ""))
        ttk.Entry(r2, textvariable=self.du_user_var).pack(side="left", fill="x", expand=True)

        r3 = ttk.Frame(du)
        r3.pack(fill="x", pady=4)
        ttk.Label(r3, text="Password:", width=18).pack(side="left")
        self.du_pass_var = tk.StringVar(value=self.settings.get("dialup_pass", ""))
        ttk.Entry(r3, textvariable=self.du_pass_var, show="*").pack(side="left", fill="x", expand=True)

        r4 = ttk.Frame(du)
        r4.pack(fill="x", pady=6)
        ttk.Label(r4, text="Redial attempts:").pack(side="left")
        self.du_attempts_var = tk.IntVar(value=int(self.settings.get("dialup_redial_attempts", 3)))
        ttk.Spinbox(r4, from_=1, to=50, textvariable=self.du_attempts_var, width=6).pack(side="left", padx=(6, 16))
        ttk.Label(r4, text="Time between redials (sec):").pack(side="left")
        self.du_delay_var = tk.IntVar(value=int(self.settings.get("dialup_redial_delay", 10)))
        ttk.Spinbox(r4, from_=1, to=300, textvariable=self.du_delay_var, width=6).pack(side="left", padx=6)

        self.du_hangup_var = tk.BooleanVar(value=bool(self.settings.get("dialup_hangup_done", False)))
        ttk.Checkbutton(du, text="Hang up when download is done", variable=self.du_hangup_var).pack(anchor="w", pady=8)

    # 9. Sounds
    def _build_sounds_tab(self, nb: ttk.Notebook) -> None:
        snd_tab = ttk.Frame(nb, padding=10)
        nb.add(snd_tab, text="Sounds")

        self.sounds_dis_var = tk.BooleanVar(value=bool(self.settings.get("sounds_disabled", False)))
        ttk.Checkbutton(snd_tab, text="Disable all sounds", variable=self.sounds_dis_var).pack(anchor="w", pady=(0, 8))

        events = [
            ("start", "Download starting"),
            ("complete", "Download complete"),
            ("error", "Download error / interrupted"),
            ("queue_complete", "Queue processing complete"),
        ]
        saved_ev = self.settings.get("sound_events") or {}
        self.sound_rows: dict[str, tuple[tk.BooleanVar, tk.StringVar]] = {}

        for key, label in events:
            cfg = saved_ev.get(key) or {}
            en_v = tk.BooleanVar(value=bool(cfg.get("enabled", key != "start")))
            path_v = tk.StringVar(value=cfg.get("path", ""))
            self.sound_rows[key] = (en_v, path_v)

            box = ttk.LabelFrame(snd_tab, text=label, padding=6)
            box.pack(fill="x", pady=3)
            ttk.Checkbutton(box, text="Enable", variable=en_v).pack(side="left")
            ttk.Entry(box, textvariable=path_v).pack(side="left", fill="x", expand=True, padx=6)
            ttk.Button(box, text="Browse...", command=lambda pv=path_v: self._browse_wav(pv)).pack(side="left", padx=(0, 4))
            ttk.Button(box, text="Play", width=6, command=lambda k=key, pv=path_v: self._play_wav(k, pv.get())).pack(side="left")

    def _browse_wav(self, var: tk.StringVar) -> None:
        p = filedialog.askopenfilename(parent=self, title="Select WAV File", filetypes=[("WAV Audio", "*.wav"), ("All files", "*.*")])
        if p:
            var.set(p)

    def _play_wav(self, key: str, path: str) -> None:
        try:
            import winsound

            if path and os.path.isfile(path):
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            elif key == "error":
                winsound.MessageBeep(winsound.MB_ICONHAND)
            else:
                winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            self.bell()

    def _save(self) -> None:
        self.settings["bridge_enabled"] = bool(self.bridge_var.get())
        self.settings["launch_on_startup"] = bool(self.startup_var.get())
        set_windows_startup(self.settings["launch_on_startup"])
        self.settings["start_minimized"] = bool(self.start_min_var.get())
        self.settings["minimize_to_tray"] = bool(self.min_tray_var.get())
        self.settings["close_to_tray"] = bool(self.close_tray_var.get())
        self.settings["clipboard_monitor"] = bool(self.clip_var.get())
        self.settings["first_priority_capture"] = bool(self.first_priority_var.get())
        self.settings["auto_check_updates"] = bool(self.auto_update_var.get())
        self.settings["intercept_all_downloads"] = bool(self.intercept_all_var.get())
        self.settings["captured_browsers"] = [b for b, v in self.browser_vars.items() if v.get()]
        self.settings["custom_browsers"] = self.custom_browsers

        self.settings["file_types"] = self.ft_text.get("1.0", "end").strip()
        self.settings["excluded_sites"] = self.excl_text.get("1.0", "end").strip()

        self.settings["download_dir"] = self.dir_var.get().strip() or self.settings["download_dir"]
        self.settings["remember_last_path"] = bool(self.remember_last_var.get())
        self.settings["category_dirs"] = self.cat_dirs
        self.settings["temp_dir"] = self.temp_var.get().strip() or str(TEMP_DIR)

        self.settings["show_start_dialog"] = bool(self.start_dlg_var.get())
        self.settings["show_complete_dialog"] = bool(self.complete_dlg_var.get())
        self.settings["show_progress_window"] = bool(self.prog_var.get())
        self.settings["minimize_progress_on_start"] = bool(self.min_prog_var.get())
        self.settings["auto_close_progress"] = bool(self.auto_close_prog_var.get())
        self.settings["auto_resume_on_startup"] = bool(self.auto_resume_var.get())
        self.settings["max_concurrent_queue"] = max(1, min(16, int(self.queue_var.get() or 3)))
        self.settings["max_retries"] = max(0, min(20, int(self.retries_var.get() or 0)))
        self.settings["retry_delay"] = max(1, min(120, int(self.retry_delay_var.get() or 5)))
        self.settings["speed_limiter_enabled"] = bool(self.speed_en_var.get())
        self.settings["speed_limit_kbps"] = max(0, int(self.speed_var.get() or 0))
        self.settings["av_scan_enabled"] = bool(self.av_var.get())
        self.settings["av_scanner_path"] = self.av_path_var.get().strip()
        self.settings["av_scanner_args"] = self.av_args_var.get().strip()

        self.settings["connection_type"] = self.conn_type_var.get()
        self.settings["max_connections"] = max(1, min(32, int(self.conns_var.get() or 8)))
        self.settings["permanent_connection"] = bool(self.perm_conn_var.get())
        self.settings["connection_timeout"] = max(5, min(300, int(self.timeout_var.get() or 30)))
        self.settings["custom_user_agent"] = self.ua_var.get().strip()
        self.settings["quota_enabled"] = bool(self.quota_en_var.get())
        self.settings["quota_mb"] = max(10, int(self.quota_mb_var.get() or 5000))
        self.settings["quota_hours"] = max(1, int(self.quota_hrs_var.get() or 24))
        self.settings["site_rules"] = self.site_rules

        pmode = self.proxy_mode_var.get()
        self.settings["proxy_mode"] = pmode
        self.settings["proxy_enabled"] = pmode == "manual"
        self.settings["proxy_http_host"] = self.p_http_h.get().strip()
        self.settings["proxy_http_port"] = self.p_http_p.get().strip()
        self.settings["proxy_https_host"] = self.p_https_h.get().strip()
        self.settings["proxy_https_port"] = self.p_https_p.get().strip()
        self.settings["proxy_socks_host"] = self.p_socks_h.get().strip()
        self.settings["proxy_socks_port"] = self.p_socks_p.get().strip()
        self.settings["proxy_socks_type"] = self.p_socks_t.get()
        self.settings["proxy_auth_enabled"] = bool(self.p_auth_var.get())
        self.settings["proxy_user"] = self.p_user_var.get().strip()
        self.settings["proxy_pass"] = self.p_pass_var.get()
        self.settings["proxy_bypass_local"] = bool(self.p_bypass_var.get())
        self.settings["proxy_exceptions"] = self.p_exc_var.get().strip()

        self.settings["site_logins"] = self._site_logins

        self.settings["dialup_enabled"] = bool(self.du_en_var.get())
        self.settings["dialup_connection"] = self.du_conn_var.get().strip()
        self.settings["dialup_user"] = self.du_user_var.get().strip()
        self.settings["dialup_pass"] = self.du_pass_var.get()
        self.settings["dialup_redial_attempts"] = max(1, int(self.du_attempts_var.get() or 3))
        self.settings["dialup_redial_delay"] = max(1, int(self.du_delay_var.get() or 10))
        self.settings["dialup_hangup_done"] = bool(self.du_hangup_var.get())

        self.settings["sounds_disabled"] = bool(self.sounds_dis_var.get())
        self.settings["sound_events"] = {
            k: {"enabled": bool(ev.get()), "path": pv.get().strip()} for k, (ev, pv) in self.sound_rows.items()
        }
        self.settings["sound_on_complete"] = (not self.settings["sounds_disabled"]) and self.settings["sound_events"]["complete"]["enabled"]

        self.on_save(self.settings)
        self.destroy()


class SchedulerDialog(tk.Toplevel):
    """Full IDM Scheduler dialog: multiple queues, Schedule tab, Download limits tab, Files in queue tab (with Move Up/Down)."""

    DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

    def __init__(
        self,
        parent: tk.Misc,
        settings: dict,
        on_save: Callable[[dict], None],
        all_items: list[DownloadItem] | None = None,
        on_start_queue: Callable[[str], None] | None = None,
        on_stop_queue: Callable[[str], None] | None = None,
        active_queues: set[str] | None = None,
        on_reorder_items: Callable[[], None] | None = None,
        initial_queue: str = "Main download queue",
    ) -> None:
        super().__init__(parent)
        self.title("Scheduler")
        self.geometry("740x520")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.settings = copy.deepcopy(settings)
        self.on_save = on_save
        self.all_items = all_items or []
        self.on_start_queue = on_start_queue
        self.on_stop_queue = on_stop_queue
        self.active_queues = active_queues or set()
        self.on_reorder_items = on_reorder_items

        self.queues: list[dict] = [dict(q) for q in (self.settings.get("queues") or [])]
        if not self.queues:
            self.queues = [{"name": "Main download queue", "mode": "onetime", "max_concurrent": 3}]
        self._current_idx = 0
        for idx, q in enumerate(self.queues):
            if q.get("name") == initial_queue:
                self._current_idx = idx
                break

        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        # Left Pane: Queues + New/Delete Queue
        left = ttk.Frame(outer, width=200)
        left.pack(side="left", fill="y", padx=(0, 10))
        ttk.Label(left, text="Queues", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))
        self.q_list = tk.Listbox(left, width=25, height=18, exportselection=False)
        self.q_list.pack(fill="both", expand=True)
        for q in self.queues:
            self.q_list.insert("end", q["name"])
        self.q_list.selection_set(self._current_idx)
        self.q_list.bind("<<ListboxSelect>>", self._on_select_queue)

        q_btns = ttk.Frame(left)
        q_btns.pack(fill="x", pady=(6, 0))
        ttk.Button(q_btns, text="New queue...", command=self._new_queue).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(q_btns, text="Delete", command=self._del_queue).pack(side="left")

        # Right Pane: Queue Title + Notebook
        right = ttk.Frame(outer)
        right.pack(side="left", fill="both", expand=True)
        self.q_title_lbl = ttk.Label(right, text="", font=("Segoe UI", 10, "bold"))
        self.q_title_lbl.pack(anchor="w", pady=(0, 4))

        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)

        # Tab 1: Schedule
        sched_tab = ttk.Frame(nb, padding=10)
        nb.add(sched_tab, text="Schedule")

        mode_row = ttk.Frame(sched_tab)
        mode_row.pack(fill="x", pady=(0, 4))
        self.mode_var = tk.StringVar(value="onetime")
        ttk.Radiobutton(mode_row, text="One-time downloading", variable=self.mode_var, value="onetime").pack(side="left", padx=(0, 16))
        ttk.Radiobutton(mode_row, text="Periodic synchronization", variable=self.mode_var, value="periodic").pack(side="left")

        sync_row = ttk.Frame(sched_tab)
        sync_row.pack(fill="x", pady=(0, 4))
        ttk.Label(sync_row, text="Periodic check interval (minutes):").pack(side="left")
        self.sync_int_var = tk.IntVar(value=60)
        ttk.Spinbox(sync_row, from_=5, to=10080, textvariable=self.sync_int_var, width=8).pack(side="left", padx=8)

        ttk.Separator(sched_tab, orient="horizontal").pack(fill="x", pady=4)
        self.startup_q_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(sched_tab, text=f"Start download on {APP_NAME} startup", variable=self.startup_q_var).pack(anchor="w", pady=2)

        ttk.Separator(sched_tab, orient="horizontal").pack(fill="x", pady=4)
        self.start_en_var = tk.BooleanVar(value=False)
        start_row = ttk.Frame(sched_tab)
        start_row.pack(fill="x", pady=2)
        ttk.Checkbutton(start_row, text="Start download at (HH:MM):", variable=self.start_en_var).pack(side="left")
        self.start_var = tk.StringVar(value="23:00")
        ttk.Entry(start_row, textvariable=self.start_var, width=10).pack(side="left", padx=12)

        days_frame = ttk.Frame(sched_tab, padding=(16, 2, 0, 2))
        days_frame.pack(fill="x")
        ttk.Label(days_frame, text="Daily:", foreground="#475569").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.day_vars: dict[str, tk.BooleanVar] = {}
        for idx, d in enumerate(self.DAYS):
            v = tk.BooleanVar(value=True)
            self.day_vars[d] = v
            ttk.Checkbutton(days_frame, text=d, variable=v).grid(row=idx % 3, column=1 + idx // 3, sticky="w", padx=4)

        ttk.Separator(sched_tab, orient="horizontal").pack(fill="x", pady=4)
        stop_row = ttk.Frame(sched_tab)
        stop_row.pack(fill="x", pady=2)
        self.stop_en_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(stop_row, text="Stop download at (HH:MM):", variable=self.stop_en_var).pack(side="left")
        self.stop_var = tk.StringVar(value="06:00")
        ttk.Entry(stop_row, textvariable=self.stop_var, width=10).pack(side="left", padx=12)

        ttk.Separator(sched_tab, orient="horizontal").pack(fill="x", pady=4)
        self.hangup_done_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(sched_tab, text="Hang up modem / disconnect when done", variable=self.hangup_done_var).pack(anchor="w", pady=1)
        self.exit_done_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(sched_tab, text=f"Exit {APP_NAME} when done", variable=self.exit_done_var).pack(anchor="w", pady=1)
        self.shutdown_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(sched_tab, text="Turn off computer when done", variable=self.shutdown_var).pack(anchor="w", pady=1)

        # Tab 2: Download limits (files at the same time)
        lim_tab = ttk.Frame(nb, padding=12)
        nb.add(lim_tab, text="Download limits")
        lr = ttk.Frame(lim_tab)
        lr.pack(fill="x", pady=8)
        ttk.Label(lr, text="Download files at the same time (1-16):").pack(side="left")
        self.max_conc_var = tk.IntVar(value=3)
        ttk.Spinbox(lr, from_=1, to=16, textvariable=self.max_conc_var, width=8).pack(side="left", padx=10)
        ttk.Label(
            lim_tab,
            text="Controls how many queued files this queue downloads simultaneously.",
            foreground="#64748B",
            wraplength=420,
        ).pack(anchor="w", pady=4)

        # Tab 3: Files in the queue
        files_tab = ttk.Frame(nb, padding=8)
        nb.add(files_tab, text="Files in the queue")
        self.q_files = ttk.Treeview(files_tab, columns=("size", "status"), show="headings")
        self.q_files.heading("size", text="File Name / Size")
        self.q_files.heading("status", text="Status")
        self.q_files.column("size", width=330)
        self.q_files.column("status", width=110)
        self.q_files.pack(fill="both", expand=True)

        f_btns = ttk.Frame(files_tab)
        f_btns.pack(fill="x", pady=(6, 0))
        ttk.Button(f_btns, text="Move Up", command=lambda: self._move_item(-1)).pack(side="left", padx=(0, 4))
        ttk.Button(f_btns, text="Move Down", command=lambda: self._move_item(1)).pack(side="left", padx=(0, 4))
        ttk.Button(f_btns, text="Remove from Queue", command=self._remove_from_queue).pack(side="right")

        # Bottom Action Row
        btn_row = ttk.Frame(self, padding=(10, 0, 10, 10))
        btn_row.pack(fill="x")
        self.start_now_btn = ttk.Button(btn_row, text="Start now", command=self._start_now)
        self.start_now_btn.pack(side="left", padx=(0, 6))
        self.stop_now_btn = ttk.Button(btn_row, text="Stop", command=self._stop_now)
        self.stop_now_btn.pack(side="left")
        ttk.Button(btn_row, text="Close", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Apply", command=self._apply).pack(side="right")

        self._load_queue_to_ui(self._current_idx)
        center_window(self, parent)

    def _save_ui_to_queue(self, idx: int) -> None:
        if not (0 <= idx < len(self.queues)):
            return
        q = self.queues[idx]
        q["mode"] = self.mode_var.get()
        q["periodic_interval_min"] = max(5, int(self.sync_int_var.get() or 60))
        q["start_on_startup"] = bool(self.startup_q_var.get())
        q["start_enabled"] = bool(self.start_en_var.get())
        q["start_time"] = self.start_var.get().strip() or "23:00"
        q["stop_enabled"] = bool(self.stop_en_var.get())
        q["stop_time"] = self.stop_var.get().strip() or "06:00"
        q["days"] = [d for d, v in self.day_vars.items() if v.get()]
        q["hangup_when_done"] = bool(self.hangup_done_var.get())
        q["exit_when_done"] = bool(self.exit_done_var.get())
        q["shutdown_when_done"] = bool(self.shutdown_var.get())
        q["max_concurrent"] = max(1, min(16, int(self.max_conc_var.get() or 3)))

    def _load_queue_to_ui(self, idx: int) -> None:
        q = self.queues[idx]
        qname = q["name"]
        self.q_title_lbl.config(text=qname)
        self.mode_var.set(q.get("mode", "onetime"))
        self.sync_int_var.set(int(q.get("periodic_interval_min", 60)))
        self.startup_q_var.set(bool(q.get("start_on_startup", False)))
        self.start_en_var.set(bool(q.get("start_enabled", False)))
        self.start_var.set(q.get("start_time", "23:00"))
        self.stop_en_var.set(bool(q.get("stop_enabled", False)))
        self.stop_var.set(q.get("stop_time", "06:00"))
        saved_days = set(q.get("days") or self.DAYS)
        for d, v in self.day_vars.items():
            v.set(d in saved_days)
        self.hangup_done_var.set(bool(q.get("hangup_when_done", False)))
        self.exit_done_var.set(bool(q.get("exit_when_done", False)))
        self.shutdown_var.set(bool(q.get("shutdown_when_done", False)))
        self.max_conc_var.set(int(q.get("max_concurrent", 3)))

        running = qname in self.active_queues
        self.start_now_btn.config(state="disabled" if running else "normal")
        self.stop_now_btn.config(state="normal" if running else "disabled")
        self._refresh_queue_files(qname)

    def _refresh_queue_files(self, qname: str) -> None:
        self.q_files.delete(*self.q_files.get_children())
        items = sorted(
            [i for i in self.all_items if i.in_queue and (i.queue_name or "Main download queue") == qname],
            key=lambda x: x.queue_order,
        )
        for it in items:
            self.q_files.insert("", "end", iid=str(it.id), values=(f"{it.filename} ({format_size(it.total_size)})", it.status))

    def _on_select_queue(self, _e=None) -> None:
        sel = self.q_list.curselection()
        if not sel:
            return
        new_idx = sel[0]
        if new_idx != self._current_idx:
            self._save_ui_to_queue(self._current_idx)
            self._current_idx = new_idx
            self._load_queue_to_ui(new_idx)

    def _new_queue(self) -> None:
        name = simpledialog.askstring("New Queue", "Enter new queue name:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if any(q["name"].lower() == name.lower() for q in self.queues):
            messagebox.showwarning("Duplicate", "A queue with that name already exists.", parent=self)
            return
        self._save_ui_to_queue(self._current_idx)
        self.queues.append({
            "name": name,
            "mode": "onetime",
            "max_concurrent": 3,
            "start_on_startup": False,
            "start_enabled": False,
            "start_time": "23:00",
            "stop_enabled": False,
            "stop_time": "06:00",
            "days": list(self.DAYS),
            "periodic_interval_min": 60,
            "exit_when_done": False,
            "shutdown_when_done": False,
            "hangup_when_done": False,
        })
        self.q_list.insert("end", name)
        self.q_list.selection_clear(0, "end")
        self._current_idx = len(self.queues) - 1
        self.q_list.selection_set(self._current_idx)
        self._load_queue_to_ui(self._current_idx)

    def _del_queue(self) -> None:
        qname = self.queues[self._current_idx]["name"]
        if qname in ("Main download queue", "Synchronization queue"):
            messagebox.showinfo("Built-in Queue", "Built-in queues cannot be deleted.", parent=self)
            return
        self.queues.pop(self._current_idx)
        self.q_list.delete(self._current_idx)
        self._current_idx = max(0, self._current_idx - 1)
        self.q_list.selection_set(self._current_idx)
        self._load_queue_to_ui(self._current_idx)

    def _move_item(self, direction: int) -> None:
        sel = self.q_files.selection()
        if not sel:
            return
        qname = self.queues[self._current_idx]["name"]
        items = sorted(
            [i for i in self.all_items if i.in_queue and (i.queue_name or "Main download queue") == qname],
            key=lambda x: x.queue_order,
        )
        sel_id = int(sel[0])
        pos = next((idx for idx, it in enumerate(items) if it.id == sel_id), -1)
        target = pos + direction
        if pos < 0 or not (0 <= target < len(items)):
            return
        items[pos].queue_order, items[target].queue_order = items[target].queue_order, items[pos].queue_order
        if items[pos].queue_order == items[target].queue_order:
            items[pos].queue_order += direction
        if self.on_reorder_items:
            self.on_reorder_items()
        self._refresh_queue_files(qname)
        self.q_files.selection_set(str(sel_id))

    def _remove_from_queue(self) -> None:
        sel = self.q_files.selection()
        if not sel:
            return
        qname = self.queues[self._current_idx]["name"]
        sel_id = int(sel[0])
        for it in self.all_items:
            if it.id == sel_id:
                it.in_queue = False
                break
        if self.on_reorder_items:
            self.on_reorder_items()
        self._refresh_queue_files(qname)

    def _save_to_settings(self) -> None:
        self._save_ui_to_queue(self._current_idx)
        self.settings["queues"] = self.queues
        main_q = self.queues[0]
        self.settings["scheduler_enabled"] = bool(main_q.get("start_enabled") or main_q.get("stop_enabled"))
        self.settings["scheduler_start_time"] = main_q.get("start_time", "23:00")
        self.settings["scheduler_stop_time"] = main_q.get("stop_time", "06:00")
        self.settings["scheduler_on_startup"] = bool(main_q.get("start_on_startup", False))
        self.settings["scheduler_exit_done"] = bool(main_q.get("exit_when_done", False))
        self.settings["scheduler_shutdown"] = bool(main_q.get("shutdown_when_done", False))
        self.on_save(self.settings)

    def _start_now(self) -> None:
        self._save_to_settings()
        qname = self.queues[self._current_idx]["name"]
        if self.on_start_queue:
            self.on_start_queue(qname)
        self.start_now_btn.config(state="disabled")
        self.stop_now_btn.config(state="normal")

    def _stop_now(self) -> None:
        qname = self.queues[self._current_idx]["name"]
        if self.on_stop_queue:
            self.on_stop_queue(qname)
        self.start_now_btn.config(state="normal")
        self.stop_now_btn.config(state="disabled")

    def _apply(self) -> None:
        self._save_to_settings()
        self.destroy()


class CategoryDialog(tk.Toplevel):
    """IDM Add / Edit Category dialog."""

    def __init__(
        self,
        parent: tk.Misc,
        default_dir: str,
        existing: dict | None = None,
        on_save: Callable[[dict], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Category Properties" if existing else "Add New Category")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_save = on_save
        self.existing = existing

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Category Name:").grid(row=0, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar(value=existing.get("name", "") if existing else "")
        name_entry = ttk.Entry(frame, textvariable=self.name_var, width=38)
        name_entry.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4)
        if existing and existing.get("builtin"):
            name_entry.config(state="disabled")

        ttk.Label(frame, text="File Extensions (e.g. .apk .ipa):").grid(row=1, column=0, sticky="w", pady=4)
        exts_str = " ".join(existing.get("extensions", [])) if existing else ""
        self.ext_var = tk.StringVar(value=exts_str)
        ext_entry = ttk.Entry(frame, textvariable=self.ext_var, width=38)
        ext_entry.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4)
        if existing and existing.get("builtin"):
            ext_entry.config(state="disabled")

        ttk.Label(frame, text="Default Save Folder:").grid(row=2, column=0, sticky="w", pady=4)
        self.dir_var = tk.StringVar(value=existing.get("save_dir", default_dir) if existing else default_dir)
        ttk.Entry(frame, textvariable=self.dir_var, width=30).grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)
        ttk.Button(frame, text="Browse...", command=self._browse).grid(row=2, column=2, padx=(6, 0), pady=4)

        btns = ttk.Frame(frame)
        btns.grid(row=3, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _ok(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Invalid Name", "Please enter a category name.", parent=self)
            return
        exts = [e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}" for e in self.ext_var.get().replace(",", " ").split() if e.strip()]
        if self.on_save:
            self.on_save({
                "name": name,
                "builtin": bool(self.existing.get("builtin")) if self.existing else False,
                "extensions": exts,
                "save_dir": self.dir_var.get().strip(),
            })
        self.destroy()


class SpeedLimiterDialog(tk.Toplevel):
    """IDM Speed Limiter settings dialog."""

    def __init__(self, parent: tk.Misc, settings: dict, on_apply: Callable[[bool, int], None]) -> None:
        super().__init__(parent)
        self.title("Speed Limiter Settings")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        self.en_var = tk.BooleanVar(value=bool(settings.get("speed_limiter_enabled", False) or int(settings.get("speed_limit_kbps") or 0) > 0))
        ttk.Checkbutton(frame, text="Turn on Speed Limiter", variable=self.en_var).pack(anchor="w", pady=(0, 8))

        r = ttk.Frame(frame)
        r.pack(fill="x", pady=4)
        ttk.Label(r, text="Maximum download speed (KB/s):").pack(side="left")
        self.kbps_var = tk.IntVar(value=max(64, int(settings.get("speed_limit_kbps") or 512)))
        ttk.Spinbox(r, from_=16, to=1000000, increment=64, textvariable=self.kbps_var, width=10).pack(side="right", padx=(8, 0))

        presets = ttk.Frame(frame)
        presets.pack(fill="x", pady=8)
        ttk.Label(presets, text="Presets:").pack(side="left", padx=(0, 6))
        for val, lbl in [(128, "128 KB/s"), (512, "512 KB/s"), (1024, "1 MB/s"), (2048, "2 MB/s"), (5120, "5 MB/s")]:
            ttk.Button(presets, text=lbl, width=8, command=lambda v=val: (self.en_var.set(True), self.kbps_var.set(v))).pack(side="left", padx=2)

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _ok(self) -> None:
        en = bool(self.en_var.get())
        kbps = max(0, int(self.kbps_var.get() or 0)) if en else 0
        self.on_apply(en, kbps)
        self.destroy()


class ColumnsDialog(tk.Toplevel):
    """IDM View -> Select Columns dialog."""

    def __init__(self, parent: tk.Misc, visible_cols: list[str], on_apply: Callable[[list[str]], None]) -> None:
        super().__init__(parent)
        self.title("Select Columns")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Select columns to display in the downloads table:").pack(anchor="w", pady=(0, 8))

        cur = set(visible_cols or DEFAULT_VISIBLE_COLUMNS)
        self.vars: dict[str, tk.BooleanVar] = {}
        for key, label, _w, _a in ALL_COLUMNS:
            v = tk.BooleanVar(value=key in cur)
            self.vars[key] = v
            ttk.Checkbutton(frame, text=label, variable=v).pack(anchor="w", pady=2)

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="Default", command=self._reset).pack(side="left")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _reset(self) -> None:
        for k, v in self.vars.items():
            v.set(k in DEFAULT_VISIBLE_COLUMNS)

    def _ok(self) -> None:
        chosen = [k for k, _lbl, _w, _a in ALL_COLUMNS if self.vars[k].get()]
        if not chosen:
            chosen = ["status"]
        self.on_apply(chosen)
        self.destroy()


class RefreshUrlDialog(tk.Toplevel):
    """IDM 'Refresh Download Address' dialog for expired links."""

    def __init__(self, parent: tk.Misc, item: DownloadItem, on_apply: Callable[[str, str], None]) -> None:
        super().__init__(parent)
        self.title("Refresh Download Address")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text=f"Update the download URL for '{item.filename}' while keeping downloaded progress ({format_size(item.downloaded_size)}):",
            wraplength=440,
        ).pack(anchor="w", pady=(0, 8))

        ttk.Label(frame, text="New Download URL:").pack(anchor="w")
        self.url_var = tk.StringVar(value=item.url)
        ttk.Entry(frame, textvariable=self.url_var, width=64).pack(fill="x", pady=(2, 8))

        ttk.Label(frame, text="Referer Page (optional):").pack(anchor="w")
        self.ref_var = tk.StringVar(value=item.referer)
        ttk.Entry(frame, textvariable=self.ref_var, width=64).pack(fill="x", pady=(2, 10))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK & Resume", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _ok(self) -> None:
        u = self.url_var.get().strip()
        if not u.startswith(("http://", "https://")):
            messagebox.showwarning("Invalid URL", "Please enter a valid http/https URL.", parent=self)
            return
        self.on_apply(u, self.ref_var.get().strip())
        self.destroy()


class MoveRenameDialog(tk.Toplevel):
    """IDM 'Move / Rename' dialog."""

    def __init__(self, parent: tk.Misc, item: DownloadItem, on_apply: Callable[[str, str], None]) -> None:
        super().__init__(parent)
        self.title("Move / Rename Download")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_apply = on_apply

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="File Name:").grid(row=0, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar(value=item.filename)
        ttk.Entry(frame, textvariable=self.name_var, width=48).grid(row=0, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(frame, text="Save Folder:").grid(row=1, column=0, sticky="w", pady=4)
        self.dir_var = tk.StringVar(value=item.save_dir)
        ttk.Entry(frame, textvariable=self.dir_var, width=40).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)
        ttk.Button(frame, text="Browse...", command=self._browse).grid(row=1, column=2, padx=(6, 0), pady=4)

        btns = ttk.Frame(frame)
        btns.grid(row=2, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", command=self._ok).pack(side="right")
        center_window(self, parent)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _ok(self) -> None:
        name = self.name_var.get().strip()
        folder = self.dir_var.get().strip()
        if not name or not folder:
            messagebox.showwarning("Invalid Input", "File name and folder are required.", parent=self)
            return
        self.on_apply(name, folder)
        self.destroy()


class ChecksumDialog(tk.Toplevel):
    """Modern MD5 / SHA-1 / SHA-256 File Integrity Verifier."""

    def __init__(self, parent: tk.Misc, filepath: str) -> None:
        super().__init__(parent)
        self.filepath = filepath
        self.title(f"File Checksum Verifier - {os.path.basename(filepath)}")
        self.resizable(False, False)
        self.transient(parent)

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=f"File: {os.path.basename(filepath)}", font=("Segoe UI", 9, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )

        self.vars: dict[str, tk.StringVar] = {}
        for idx, alg in enumerate(("MD5", "SHA-1", "SHA-256"), start=1):
            ttk.Label(frame, text=f"{alg}:", width=10).grid(row=idx, column=0, sticky="w", pady=3)
            v = tk.StringVar(value="Calculating...")
            self.vars[alg] = v
            ttk.Entry(frame, textvariable=v, state="readonly", width=66, font=("Consolas", 9)).grid(
                row=idx, column=1, sticky="ew", padx=(4, 6), pady=3
            )
            ttk.Button(frame, text="Copy", width=6, command=lambda sv=v: self._copy(sv.get())).grid(
                row=idx, column=2, pady=3
            )

        ttk.Label(frame, text="Compare:").grid(row=4, column=0, sticky="w", pady=(10, 3))
        self.expected_var = tk.StringVar()
        self.expected_var.trace_add("write", lambda *_a: self._check_match())
        ttk.Entry(frame, textvariable=self.expected_var, width=66, font=("Consolas", 9)).grid(
            row=4, column=1, columnspan=2, sticky="ew", padx=(4, 0), pady=(10, 3)
        )

        self.match_lbl = ttk.Label(frame, text="Paste an expected MD5, SHA-1, or SHA-256 hash above to verify.", foreground="#64748B")
        self.match_lbl.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 10))

        ttk.Button(frame, text="Close", command=self.destroy).grid(row=6, column=2, sticky="e")
        center_window(self, parent)

        import threading
        threading.Thread(target=self._compute_hashes, daemon=True).start()

    def _copy(self, val: str) -> None:
        if val and val != "Calculating...":
            self.clipboard_clear()
            self.clipboard_append(val)

    def _compute_hashes(self) -> None:
        import hashlib

        h_md5 = hashlib.md5()
        h_sha1 = hashlib.sha1()
        h_sha256 = hashlib.sha256()
        try:
            with open(self.filepath, "rb") as f:
                while True:
                    chunk = f.read(1024 * 1024)
                    if not chunk:
                        break
                    h_md5.update(chunk)
                    h_sha1.update(chunk)
                    h_sha256.update(chunk)
            results = {
                "MD5": h_md5.hexdigest(),
                "SHA-1": h_sha1.hexdigest(),
                "SHA-256": h_sha256.hexdigest(),
            }
        except Exception as exc:
            results = {"MD5": f"Error: {exc}", "SHA-1": "", "SHA-256": ""}

        if self.winfo_exists():
            self.after(0, lambda: self._apply_hashes(results))

    def _apply_hashes(self, results: dict[str, str]) -> None:
        for k, val in results.items():
            self.vars[k].set(val)
        self._check_match()

    def _check_match(self) -> None:
        exp = self.expected_var.get().strip().lower()
        if not exp:
            self.match_lbl.config(text="Paste an expected MD5, SHA-1, or SHA-256 hash above to verify.", foreground="#64748B")
            return
        vals = {k: v.get().strip().lower() for k, v in self.vars.items()}
        for k, hv in vals.items():
            if hv and hv == exp:
                self.match_lbl.config(text=f"Match! Verified ({k}).", foreground="#15803D")
                return
        self.match_lbl.config(text="Hash does NOT match any computed checksum.", foreground="#B91C1C")
