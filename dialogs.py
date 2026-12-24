"""Core IDM-style Dialogs and Progress Window for Polly IT Download Manager."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from app_config import (
    APP_NAME,
    APP_VERSION,
    BRIDGE_HOST,
    BRIDGE_PORT,
    EXTENSION_DIR,
    FIREFOX_EXTENSION_DIR,
    GITHUB_RELEASES_WEB,
    categorize_filename,
    clean_subprocess_env,
    format_eta,
    format_size,
    format_speed,
    get_category_names,
    get_category_save_dir,
)
from dialogs_settings import (  # noqa: F401 - re-exported for convenience
    CategoryDialog,
    ChecksumDialog,
    ColumnsDialog,
    KeysDialog,
    MoveRenameDialog,
    OptionsDialog,
    PanelCustomizeDialog,
    RefreshUrlDialog,
    SchedulerDialog,
    SiteRulesDialog,
    SpeedLimiterDialog,
    bring_to_front,
    center_window,
)
from downloader import (
    _is_generic_media_stem,
    discard_prefetched_probe,
    download_app_update_installer,
    is_video_page_url,
    probe_url,
    resolve_site_auth,
)
from grabber import crawl_site_links, expand_batch_url
from storage import DownloadItem, GrabberProject


class AddUrlDialog(tk.Toplevel):
    """IDM-style 'Download File Info' dialog with Category, Queue, Description, Auth, and Connections."""

    def __init__(
        self,
        parent: tk.Misc,
        default_dir: str,
        default_conns: int,
        initial_url: str = "",
        settings: dict | None = None,
        initial_filename: str = "",
        initial_referer: str = "",
        initial_format_spec: str = "",
        from_browser: bool = False,
        on_submit: Callable[[dict], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"Download File Info - {APP_NAME}")
        self.resizable(False, False)
        parent_visible = bool(parent.winfo_ismapped() and parent.state() == "normal")
        if not from_browser and parent_visible:
            self.transient(parent)
        self.grab_set()
        self.settings = settings or {}
        self.on_submit = on_submit
        self._probed_info: dict = {}
        self._dir_manually_edited = False
        self._name_manually_edited = False
        self._format_spec = initial_format_spec

        if not initial_url:
            try:
                clip = self.clipboard_get().strip()
                if clip.startswith(("http://", "https://")) and "\n" not in clip:
                    initial_url = clip
            except Exception:
                pass

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Address (URL):").grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.url_var = tk.StringVar(value=initial_url)
        self.url_entry = ttk.Entry(frame, textvariable=self.url_var, width=58)
        self.url_entry.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=(0, 4))
        self.url_entry.focus_set()

        self.probe_btn = ttk.Button(frame, text="Check URL", command=self._start_probe)
        self.probe_btn.grid(row=0, column=3, padx=(6, 0), pady=(0, 4))

        ttk.Label(frame, text="File Name:").grid(row=1, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar(value=initial_filename)
        name_entry = ttk.Entry(frame, textvariable=self.name_var, width=58)
        name_entry.grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=4
        )
        name_entry.bind("<Key>", lambda _e: setattr(self, "_name_manually_edited", True))

        ttk.Label(frame, text="Category:").grid(row=2, column=0, sticky="w", pady=4)
        cat_choices = get_category_names(self.settings)
        init_cat = categorize_filename(initial_filename, self.settings) if initial_filename else "General"
        if init_cat not in cat_choices:
            init_cat = cat_choices[0] if cat_choices else "General"
        self.cat_var = tk.StringVar(value=init_cat)
        cat_cb = ttk.Combobox(frame, textvariable=self.cat_var, values=cat_choices, state="readonly", width=20)
        cat_cb.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=4)
        cat_cb.bind("<<ComboboxSelected>>", self._on_category_changed)

        ttk.Label(frame, text="Queue:").grid(row=2, column=2, sticky="e", padx=(8, 4), pady=4)
        q_names = [q["name"] for q in (self.settings.get("queues") or [])] or ["Main download queue"]
        self.queue_var = tk.StringVar(value=q_names[0])
        ttk.Combobox(frame, textvariable=self.queue_var, values=q_names, state="readonly", width=20).grid(
            row=2, column=3, sticky="ew", padx=(6, 0), pady=4
        )

        ttk.Label(frame, text="Save As / Folder:").grid(row=3, column=0, sticky="w", pady=4)
        init_dir = get_category_save_dir(init_cat, self.settings) if self.settings else default_dir
        self.dir_var = tk.StringVar(value=init_dir or default_dir)
        dir_entry = ttk.Entry(frame, textvariable=self.dir_var, width=48)
        dir_entry.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4)
        dir_entry.bind("<Key>", lambda _e: setattr(self, "_dir_manually_edited", True))
        ttk.Button(frame, text="Browse...", command=self._browse_dir).grid(row=3, column=3, padx=(6, 0), pady=4)

        self.remember_var = tk.BooleanVar(value=bool(self.settings.get("remember_last_path", True)))
        ttk.Checkbutton(frame, text="Remember this path for this category", variable=self.remember_var).grid(
            row=4, column=1, columnspan=3, sticky="w", padx=(8, 0), pady=(0, 4)
        )

        ttk.Label(frame, text="Description:").grid(row=5, column=0, sticky="w", pady=4)
        self.desc_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.desc_var, width=58).grid(
            row=5, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=4
        )

        ttk.Label(frame, text="Referer:").grid(row=6, column=0, sticky="w", pady=4)
        self.ref_var = tk.StringVar(value=initial_referer)
        ttk.Entry(frame, textvariable=self.ref_var, width=42).grid(
            row=6, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4
        )
        conn_wrap = ttk.Frame(frame)
        conn_wrap.grid(row=6, column=3, sticky="e", padx=(6, 0), pady=4)
        ttk.Label(conn_wrap, text="Conns:").pack(side="left")
        self.conn_var = tk.IntVar(value=max(1, min(32, int(default_conns or 8))))
        ttk.Spinbox(conn_wrap, from_=1, to=32, textvariable=self.conn_var, width=5).pack(side="left", padx=(4, 0))

        # Authorization row
        auth_match = resolve_site_auth(initial_url, self.settings) if initial_url else None
        self.use_auth_var = tk.BooleanVar(value=bool(auth_match))
        ttk.Checkbutton(frame, text="Use authorization", variable=self.use_auth_var, command=self._toggle_auth).grid(
            row=7, column=0, sticky="w", pady=4
        )
        self.auth_frame = ttk.Frame(frame)
        self.auth_frame.grid(row=7, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=4)
        ttk.Label(self.auth_frame, text="Login:").pack(side="left")
        self.user_var = tk.StringVar(value=auth_match[0] if auth_match else "")
        self.user_entry = ttk.Entry(self.auth_frame, textvariable=self.user_var, width=18)
        self.user_entry.pack(side="left", padx=(4, 10))
        ttk.Label(self.auth_frame, text="Password:").pack(side="left")
        self.pass_var = tk.StringVar(value=auth_match[1] if auth_match else "")
        self.pass_entry = ttk.Entry(self.auth_frame, textvariable=self.pass_var, show="*", width=18)
        self.pass_entry.pack(side="left", padx=(4, 0))
        self._toggle_auth()

        self.info_label = ttk.Label(frame, text=self._format_info_line(0, None), foreground="#475569")
        self.info_label.grid(row=8, column=0, columnspan=4, sticky="w", pady=(6, 10))

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=9, column=0, columnspan=4, sticky="e")
        ttk.Button(btn_row, text="Download Later", command=lambda: self._submit(False)).pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Start Download", command=lambda: self._submit(True)).pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Cancel", command=self._on_cancel).pack(side="left")

        self.bind("<Return>", lambda _e: self._submit(True))
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

        if self._format_spec.startswith("__STAGE__"):
            self._apply_staged_blob_info()
        elif initial_url:
            self._start_probe()
        if from_browser or not (parent.winfo_ismapped() and parent.state() == "normal"):
            bring_to_front(self, center_on_screen=True)
        else:
            center_window(self, parent)

    def _apply_staged_blob_info(self) -> None:
        import json

        try:
            meta = json.loads(self._format_spec[len("__STAGE__"):])
            sz = int(meta.get("size") or 0)
        except Exception:
            sz = 0
        self._probed_info = {
            "total_size": sz,
            "supports_range": False,
            "filename": self.name_var.get().strip() or "downloaded_file",
        }
        self.probe_btn.config(state="disabled")
        self.info_label.config(text=self._format_info_line(sz, False))

    def _on_cancel(self) -> None:
        if self._format_spec.startswith("__STAGE__"):
            import json
            try:
                meta = json.loads(self._format_spec[len("__STAGE__"):])
                sp = meta.get("path") or ""
                if sp and os.path.isfile(sp):
                    os.remove(sp)
            except Exception:
                pass
        self.destroy()

    def _toggle_auth(self) -> None:
        st = "normal" if self.use_auth_var.get() else "disabled"
        self.user_entry.config(state=st)
        self.pass_entry.config(state=st)

    def _on_category_changed(self, _e=None) -> None:
        if not self._dir_manually_edited and self.settings:
            cat = self.cat_var.get()
            self.dir_var.set(get_category_save_dir(cat, self.settings))

    def _browse_dir(self) -> None:
        start_dir = self.dir_var.get().strip() or os.path.expanduser("~")
        while start_dir and not os.path.isdir(start_dir):
            parent_d = os.path.dirname(start_dir)
            if parent_d == start_dir:
                start_dir = os.path.expanduser("~")
                break
            start_dir = parent_d
        cur_name = self.name_var.get().strip() or self._probed_info.get("filename") or "downloaded_file"
        ext = Path(cur_name).suffix
        filetypes = (
            [(f"{ext.lstrip('.').upper()} files", f"*{ext}"), ("All files", "*.*")]
            if ext
            else [("All files", "*.*")]
        )
        chosen = filedialog.asksaveasfilename(
            parent=self,
            title="Save As",
            initialdir=start_dir or os.path.expanduser("~"),
            initialfile=cur_name,
            defaultextension=ext or "",
            filetypes=filetypes,
            confirmoverwrite=False,
        )
        if chosen:
            chosen_dir = os.path.dirname(chosen)
            chosen_name = os.path.basename(chosen)
            if chosen_dir:
                self._dir_manually_edited = True
                self.dir_var.set(chosen_dir)
            if chosen_name:
                if chosen_name != cur_name:
                    self._name_manually_edited = True
                self.name_var.set(chosen_name)
            self.info_label.config(
                text=self._format_info_line(
                    int(self._probed_info.get("total_size") or 0),
                    self._probed_info.get("supports_range"),
                )
            )

    def _start_probe(self) -> None:
        url = self.url_var.get().strip()
        if not url.startswith(("http://", "https://")):
            return
        self.info_label.config(text="Checking URL info...")
        self.probe_btn.config(state="disabled")
        auth = (self.user_var.get().strip(), self.pass_var.get()) if self.use_auth_var.get() else None
        ref = self.ref_var.get().strip()

        def worker() -> None:
            info = probe_url(url, settings=self.settings, auth=auth, referer=ref)
            if self.winfo_exists():
                self.after(0, lambda: self._apply_probe(info))

        threading.Thread(target=worker, daemon=True).start()

    def _format_info_line(self, total_size: int, supports_range: bool | None) -> str:
        size_str = format_size(total_size) if total_size > 0 else "Unknown"
        resume_str = "Unknown" if supports_range is None else ("Yes" if supports_range else "No")
        free_str = ""
        try:
            import shutil

            probe_path = self.dir_var.get().strip() or os.path.expanduser("~")
            while probe_path and not os.path.exists(probe_path):
                parent_p = os.path.dirname(probe_path)
                if parent_p == probe_path:
                    break
                probe_path = parent_p
            if os.path.exists(probe_path):
                free_bytes = shutil.disk_usage(probe_path).free
                free_str = f"   |   Free space: {format_size(free_bytes)}"
        except Exception:
            pass
        return f"File size: {size_str}   |   Resume: {resume_str}{free_str}"

    def _apply_probe(self, info: dict) -> None:
        self._probed_info = info
        self.probe_btn.config(state="normal")
        fname = info.get("filename") or "downloaded_file"
        cur_name = self.name_var.get().strip()
        cur_stem = Path(cur_name).stem if cur_name else ""
        probed_stem = Path(fname).stem
        cur_is_sheet_pdf = bool(re.search(r" - .+\.pdf$", cur_name, re.I))
        probed_is_workbook_pdf = bool(re.search(r"\.(?:xlsx?|xls|ods|csv)\.pdf$", fname, re.I))
        should_use_server = (
            not self._name_manually_edited
            and bool(fname)
            and not (cur_is_sheet_pdf and (probed_is_workbook_pdf or " - " not in fname))
            and (
                not cur_name
                or _is_generic_media_stem(cur_stem)
                or (bool(info.get("has_content_disposition")) and not _is_generic_media_stem(probed_stem))
                or (
                    not _is_generic_media_stem(probed_stem)
                    and re.search(r"s\d+e\d+|ep(?:isode)?[\s._-]*\d+", probed_stem, re.I)
                    and not re.search(r"s\d+e\d+|ep(?:isode)?[\s._-]*\d+", cur_stem, re.I)
                )
            )
        )
        if should_use_server:
            self.name_var.set(fname)
        cat = categorize_filename(self.name_var.get() or fname, self.settings)
        self.cat_var.set(cat)
        if not self._dir_manually_edited and self.settings:
            self.dir_var.set(get_category_save_dir(cat, self.settings))
        self.info_label.config(
            text=self._format_info_line(int(info.get("total_size") or 0), bool(info.get("supports_range")))
        )

    def _submit(self, start_now: bool) -> None:
        url = self.url_var.get().strip()
        is_staged = self._format_spec.startswith("__STAGE__")
        if not (url.startswith(("http://", "https://")) or (is_staged and url.startswith(("blob:", "data:")))):
            messagebox.showwarning("Invalid URL", "Please enter a valid http:// or https:// URL.", parent=self)
            return
        filename = self.name_var.get().strip() or self._probed_info.get("filename") or "downloaded_file"
        save_dir = self.dir_var.get().strip()
        if not save_dir:
            messagebox.showwarning("Invalid Folder", "Please select a destination folder.", parent=self)
            return
        cat = self.cat_var.get() or categorize_filename(filename, self.settings)
        data = {
            "url": url,
            "filename": filename,
            "save_dir": save_dir,
            "category": cat,
            "queue_name": self.queue_var.get() or "Main download queue",
            "description": self.desc_var.get().strip(),
            "referer": self.ref_var.get().strip(),
            "auth_user": self.user_var.get().strip() if self.use_auth_var.get() else "",
            "auth_pass": self.pass_var.get() if self.use_auth_var.get() else "",
            "connections": max(1, min(32, int(self.conn_var.get() or 8))),
            "total_size": int(self._probed_info.get("total_size") or 0),
            "supports_range": bool(self._probed_info.get("supports_range", True)),
            "etag": self._probed_info.get("etag", ""),
            "last_modified": self._probed_info.get("last_modified", ""),
            "remember_path": bool(self.remember_var.get()),
            "format_spec": self._format_spec,
            "start_now": start_now,
        }
        self._submitted = True
        if self.on_submit:
            self.on_submit(data)
        self.destroy()

    def destroy(self) -> None:
        if not getattr(self, "_submitted", False):
            try:
                discard_prefetched_probe(self.url_var.get().strip(), self.ref_var.get().strip())
            except Exception:
                pass
        super().destroy()


def _format_size_3(num_bytes: int | float | None) -> str:
    """Format byte count with 3 decimals like classic IDM (e.g. '242.730 MB')."""
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    if num_bytes == 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.3f} {unit}"
        value /= 1024.0
    return f"{value:.3f} TB"


def _format_rate_idm(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return "0 B/sec"
    return f"{_format_size_3(bytes_per_sec)}/sec"


def _format_eta_idm(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds > 86400 * 30:
        return "--"
    secs = int(seconds)
    hours, rem = divmod(secs, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours} hr {minutes} min {secs} sec"
    if minutes > 0:
        return f"{minutes} min {secs} sec"
    return f"{secs} sec"


class ProgressWindow(tk.Toplevel):
    """IDM-style 3-tab Download Progress Window with Start/Pause, Cancel, and Hide/Show details."""

    def __init__(
        self,
        parent: tk.Misc,
        item: DownloadItem,
        on_pause_resume: Callable[[DownloadItem], None],
        on_cancel: Callable[[DownloadItem], None],
        settings: dict | None = None,
        on_save_item: Callable[[DownloadItem], None] | None = None,
        from_browser: bool = False,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.on_pause_resume = on_pause_resume
        self.on_cancel = on_cancel
        self.settings = settings or {}
        self.on_save_item = on_save_item
        self._details_visible = False
        self._use_custom_caption = (sys.platform == "win32")
        self._arrow_phase = 0
        self._arrow_anim_after = None
        self._drag_offset = (0, 0)
        self._iconified_mode = False
        self._hidden_to_tray = False
        self._pre_min_pos: tuple[int, int] | None = None

        if self._use_custom_caption:
            self.withdraw()
            self.overrideredirect(True)

        self.geometry("610x360")
        self.resizable(False, False)

        if self._use_custom_caption:
            shell = tk.Frame(self, bg="#CBD5E1", padx=1, pady=1)
            shell.pack(fill="both", expand=True)
            body_root = tk.Frame(shell, bg="#F0F0F0")
            body_root.pack(fill="both", expand=True)

            tbar = tk.Frame(body_root, bg="#FFFFFF", height=32)
            tbar.pack(fill="x")
            tbar.pack_propagate(False)

            icon_cv = tk.Canvas(tbar, width=18, height=18, bg="#FFFFFF", highlightthickness=0)
            icon_cv.pack(side="left", padx=(8, 4), pady=7)
            icon_cv.create_oval(1, 1, 17, 17, fill="#16A34A", outline="#15803D")
            icon_cv.create_line(9, 4, 9, 12, fill="#FFFFFF", width=2)
            icon_cv.create_polygon(5, 9, 13, 9, 9, 14, fill="#FFFFFF", outline="")

            self._title_lbl = tk.Label(
                tbar, text="", bg="#FFFFFF", fg="#0F172A", anchor="w", font=("Segoe UI", 9)
            )
            self._title_lbl.pack(side="left", fill="x", expand=True, padx=(2, 6))

            # Right caption controls: IDM animated -> arrow | Minimize | Maximize | Close
            self._close_btn = tk.Label(
                tbar, text="×", width=4, bg="#FFFFFF", fg="#0F172A", font=("Segoe UI", 12), cursor="hand2"
            )
            self._close_btn.pack(side="right", fill="y")
            self._close_btn.bind("<Enter>", lambda _e: self._close_btn.config(bg="#E81123", fg="#FFFFFF"))
            self._close_btn.bind("<Leave>", lambda _e: self._close_btn.config(bg="#FFFFFF", fg="#0F172A"))
            self._close_btn.bind("<Button-1>", lambda _e: self._on_cancel_click())

            self._max_btn = tk.Label(
                tbar, text="□", width=4, bg="#FFFFFF", fg="#94A3B8", font=("Segoe UI", 10)
            )
            self._max_btn.pack(side="right", fill="y")

            self._min_btn = tk.Label(
                tbar, text="—", width=4, bg="#FFFFFF", fg="#0F172A", font=("Segoe UI", 9), cursor="hand2"
            )
            self._min_btn.pack(side="right", fill="y")
            self._min_btn.bind("<Enter>", lambda _e: self._min_btn.config(bg="#E2E8F0"))
            self._min_btn.bind("<Leave>", lambda _e: self._min_btn.config(bg="#FFFFFF"))
            self._min_btn.bind("<Button-1>", lambda _e: self._minimize_win())

            self.arrow_btn = tk.Canvas(
                tbar, width=32, height=30, bg="#FFFFFF", highlightthickness=0, cursor="hand2"
            )
            self.arrow_btn.pack(side="right", padx=(2, 2), pady=1)
            self.arrow_btn.bind("<Enter>", lambda _e: self.arrow_btn.config(bg="#F1F5F9"))
            self.arrow_btn.bind("<Leave>", lambda _e: self.arrow_btn.config(bg="#FFFFFF"))
            self.arrow_btn.bind("<Button-1>", lambda _e: self._minimize_to_tray())
            self._draw_idm_arrow(offset=0)

            for drag_w in (tbar, icon_cv, self._title_lbl):
                drag_w.bind("<ButtonPress-1>", self._start_drag)
                drag_w.bind("<B1-Motion>", self._on_drag_motion)

            tk.Frame(body_root, bg="#E2E8F0", height=1).pack(fill="x")
            outer = ttk.Frame(body_root, padding=8)
            outer.pack(fill="both", expand=True)
        else:
            self._title_lbl = None
            self.arrow_btn = None
            outer = ttk.Frame(self, padding=8)
            outer.pack(fill="both", expand=True)

        self.title(f"{int(item.progress_pct)}% {item.filename}")

        nb = ttk.Notebook(outer)
        nb.pack(fill="both", expand=True)
        self.nb = nb

        # Tab 1: Download status
        st_tab = ttk.Frame(nb, padding=8)
        nb.add(st_tab, text="Download status")

        info_card = tk.Frame(st_tab, bg="#FFFFFF", bd=1, relief="solid", highlightbackground="#E2E8F0", highlightthickness=1, padx=10, pady=8)
        info_card.pack(fill="x", pady=(0, 8))

        disp_url = item.url if len(item.url) <= 78 else item.url[:75] + "..."
        self.url_lbl = tk.Label(info_card, text=disp_url, bg="#FFFFFF", fg="#0F172A", anchor="w", font=("Segoe UI", 9))
        self.url_lbl.pack(fill="x", pady=(0, 4))

        grid = tk.Frame(info_card, bg="#FFFFFF")
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)

        labels = [
            ("Status", "status"),
            ("File size", "size"),
            ("Downloaded", "downloaded"),
            ("Transfer rate", "speed"),
            ("Time left", "eta"),
            ("Resume capability", "resume"),
        ]
        self.val_labels: dict[str, tk.Label] = {}
        for row, (title, key) in enumerate(labels):
            tk.Label(grid, text=title, bg="#FFFFFF", fg="#1E293B", width=22, anchor="w", font=("Segoe UI", 9)).grid(
                row=row, column=0, sticky="w", pady=1
            )
            lbl = tk.Label(
                grid,
                text="",
                bg="#FFFFFF",
                fg="#1D4ED8" if key == "status" else "#0F172A",
                anchor="w",
                font=("Segoe UI", 9),
            )
            lbl.grid(row=row, column=1, sticky="w", pady=1)
            self.val_labels[key] = lbl

        self.error_lbl = ttk.Label(
            st_tab, text="", foreground="#B91C1C", wraplength=570, justify="left", font=("Segoe UI", 8)
        )

        # Classic IDM green overall progress bar
        self.main_bar = tk.Canvas(
            st_tab, height=18, bg="#E2E8F0", highlightthickness=1, highlightbackground="#94A3B8"
        )
        self.main_bar.pack(fill="x", pady=(2, 8))
        self.main_bar.bind("<Configure>", lambda _e: self._draw_main_bar())

        # Action row: << Hide details | Start/Pause | Cancel
        btn_row = ttk.Frame(st_tab)
        btn_row.pack(fill="x", pady=(0, 6))
        self.btn_row = btn_row
        self.details_btn = ttk.Button(btn_row, text="Show details >>", width=16, command=self._toggle_details)
        self.details_btn.pack(side="left")
        self.cancel_btn = ttk.Button(btn_row, text="Cancel", width=11, command=self._on_cancel_click)
        self.cancel_btn.pack(side="right", padx=(8, 0))
        self.pause_btn = ttk.Button(btn_row, text="Pause", width=11, command=lambda: self.on_pause_resume(self.item))
        self.pause_btn.pack(side="right")

        # Details container (Segment bar + Connections table) — hidden by default
        self.details_frame = ttk.Frame(st_tab)

        ttk.Label(
            self.details_frame,
            text="Start positions and download progress by connections",
            font=("Segoe UI", 9),
        ).pack(anchor="center", pady=(2, 3))

        self.seg_canvas = tk.Canvas(
            self.details_frame, height=16, bg="#E2E8F0", highlightthickness=1, highlightbackground="#94A3B8"
        )
        self.seg_canvas.pack(fill="x", pady=(0, 6))
        self.seg_canvas.bind("<Configure>", lambda _e: self._draw_segments(self.item))

        tree_wrap = ttk.Frame(self.details_frame)
        tree_wrap.pack(fill="both", expand=True)
        self.seg_tree = ttk.Treeview(tree_wrap, columns=("n", "dl", "info"), show="headings", height=6)
        self.seg_tree.heading("n", text="N.", anchor="w")
        self.seg_tree.heading("dl", text="Downloaded", anchor="e")
        self.seg_tree.heading("info", text="Info", anchor="w")
        self.seg_tree.column("n", width=44, anchor="w", stretch=False)
        self.seg_tree.column("dl", width=115, anchor="e", stretch=False)
        self.seg_tree.column("info", width=390, anchor="w")
        ysb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.seg_tree.yview)
        self.seg_tree.configure(yscrollcommand=ysb.set)
        self.seg_tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")

        # Tab 2: Speed Limiter
        sl_tab = ttk.Frame(nb, padding=14)
        nb.add(sl_tab, text="Speed Limiter")

        self.sl_en_var = tk.BooleanVar(value=int(item.speed_limit_kbps or 0) > 0)
        ttk.Checkbutton(sl_tab, text="Use speed limiter for this download", variable=self.sl_en_var, command=self._apply_speed).pack(anchor="w", pady=(0, 8))

        sl_row = ttk.Frame(sl_tab)
        sl_row.pack(fill="x", pady=4)
        ttk.Label(sl_row, text="Maximum download speed (KB/s):").pack(side="left")
        self.sl_kbps_var = tk.IntVar(value=max(64, int(item.speed_limit_kbps or 512)))
        ttk.Spinbox(sl_row, from_=16, to=1000000, increment=64, textvariable=self.sl_kbps_var, width=10).pack(side="left", padx=10)
        ttk.Button(sl_row, text="Apply", command=self._apply_speed).pack(side="left")

        p_row = ttk.Frame(sl_tab)
        p_row.pack(fill="x", pady=10)
        ttk.Label(p_row, text="Quick presets:").pack(side="left", padx=(0, 6))
        for val, lbl in [(128, "128 KB/s"), (512, "512 KB/s"), (1024, "1 MB/s"), (2048, "2 MB/s")]:
            ttk.Button(
                p_row,
                text=lbl,
                width=9,
                command=lambda v=val: (self.sl_en_var.set(True), self.sl_kbps_var.set(v), self._apply_speed()),
            ).pack(side="left", padx=2)

        # Tab 3: Options on completion
        comp_tab = ttk.Frame(nb, padding=14)
        nb.add(comp_tab, text="Options on completion")

        self.open_done_var = tk.BooleanVar(value=bool(item.open_on_complete))
        ttk.Checkbutton(comp_tab, text="Open file when download completes", variable=self.open_done_var, command=self._apply_completion_opts).pack(anchor="w", pady=4)

        self.hangup_done_var = tk.BooleanVar(value=bool(item.hangup_on_complete))
        ttk.Checkbutton(comp_tab, text="Hang up modem / disconnect when done", variable=self.hangup_done_var, command=self._apply_completion_opts).pack(anchor="w", pady=4)

        self.shutdown_done_var = tk.BooleanVar(value=bool(item.shutdown_on_complete))
        ttk.Checkbutton(comp_tab, text="Turn off computer when download completes", variable=self.shutdown_done_var, command=self._apply_completion_opts).pack(anchor="w", pady=4)

        self.refresh(item)
        self._fit_height(expanded=False)
        if self._use_custom_caption:
            self._apply_win32_caption_style()
        if self.settings.get("minimize_progress_on_start"):
            self._minimize_win()
        elif from_browser or not (parent.winfo_ismapped() and parent.state() == "normal"):
            bring_to_front(self, center_on_screen=True)
            self._fit_height(expanded=False)
            if self._use_custom_caption:
                self._apply_win32_caption_style()
                self.after(250, lambda: self.winfo_exists() and self.attributes("-topmost", False))
        else:
            center_window(self, parent)
            self.deiconify()
            self._fit_height(expanded=False)
            if self._use_custom_caption:
                self._apply_win32_caption_style()
                center_window(self, parent)
            self.lift()
        if self._use_custom_caption:
            self.bind("<Map>", self._on_pw_map)
            self._schedule_arrow_anim()

    def title(self, string: str | None = None):  # type: ignore[override]
        if string is None:
            return super().title()
        res = super().title(string)
        lbl = getattr(self, "_title_lbl", None)
        if lbl is not None and lbl.winfo_exists():
            disp = string if len(string) <= 58 else string[:55] + "..."
            lbl.config(text=disp)
        return res

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_offset = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _on_drag_motion(self, event: tk.Event) -> None:
        nx = event.x_root - self._drag_offset[0]
        ny = event.y_root - self._drag_offset[1]
        self.geometry(f"+{nx}+{ny}")

    def _apply_win32_caption_style(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.winfo_id()) or self.winfo_id()
            GWL_STYLE = -16
            GWL_EXSTYLE = -20
            WS_MINIMIZEBOX = 0x00020000
            WS_SYSMENU = 0x00080000
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020

            st = user32.GetWindowLongW(hwnd, GWL_STYLE)
            user32.SetWindowLongW(hwnd, GWL_STYLE, st | WS_MINIMIZEBOX | WS_SYSMENU)
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)

            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    def _minimize_win(self) -> None:
        """Minimize ProgressWindow cleanly to the Windows Taskbar (with native click-to-restore)."""
        self._hidden_to_tray = False
        if not self._use_custom_caption:
            self.iconify()
            return
        try:
            self._pre_min_pos = (self.winfo_x(), self.winfo_y())
            self._iconified_mode = True
            self.overrideredirect(False)
            self.update_idletasks()
            self.iconify()
        except Exception:
            self._iconified_mode = False
            try:
                self.withdraw()
                self._hidden_to_tray = True
            except Exception:
                pass

    def _minimize_to_tray(self) -> None:
        """Minimize/hide ProgressWindow cleanly to System Tray (restored via Tray or main window)."""
        self._pre_min_pos = (self.winfo_x(), self.winfo_y())
        self._hidden_to_tray = True
        self._iconified_mode = False
        self.withdraw()

    def _on_pw_map(self, _event=None) -> None:
        if not self._use_custom_caption or not self._iconified_mode:
            return
        try:
            if self.state() == "normal":
                self._iconified_mode = False
                self.overrideredirect(True)
                self.update_idletasks()
                if self._pre_min_pos:
                    w = self.winfo_width() or 610
                    h = max(self.winfo_height(), self.winfo_reqheight() + 14, 360)
                    px, py = self._pre_min_pos
                    self.geometry(f"{w}x{h}+{px}+{py}")
                self._apply_win32_caption_style()
                self.lift()
        except Exception:
            pass

    def _restore_win(self) -> None:
        self._hidden_to_tray = False
        if not self._use_custom_caption:
            self.deiconify()
            self.lift()
            return
        try:
            self._iconified_mode = False
            self.deiconify()
            if not self.overrideredirect():
                self.overrideredirect(True)
            if self.state() == "iconic":
                self.state("normal")
            self.update_idletasks()
            if self._pre_min_pos:
                w = self.winfo_width() or 610
                h = self.winfo_height() or 325
                px, py = self._pre_min_pos
                self.geometry(f"{w}x{h}+{px}+{py}")
            self._apply_win32_caption_style()
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _draw_idm_arrow(self, offset: int = 0) -> None:
        cv = getattr(self, "arrow_btn", None)
        if cv is None or not cv.winfo_exists():
            return
        cv.delete("all")
        sx = 6 + offset
        # Black shaft + crisp bright green (#16A34A) IDM arrow head
        cv.create_line(sx, 15, sx + 12, 15, fill="#0F172A", width=2.4)
        cv.create_polygon(sx + 10, 9, sx + 20, 15, sx + 10, 21, fill="#16A34A", outline="#15803D")

    def _schedule_arrow_anim(self) -> None:
        if not self.winfo_exists():
            return
        if self.item.status == "Downloading":
            self._arrow_phase = (self._arrow_phase + 1) % 6
            offsets = (0, 2, 4, 2, 0, 0)
            self._draw_idm_arrow(offset=offsets[self._arrow_phase])
        else:
            self._draw_idm_arrow(offset=0)
        self._arrow_anim_after = self.after(180, self._schedule_arrow_anim)

    def _fit_height(self, expanded: bool = False) -> None:
        self.update_idletasks()
        min_h = (520 if self._use_custom_caption else 488) if expanded else (360 if self._use_custom_caption else 326)
        req_h = max(min_h, self.winfo_reqheight() + 14)
        self.geometry(f"610x{req_h}")

    def _toggle_details(self) -> None:
        if self._details_visible:
            self.details_frame.pack_forget()
            self._details_visible = False
            self.details_btn.config(text="Show details >>")
            self._fit_height(expanded=False)
        else:
            self.details_frame.pack(fill="both", expand=True)
            self._details_visible = True
            self.details_btn.config(text="<< Hide details")
            self._fit_height(expanded=True)
            self._draw_segments(self.item)

    def _on_cancel_click(self) -> None:
        if self.item.status in ("Downloading", "Queued"):
            self.on_cancel(self.item)
        self.destroy()

    def _apply_speed(self) -> None:
        self.item.speed_limit_kbps = max(16, int(self.sl_kbps_var.get() or 512)) if self.sl_en_var.get() else 0
        if self.on_save_item:
            self.on_save_item(self.item)

    def _apply_completion_opts(self) -> None:
        self.item.open_on_complete = bool(self.open_done_var.get())
        self.item.hangup_on_complete = bool(self.hangup_done_var.get())
        self.item.shutdown_on_complete = bool(self.shutdown_done_var.get())

    def refresh(self, item: DownloadItem) -> None:
        if not self.winfo_exists():
            return
        self.item = item
        merge_pct = float(getattr(item, "merge_pct", -1.0))
        is_merging = item.status == "Downloading" and merge_pct >= 0.0
        pct = merge_pct if is_merging else item.progress_pct
        self.title(f"{'Merging ' if is_merging else ''}{int(pct)}% {item.filename}")

        is_error = item.status == "Error"
        if is_merging:
            st_txt = f"Rebuilding / Merging parts... ({merge_pct:.1f}%)"
            st_fg = "#0284C7"
        elif item.status == "Downloading":
            if not item.segments and item.downloaded_size == 0 and is_video_page_url(item.url):
                st_txt = "Connecting / Resolving stream..."
            else:
                st_txt = "Receiving data..."
            st_fg = "#1D4ED8"
        elif item.status == "Paused":
            st_txt = "Pause"
            st_fg = "#1D4ED8"
        elif item.status == "Complete":
            st_txt = "Complete"
            st_fg = "#15803D"
        elif is_error:
            st_txt = "Error"
            st_fg = "#B91C1C"
        else:
            st_txt = item.status
            st_fg = "#475569"

        self.val_labels["status"].config(text=st_txt, fg=st_fg)
        self.val_labels["size"].config(text=_format_size_3(item.total_size) if item.total_size > 0 else "Unknown")
        if is_merging and getattr(item, "merge_total_bytes", 0) > 0:
            dl_txt = f"{_format_size_3(item.merge_done_bytes)} / {_format_size_3(item.merge_total_bytes)} ( {merge_pct:.2f} % )"
        else:
            dl_txt = f"{_format_size_3(item.downloaded_size)} ( {item.progress_pct:.2f} % )"
        self.val_labels["downloaded"].config(text=dl_txt)
        self.val_labels["speed"].config(text=_format_rate_idm(item.speed) if item.status == "Downloading" else "0 B/sec")
        self.val_labels["eta"].config(text=_format_eta_idm(item.eta) if item.status == "Downloading" else "--")
        self.val_labels["resume"].config(text="Yes" if item.supports_range else "No")

        if is_merging:
            self.pause_btn.config(text="Merging...", state="disabled")
        else:
            self.pause_btn.config(
                text="Pause" if item.status == "Downloading" else "Start",
                state="disabled" if item.status == "Complete" else "normal",
            )

        self._draw_main_bar()

        err_msg = (item.error_message or "").strip()
        if is_error and err_msg:
            if len(err_msg) > 220:
                err_msg = err_msg[:217] + "..."
            self.error_lbl.config(text=err_msg)
            if not self.error_lbl.winfo_manager():
                self.error_lbl.pack(fill="x", pady=(0, 4), before=self.main_bar)
        elif self.error_lbl.winfo_manager():
            self.error_lbl.pack_forget()
            self.error_lbl.config(text="")

        self._draw_segments(item)

    def _draw_main_bar(self) -> None:
        if not self.winfo_exists():
            return
        self.main_bar.delete("all")
        mw = self.main_bar.winfo_width()
        if mw <= 10:
            mw = 570
        merge_pct = float(getattr(self.item, "merge_pct", -1.0))
        if self.item.status == "Downloading" and merge_pct >= 0.0:
            fill_mw = int((max(0.0, min(100.0, merge_pct)) / 100.0) * mw)
            if fill_mw > 0:
                self.main_bar.create_rectangle(0, 0, fill_mw, 18, fill="#0284C7", outline="")
                self.main_bar.create_rectangle(0, 1, fill_mw, 6, fill="#38BDF8", outline="")
            txt_color = "#FFFFFF" if fill_mw > mw * 0.56 else "#0F172A"
            self.main_bar.create_text(
                mw // 2, 9,
                text=f"Merging parts... {merge_pct:.1f}%",
                fill=txt_color,
                font=("Segoe UI", 8, "bold"),
            )
            return
        fill_mw = int((self.item.progress_pct / 100.0) * mw)
        if fill_mw > 0:
            self.main_bar.create_rectangle(0, 0, fill_mw, 18, fill="#15803D", outline="")

    def _draw_segments(self, item: DownloadItem) -> None:
        if not self.winfo_exists():
            return
        self.seg_canvas.delete("all")
        w = self.seg_canvas.winfo_width()
        if w <= 10:
            w = 570
        h = 16
        segs = item.segments
        if not segs or item.total_size <= 0:
            fill_w = int((item.progress_pct / 100.0) * w)
            if fill_w > 0:
                self.seg_canvas.create_rectangle(0, 0, fill_w, h, fill="#1D4ED8", outline="")
                self.seg_canvas.create_rectangle(0, 1, fill_w, 5, fill="#60A5FA", outline="")
            self.seg_tree.delete(*self.seg_tree.get_children())
            info_txt = "Receiving data..." if item.status == "Downloading" else ("Disconnect." if item.status == "Paused" else item.status)
            self.seg_tree.insert("", "end", values=(1, _format_size_3(item.downloaded_size), info_txt))
            return

        n = len(segs)
        slot_w = w / n
        self.seg_tree.delete(*self.seg_tree.get_children())
        for i, seg in enumerate(segs):
            seg_total = max(1, seg["end"] - seg["start"] + 1)
            dl = seg.get("downloaded", 0)
            seg_pct = min(1.0, dl / seg_total)
            x0 = i * slot_w
            x1 = x0 + slot_w * seg_pct
            if x1 > x0:
                self.seg_canvas.create_rectangle(x0, 0, x1, h, fill="#1D4ED8", outline="")
                self.seg_canvas.create_rectangle(x0, 1, x1, 5, fill="#60A5FA", outline="")
                self.seg_canvas.create_rectangle(x0, 5, x1, 10, fill="#2563EB", outline="")
            if i > 0:
                self.seg_canvas.create_line(x0, 0, x0, h, fill="#64748B")

            if dl >= seg_total:
                info = "Complete"
            elif item.status == "Downloading":
                info = f"Receiving data... ({seg_pct * 100:.0f}%)"
            elif item.status == "Paused":
                info = "Disconnect."
            else:
                info = item.status
            self.seg_tree.insert("", "end", values=(i + 1, _format_size_3(dl), info))


class DownloadCompleteDialog(tk.Toplevel):
    """IDM-style compact 'Download complete' popup with single-line Address/Path fields."""

    def __init__(
        self,
        parent: tk.Misc,
        item: DownloadItem,
        on_dont_show_again: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.on_dont_show_again = on_dont_show_again
        self.title(f"Download complete - {item.filename}")
        self.resizable(False, False)
        parent_visible = bool(parent.winfo_ismapped() and parent.state() == "normal")

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 10))
        self._icon_photo = _build_file_properties_icon(item.filename)
        if self._icon_photo is not None:
            ttk.Label(header, image=self._icon_photo).pack(side="left", padx=(0, 12))
        hdr_text = ttk.Frame(header)
        hdr_text.pack(side="left", fill="x", expand=True)
        ttk.Label(hdr_text, text="Download complete", font=("Segoe UI", 10, "bold"), foreground="#15803D").pack(
            anchor="w"
        )
        size_bytes = int(item.downloaded_size or item.total_size or 0)
        if size_bytes <= 0 and item.full_path and os.path.exists(item.full_path):
            try:
                size_bytes = int(os.path.getsize(item.full_path))
            except OSError:
                size_bytes = 0
        size_line = (
            f"Downloaded {format_size(size_bytes)} ({size_bytes:,} Bytes)"
            if size_bytes > 0
            else "Downloaded Unknown size"
        )
        ttk.Label(hdr_text, text=size_line, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        ttk.Label(frame, text="Address", font=("Segoe UI", 9)).pack(anchor="w")
        addr_var = tk.StringVar(value=item.url or "")
        addr_entry = ttk.Entry(frame, textvariable=addr_var, width=64, state="readonly")
        addr_entry.pack(fill="x", pady=(2, 8))

        ttk.Label(frame, text="The file saved as", font=("Segoe UI", 9)).pack(anchor="w")
        saved_var = tk.StringVar(value=os.path.normpath(item.full_path or ""))
        saved_entry = ttk.Entry(frame, textvariable=saved_var, width=64, state="readonly")
        saved_entry.pack(fill="x", pady=(2, 12))

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(0, 8))
        ttk.Button(btns, text="Open", width=11, command=self._open_file).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Open with...", width=12, command=self._open_with).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Open folder", width=12, command=self._open_folder).pack(side="left", padx=(0, 14))
        ttk.Button(btns, text="Close", width=11, command=self._close).pack(side="right")

        self.dont_show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="Don't show this dialog again", variable=self.dont_show_var).pack(anchor="w")
        self._closing = False
        self.protocol("WM_DELETE_WINDOW", self._close)
        if parent_visible:
            center_window(self, parent)
        bring_to_front(self, center_on_screen=(not parent_visible), keep_topmost=True)
        # Re-assert top position slightly after ProgressWindow auto-close (700ms)
        self._reassert_id = self.after(850, self._reassert_topmost)

    def _reassert_topmost(self) -> None:
        self._reassert_id = None
        if self._closing:
            return
        try:
            if self.winfo_exists():
                bring_to_front(self, center_on_screen=False, keep_topmost=True)
        except Exception:
            pass

    def _open_file(self) -> None:
        if os.path.exists(self.item.full_path):
            if sys.platform == "win32":
                os.startfile(self.item.full_path)
            else:
                subprocess.Popen(["xdg-open", self.item.full_path])
        self._close()

    def _open_with(self) -> None:
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass
        if sys.platform == "win32" and os.path.exists(self.item.full_path):
            subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", os.path.normpath(self.item.full_path)])
        self._close()

    def _open_folder(self) -> None:
        if sys.platform == "win32" and os.path.exists(self.item.full_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.item.full_path)])
        elif os.path.isdir(self.item.save_dir):
            os.startfile(self.item.save_dir) if sys.platform == "win32" else subprocess.Popen(["xdg-open", self.item.save_dir])
        self._close()

    def _close(self) -> None:
        if self._closing:
            return
        self._closing = True
        if getattr(self, "_reassert_id", None) is not None:
            try:
                self.after_cancel(self._reassert_id)
            except Exception:
                pass
            self._reassert_id = None
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass
        if self.dont_show_var.get() and self.on_dont_show_again:
            self.on_dont_show_again()
        try:
            self.destroy()
        except Exception:
            pass


def _get_file_type_description(filename: str) -> str:
    """Return a human-readable file type description (using Windows shell type name when available)."""
    ext = Path(filename or "").suffix.strip()
    if sys.platform == "win32" and ext:
        try:
            from ctypes import wintypes

            class _SHFILEINFOW(ctypes.Structure):
                _fields_ = [
                    ("hIcon", ctypes.c_void_p),
                    ("iIcon", ctypes.c_int),
                    ("dwAttributes", wintypes.DWORD),
                    ("szDisplayName", wintypes.WCHAR * 260),
                    ("szTypeName", wintypes.WCHAR * 80),
                ]

            shfi = _SHFILEINFOW()
            shell32 = ctypes.windll.shell32
            shell32.SHGetFileInfoW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.POINTER(_SHFILEINFOW),
                ctypes.c_uint,
                ctypes.c_uint,
            ]
            shell32.SHGetFileInfoW.restype = ctypes.c_void_p
            # SHGFI_TYPENAME (0x0400) | SHGFI_USEFILEATTRIBUTES (0x0010), FILE_ATTRIBUTE_NORMAL (0x80)
            res = shell32.SHGetFileInfoW(
                os.path.basename(filename),
                0x80,
                ctypes.byref(shfi),
                ctypes.sizeof(shfi),
                0x0400 | 0x0010,
            )
            if res and shfi.szTypeName.strip():
                return shfi.szTypeName.strip()
        except Exception:
            pass
    ext_upper = ext.lstrip(".").upper()
    return f"{ext_upper} File" if ext_upper else "File"


def _build_file_properties_icon(filename: str):
    """Render a crisp 32x32 document/media badge icon for the File Properties header."""
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageTk
    except Exception:
        return None

    ext = Path(filename or "").suffix.lower().lstrip(".")
    badge_text = (ext[:4] or "FILE").upper()
    color_map = {
        "pdf": ("#DC2626", "#991B1B"),
        "zip": ("#D97706", "#92400E"),
        "rar": ("#D97706", "#92400E"),
        "7z": ("#D97706", "#92400E"),
        "mp4": ("#7C3AED", "#5B21B6"),
        "mkv": ("#7C3AED", "#5B21B6"),
        "webm": ("#7C3AED", "#5B21B6"),
        "avi": ("#7C3AED", "#5B21B6"),
        "mov": ("#7C3AED", "#5B21B6"),
        "mp3": ("#0891B2", "#155E75"),
        "m4a": ("#0891B2", "#155E75"),
        "wav": ("#0891B2", "#155E75"),
        "flac": ("#0891B2", "#155E75"),
        "exe": ("#059669", "#065F46"),
        "msi": ("#059669", "#065F46"),
        "doc": ("#2563EB", "#1E40AF"),
        "docx": ("#2563EB", "#1E40AF"),
        "xls": ("#16A34A", "#166534"),
        "xlsx": ("#16A34A", "#166534"),
    }
    banner_fill, banner_edge = color_map.get(ext, ("#475569", "#334155"))

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([10, 4, 54, 60], radius=5, fill="#FFFFFF", outline="#94A3B8", width=2)
    d.rectangle([10, 4, 54, 24], fill=banner_fill, outline=banner_edge, width=1)
    d.line([(16, 34), (48, 34)], fill="#CBD5E1", width=3)
    d.line([(16, 44), (46, 44)], fill="#CBD5E1", width=3)
    d.line([(16, 52), (38, 52)], fill="#CBD5E1", width=3)
    try:
        font = ImageFont.truetype("segoeui.ttf", 13)
    except Exception:
        font = ImageFont.load_default()
    bbox = d.textbbox((0, 0), badge_text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    d.text(((64 - tw) // 2, 13 - th // 2), badge_text, fill="#FFFFFF", font=font)

    return ImageTk.PhotoImage(img.resize((32, 32), Image.Resampling.LANCZOS))


class PropertiesDialog(tk.Toplevel):
    """IDM-style File Properties dialog with file metadata, Move, Open, and editable fields."""

    def __init__(
        self,
        parent: tk.Misc,
        item: DownloadItem,
        settings: dict | None = None,
        on_save: Callable[[DownloadItem], None] | None = None,
        on_move: Callable[[DownloadItem, str, str], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.settings = settings or {}
        self.on_save = on_save
        self.on_move = on_move
        self._header_icon_img = None

        self.title("File Properties")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        outer = ttk.Frame(self, padding=(14, 12, 14, 12))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)

        # Header row: large file icon + filename
        hdr = ttk.Frame(outer)
        hdr.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self._header_icon_img = _build_file_properties_icon(item.filename)
        if self._header_icon_img is not None:
            ttk.Label(hdr, image=self._header_icon_img).pack(side="left", padx=(2, 12))
        self.header_name_lbl = ttk.Label(
            hdr,
            text=item.filename,
            font=("Segoe UI", 10),
            wraplength=390,
            justify="left",
        )
        self.header_name_lbl.pack(side="left", fill="x", expand=True)

        ttk.Separator(outer, orient="horizontal").grid(
            row=1, column=0, columnspan=3, sticky="ew", pady=(0, 8)
        )

        # Type / Status / Size
        ttk.Label(outer, text="Type:").grid(row=2, column=0, sticky="w", pady=2)
        self.type_var = tk.StringVar(value=_get_file_type_description(item.filename))
        ttk.Label(outer, textvariable=self.type_var, wraplength=390).grid(
            row=2, column=1, columnspan=2, sticky="w", padx=(10, 0), pady=2
        )

        ttk.Label(outer, text="Status:").grid(row=3, column=0, sticky="w", pady=2)
        status_text = item.status
        if item.status != "Complete" and item.total_size > 0:
            status_text = f"{item.status} ({item.progress_pct:.1f}%)"
        if item.status == "Error" and item.error_message:
            status_text = f"Error - {item.error_message[:70]}"
        ttk.Label(outer, text=status_text, wraplength=390).grid(
            row=3, column=1, columnspan=2, sticky="w", padx=(10, 0), pady=2
        )

        ttk.Label(outer, text="Size:").grid(row=4, column=0, sticky="w", pady=2)
        size_bytes = item.total_size
        if size_bytes <= 0 and os.path.exists(item.full_path):
            try:
                size_bytes = os.path.getsize(item.full_path)
            except OSError:
                size_bytes = item.downloaded_size
        if size_bytes <= 0:
            size_bytes = item.downloaded_size
        size_text = (
            f"{format_size(size_bytes)} ({size_bytes} Bytes)" if size_bytes > 0 else "Unknown"
        )
        ttk.Label(outer, text=size_text).grid(
            row=4, column=1, columnspan=2, sticky="w", padx=(10, 0), pady=2
        )

        # Save To + Move button
        ttk.Label(outer, text="Save To:").grid(row=5, column=0, sticky="w", pady=(6, 4))
        self.save_to_var = tk.StringVar()
        self.save_entry = ttk.Entry(
            outer, textvariable=self.save_to_var, state="readonly", width=44
        )
        self.save_entry.grid(row=5, column=1, sticky="ew", padx=(10, 6), pady=(6, 4))
        self.move_btn = ttk.Button(outer, text="Move", width=9, command=self._move_file)
        self.move_btn.grid(row=5, column=2, pady=(6, 4))
        self._refresh_save_to()

        # Address
        ttk.Label(outer, text="Address:").grid(row=6, column=0, sticky="w", pady=4)
        self.url_var = tk.StringVar(value=item.url)
        addr_state = "readonly" if item.status == "Complete" else "normal"
        ttk.Entry(outer, textvariable=self.url_var, state=addr_state, width=54).grid(
            row=6, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4
        )

        # Description
        ttk.Label(outer, text="Description:").grid(row=7, column=0, sticky="w", pady=4)
        self.desc_var = tk.StringVar(value=item.description)
        ttk.Entry(outer, textvariable=self.desc_var, width=54).grid(
            row=7, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4
        )

        ttk.Separator(outer, orient="horizontal").grid(
            row=8, column=0, columnspan=3, sticky="ew", pady=(8, 6)
        )

        # Web page link section
        ttk.Label(
            outer,
            text="The web page from which this file was obtained:",
        ).grid(row=9, column=0, columnspan=3, sticky="w", pady=(0, 2))

        self.page_link_lbl = tk.Label(
            outer,
            text="",
            justify="left",
            wraplength=460,
            anchor="w",
        )
        self.page_link_lbl.grid(row=10, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self._update_source_link(item.referer)

        # Referer
        ttk.Label(outer, text="Referer:").grid(row=11, column=0, sticky="w", pady=4)
        self.ref_var = tk.StringVar(value=item.referer)
        ttk.Entry(outer, textvariable=self.ref_var, width=54).grid(
            row=11, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4
        )

        # Login / Password
        ttk.Label(outer, text="Login").grid(row=12, column=0, sticky="e", padx=(0, 4), pady=3)
        self.user_var = tk.StringVar(value=item.auth_user)
        ttk.Entry(outer, textvariable=self.user_var, width=28).grid(
            row=12, column=1, sticky="w", padx=(10, 0), pady=3
        )

        ttk.Label(outer, text="Password").grid(row=13, column=0, sticky="e", padx=(0, 4), pady=3)
        self.pass_var = tk.StringVar(value=item.auth_pass)
        ttk.Entry(outer, textvariable=self.pass_var, show="*", width=28).grid(
            row=13, column=1, sticky="w", padx=(10, 0), pady=3
        )

        ttk.Separator(outer, orient="horizontal").grid(
            row=14, column=0, columnspan=3, sticky="ew", pady=(10, 8)
        )

        # Bottom Open / OK buttons
        btns = ttk.Frame(outer)
        btns.grid(row=15, column=0, columnspan=3, sticky="e")
        self.open_btn = ttk.Button(btns, text="Open", width=11, command=self._open_file)
        self.open_btn.pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="OK", width=11, command=self._save).pack(side="left")

        self.bind("<Return>", lambda _e: self._save())
        self.bind("<Escape>", lambda _e: self.destroy())
        center_window(self, parent)

    def _refresh_save_to(self) -> None:
        if self.item.status == "Complete" and not os.path.exists(self.item.full_path):
            self.save_to_var.set("The file has been moved.")
        else:
            self.save_to_var.set(self.item.full_path)

    def _update_source_link(self, url: str) -> None:
        clean = str(url or "").strip()
        if clean.startswith(("http://", "https://")):
            self.page_link_lbl.configure(
                text=clean,
                fg="#0066CC",
                cursor="hand2",
                font=("Segoe UI", 9, "underline"),
            )
            self.page_link_lbl.bind("<Button-1>", lambda _e, u=clean: webbrowser.open(u))
        else:
            self.page_link_lbl.configure(
                text="(Not available)",
                fg="#64748B",
                cursor="",
                font=("Segoe UI", 9),
            )
            self.page_link_lbl.unbind("<Button-1>")

    def _move_file(self) -> None:
        if self.item.status == "Downloading":
            messagebox.showinfo(
                "Active Download",
                "Pause the download before moving or renaming.",
                parent=self,
            )
            return

        def _apply_move(new_name: str, new_dir: str) -> None:
            if self.on_move:
                ok = self.on_move(self.item, new_name, new_dir)
                if ok is False:
                    return
            else:
                old_path = self.item.full_path
                os.makedirs(new_dir, exist_ok=True)
                new_path = os.path.join(new_dir, new_name)
                if (
                    self.item.status == "Complete"
                    and os.path.exists(old_path)
                    and os.path.normpath(old_path) != os.path.normpath(new_path)
                ):
                    try:
                        shutil.move(old_path, new_path)
                    except OSError as exc:
                        messagebox.showerror("Move Failed", str(exc), parent=self)
                        return
                self.item.filename = new_name
                self.item.save_dir = new_dir
                self.item.category = categorize_filename(new_name, self.settings)
                if self.on_save:
                    self.on_save(self.item)

            self.header_name_lbl.configure(text=self.item.filename)
            self.type_var.set(_get_file_type_description(self.item.filename))
            self._refresh_save_to()

        MoveRenameDialog(self, self.item, _apply_move)

    def _open_file(self) -> None:
        path = self.item.full_path
        if not os.path.exists(path):
            messagebox.showwarning(
                "File Not Found",
                f"The file has been moved or deleted:\n{path}",
                parent=self,
            )
            return
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])

    def _save(self) -> None:
        new_url = self.url_var.get().strip()
        if self.item.status != "Complete" and new_url.startswith(("http://", "https://")):
            self.item.url = new_url
        self.item.referer = self.ref_var.get().strip()
        self.item.description = self.desc_var.get().strip()
        self.item.auth_user = self.user_var.get().strip()
        self.item.auth_pass = self.pass_var.get()
        if self.on_save:
            self.on_save(self.item)
        self.destroy()


def show_about_dialog(parent: tk.Misc) -> None:
    from app_config import BASE_DIR, RESOURCE_DIR

    dlg = tk.Toplevel(parent)
    dlg.title(f"About {APP_NAME}")
    dlg.resizable(False, False)
    try:
        dlg.transient(parent)
        dlg.grab_set()
    except Exception:
        pass

    wrap = ttk.Frame(dlg, padding=(18, 14, 18, 14))
    wrap.pack(fill="both", expand=True)

    logo_img = None
    for base in (Path(RESOURCE_DIR), Path(BASE_DIR), Path(__file__).resolve().parent):
        cand = base / "pollyit_logo.png"
        if cand.is_file():
            try:
                from PIL import Image, ImageTk

                im = Image.open(cand).convert("RGBA")
                w = 290
                h = max(1, round(im.height * (w / im.width)))
                logo_img = ImageTk.PhotoImage(im.resize((w, h), Image.Resampling.LANCZOS))
                break
            except Exception:
                pass

    if logo_img is not None:
        dlg._logo_img = logo_img  # type: ignore[attr-defined]
        ttk.Label(wrap, image=logo_img).pack(pady=(0, 8))
        ttk.Separator(wrap, orient="horizontal").pack(fill="x", pady=(0, 10))

    ttk.Label(
        wrap,
        text=f"{APP_NAME} v{APP_VERSION}",
        font=("Segoe UI", 11, "bold"),
    ).pack(anchor="w")

    ttk.Label(
        wrap,
        text=(
            "A fast, multi-threaded IDM-style download manager built for Polly IT.\n"
            "Supports up to 32-thread segmented downloads, pause/resume, multi-queues,\n"
            "Scheduler, Site Grabber, Batch Download, Speed Limiter, System Tray,\n"
            "Browser Integration (Chrome/Edge/Brave/Firefox), and video quality grabbing.\n\n"
            "Build by Jaman\n"
            "Contact: jaman.online247@gmail.com"
        ),
        justify="left",
        padding=(0, 6, 0, 12),
    ).pack(anchor="w")

    ttk.Button(wrap, text="OK", width=11, command=dlg.destroy).pack(anchor="e")
    dlg.bind("<Return>", lambda _e: dlg.destroy())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    center_window(dlg, parent)
    bring_to_front(dlg)


class BatchDownloadDialog(tk.Toplevel):
    """IDM-style Batch Download dialog supporting wildcard ranges [01-10] / [a-z] and URL lists."""

    def __init__(
        self,
        parent: tk.Misc,
        default_dir: str,
        initial_urls: list[str] | None = None,
        settings: dict | None = None,
        from_browser: bool = False,
        on_submit: Callable[[list[str], str, bool, str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"Batch Download - {APP_NAME}")
        self.geometry("640x500")
        parent_visible = bool(parent.winfo_ismapped() and parent.state() == "normal")
        if not from_browser and parent_visible:
            self.transient(parent)
        self.grab_set()
        self.settings = settings or {}
        self.on_submit = on_submit

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="Enter URLs (one per line) or wildcard pattern like: https://example.com/file_[01-10].zip",
        ).pack(anchor="w")

        self.input_text = tk.Text(frame, height=6, font=("Consolas", 9))
        self.input_text.pack(fill="x", pady=(4, 6))
        if initial_urls:
            self.input_text.insert("1.0", "\n".join(initial_urls))

        mid_row = ttk.Frame(frame)
        mid_row.pack(fill="x", pady=(0, 6))
        ttk.Button(mid_row, text="Preview Generated URLs", command=self._preview).pack(side="left")
        self.count_lbl = ttk.Label(mid_row, text="0 URLs", foreground="#475569")
        self.count_lbl.pack(side="left", padx=10)
        ttk.Button(mid_row, text="Remove Selected", command=self._remove_sel).pack(side="right")

        ttk.Label(frame, text="Preview:").pack(anchor="w")
        self.preview_list = tk.Listbox(frame, height=9, selectmode="extended")
        self.preview_list.pack(fill="both", expand=True, pady=(2, 8))

        q_row = ttk.Frame(frame)
        q_row.pack(fill="x", pady=(0, 6))
        ttk.Label(q_row, text="Queue:").pack(side="left")
        q_names = [q["name"] for q in (self.settings.get("queues") or [])] or ["Main download queue"]
        self.q_var = tk.StringVar(value=q_names[0])
        ttk.Combobox(q_row, textvariable=self.q_var, values=q_names, state="readonly", width=26).pack(side="left", padx=6)

        dir_row = ttk.Frame(frame)
        dir_row.pack(fill="x", pady=(0, 10))
        ttk.Label(dir_row, text="Save To:").pack(side="left")
        self.dir_var = tk.StringVar(value=default_dir)
        ttk.Entry(dir_row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(dir_row, text="Browse...", command=self._browse).pack(side="left")

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Add to Queue", command=lambda: self._submit(False)).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Download All Now", command=lambda: self._submit(True)).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Cancel", command=self.destroy).pack(side="left")

        if initial_urls:
            self._preview()
        if from_browser or not (parent.winfo_ismapped() and parent.state() == "normal"):
            bring_to_front(self, center_on_screen=True)
        else:
            center_window(self, parent)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _remove_sel(self) -> None:
        for idx in reversed(self.preview_list.curselection()):
            self.preview_list.delete(idx)
        self.count_lbl.config(text=f"{self.preview_list.size()} URL(s) ready")

    def _preview(self) -> list[str]:
        raw = self.input_text.get("1.0", "end")
        urls = expand_batch_url(raw)
        self.preview_list.delete(0, "end")
        for u in urls:
            self.preview_list.insert("end", u)
        self.count_lbl.config(text=f"{len(urls)} URL(s) ready")
        return urls

    def _submit(self, start_now: bool) -> None:
        if self.preview_list.size() == 0:
            self._preview()
        urls = list(self.preview_list.get(0, "end"))
        if not urls:
            messagebox.showwarning("No URLs", "Please enter at least one valid http/https URL.", parent=self)
            return
        save_dir = self.dir_var.get().strip()
        if self.on_submit:
            self.on_submit(urls, save_dir, start_now, self.q_var.get() or "Main download queue")
        self.destroy()


class SiteGrabberDialog(tk.Toplevel):
    """IDM-style Site Grabber Wizard with Project Templates, Filters, Excludes, Auth, and Saved Projects."""

    TEMPLATES = [
        "All Downloadable Files",
        "All images from the page",
        "All videos & audio",
        "All documents / PDFs",
        "Compressed",
        "Programs",
        "Complete website",
        "Custom",
    ]

    def __init__(
        self,
        parent: tk.Misc,
        default_dir: str,
        project: GrabberProject | None = None,
        on_submit: Callable[[list[str], str, bool], None] | None = None,
        on_save_project: Callable[[GrabberProject], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"Site Grabber - {APP_NAME}")
        self.geometry("740x580")
        self.transient(parent)
        self.project = project
        self.on_submit = on_submit
        self.on_save_project = on_save_project
        self._stop_scan = False
        self._found_urls: list[str] = list(project.urls) if project else []

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        top = ttk.Frame(frame)
        top.pack(fill="x", pady=(0, 8))

        ttk.Label(top, text="Project Name:").grid(row=0, column=0, sticky="w", pady=3)
        self.proj_name_var = tk.StringVar(value=project.name if project else "New Grabber Project")
        ttk.Entry(top, textvariable=self.proj_name_var, width=26).grid(row=0, column=1, sticky="ew", padx=6, pady=3)

        ttk.Label(top, text="Template:").grid(row=0, column=2, sticky="e", pady=3)
        self.filter_var = tk.StringVar(value=project.filter_mode if project else "All Downloadable Files")
        ttk.Combobox(top, textvariable=self.filter_var, values=self.TEMPLATES, state="readonly", width=24).grid(
            row=0, column=3, sticky="w", padx=6, pady=3
        )

        ttk.Label(top, text="Start Page URL:").grid(row=1, column=0, sticky="w", pady=3)
        self.url_var = tk.StringVar(value=project.start_url if project else "")
        ttk.Entry(top, textvariable=self.url_var, width=54).grid(row=1, column=1, columnspan=3, sticky="ew", padx=6, pady=3)

        ttk.Label(top, text="Depth (0-5):").grid(row=2, column=0, sticky="w", pady=3)
        df = ttk.Frame(top)
        df.grid(row=2, column=1, sticky="w", padx=6, pady=3)
        self.depth_var = tk.IntVar(value=project.depth if project else 1)
        ttk.Spinbox(df, from_=0, to=5, textvariable=self.depth_var, width=5).pack(side="left")
        ttk.Label(df, text="Max pages:").pack(side="left", padx=(10, 4))
        self.max_pages_var = tk.IntVar(value=project.max_pages if project else 25)
        ttk.Spinbox(df, from_=1, to=500, textvariable=self.max_pages_var, width=6).pack(side="left")

        self.same_dom_var = tk.BooleanVar(value=project.same_domain if project else True)
        ttk.Checkbutton(top, text="Stay within same domain", variable=self.same_dom_var).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=6
        )

        ttk.Label(top, text="Custom Exts:").grid(row=3, column=0, sticky="w", pady=3)
        self.ext_var = tk.StringVar(value=project.custom_exts if project else ".pdf, .zip, .mp4")
        ttk.Entry(top, textvariable=self.ext_var, width=26).grid(row=3, column=1, sticky="ew", padx=6, pady=3)

        ttk.Label(top, text="Exclude patterns:").grid(row=3, column=2, sticky="e", pady=3)
        self.excl_var = tk.StringVar(value=project.exclude_patterns if project else "")
        ttk.Entry(top, textvariable=self.excl_var, width=26).grid(row=3, column=3, sticky="ew", padx=6, pady=3)

        ttk.Label(top, text="Auth (optional):").grid(row=4, column=0, sticky="w", pady=3)
        af = ttk.Frame(top)
        af.grid(row=4, column=1, sticky="w", padx=6, pady=3)
        ttk.Label(af, text="User:").pack(side="left")
        self.user_var = tk.StringVar(value=project.auth_user if project else "")
        ttk.Entry(af, textvariable=self.user_var, width=11).pack(side="left", padx=(2, 6))
        ttk.Label(af, text="Pass:").pack(side="left")
        self.pass_var = tk.StringVar(value=project.auth_pass if project else "")
        ttk.Entry(af, textvariable=self.pass_var, show="*", width=11).pack(side="left", padx=2)

        self.scan_btn = ttk.Button(top, text="Scan Site", command=self._start_scan)
        self.scan_btn.grid(row=4, column=2, padx=4, pady=3, sticky="e")
        self.stop_btn = ttk.Button(top, text="Stop Scan", command=self._cancel_scan, state="disabled")
        self.stop_btn.grid(row=4, column=3, padx=4, pady=3, sticky="w")
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)

        self.status_lbl = ttk.Label(frame, text="Enter a URL and click Scan Site.", foreground="#475569")
        self.status_lbl.pack(anchor="w", pady=(0, 4))

        list_frame = ttk.Frame(frame)
        list_frame.pack(fill="both", expand=True, pady=(0, 8))
        self.listbox = tk.Listbox(list_frame, selectmode="extended")
        ysb = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=ysb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")

        for u in self._found_urls:
            self.listbox.insert("end", u)
        if self._found_urls:
            self.listbox.select_set(0, "end")

        sel_row = ttk.Frame(frame)
        sel_row.pack(fill="x", pady=(0, 6))
        ttk.Button(sel_row, text="Select All", command=lambda: self.listbox.select_set(0, "end")).pack(side="left", padx=(0, 6))
        ttk.Button(sel_row, text="Clear Selection", command=lambda: self.listbox.select_clear(0, "end")).pack(side="left")
        if self.on_save_project:
            ttk.Button(sel_row, text="Save Project", command=self._save_proj).pack(side="right")

        dir_row = ttk.Frame(frame)
        dir_row.pack(fill="x", pady=(0, 8))
        ttk.Label(dir_row, text="Save To:").pack(side="left")
        self.dir_var = tk.StringVar(value=(project.save_dir if project and project.save_dir else default_dir))
        ttk.Entry(dir_row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(dir_row, text="Browse...", command=self._browse).pack(side="left")

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Add Selected to Queue", command=lambda: self._submit(False)).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Download Selected Now", command=lambda: self._submit(True)).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Close", command=self.destroy).pack(side="left")
        center_window(self, parent)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _cancel_scan(self) -> None:
        self._stop_scan = True

    def _build_project_obj(self) -> GrabberProject:
        return GrabberProject(
            id=self.project.id if self.project else None,
            name=self.proj_name_var.get().strip() or "Grabber Project",
            start_url=self.url_var.get().strip(),
            template=self.filter_var.get(),
            depth=int(self.depth_var.get() or 1),
            max_pages=int(self.max_pages_var.get() or 25),
            filter_mode=self.filter_var.get(),
            custom_exts=self.ext_var.get().strip(),
            exclude_patterns=self.excl_var.get().strip(),
            same_domain=bool(self.same_dom_var.get()),
            save_dir=self.dir_var.get().strip(),
            auth_user=self.user_var.get().strip(),
            auth_pass=self.pass_var.get(),
            urls=list(self._found_urls),
            last_run=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )

    def _save_proj(self) -> None:
        if not self.url_var.get().strip().startswith(("http://", "https://")):
            messagebox.showwarning("Invalid URL", "Please enter a valid start URL first.", parent=self)
            return
        proj = self._build_project_obj()
        if self.on_save_project:
            self.on_save_project(proj)
            self.project = proj
            self.status_lbl.config(text=f"Saved project '{proj.name}'.")

    def _start_scan(self) -> None:
        url = self.url_var.get().strip()
        if not url.startswith(("http://", "https://")):
            messagebox.showwarning("Invalid URL", "Please enter a valid http:// or https:// URL.", parent=self)
            return
        self._stop_scan = False
        self._found_urls = []
        self.listbox.delete(0, "end")
        self.scan_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        auth = (self.user_var.get().strip(), self.pass_var.get()) if self.user_var.get().strip() else None

        def worker() -> None:
            urls = crawl_site_links(
                start_url=url,
                max_depth=int(self.depth_var.get() or 1),
                filter_mode=self.filter_var.get(),
                custom_exts_str=self.ext_var.get(),
                max_pages=int(self.max_pages_var.get() or 25),
                exclude_patterns=self.excl_var.get(),
                same_domain=bool(self.same_dom_var.get()),
                auth=auth,
                stop_check=lambda: self._stop_scan,
                on_progress=lambda msg: self.winfo_exists() and self.after(0, lambda m=msg: self.status_lbl.config(text=m)),
            )
            if self.winfo_exists():
                self.after(0, lambda: self._finish_scan(urls))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan(self, urls: list[str]) -> None:
        self._found_urls = urls
        self.scan_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        for u in urls:
            self.listbox.insert("end", u)
        self.listbox.select_set(0, "end")
        self.status_lbl.config(text=f"Found {len(urls)} matching file(s).")

    def _submit(self, start_now: bool) -> None:
        idxs = self.listbox.curselection()
        if not idxs:
            messagebox.showwarning("No Selection", "Select at least one URL to download.", parent=self)
            return
        selected_urls = [self._found_urls[i] for i in idxs if i < len(self._found_urls)]
        if self.on_save_project and self.url_var.get().strip().startswith(("http://", "https://")):
            self.on_save_project(self._build_project_obj())
        if self.on_submit:
            self.on_submit(selected_urls, self.dir_var.get().strip(), start_now)
        self.destroy()


class BrowserIntegrationDialog(tk.Toplevel):
    """Shows Browser Extension setup instructions for Chrome/Edge/Brave/Opera & Mozilla Firefox."""

    def __init__(
        self,
        parent: tk.Misc,
        bridge_running: bool,
        on_open_guide: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_open_guide = on_open_guide
        self.title(f"Browser Integration - {APP_NAME}")
        self.resizable(False, False)
        self.transient(parent)

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)

        status_txt = f"Bridge Server: Running on http://{BRIDGE_HOST}:{BRIDGE_PORT}" if bridge_running else "Bridge Server: Stopped"
        status_fg = "#15803D" if bridge_running else "#B91C1C"
        ttk.Label(frame, text=status_txt, foreground=status_fg, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))

        nb = ttk.Notebook(frame)
        nb.pack(fill="both", expand=True, pady=(0, 10))

        cr_tab = ttk.Frame(nb, padding=10)
        nb.add(cr_tab, text="Chrome / Edge / Brave / Opera")
        cr_text = (
            "Recommended for Microsoft Edge (1-Click Store Install):\n"
            "   https://microsoftedge.microsoft.com/addons/detail/polly-it-download-manager/adhfnkeapaimlkfndoaeonkkbbhpdlob\n\n"
            "Chrome / Brave / Opera / Unpacked Local Folder:\n"
            "1. Open your browser's Extensions page:\n"
            "   • Google Chrome:  chrome://extensions\n"
            "   • Microsoft Edge: edge://extensions\n"
            "   • Brave:          brave://extensions\n"
            "   • Opera / Vivaldi: opera://extensions  |  vivaldi://extensions\n"
            "2. Turn ON 'Developer mode' (top-right toggle).\n"
            "3. Click 'Load unpacked' and select this folder:\n"
            f"   {EXTENSION_DIR}"
        )
        ttk.Label(cr_tab, text=cr_text, justify="left").pack(anchor="w")

        ff_tab = ttk.Frame(nb, padding=10)
        nb.add(ff_tab, text="Mozilla Firefox / Waterfox / LibreWolf")
        ff_text = (
            "Method A — Recommended (Official Mozilla Add-ons Store, Permanent):\n"
            "1. Open in Firefox (or click 'Firefox Add-on Store...' below):\n"
            "   https://addons.mozilla.org/en-US/firefox/addon/pidm-integration/\n"
            "2. Click 'Add to Firefox' to install permanently with automatic updates.\n\n"
            "Method B — Local Unpacked Test (Temporary Add-on):\n"
            "1. Open  about:debugging#/runtime/this-firefox  -> 'Load Temporary Add-on...'\n"
            "2. Select manifest.json inside:\n"
            f"   {FIREFOX_EXTENSION_DIR}"
        )
        ttk.Label(ff_tab, text=ff_text, justify="left").pack(anchor="w")

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Edge Add-on Store...", command=self._open_edge_store).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Chrome/Edge Folder", command=self._open_ext_dir).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Firefox Add-on Store...", command=self._open_ff_store).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Firefox Folder", command=self._open_ff_dir).pack(side="left", padx=(0, 6))
        if self.on_open_guide:
            ttk.Button(btn_row, text="User Guide (বাংলা)...", command=self.on_open_guide).pack(side="left")
        ttk.Button(btn_row, text="Close", command=self.destroy).pack(side="right")
        center_window(self, parent)

    def _open_edge_store(self) -> None:
        import webbrowser

        webbrowser.open("https://microsoftedge.microsoft.com/addons/detail/polly-it-download-manager/adhfnkeapaimlkfndoaeonkkbbhpdlob")

    def _open_ext_dir(self) -> None:
        if os.path.isdir(EXTENSION_DIR):
            os.startfile(str(EXTENSION_DIR))

    def _open_ff_store(self) -> None:
        import webbrowser

        webbrowser.open("https://addons.mozilla.org/en-US/firefox/addon/pidm-integration/")

    def _open_ff_dir(self) -> None:
        target = FIREFOX_EXTENSION_DIR if os.path.isdir(FIREFOX_EXTENSION_DIR) else EXTENSION_DIR
        if os.path.isdir(target):
            os.startfile(str(target))


class DropBasketWindow(tk.Toplevel):
    """Draggable floating always-on-top IDM Drop Basket with right-click menu."""

    def __init__(
        self,
        parent: tk.Misc,
        on_url_dropped: Callable[[str], None],
        on_batch_clipboard: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_url_dropped = on_url_dropped
        self.on_batch_clipboard = on_batch_clipboard
        self.title("Polly IT Drop")
        self.geometry("148x72+40+40")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self._drag_start = (0, 0)
        self._moved = False

        box = tk.Frame(self, bg="#159957", cursor="hand2")
        box.pack(fill="both", expand=True)
        lbl = tk.Label(
            box,
            text="⬇ Polly IT Drop\nClick to Paste URL",
            bg="#159957",
            fg="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            justify="center",
        )
        lbl.pack(expand=True)

        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Add New Download...", command=self._on_click)
        if on_batch_clipboard:
            menu.add_command(label="Batch Download from Clipboard", command=on_batch_clipboard)
        menu.add_separator()
        menu.add_command(label="Hide Drop Basket", command=self.destroy)
        self._menu = menu

        for w in (box, lbl):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._do_drag)
            w.bind("<ButtonRelease-1>", self._end_drag)
            w.bind("<Button-3>", lambda e: self._menu.tk_popup(e.x_root, e.y_root))

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_start = (event.x, event.y)
        self._moved = False

    def _do_drag(self, event: tk.Event) -> None:
        dx = event.x - self._drag_start[0]
        dy = event.y - self._drag_start[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
        x = self.winfo_x() + dx
        y = self.winfo_y() + dy
        self.geometry(f"+{x}+{y}")

    def _end_drag(self, _event: tk.Event) -> None:
        if not self._moved:
            self._on_click()

    def _on_click(self) -> None:
        url = ""
        try:
            clip = self.clipboard_get().strip()
            if clip.startswith(("http://", "https://")):
                url = clip
        except Exception:
            pass
        self.on_url_dropped(url)


class ShutdownCountdownDialog(tk.Toplevel):
    """15-second cancellable countdown before turning off computer when done."""

    def __init__(self, parent: tk.Misc, on_confirm_shutdown: Callable[[], None]) -> None:
        super().__init__(parent)
        self.title("Turn Off Computer")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.on_confirm = on_confirm_shutdown
        self._remaining = 15
        self._cancelled = False

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Downloads finished!", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 6))
        self.lbl = ttk.Label(frame, text=f"Computer will shut down in {self._remaining} seconds...")
        self.lbl.pack(anchor="w", pady=(0, 12))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel Shutdown", command=self._cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Shut Down Now", command=self._now).pack(side="right")
        center_window(self, parent)
        self.after(1000, self._tick)

    def _tick(self) -> None:
        if self._cancelled or not self.winfo_exists():
            return
        self._remaining -= 1
        if self._remaining <= 0:
            self._now()
            return
        self.lbl.config(text=f"Computer will shut down in {self._remaining} seconds...")
        self.after(1000, self._tick)

    def _cancel(self) -> None:
        self._cancelled = True
        self.destroy()

    def _now(self) -> None:
        self._cancelled = True
        self.destroy()
        self.on_confirm()


def _build_updater_command(installer_path: str) -> list[str]:
    """Build command arguments to run the downloaded setup in automatic upgrade mode."""
    cmd = [installer_path, "--auto-update", "--relaunch"]
    if getattr(sys, "frozen", False):
        app_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.isdir(os.path.join(app_dir, "_internal")):
            cmd.extend(["--install-dir", app_dir])
    return cmd


class CheckingUpdatesDialog(tk.Toplevel):
    """Compact progress dialog displayed while querying GitHub Releases."""

    def __init__(
        self,
        parent: tk.Misc,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_cancel = on_cancel
        self.title("Check for Updates")
        self.resizable(False, False)

        wrap = ttk.Frame(self, padding=16)
        wrap.pack(fill="both", expand=True)

        ttk.Label(
            wrap,
            text=f"Checking for {APP_NAME} updates...",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")

        self.status_var = tk.StringVar(
            value=f"Installed: v{APP_VERSION} — Querying GitHub Releases..."
        )
        ttk.Label(wrap, textvariable=self.status_var).pack(anchor="w", pady=(4, 10))

        self.progress = ttk.Progressbar(wrap, mode="indeterminate", length=360)
        self.progress.pack(fill="x", pady=(0, 12))
        self.progress.start(12)

        btns = ttk.Frame(wrap)
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=self._cancel).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        center_window(self, parent)
        bring_to_front(self, center_on_screen=True, keep_topmost=True)

    def _cancel(self) -> None:
        if self.on_cancel:
            self.on_cancel()
        try:
            self.progress.stop()
        except Exception:
            pass
        self.destroy()


class UpdateAvailableDialog(tk.Toplevel):
    """IDM-style automatic update notification and one-click updater dialog."""

    def __init__(
        self,
        parent: tk.Misc,
        update_info: dict,
        settings: dict | None = None,
        on_skip_version: Callable[[str], None] | None = None,
        on_install_started: Callable[[], None] | None = None,
        allow_skip: bool = True,
    ) -> None:
        super().__init__(parent)
        self.update_info = dict(update_info or {})
        self.settings = settings
        self.on_skip_version = on_skip_version
        self.on_install_started = on_install_started
        self.allow_skip = allow_skip
        self._downloading = False
        self._cancel_requested = False

        latest_ver = str(self.update_info.get("latest_version") or "").strip()
        current_ver = str(self.update_info.get("current_version") or APP_VERSION).strip()
        installer_size = int(self.update_info.get("installer_size") or 0)

        self.title(f"{APP_NAME} Update")
        self.resizable(False, False)

        wrap = ttk.Frame(self, padding=14)
        wrap.pack(fill="both", expand=True)

        ttk.Label(
            wrap,
            text=f"A new version of {APP_NAME} is available!",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w")

        size_note = f" ({format_size(installer_size)})" if installer_size > 0 else ""
        ver_line = f"Installed: v{current_ver}    |    Latest: v{latest_ver}{size_note}"
        ttk.Label(wrap, text=ver_line, foreground="#1e5a96").pack(anchor="w", pady=(4, 10))

        ttk.Label(wrap, text="What's new in this update:").pack(anchor="w")
        notes_frame = ttk.Frame(wrap)
        notes_frame.pack(fill="both", expand=True, pady=(3, 10))

        notes_text = tk.Text(
            notes_frame,
            width=60,
            height=9,
            wrap="word",
            font=("Segoe UI", 9),
            relief="solid",
            borderwidth=1,
            padx=6,
            pady=6,
        )
        notes_scroll = ttk.Scrollbar(notes_frame, orient="vertical", command=notes_text.yview)
        notes_text.configure(yscrollcommand=notes_scroll.set)
        notes_scroll.pack(side="right", fill="y")
        notes_text.pack(side="left", fill="both", expand=True)

        raw_notes = str(self.update_info.get("notes") or "").strip()
        if not raw_notes:
            raw_notes = "Performance improvements, browser integration enhancements, and bug fixes."
        notes_text.insert("1.0", raw_notes)
        notes_text.configure(state="disabled")

        self.status_var = tk.StringVar(
            value="Click 'Update Now' to download and install the update automatically."
        )
        ttk.Label(wrap, textvariable=self.status_var).pack(anchor="w", pady=(0, 4))

        self.progress = ttk.Progressbar(wrap, mode="determinate", maximum=100, length=460)
        self.progress.pack(fill="x", pady=(0, 12))

        btns = ttk.Frame(wrap)
        btns.pack(fill="x")

        self.update_btn = ttk.Button(
            btns, text="Update Now", command=self._start_update
        )
        self.update_btn.pack(side="left")

        self.github_btn = ttk.Button(
            btns, text="View on GitHub", command=self._open_github
        )
        self.github_btn.pack(side="left", padx=(6, 0))

        self.later_btn = ttk.Button(
            btns, text="Remind Me Later", command=self._on_later_or_cancel
        )
        self.later_btn.pack(side="right")

        if self.allow_skip and latest_ver:
            self.skip_btn = ttk.Button(
                btns, text="Skip This Version", command=self._skip_version
            )
            self.skip_btn.pack(side="right", padx=(0, 6))
        else:
            self.skip_btn = None

        self.protocol("WM_DELETE_WINDOW", self._on_later_or_cancel)
        self.update_idletasks()
        center_window(self, parent)
        bring_to_front(self, center_on_screen=True, keep_topmost=True)

    def _open_github(self) -> None:
        url = str(self.update_info.get("html_url") or GITHUB_RELEASES_WEB)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def _skip_version(self) -> None:
        latest_ver = str(self.update_info.get("latest_version") or "").strip()
        if self.on_skip_version and latest_ver:
            self.on_skip_version(latest_ver)
        self.destroy()

    def _on_later_or_cancel(self) -> None:
        if self._downloading:
            self._cancel_requested = True
            self.status_var.set("Cancelling update download...")
            if self.later_btn.winfo_exists():
                self.later_btn.configure(state="disabled")
            return
        self.destroy()

    def _start_update(self) -> None:
        if self._downloading:
            return
        installer_url = str(self.update_info.get("installer_url") or "").strip()
        if not installer_url:
            self._open_github()
            return

        self._downloading = True
        self._cancel_requested = False
        self.update_btn.configure(state="disabled")
        if self.skip_btn is not None:
            self.skip_btn.configure(state="disabled")
        self.later_btn.configure(text="Cancel")
        self.progress["value"] = 0
        self.status_var.set("Connecting to GitHub...")

        def _worker() -> None:
            try:
                def _on_prog(downloaded: int, total: int) -> None:
                    def _ui() -> None:
                        if not self.winfo_exists():
                            return
                        if total > 0:
                            pct = min(100.0, (downloaded / total) * 100.0)
                            self.progress["value"] = pct
                            self.status_var.set(
                                f"Downloading update... {format_size(downloaded)} / {format_size(total)} ({pct:.0f}%)"
                            )
                        else:
                            self.status_var.set(f"Downloading update... {format_size(downloaded)}")

                    try:
                        self.after(0, _ui)
                    except tk.TclError:
                        pass

                path = download_app_update_installer(
                    installer_url,
                    settings=self.settings,
                    progress_cb=_on_prog,
                    cancel_check=lambda: self._cancel_requested,
                )

                def _launch() -> None:
                    if not self.winfo_exists():
                        return
                    self._downloading = False
                    self.progress["value"] = 100
                    self.status_var.set("Installing update automatically...")
                    try:
                        subprocess.Popen(
                            _build_updater_command(path),
                            env=clean_subprocess_env(),
                        )
                    except Exception as exc:
                        messagebox.showerror(
                            "Update Error",
                            f"Could not start the installer:\n{exc}",
                            parent=self,
                        )
                        self.destroy()
                        return
                    self.destroy()
                    if self.on_install_started:
                        self.on_install_started()

                self.after(0, _launch)
            except InterruptedError:
                def _cancelled() -> None:
                    if not self.winfo_exists():
                        return
                    self._downloading = False
                    self.destroy()

                try:
                    self.after(0, _cancelled)
                except tk.TclError:
                    pass
            except Exception as exc:
                msg = str(exc)

                def _err() -> None:
                    if not self.winfo_exists():
                        return
                    self._downloading = False
                    self.progress["value"] = 0
                    self.status_var.set("Update download failed.")
                    self.update_btn.configure(state="normal")
                    if self.skip_btn is not None:
                        self.skip_btn.configure(state="normal")
                    self.later_btn.configure(text="Remind Me Later", state="normal")
                    messagebox.showerror(
                        "Update Failed",
                        f"Failed to download update:\n{msg}\n\nYou can also download it manually via 'View on GitHub'.",
                        parent=self,
                    )

                try:
                    self.after(0, _err)
                except tk.TclError:
                    pass

        threading.Thread(target=_worker, daemon=True, name="app-update-dl").start()

