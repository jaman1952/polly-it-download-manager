"""Main GUI entry point for Polly IT Download Manager."""

from __future__ import annotations

import html
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from app_config import (
    ALL_COLUMNS,
    APP_NAME,
    APP_VERSION,
    BRIDGE_HOST,
    BRIDGE_PORT,
    DATA_DIR,
    DEFAULT_VISIBLE_COLUMNS,
    EXTENSION_DIR,
    FIREFOX_EXTENSION_DIR,
    RESOURCE_DIR,
    categorize_filename,
    clean_subprocess_env,
    ensure_dirs,
    format_eta,
    format_size,
    format_speed,
    get_all_categories,
    get_category_save_dir,
)
from browser_bridge import BrowserBridgeServer
from dialogs import (
    AddUrlDialog,
    BatchDownloadDialog,
    BrowserIntegrationDialog,
    CategoryDialog,
    CheckingUpdatesDialog,
    ChecksumDialog,
    ColumnsDialog,
    DownloadCompleteDialog,
    DropBasketWindow,
    MoveRenameDialog,
    OptionsDialog,
    ProgressWindow,
    PropertiesDialog,
    RefreshUrlDialog,
    SchedulerDialog,
    ShutdownCountdownDialog,
    SiteGrabberDialog,
    SpeedLimiterDialog,
    UpdateAvailableDialog,
    center_window,
    show_about_dialog,
)
from downloader import (
    DownloadManagerEngine,
    _get_shared_ssl_context,
    check_for_app_update,
    extract_filename_from_headers_or_url,
)
from icons import IconStore
from storage import DownloadItem, GrabberProject, StorageManager
from tray import SystemTrayIcon


class _ToolTip:
    """Simple hover tooltip for toolbar buttons."""

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self.tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e=None) -> None:
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(
            self.tip,
            text=self.text,
            bg="#FEF9C3",
            fg="#1E293B",
            relief="solid",
            bd=1,
            padx=6,
            pady=2,
            font=("Segoe UI", 8),
        ).pack()

    def _hide(self, _e=None) -> None:
        if self.tip:
            self.tip.destroy()
            self.tip = None


class PollyITDownloadManager(tk.Tk):
    """Full IDM-inspired main application window."""

    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.storage = StorageManager()
        self.settings = self.storage.load_settings()
        ensure_dirs(self.settings)
        self._boot_minimized = bool(start_minimized or self.settings.get("start_minimized"))
        if self._boot_minimized:
            self.withdraw()

        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1160x660")
        self.minsize(880, 520)

        self.icons = IconStore()
        if self.icons.app_icon:
            self.iconphoto(True, self.icons.app_icon)

        self._ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.engine = DownloadManagerEngine(
            storage=self.storage,
            get_settings=lambda: self.settings,
            on_item_update=lambda item: self._ui_queue.put(("update", item)),
            on_item_complete=lambda item: self._ui_queue.put(("complete", item)),
            on_queue_complete=lambda qn, qc: self._ui_queue.put(("queue_complete", (qn, qc))),
        )

        self.downloads: dict[int, DownloadItem] = {}
        self.engine.set_items_provider(lambda: list(self.downloads.values()))
        self.progress_windows: dict[int, ProgressWindow] = {}
        self.complete_dialogs: dict[int, DownloadCompleteDialog] = {}
        self.drop_basket: DropBasketWindow | None = None
        self.current_filter = "All Downloads"
        self._last_clipboard = ""
        self._last_sched_minute = ""
        self._last_periodic_run: dict[str, float] = {}
        self._find_query = ""
        self._live_search = ""
        self._sort_key = "last_try"
        self._sort_reverse = True
        self._categories_visible = bool(self.settings.get("categories_visible", True))
        self._toolbar_visible = bool(self.settings.get("toolbar_visible", True))
        self._toolbar_compact = self.settings.get("toolbar_style", "Standard") == "Compact"
        self.dark_mode_var = tk.BooleanVar(value=bool(self.settings.get("dark_mode", False)))
        self._exiting = False

        self.bridge = BrowserBridgeServer(
            on_add_url=lambda payload: self._enqueue_ui_event("bridge_add", payload),
            on_add_batch=lambda urls: self._enqueue_ui_event("bridge_batch", urls),
            get_settings=lambda: self.settings,
            on_show_window=lambda: self._enqueue_ui_event("bridge_show", None),
            get_status=self._get_bridge_status,
        )
        if self.settings.get("bridge_enabled", True):
            self.bridge.start()
        threading.Thread(target=_get_shared_ssl_context, daemon=True).start()

        self._configure_style()
        self._build_menu()
        self._build_toolbar()
        self._build_main_panes()
        self._build_statusbar()
        self._build_context_menu()
        self._build_sidebar_menu()

        self._load_initial_downloads()
        self._rebuild_sidebar()
        self._apply_visible_columns()
        self._apply_theme()
        self._update_toolbar_states()

        if not self._toolbar_visible:
            self.toolbar_frame.pack_forget()
        if not self._categories_visible:
            self.paned.forget(self.sidebar_frame)

        if not self._boot_minimized:
            center_window(self)
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self._tray_suppress_unmap = False
        self.bind("<Unmap>", self._on_main_unmap)

        self._update_check_inflight = False
        self._update_dialog: UpdateAvailableDialog | None = None
        self._checking_dialog: CheckingUpdatesDialog | None = None
        self._checking_cancelled = False
        self._active_add_dialogs: dict[tuple[str, str], AddUrlDialog] = {}
        self._recent_bridge_adds: dict[tuple[str, str], float] = {}

        self.tray = SystemTrayIcon(
            tooltip=f"{APP_NAME} {APP_VERSION}",
            on_show=lambda: self.after(0, self._restore_from_tray),
            on_add_url=lambda: self.after(0, self._tray_add_url),
            on_pause_all=lambda: self.after(0, self.action_stop_all),
            on_start_queue=lambda: self.after(0, self.action_start_queue),
            on_stop_queue=lambda: self.after(0, self.action_stop_queue),
            on_drop_basket=lambda: self.after(0, self.action_toggle_drop_basket),
            on_speed_limiter=lambda: self.after(0, self.action_speed_limiter_dialog),
            on_options=lambda: self.after(0, self.action_options),
            on_check_updates=lambda: self.after(0, self.action_check_updates),
            on_exit=lambda: self.after(0, self._force_exit),
        )
        self.tray.start()

        if self._boot_minimized:
            self.withdraw()

        self.after(20, self._poll_ui_queue)
        self.after(1500, self._periodic_checks)
        self.after(3000, self._cleanup_temp_updater)
        self.after(5000, lambda: self._check_updates_async(manual=False))
        self.after(1200, self._run_startup_queues)

    def _enqueue_ui_event(self, kind: str, payload: object) -> None:
        self._ui_queue.put((kind, payload))
        if sys.platform == "win32":
            try:
                import ctypes
                hwnd = self.winfo_id()
                if hwnd:
                    ctypes.windll.user32.PostMessageW(hwnd, 0, 0, 0)
            except Exception:
                pass

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        for theme in ("vista", "xpnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Treeview", rowheight=26, font=("Segoe UI", 9), borderwidth=0)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), padding=(6, 4))
        style.configure("Toolbar.TButton", font=("Segoe UI", 8), padding=(6, 4))
        style.map(
            "Treeview",
            background=[("selected", "#DCFCE7")],
            foreground=[("selected", "#14532D")],
        )

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------
    def _build_menu(self) -> None:
        menubar = tk.Menu(self)

        # 1. Tasks
        tasks_menu = tk.Menu(menubar, tearoff=0)
        tasks_menu.add_command(label="Add new download", accelerator="Ctrl+N", command=self.action_add_url)
        tasks_menu.add_command(label="Add batch download", accelerator="Ctrl+B", command=self.action_batch_download)
        tasks_menu.add_command(label="Add batch download from clipboard", command=self.action_batch_from_clipboard)
        tasks_menu.add_command(label="Run site grabber", command=self.action_site_grabber)
        tasks_menu.add_separator()
        tasks_menu.add_command(label="Show drop target", command=self.action_toggle_drop_basket)
        tasks_menu.add_separator()

        export_menu = tk.Menu(tasks_menu, tearoff=0)
        export_menu.add_command(label="To text file (.txt)...", command=lambda: self.action_export_list("txt"))
        export_menu.add_command(label="To IDM export file (.ef2)...", command=lambda: self.action_export_list("ef2"))
        tasks_menu.add_cascade(label="Export", menu=export_menu)

        import_menu = tk.Menu(tasks_menu, tearoff=0)
        import_menu.add_command(label="From text file (.txt)...", command=self.action_import_list)
        import_menu.add_command(label="From IDM export file (.ef2)...", command=self.action_import_list)
        tasks_menu.add_cascade(label="Import", menu=import_menu)

        tasks_menu.add_separator()
        tasks_menu.add_command(label="Browser integration...", command=self.action_browser_integration)
        tasks_menu.add_separator()
        tasks_menu.add_command(label="Exit", command=self._force_exit)
        menubar.add_cascade(label="Tasks", menu=tasks_menu)

        # 2. File
        file_menu = tk.Menu(menubar, tearoff=0, postcommand=self._refresh_file_move_queue_menu)
        file_menu.add_command(label="Download Now / Resume", command=self.action_resume)
        file_menu.add_command(label="Stop Download", command=self.action_stop)
        file_menu.add_command(label="Redownload", command=self.action_redownload)
        file_menu.add_command(label="Refresh Download Address...", command=self.action_refresh_address)
        file_menu.add_command(label="Move / Rename...", command=self.action_move_rename)
        self.file_move_q_menu = tk.Menu(file_menu, tearoff=0)
        file_menu.add_cascade(label="Move to Queue", menu=self.file_move_q_menu)
        file_menu.add_separator()
        file_menu.add_command(label="Remove", accelerator="Del", command=self.action_delete)
        file_menu.add_command(label="Delete with File from Disk", command=self.action_delete_with_file)
        file_menu.add_separator()
        file_menu.add_command(label="Open File", command=self.action_open_file)
        file_menu.add_command(label="Open With...", command=self.action_open_with)
        file_menu.add_command(label="Open Containing Folder", command=self.action_open_folder)
        file_menu.add_command(label="Verify Checksum (MD5 / SHA-256)...", command=self.action_verify_checksum)
        file_menu.add_separator()
        file_menu.add_command(label="Properties...", command=self.action_properties)
        menubar.add_cascade(label="File", menu=file_menu)

        # 3. Downloads
        dl_menu = tk.Menu(menubar, tearoff=0, postcommand=self._refresh_queue_submenus)
        dl_menu.add_command(label="Resume All", command=self.action_resume_all)
        dl_menu.add_command(label="Pause All / Stop All", command=self.action_stop_all)
        dl_menu.add_separator()
        dl_menu.add_command(label="Delete All Completed", command=self.action_delete_completed)
        dl_menu.add_separator()
        dl_menu.add_command(label="Find (Ctrl-F)", command=self.action_find)
        dl_menu.add_command(label="Find Next (F3)", command=self.action_find_next)
        dl_menu.add_separator()
        dl_menu.add_command(label="Scheduler...", command=self.action_scheduler)
        self.start_q_menu = tk.Menu(dl_menu, tearoff=0)
        dl_menu.add_cascade(label="Start queue", menu=self.start_q_menu)
        self.stop_q_menu = tk.Menu(dl_menu, tearoff=0)
        dl_menu.add_cascade(label="Stop queue", menu=self.stop_q_menu)
        dl_menu.add_separator()

        speed_menu = tk.Menu(dl_menu, tearoff=0)
        speed_menu.add_command(label="Turn off (Unlimited)", command=lambda: self.action_set_speed_limit(0, False))
        speed_menu.add_command(label="Turn on (Use saved limit)", command=self.action_turn_on_saved_speed_limit)
        speed_menu.add_separator()
        speed_menu.add_command(label="Limit to 128 KB/s", command=lambda: self.action_set_speed_limit(128, True))
        speed_menu.add_command(label="Limit to 512 KB/s", command=lambda: self.action_set_speed_limit(512, True))
        speed_menu.add_command(label="Limit to 1 MB/s", command=lambda: self.action_set_speed_limit(1024, True))
        speed_menu.add_command(label="Limit to 2 MB/s", command=lambda: self.action_set_speed_limit(2048, True))
        speed_menu.add_separator()
        speed_menu.add_command(label="Settings...", command=self.action_speed_limiter_dialog)
        dl_menu.add_cascade(label="Speed Limiter", menu=speed_menu)

        dl_menu.add_command(label="Options...", command=self.action_options)
        menubar.add_cascade(label="Downloads", menu=dl_menu)

        # 4. View
        self.view_menu = tk.Menu(menubar, tearoff=0)
        self.view_menu.add_command(
            label="Hide categories" if self._categories_visible else "Show categories",
            command=self.action_toggle_categories,
        )

        arrange_menu = tk.Menu(self.view_menu, tearoff=0)
        for key, lbl in [
            ("name", "By File Name"),
            ("q", "By Queue (Q)"),
            ("size", "By Size"),
            ("status", "By Status"),
            ("time_left", "By Time Left"),
            ("rate", "By Transfer Rate"),
            ("id", "By Date Added"),
            ("description", "By Description"),
            ("category", "By Category"),
        ]:
            arrange_menu.add_command(label=lbl, command=lambda k=key: self.action_arrange_files(k))
        self.view_menu.add_cascade(label="Arrange files", menu=arrange_menu)

        self.view_menu.add_command(label="Select Columns...", command=self.action_select_columns)

        toolbar_menu = tk.Menu(self.view_menu, tearoff=0)
        toolbar_menu.add_command(label="Show / Hide Toolbar", command=self.action_toggle_toolbar)
        toolbar_menu.add_separator()
        toolbar_menu.add_command(label="Standard (Icons + Labels)", command=lambda: self.action_set_toolbar_style("Standard"))
        toolbar_menu.add_command(label="Compact (Icons Only)", command=lambda: self.action_set_toolbar_style("Compact"))
        self.view_menu.add_cascade(label="Toolbar", menu=toolbar_menu)

        self.view_menu.add_command(label="Show Drop Basket", command=self.action_toggle_drop_basket)
        self.view_menu.add_checkbutton(
            label="Dark Mode support",
            variable=self.dark_mode_var,
            command=self.action_toggle_dark_mode,
        )
        self.view_menu.add_separator()
        self.view_menu.add_command(label="Refresh List", accelerator="F5", command=self._refresh_table)
        menubar.add_cascade(label="View", menu=self.view_menu)

        # 5. Categories
        cat_menu = tk.Menu(menubar, tearoff=0)
        cat_menu.add_command(label="Add Category...", command=self.action_add_category)
        cat_menu.add_command(label="Category Properties...", command=self.action_edit_selected_category)
        cat_menu.add_command(label="Delete Category", command=self.action_delete_selected_category)
        cat_menu.add_separator()
        cat_menu.add_command(label="Open Category Folder", command=self.action_open_selected_category_folder)
        cat_menu.add_command(label="Restore Built-in Categories", command=self.action_restore_categories)
        menubar.add_cascade(label="Categories", menu=cat_menu)

        # 6. Help
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Browser Extension Setup...", command=self.action_browser_integration)
        help_menu.add_command(
            label="Extension User Guide (বাংলা / Web)...",
            command=self.action_open_extension_guide,
        )
        help_menu.add_command(label="Keyboard Shortcuts...", command=self.action_show_shortcuts)
        help_menu.add_command(label="Check for Updates...", command=self.action_check_updates)
        help_menu.add_separator()
        help_menu.add_command(label=f"About {APP_NAME}...", command=lambda: show_about_dialog(self))
        menubar.add_cascade(label="Help", menu=help_menu)

        self.config(menu=menubar)
        self.bind("<Control-n>", lambda _e: self.action_add_url())
        self.bind("<Control-b>", lambda _e: self.action_batch_download())
        self.bind("<Control-v>", self._on_ctrl_v)
        self.bind("<Control-a>", self._on_ctrl_a)
        self.bind("<Control-f>", lambda _e: self.action_find())
        self.bind("<F3>", lambda _e: self.action_find_next())
        self.bind("<F5>", lambda _e: self._refresh_table())
        self.bind("<Delete>", lambda _e: self.action_delete())

    def _populate_move_queue_menu(self, menu: tk.Menu) -> None:
        menu.delete(0, "end")
        for q in self.settings.get("queues") or []:
            qname = q["name"]
            menu.add_command(label=qname, command=lambda qn=qname: self.action_move_to_queue(qn, True))
        menu.add_separator()
        menu.add_command(label="Remove from queue", command=lambda: self.action_move_to_queue("", False))

    def _refresh_file_move_queue_menu(self) -> None:
        self._populate_move_queue_menu(self.file_move_q_menu)

    def _refresh_ctx_move_queue_menu(self) -> None:
        self._populate_move_queue_menu(self.ctx_move_q_menu)

    def _refresh_queue_submenus(self) -> None:
        self.start_q_menu.delete(0, "end")
        self.stop_q_menu.delete(0, "end")
        for q in self.settings.get("queues") or []:
            qname = q["name"]
            self.start_q_menu.add_command(label=qname, command=lambda qn=qname: self.action_start_queue(qn))
            self.stop_q_menu.add_command(label=qname, command=lambda qn=qname: self.action_stop_queue(qn))
        self.stop_q_menu.add_separator()
        self.stop_q_menu.add_command(label="Stop All Queues", command=lambda: self.action_stop_queue(None))

    # ------------------------------------------------------------------
    # Toolbar, Main Panes, Status Bar, Context Menus
    # ------------------------------------------------------------------
    def _build_toolbar(self) -> None:
        tb = tk.Frame(self, bg="#F8FAFC", bd=0, highlightthickness=1, highlightbackground="#E2E8F0")
        tb.pack(side="top", fill="x")
        self.toolbar_frame = tb

        self.tb_buttons: dict[str, tk.Button] = {}
        self.tb_labels: dict[str, str] = {}
        specs = [
            ("add_url", "Add URL", "Add a new download URL (Ctrl+N)", self.action_add_url),
            ("resume", "Resume", "Resume / Download selected item(s)", self.action_resume),
            ("stop", "Stop", "Pause / Stop selected download(s)", self.action_stop),
            ("stop_all", "Stop All", "Pause / Stop all active downloads", self.action_stop_all),
            ("delete", "Delete", "Remove selected item(s) from list (Del)", self.action_delete),
            ("delete_completed", "Delete Comp.", "Remove all completed items from list", self.action_delete_completed),
            ("options", "Options", "Open IDM Configuration Options", self.action_options),
            ("scheduler", "Scheduler", "Open Scheduler & Queue Manager", self.action_scheduler),
            ("start_queue", "Start Queue", "Start Main download queue", self.action_start_queue),
            ("stop_queue", "Stop Queue", "Stop running queue(s)", self.action_stop_queue),
            ("grabber", "Grabber", "Open Site Grabber Wizard", self.action_site_grabber),
        ]
        for key, label, tip, cmd in specs:
            self.tb_labels[key] = label
            btn = tk.Button(
                tb,
                text="" if self._toolbar_compact else label,
                image=self.icons.toolbar[key],
                compound="top",
                command=cmd,
                relief="flat",
                bg="#F8FAFC",
                activebackground="#E2E8F0",
                bd=0,
                padx=9,
                pady=5,
                font=("Segoe UI", 8),
                cursor="hand2",
            )
            btn.pack(side="left", padx=2, pady=3)
            btn.bind("<Enter>", lambda _e, b=btn: b.cget("state") == "normal" and b.config(bg="#E2E8F0" if not self.dark_mode_var.get() else "#1E293B"))
            btn.bind("<Leave>", lambda _e, b=btn: b.config(bg="#0F172A" if self.dark_mode_var.get() else "#F8FAFC"))
            _ToolTip(btn, tip)
            self.tb_buttons[key] = btn

        # Right-side Quick Search box in toolbar
        search_wrap = tk.Frame(tb, bg="#F8FAFC")
        search_wrap.pack(side="right", padx=10, pady=4)
        self.search_wrap = search_wrap
        self.search_lbl = tk.Label(search_wrap, text="Search:", bg="#F8FAFC", fg="#64748B", font=("Segoe UI", 8))
        self.search_lbl.pack(side="left", padx=(0, 5))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_a: self._on_live_search())
        self.search_entry = ttk.Entry(search_wrap, textvariable=self.search_var, width=22)
        self.search_entry.pack(side="left")

    def _build_main_panes(self) -> None:
        self.paned = ttk.PanedWindow(self, orient="horizontal")
        self.paned.pack(fill="both", expand=True)
        paned = self.paned

        # Left Sidebar: Categories, Queues, Grabber Projects
        self.sidebar_frame = tk.Frame(paned, bg="#FFFFFF", width=205)
        sidebar = self.sidebar_frame
        self.cat_header = tk.Label(
            sidebar,
            text="Categories",
            bg="#F1F5F9",
            fg="#0F172A",
            anchor="w",
            padx=8,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self.cat_header.pack(fill="x")

        self.cat_tree = ttk.Treeview(sidebar, show="tree", selectmode="browse")
        self.cat_tree.pack(fill="both", expand=True)
        self.cat_tree.bind("<<TreeviewSelect>>", self._on_category_select)
        self.cat_tree.bind("<Double-1>", self._on_sidebar_double_click)
        self.cat_tree.bind("<Button-3>", self._on_sidebar_right_click)
        paned.add(sidebar, weight=0)

        # Right Main Table
        table_frame = ttk.Frame(paned)
        all_col_ids = tuple(k for k, _lbl, _w, _a in ALL_COLUMNS)
        self.table = ttk.Treeview(
            table_frame, columns=all_col_ids, show="tree headings", selectmode="extended"
        )

        self.table.heading("#0", text="File Name", anchor="w", command=lambda: self.action_arrange_files("name"))
        self.table.column("#0", width=330, minwidth=160, anchor="w")
        for key, label, width, anchor in ALL_COLUMNS:
            self.table.heading(key, text=label, anchor=anchor, command=lambda k=key: self.action_arrange_files(k))
            self.table.column(key, width=width, minwidth=32 if key == "q" else 65, anchor=anchor, stretch=(key != "q"))

        ysb = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        xsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        self.table.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        self.table.bind("<<TreeviewSelect>>", lambda _e: self._update_toolbar_states())
        self.table.bind("<Double-1>", self._on_table_double_click)
        self.table.bind("<Button-3>", self._on_table_right_click)
        self.table.bind("<ButtonPress-1>", self._on_table_press)
        self.table.bind("<B1-Motion>", self._on_table_drag)
        self.table.bind("<ButtonRelease-1>", self._on_table_release)

        self._drag_start: tuple[int, int] | None = None
        self._drag_active: bool = False
        self._drag_ctrl: bool = False
        self._drag_shift: bool = False
        self._drag_initial_sel: list[str] = []
        self._marquee_edges: tuple[tk.Frame, tk.Frame, tk.Frame, tk.Frame] = tuple(
            tk.Frame(self.table, bg="#2563EB", highlightthickness=0, bd=0) for _ in range(4)
        )  # type: ignore[assignment]
        paned.add(table_frame, weight=1)

    def _build_statusbar(self) -> None:
        sb = tk.Frame(self, bg="#F1F5F9", bd=0, highlightthickness=1, highlightbackground="#CBD5E1")
        sb.pack(side="bottom", fill="x")
        self.statusbar_frame = sb
        self.status_lbl = tk.Label(
            sb, text="Ready", bg="#F1F5F9", fg="#334155", anchor="w", padx=8, pady=2, font=("Segoe UI", 8)
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)

        self.speed_lbl = tk.Label(
            sb, text="Speed Limiter: Off", bg="#F1F5F9", fg="#475569", anchor="e", padx=10, pady=2, font=("Segoe UI", 8), cursor="hand2"
        )
        self.speed_lbl.pack(side="right")
        self.speed_lbl.bind("<Button-1>", lambda _e: self.action_speed_limiter_dialog())

        self.queue_lbl = tk.Label(
            sb, text="Queue: Stopped", bg="#F1F5F9", fg="#475569", anchor="e", padx=10, pady=2, font=("Segoe UI", 8), cursor="hand2"
        )
        self.queue_lbl.pack(side="right")
        self.queue_lbl.bind("<Button-1>", lambda _e: self.action_scheduler())

    def _build_context_menu(self) -> None:
        self.ctx_menu = tk.Menu(self, tearoff=0, postcommand=self._refresh_ctx_move_queue_menu)
        self.ctx_menu.add_command(label="Resume Download", command=self.action_resume)
        self.ctx_menu.add_command(label="Pause / Stop Download", command=self.action_stop)
        self.ctx_menu.add_command(label="Redownload", command=self.action_redownload)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Show Progress Window", command=self.action_show_progress)
        self.ctx_menu.add_command(label="Refresh Download Address...", command=self.action_refresh_address)
        self.ctx_menu.add_command(label="Move / Rename...", command=self.action_move_rename)
        self.ctx_move_q_menu = tk.Menu(self.ctx_menu, tearoff=0)
        self.ctx_menu.add_cascade(label="Move to Queue", menu=self.ctx_move_q_menu)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Open File", command=self.action_open_file)
        self.ctx_menu.add_command(label="Open With...", command=self.action_open_with)
        self.ctx_menu.add_command(label="Open Containing Folder", command=self.action_open_folder)
        self.ctx_menu.add_command(label="Copy Download URL", command=self.action_copy_url)
        self.ctx_menu.add_command(label="Copy File Path", command=self.action_copy_filepath)
        self.ctx_menu.add_command(label="Verify Checksum (MD5 / SHA-256)...", command=self.action_verify_checksum)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Properties...", command=self.action_properties)
        self.ctx_menu.add_command(label="Remove from List", command=self.action_delete)
        self.ctx_menu.add_command(label="Delete with File from Disk", command=self.action_delete_with_file)

    def _build_sidebar_menu(self) -> None:
        self.sidebar_menu = tk.Menu(self, tearoff=0)

    def _rebuild_sidebar(self) -> None:
        sel = self.cat_tree.selection()
        cur_sel = sel[0] if sel else self.current_filter
        self.cat_tree.delete(*self.cat_tree.get_children())

        root_all = self.cat_tree.insert(
            "", "end", iid="All Downloads", text=" All Downloads", image=self.icons.small["folder_all"], open=True
        )
        cat_icons = {
            "Compressed": "folder_zip",
            "Documents": "folder_doc",
            "Music": "folder_music",
            "Programs": "folder_prog",
            "Video": "folder_video",
            "General": "folder_general",
        }
        for cat in get_all_categories(self.settings):
            cname = cat["name"]
            ico = self.icons.small.get(cat_icons.get(cname, "folder_all"))
            self.cat_tree.insert(root_all, "end", iid=f"cat:{cname}", text=f" {cname}", image=ico)

        self.cat_tree.insert(
            "", "end", iid="Unfinished", text=" Unfinished", image=self.icons.small["folder_unfinished"]
        )
        self.cat_tree.insert(
            "", "end", iid="Finished", text=" Finished", image=self.icons.small["folder_finished"]
        )

        grab_node = self.cat_tree.insert(
            "", "end", iid="Grabber projects", text=" Grabber projects", image=self.icons.small["folder_all"], open=True
        )
        for proj in self.storage.get_grabber_projects():
            self.cat_tree.insert(
                grab_node, "end", iid=f"grabber:{proj.id}", text=f" {proj.name}", image=self.icons.small["file_other"]
            )

        q_node = self.cat_tree.insert(
            "", "end", iid="Queues", text=" Queues", image=self.icons.small["folder_queue"], open=True
        )
        for q in self.settings.get("queues") or []:
            qname = q["name"]
            self.cat_tree.insert(
                q_node, "end", iid=f"queue:{qname}", text=f" {qname}", image=self.icons.small["folder_queue"]
            )

        if self.cat_tree.exists(cur_sel):
            self.cat_tree.selection_set(cur_sel)
        else:
            self.cat_tree.selection_set("All Downloads")

    def _apply_visible_columns(self) -> None:
        visible = self.settings.get("visible_columns") or DEFAULT_VISIBLE_COLUMNS
        self.table.configure(displaycolumns=tuple(c for c in visible if any(c == k for k, *_ in ALL_COLUMNS)))

    def _apply_theme(self) -> None:
        dark = bool(self.dark_mode_var.get())
        style = ttk.Style(self)
        if dark:
            style.configure("Treeview", background="#1E293B", fieldbackground="#1E293B", foreground="#F8FAFC")
            style.configure("Treeview.Heading", background="#0F172A", foreground="#E2E8F0")
            style.map("Treeview", background=[("selected", "#14532D")], foreground=[("selected", "#DCFCE7")])
            self.toolbar_frame.config(bg="#0F172A", highlightbackground="#334155")
            self.search_wrap.config(bg="#0F172A")
            self.search_lbl.config(bg="#0F172A", fg="#94A3B8")
            for btn in self.tb_buttons.values():
                btn.config(bg="#0F172A", fg="#E2E8F0", activebackground="#1E293B", activeforeground="#FFFFFF")
            self.sidebar_frame.config(bg="#1E293B")
            self.cat_header.config(bg="#0F172A", fg="#F8FAFC")
            self.statusbar_frame.config(bg="#0F172A", highlightbackground="#334155")
            self.status_lbl.config(bg="#0F172A", fg="#CBD5E1")
            self.speed_lbl.config(bg="#0F172A", fg="#94A3B8")
            self.queue_lbl.config(bg="#0F172A", fg="#94A3B8")
            self.table.tag_configure("even", background="#1E293B")
            self.table.tag_configure("odd", background="#172033")
            self.table.tag_configure("st_Complete", foreground="#4ADE80")
            self.table.tag_configure("st_Downloading", foreground="#60A5FA")
            self.table.tag_configure("st_Error", foreground="#F87171")
            self.table.tag_configure("st_Paused", foreground="#FBBF24")
            self.table.tag_configure("st_Queued", foreground="#CBD5E1")
        else:
            style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF", foreground="#0F172A")
            style.configure("Treeview.Heading", background="#F1F5F9", foreground="#0F172A")
            style.map("Treeview", background=[("selected", "#DCFCE7")], foreground=[("selected", "#14532D")])
            self.toolbar_frame.config(bg="#F8FAFC", highlightbackground="#E2E8F0")
            self.search_wrap.config(bg="#F8FAFC")
            self.search_lbl.config(bg="#F8FAFC", fg="#64748B")
            for btn in self.tb_buttons.values():
                btn.config(bg="#F8FAFC", fg="#0F172A", activebackground="#E2E8F0", activeforeground="#0F172A")
            self.sidebar_frame.config(bg="#FFFFFF")
            self.cat_header.config(bg="#F1F5F9", fg="#0F172A")
            self.statusbar_frame.config(bg="#F1F5F9", highlightbackground="#CBD5E1")
            self.status_lbl.config(bg="#F1F5F9", fg="#334155")
            self.speed_lbl.config(bg="#F1F5F9", fg="#475569")
            self.queue_lbl.config(bg="#F1F5F9", fg="#475569")
            self.table.tag_configure("even", background="#FFFFFF")
            self.table.tag_configure("odd", background="#F8FAFC")
            self.table.tag_configure("st_Complete", foreground="#15803D")
            self.table.tag_configure("st_Downloading", foreground="#1D4ED8")
            self.table.tag_configure("st_Error", foreground="#B91C1C")
            self.table.tag_configure("st_Paused", foreground="#B45309")
            self.table.tag_configure("st_Queued", foreground="#334155")
        self._update_statusbar()

    # ------------------------------------------------------------------
    # Data & UI Sync
    # ------------------------------------------------------------------
    def _load_initial_downloads(self) -> None:
        for item in self.storage.get_all_downloads():
            if item.id is not None:
                self.downloads[item.id] = item
        self._refresh_table()

    def _poll_ui_queue(self) -> None:
        updated = False
        latest_by_id: dict[int, DownloadItem] = {}
        completed_items: list[DownloadItem] = []
        completed_queues: list[tuple[str, dict]] = []

        while not self._ui_queue.empty():
            try:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "update":
                    item: DownloadItem = payload  # type: ignore[assignment]
                    if item.id is not None:
                        self.downloads[item.id] = item
                        latest_by_id[item.id] = item
                        updated = True
                elif kind == "complete":
                    completed_items.append(payload)  # type: ignore[arg-type]
                elif kind == "queue_complete":
                    completed_queues.append(payload)  # type: ignore[arg-type]
                elif kind == "bridge_add":
                    self._handle_bridge_add(payload)  # type: ignore[arg-type]
                elif kind == "bridge_batch":
                    self._handle_bridge_batch(payload)  # type: ignore[arg-type]
                elif kind == "bridge_show":
                    self._restore_from_tray()
            except queue.Empty:
                break

        for did, item in latest_by_id.items():
            self._update_table_row(item)
            pw = self.progress_windows.get(did)
            if pw and pw.winfo_exists():
                pw.refresh(item)
                if item.status == "Complete" and self.settings.get("auto_close_progress", True):
                    pw.after(700, pw.destroy)

        for item in completed_items:
            if item.status == "Complete":
                item.created_at = max(float(item.created_at or 0.0), time.time())
                self.storage.update_download(item)
                updated = True
            self._on_download_completed(item)

        if completed_items and self._sort_key in ("id", "last_try") and self._sort_reverse:
            self._refresh_table()
            try:
                self.table.yview_moveto(0)
            except Exception:
                pass

        for qname, qcfg in completed_queues:
            self._on_queue_completed(qname, qcfg)

        if updated:
            self._update_toolbar_states()
            self._update_statusbar()

        self.after(20, self._poll_ui_queue)

    def _on_download_completed(self, item: DownloadItem) -> None:
        if item.open_on_complete and os.path.exists(item.full_path):
            if sys.platform == "win32":
                os.startfile(item.full_path)
            else:
                subprocess.Popen(["xdg-open", item.full_path])
        elif self.settings.get("show_complete_dialog", True):
            if item.id is not None:
                existing = self.complete_dialogs.get(item.id)
                if existing and existing.winfo_exists():
                    existing.lift()
                    return
            dlg = DownloadCompleteDialog(
                self,
                item,
                on_dont_show_again=lambda: self._disable_complete_dialog(),
            )
            if item.id is not None:
                item_id = item.id
                self.complete_dialogs[item_id] = dlg
                dlg.bind(
                    "<Destroy>",
                    lambda _e, k=item_id, w=dlg: (
                        self.complete_dialogs.pop(k, None)
                        if self.complete_dialogs.get(k) is w
                        else None
                    ),
                    add="+",
                )
        else:
            if hasattr(self, "tray"):
                self.tray.show_notification(
                    "Download Complete",
                    f"{item.filename} ({format_size(item.total_size)})",
                )
        if item.shutdown_on_complete:
            self._trigger_shutdown_countdown()

    def _disable_complete_dialog(self) -> None:
        self.settings["show_complete_dialog"] = False
        self.storage.save_settings(self.settings)

    def _on_queue_completed(self, qname: str, qcfg: dict) -> None:
        self._update_toolbar_states()
        self._update_statusbar()
        if hasattr(self, "tray") and not qcfg.get("exit_when_done") and not qcfg.get("shutdown_when_done"):
            self.tray.show_notification("Queue Complete", f"'{qname}' has finished all downloads.")
        if qcfg.get("hangup_when_done"):
            from downloader import hangup_dialup
            hangup_dialup(self.settings)
        if qcfg.get("shutdown_when_done"):
            self._trigger_shutdown_countdown()
        elif qcfg.get("exit_when_done"):
            self._force_exit()

    def _trigger_shutdown_countdown(self) -> None:
        def do_shutdown() -> None:
            if sys.platform == "win32":
                subprocess.Popen(["shutdown", "/s", "/t", "0"])

        ShutdownCountdownDialog(self, do_shutdown)

    def _run_startup_queues(self) -> None:
        for q in self.settings.get("queues") or []:
            if q.get("start_on_startup"):
                self.action_start_queue(q["name"])
        if self.settings.get("auto_resume_on_startup"):
            for item in list(self.downloads.values()):
                if item.status in ("Paused", "Queued"):
                    self.engine.start_download(item)

    def _periodic_checks(self) -> None:
        # 1. Clipboard monitor
        if self.settings.get("clipboard_monitor"):
            try:
                clip = self.clipboard_get().strip()
                if (
                    clip != self._last_clipboard
                    and clip.startswith(("http://", "https://"))
                    and "\n" not in clip
                    and len(clip) < 2048
                ):
                    self._last_clipboard = clip
                    self.action_add_url(initial_url=clip)
            except Exception:
                pass

        # 2. Multi-queue Scheduler & Periodic Synchronization
        now = datetime.now()
        now_hm = now.strftime("%H:%M")
        today_name = now.strftime("%A")
        now_ts = now.timestamp()

        if now_hm != self._last_sched_minute:
            self._last_sched_minute = now_hm
            for q in self.settings.get("queues") or []:
                qname = q.get("name", "Main download queue")
                allowed_days = set(q.get("days") or [today_name])
                if q.get("start_enabled") and now_hm == q.get("start_time") and today_name in allowed_days:
                    self.action_start_queue(qname)
                if q.get("stop_enabled") and now_hm == q.get("stop_time"):
                    self.action_stop_queue(qname)

        # Periodic sync interval
        for q in self.settings.get("queues") or []:
            if q.get("mode") == "periodic" and q.get("start_enabled"):
                qname = q["name"]
                interval_sec = max(60, int(q.get("periodic_interval_min") or 60) * 60)
                last_run = self._last_periodic_run.get(qname, 0.0)
                if now_ts - last_run >= interval_sec:
                    self._last_periodic_run[qname] = now_ts
                    self.action_start_queue(qname)

        self.after(3000, self._periodic_checks)

    def _on_live_search(self) -> None:
        self._live_search = self.search_var.get().strip().lower()
        self._refresh_table()

    def _matches_filter(self, item: DownloadItem) -> bool:
        if self._live_search:
            q = self._live_search
            if q not in item.filename.lower() and q not in item.url.lower() and q not in (item.description or "").lower():
                return False
        f = self.current_filter
        if f == "All Downloads":
            return True
        if f == "Unfinished":
            return item.status != "Complete"
        if f == "Finished":
            return item.status == "Complete"
        if f == "Queues":
            return item.in_queue
        if f.startswith("queue:"):
            qname = f[6:]
            return item.in_queue and (item.queue_name or "Main download queue") == qname
        if f.startswith("cat:"):
            cname = f[4:]
            return item.category == cname or (cname == "General" and item.category == "Other")
        if f in ("Grabber projects",):
            return False
        return item.category == f

    def _icon_for_item(self, item: DownloadItem):
        ext = Path(item.filename).suffix.lower()
        if ext == ".pdf":
            return self.icons.small["file_pdf"]
        cat = categorize_filename(item.filename, self.settings)
        mapping = {
            "Compressed": "file_zip",
            "Video": "file_video",
            "Music": "file_music",
            "Programs": "file_prog",
            "Documents": "file_doc",
        }
        return self.icons.small[mapping.get(cat, "file_other")]

    def _format_row_values(self, item: DownloadItem) -> tuple:
        if item.in_queue and item.status != "Complete":
            qn = item.queue_name or "Main download queue"
            q_mark = "Q" if qn == "Main download queue" else ("S" if qn == "Synchronization queue" else qn[:2].upper())
        else:
            q_mark = ""
        size_str = format_size(item.total_size) if item.total_size > 0 else (
            format_size(item.downloaded_size) if item.downloaded_size > 0 else "Unknown"
        )
        if item.status == "Downloading":
            if getattr(item, "merge_pct", -1.0) >= 0.0:
                status_str = f"Merging {item.merge_pct:.1f}%"
            else:
                status_str = f"Downloading {item.progress_pct:.1f}%"
        elif item.status == "Paused" and item.downloaded_size > 0 and item.total_size > 0:
            status_str = f"Paused ({item.progress_pct:.1f}%)"
        else:
            status_str = item.status
        eta_str = format_eta(item.eta) if item.status == "Downloading" else ""
        rate_str = format_speed(item.speed) if item.status == "Downloading" else ""
        return (q_mark, size_str, status_str, eta_str, rate_str, item.last_try, item.description, item.save_dir, item.category)

    def _sort_key_fn(self, item: DownloadItem):
        ts = float(item.created_at or 0.0)
        did = int(item.id or 0)
        # Keep newest/most-recently-completed items first in tie-breaks for both asc & desc sorts
        tie = (ts, did) if self._sort_reverse else (-ts, -did)
        if self._sort_key == "name":
            return (item.filename.lower(), *tie)
        if self._sort_key == "q":
            return (0 if item.in_queue else 1, (item.queue_name or "").lower(), *tie)
        if self._sort_key == "size":
            return (item.total_size, *tie)
        if self._sort_key == "status":
            return (item.status, *tie)
        if self._sort_key == "time_left":
            return (item.eta if item.eta is not None else 9e9, *tie)
        if self._sort_key == "rate":
            return (item.speed, *tie)
        if self._sort_key in ("id", "last_try"):
            return (ts, did)
        if self._sort_key == "description":
            return ((item.description or "").lower(), *tie)
        if self._sort_key == "save_dir":
            return ((item.save_dir or "").lower(), *tie)
        if self._sort_key == "category":
            return ((item.category or "").lower(), *tie)
        return (ts, did)

    def _update_sort_headings(self) -> None:
        arrow = " ▼" if self._sort_reverse else " ▲"
        self.table.heading("#0", text=f"File Name{arrow if self._sort_key == 'name' else ''}")
        for key, label, _w, _a in ALL_COLUMNS:
            suffix = arrow if self._sort_key == key else ""
            self.table.heading(key, text=f"{label}{suffix}")

    def _row_tags(self, item: DownloadItem, row_idx: int) -> tuple[str, str]:
        stripe = "even" if row_idx % 2 == 0 else "odd"
        st_tag = f"st_{item.status}" if item.status in ("Complete", "Downloading", "Error", "Paused", "Queued") else "st_Queued"
        return (stripe, st_tag)

    def _refresh_table(self) -> None:
        self._update_sort_headings()
        selected = set(self.table.selection())
        self.table.delete(*self.table.get_children())
        row_idx = 0
        for item in sorted(self.downloads.values(), key=self._sort_key_fn, reverse=self._sort_reverse):
            if self._matches_filter(item):
                iid = str(item.id)
                self.table.insert(
                    "",
                    "end",
                    iid=iid,
                    text=f" {item.filename}",
                    image=self._icon_for_item(item),
                    values=self._format_row_values(item),
                    tags=self._row_tags(item, row_idx),
                )
                row_idx += 1
        for iid in selected:
            if self.table.exists(iid):
                self.table.selection_add(iid)
        if self._sort_key in ("id", "last_try") and self._sort_reverse and not selected:
            try:
                self.table.yview_moveto(0)
            except Exception:
                pass
        self._update_statusbar()
        self._update_toolbar_states()

    def _update_table_row(self, item: DownloadItem) -> None:
        iid = str(item.id)
        if not self._matches_filter(item):
            if self.table.exists(iid):
                self.table.delete(iid)
            return
        if self.table.exists(iid):
            idx = self.table.index(iid)
            self.table.item(
                iid,
                text=f" {item.filename}",
                image=self._icon_for_item(item),
                values=self._format_row_values(item),
                tags=self._row_tags(item, idx),
            )
        else:
            self._refresh_table()

    def _selected_items(self) -> list[DownloadItem]:
        items = []
        for iid in self.table.selection():
            try:
                did = int(iid)
                if did in self.downloads:
                    items.append(self.downloads[did])
            except ValueError:
                pass
        return items

    def _update_toolbar_states(self) -> None:
        sel = self._selected_items()
        has_sel = len(sel) > 0
        can_resume = any(i.status in ("Paused", "Queued", "Error") for i in sel)
        can_stop = any(i.status in ("Downloading", "Queued") for i in sel)
        any_active = any(i.status in ("Downloading", "Queued") for i in self.downloads.values())
        any_complete = any(i.status == "Complete" for i in self.downloads.values())

        def set_btn(key: str, enabled: bool) -> None:
            btn = self.tb_buttons[key]
            btn.config(
                state="normal" if enabled else "disabled",
                image=self.icons.toolbar[key] if enabled else self.icons.toolbar_disabled[key],
            )

        set_btn("resume", can_resume)
        set_btn("stop", can_stop)
        set_btn("stop_all", any_active)
        set_btn("delete", has_sel)
        set_btn("delete_completed", any_complete)
        set_btn("start_queue", not self.engine.queue_running)
        set_btn("stop_queue", self.engine.queue_running)

    def _update_statusbar(self) -> None:
        total = len(self.downloads)
        active = [i for i in self.downloads.values() if i.status == "Downloading"]
        total_speed = sum(i.speed for i in active)
        speed_txt = f"  |  Total Speed: {format_speed(total_speed)}" if active else ""
        self.status_lbl.config(text=f"Total: {total} downloads  |  Active: {len(active)}{speed_txt}")

        sl_on = bool(self.settings.get("speed_limiter_enabled") or int(self.settings.get("speed_limit_kbps") or 0) > 0)
        sl_kbps = int(self.settings.get("speed_limit_kbps") or 0)
        if sl_on and sl_kbps > 0:
            self.speed_lbl.config(text=f"Speed Limiter: {sl_kbps} KB/s", fg="#B45309")
        else:
            self.speed_lbl.config(text="Speed Limiter: Off", fg="#64748B")

        if self.engine.queue_running:
            qnames = ", ".join(sorted(self.engine.active_queues))
            self.queue_lbl.config(text=f"Queue: Running ({qnames})", fg="#15803D")
        else:
            self.queue_lbl.config(text="Queue: Stopped", fg="#64748B")

        if active:
            spd = format_speed(total_speed) or "0 B/s"
            self.title(f"{len(active)} active ({spd}) - {APP_NAME} {APP_VERSION}")
            if hasattr(self, "tray"):
                self.tray.set_tooltip(f"{APP_NAME} — {len(active)} active ({spd})")
        else:
            self.title(f"{APP_NAME} {APP_VERSION}")
            if hasattr(self, "tray"):
                self.tray.set_tooltip(f"{APP_NAME} {APP_VERSION}")

    def _get_bridge_status(self) -> dict:
        items = list(self.downloads.values())
        active = [
            {
                "id": i.id,
                "filename": i.filename,
                "progress": round(i.progress_pct, 1),
                "speed": format_speed(i.speed) or "0 B/s",
                "eta": format_eta(i.eta) or "--",
            }
            for i in items
            if i.status == "Downloading"
        ]
        return {
            "total": len(items),
            "active_count": len(active),
            "total_speed": format_speed(sum(i.speed for i in items if i.status == "Downloading")) or "0 B/s",
            "active": active[:5],
        }

    # ------------------------------------------------------------------
    # Sidebar & Table Events
    # ------------------------------------------------------------------
    def _on_category_select(self, _event=None) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            return
        nid = sel[0]
        if nid.startswith("grabber:"):
            return
        self.current_filter = nid
        self._refresh_table()

    def _on_sidebar_double_click(self, _event=None) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            return
        nid = sel[0]
        if nid.startswith("grabber:"):
            pid = int(nid.split(":", 1)[1])
            proj = next((p for p in self.storage.get_grabber_projects() if p.id == pid), None)
            if proj:
                self._open_grabber_project(proj)
        elif nid.startswith("queue:"):
            qname = nid.split(":", 1)[1]
            self.action_scheduler(initial_queue=qname)

    def _on_sidebar_right_click(self, event: tk.Event) -> None:
        nid = self.cat_tree.identify_row(event.y)
        if not nid:
            return
        self.cat_tree.selection_set(nid)
        self.sidebar_menu.delete(0, "end")

        if nid.startswith("cat:") or nid == "All Downloads":
            self.sidebar_menu.add_command(label="Add Category...", command=self.action_add_category)
            if nid.startswith("cat:"):
                cname = nid[4:]
                self.sidebar_menu.add_command(label="Properties...", command=lambda c=cname: self._edit_category(c))
                self.sidebar_menu.add_command(label="Open Folder", command=lambda c=cname: self._open_category_folder(c))
                if not any(cat["name"] == cname and cat["builtin"] for cat in get_all_categories(self.settings)):
                    self.sidebar_menu.add_command(label="Delete Category", command=lambda c=cname: self._delete_category(c))
        elif nid.startswith("queue:") or nid == "Queues":
            if nid.startswith("queue:"):
                qname = nid[6:]
                self.sidebar_menu.add_command(label="Start Queue", command=lambda q=qname: self.action_start_queue(q))
                self.sidebar_menu.add_command(label="Stop Queue", command=lambda q=qname: self.action_stop_queue(q))
                self.sidebar_menu.add_separator()
                self.sidebar_menu.add_command(label="Scheduler / Properties...", command=lambda q=qname: self.action_scheduler(q))
            else:
                self.sidebar_menu.add_command(label="Open Scheduler...", command=self.action_scheduler)
        elif nid.startswith("grabber:") or nid == "Grabber projects":
            if nid.startswith("grabber:"):
                pid = int(nid.split(":", 1)[1])
                self.sidebar_menu.add_command(label="Open Project in Site Grabber...", command=lambda p=pid: self._open_grabber_by_id(p))
                self.sidebar_menu.add_command(label="Delete Project", command=lambda p=pid: self._delete_grabber_project(p))
            else:
                self.sidebar_menu.add_command(label="New Grabber Project...", command=self.action_site_grabber)
        else:
            return
        self.sidebar_menu.tk_popup(event.x_root, event.y_root)

    def _on_table_double_click(self, event=None) -> str | None:
        if event is not None:
            try:
                region = self.table.identify_region(event.x, event.y)
                if region not in ("tree", "cell"):
                    return None
                row_id = self.table.identify_row(event.y)
                if not row_id:
                    return None
                if self.table.selection() != (row_id,):
                    self.table.selection_set(row_id)
            except Exception:
                pass
        sel = self._selected_items()
        if not sel:
            return None
        item = sel[0]
        if item.status == "Downloading" or getattr(item, "merge_pct", -1.0) >= 0:
            self._open_progress_window(item)
        else:
            self.action_properties()
        return "break"

    def _on_table_right_click(self, event: tk.Event) -> None:
        row_id = self.table.identify_row(event.y)
        if row_id:
            if row_id not in self.table.selection():
                self.table.selection_set(row_id)
            self.ctx_menu.tk_popup(event.x_root, event.y_root)

    def _hide_marquee_box(self) -> None:
        for edge in getattr(self, "_marquee_edges", ()):
            try:
                edge.place_forget()
            except Exception:
                pass

    def _draw_marquee_box(self, x0: int, y0: int, x1: int, y1: int) -> None:
        w = max(1, self.table.winfo_width())
        h = max(1, self.table.winfo_height())
        left = max(0, min(x0, x1))
        right = min(w, max(x0, x1))
        top = max(0, min(y0, y1))
        bottom = min(h, max(y0, y1))
        bw = max(1, right - left)
        bh = max(1, bottom - top)
        t_edge, b_edge, l_edge, r_edge = self._marquee_edges
        t_edge.place(x=left, y=top, width=bw, height=2)
        b_edge.place(x=left, y=max(top, bottom - 2), width=bw, height=2)
        l_edge.place(x=left, y=top, width=2, height=bh)
        r_edge.place(x=max(left, right - 2), y=top, width=2, height=bh)
        for edge in self._marquee_edges:
            edge.lift()

    def _on_table_press(self, event: tk.Event) -> str | None:
        region = self.table.identify_region(event.x, event.y)
        if region in ("heading", "separator"):
            self._drag_start = None
            self._drag_active = False
            self._hide_marquee_box()
            return None
        self._drag_start = (int(event.x), int(event.y))
        self._drag_active = False
        self._drag_ctrl = bool(getattr(event, "state", 0) & 0x0004)
        self._drag_shift = bool(getattr(event, "state", 0) & 0x0001)
        self._drag_initial_sel = list(self.table.selection())
        return None

    def _on_table_drag(self, event: tk.Event) -> str | None:
        if self._drag_start is None:
            return None
        x0, y0 = self._drag_start
        x1, y1 = int(event.x), int(event.y)
        if not self._drag_active:
            if abs(x1 - x0) <= 4 and abs(y1 - y0) <= 4:
                return None
            self._drag_active = True

        # Auto-scroll when dragging past top or bottom viewport bounds
        th = self.table.winfo_height()
        if y1 < 26:
            self.table.yview_scroll(-1, "units")
        elif th > 30 and y1 > th - 12:
            self.table.yview_scroll(1, "units")

        self._draw_marquee_box(x0, y0, x1, y1)

        y_top = min(y0, y1)
        y_bot = max(y0, y1)
        hit: list[str] = []
        for iid in self.table.get_children(""):
            bbox = self.table.bbox(iid)
            if not bbox:
                continue
            _rx, ry, _rw, rh = bbox
            if ry + rh >= y_top and ry <= y_bot:
                hit.append(iid)

        if self._drag_ctrl:
            combined = list(dict.fromkeys(self._drag_initial_sel + hit))
            self.table.selection_set(combined)
        else:
            self.table.selection_set(hit)
        self._update_toolbar_states()
        return "break"

    def _on_table_release(self, event: tk.Event) -> str | None:
        self._hide_marquee_box()
        if self._drag_active:
            self._drag_start = None
            self._drag_active = False
            self._update_toolbar_states()
            return "break"
        was_started = self._drag_start is not None
        self._drag_start = None
        if was_started and not self._drag_ctrl and not self._drag_shift:
            region = self.table.identify_region(event.x, event.y)
            if region not in ("heading", "separator") and not self.table.identify_row(event.y):
                self.table.selection_set(())
                self._update_toolbar_states()
        return None

    def _open_progress_window(self, item: DownloadItem, from_browser: bool = False) -> None:
        if item.id is None:
            return
        existing = self.progress_windows.get(item.id)
        if existing and existing.winfo_exists():
            existing.refresh(item)
            if hasattr(existing, "_restore_win"):
                existing._restore_win()
            else:
                existing.lift()
                existing.focus_force()
            return
        pw = ProgressWindow(
            self,
            item,
            on_pause_resume=self._toggle_pause_resume,
            on_cancel=self.engine.stop_download,
            settings=self.settings,
            on_save_item=self.storage.update_download,
            from_browser=from_browser,
        )
        self.progress_windows[item.id] = pw

    def _toggle_pause_resume(self, item: DownloadItem) -> None:
        if item.status == "Downloading":
            self.engine.stop_download(item)
        else:
            self.engine.start_download(item)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _create_and_maybe_start_item(self, data: dict, from_browser: bool = False) -> None:
        cat = data["category"]
        if data.get("remember_path", True):
            last_dirs = self.settings.setdefault("last_save_dirs", {})
            last_dirs[cat] = data["save_dir"]
            self.storage.save_settings(self.settings)

        item = DownloadItem(
            id=None,
            url=data["url"],
            filename=data["filename"],
            save_dir=data["save_dir"],
            category=cat,
            total_size=data.get("total_size", 0),
            supports_range=data.get("supports_range", True),
            connections=data.get("connections", int(self.settings.get("max_connections", 8))),
            status="Queued",
            in_queue=True,
            queue_name=data.get("queue_name", "Main download queue"),
            description=data.get("description", ""),
            referer=data.get("referer", ""),
            auth_user=data.get("auth_user", ""),
            auth_pass=data.get("auth_pass", ""),
            etag=data.get("etag", ""),
            last_modified=data.get("last_modified", ""),
            format_spec=data.get("format_spec", ""),
        )
        self.storage.add_download(item)
        if item.id is not None:
            self.downloads[item.id] = item
        self._refresh_table()
        if data.get("start_now", True):
            self.engine.start_download(item)
            if self.settings.get("show_progress_window", True):
                self._open_progress_window(item, from_browser=from_browser)

    def action_add_url(
        self,
        initial_url: str = "",
        initial_filename: str = "",
        initial_referer: str = "",
        initial_format_spec: str = "",
        from_browser: bool = False,
    ) -> None:
        dlg_key = (initial_url.strip(), str(initial_format_spec or ""))
        if from_browser and dlg_key[0]:
            existing = self._active_add_dialogs.get(dlg_key)
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                        return
                except Exception:
                    pass
                self._active_add_dialogs.pop(dlg_key, None)

        dlg = AddUrlDialog(
            self,
            default_dir=self.settings["download_dir"],
            default_conns=int(self.settings["max_connections"]),
            initial_url=initial_url,
            settings=self.settings,
            initial_filename=initial_filename,
            initial_referer=initial_referer,
            initial_format_spec=initial_format_spec,
            from_browser=from_browser,
            on_submit=lambda d: self._create_and_maybe_start_item(d, from_browser=from_browser),
        )
        if from_browser and dlg_key[0]:
            self._active_add_dialogs[dlg_key] = dlg
            dlg.bind(
                "<Destroy>",
                lambda _e, k=dlg_key, w=dlg: (
                    self._active_add_dialogs.pop(k, None)
                    if self._active_add_dialogs.get(k) is w
                    else None
                ),
                add="+",
            )

    def action_resume(self) -> None:
        show_pw = bool(self.settings.get("show_progress_window", True))
        resumed = False
        for item in self._selected_items():
            if item.status in ("Paused", "Queued", "Error"):
                item.created_at = max(float(item.created_at or 0.0), time.time())
                self.storage.update_download(item)
                self.engine.start_download(item)
                resumed = True
                if show_pw:
                    self._open_progress_window(item)
            elif item.status == "Downloading" and show_pw:
                self._open_progress_window(item)
        if resumed and self._sort_key in ("id", "last_try") and self._sort_reverse:
            self._refresh_table()

    def action_resume_all(self) -> None:
        show_pw = bool(self.settings.get("show_progress_window", True))
        for item in self.downloads.values():
            if item.status in ("Paused", "Queued", "Error"):
                self.engine.start_download(item)
                if show_pw:
                    self._open_progress_window(item)

    def action_stop(self) -> None:
        for item in self._selected_items():
            self.engine.stop_download(item)

    def action_stop_all(self) -> None:
        self.engine.stop_all(list(self.downloads.values()))
        self._update_toolbar_states()
        self._update_statusbar()

    def action_delete(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        if not messagebox.askyesno(
            "Confirm Delete", f"Remove {len(sel)} selected download(s) from the list?", parent=self
        ):
            return
        for item in sel:
            self.engine.stop_download(item)
            self.engine.cleanup_part_files(item)
            if item.id is not None:
                self.storage.delete_download(item.id)
                self.downloads.pop(item.id, None)
        self._refresh_table()

    def action_delete_with_file(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        if not messagebox.askyesno(
            "Delete Files from Disk",
            f"Permanently delete {len(sel)} selected item(s) AND their downloaded files from disk?",
            parent=self,
        ):
            return
        for item in sel:
            self.engine.stop_download(item)
            self.engine.cleanup_part_files(item)
            if os.path.exists(item.full_path):
                try:
                    os.remove(item.full_path)
                except OSError:
                    pass
            if item.id is not None:
                self.storage.delete_download(item.id)
                self.downloads.pop(item.id, None)
        self._refresh_table()

    def action_delete_completed(self) -> None:
        completed = [i for i in self.downloads.values() if i.status == "Complete"]
        if not completed:
            return
        if not messagebox.askyesno(
            "Delete Completed",
            f"Remove all {len(completed)} completed downloads from the list? (Files on disk will be kept)",
            parent=self,
        ):
            return
        self.storage.delete_completed()
        for item in completed:
            if item.id is not None:
                self.downloads.pop(item.id, None)
        self._refresh_table()

    def action_start_queue(self, queue_name: str = "Main download queue") -> None:
        self.engine.start_queue(list(self.downloads.values()), queue_name=queue_name)
        self._update_toolbar_states()
        self._update_statusbar()

    def action_stop_queue(self, queue_name: str | None = None) -> None:
        self.engine.stop_queue(list(self.downloads.values()), queue_name=queue_name)
        self._update_toolbar_states()
        self._update_statusbar()

    def action_move_to_queue(self, queue_name: str, in_queue: bool) -> None:
        sel = self._selected_items()
        if not sel:
            return
        for item in sel:
            item.in_queue = in_queue
            if queue_name:
                item.queue_name = queue_name
            self.storage.update_download(item)
        self._refresh_table()

    def action_refresh_address(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        item = sel[0]

        def on_apply(new_url: str, new_ref: str) -> None:
            self.engine.stop_download(item)
            item.url = new_url
            item.referer = new_ref
            item.status = "Queued"
            item.error_message = ""
            self.storage.update_download(item)
            self.engine.start_download(item)
            self._refresh_table()

        RefreshUrlDialog(self, item, on_apply)

    def _move_download_item(self, item: DownloadItem, new_name: str, new_dir: str) -> bool:
        """Move/rename a download file on disk (when complete) and persist new location."""
        old_path = item.full_path
        try:
            os.makedirs(new_dir, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Move Failed", str(exc), parent=self)
            return False
        new_path = os.path.join(new_dir, new_name)
        if (
            item.status == "Complete"
            and os.path.exists(old_path)
            and os.path.normpath(old_path) != os.path.normpath(new_path)
        ):
            try:
                shutil.move(old_path, new_path)
            except OSError as exc:
                messagebox.showerror("Move Failed", str(exc), parent=self)
                return False
        item.filename = new_name
        item.save_dir = new_dir
        item.category = categorize_filename(new_name, self.settings)
        self.storage.update_download(item)
        self._refresh_table()
        return True

    def action_move_rename(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        item = sel[0]
        if item.status == "Downloading":
            messagebox.showinfo("Active Download", "Pause the download before moving or renaming.", parent=self)
            return

        MoveRenameDialog(
            self,
            item,
            lambda new_name, new_dir: self._move_download_item(item, new_name, new_dir),
        )

    def action_options(self) -> None:
        def on_save(new_settings: dict) -> None:
            self.settings = new_settings
            self.storage.save_settings(new_settings)
            if new_settings.get("bridge_enabled", True):
                self.bridge.start()
            else:
                self.bridge.stop()
            self._rebuild_sidebar()
            self._update_statusbar()

        OptionsDialog(
            self,
            self.settings,
            on_save=on_save,
            on_open_browser_setup=self.action_browser_integration,
        )

    def action_batch_download(self, initial_urls: list[str] | None = None, from_browser: bool = False) -> None:
        def on_submit(urls: list[str], save_dir: str, start_now: bool, qname: str) -> None:
            self._enqueue_many(urls, save_dir, start_now, queue_name=qname)

        BatchDownloadDialog(
            self,
            default_dir=self.settings["download_dir"],
            initial_urls=initial_urls,
            settings=self.settings,
            from_browser=from_browser,
            on_submit=on_submit,
        )

    def action_site_grabber(self) -> None:
        self._open_grabber_project(None)

    def _open_grabber_by_id(self, pid: int) -> None:
        proj = next((p for p in self.storage.get_grabber_projects() if p.id == pid), None)
        if proj:
            self._open_grabber_project(proj)

    def _open_grabber_project(self, project: GrabberProject | None) -> None:
        def on_submit(urls: list[str], save_dir: str, start_now: bool) -> None:
            self._enqueue_many(urls, save_dir, start_now)

        def on_save_proj(proj: GrabberProject) -> None:
            self.storage.save_grabber_project(proj)
            self._rebuild_sidebar()

        SiteGrabberDialog(
            self,
            default_dir=self.settings["download_dir"],
            project=project,
            on_submit=on_submit,
            on_save_project=on_save_proj,
        )

    def _delete_grabber_project(self, pid: int) -> None:
        if messagebox.askyesno("Delete Grabber Project", "Remove this saved Grabber project?", parent=self):
            self.storage.delete_grabber_project(pid)
            self._rebuild_sidebar()

    def action_browser_integration(self) -> None:
        BrowserIntegrationDialog(
            self,
            self.bridge.running,
            on_open_guide=self.action_open_extension_guide,
        )

    def action_open_extension_guide(self) -> None:
        """Render the localized Bengali extension installation & user guide HTML and open it in the browser."""
        candidates = [
            EXTENSION_DIR / "guide_bn.html",
            RESOURCE_DIR / "browser_extension" / "guide_bn.html",
        ]
        template_path = next((p for p in candidates if p.is_file()), None)
        if template_path is None:
            messagebox.showwarning(
                "Guide Not Found",
                "Extension user guide file (guide_bn.html) was not found.",
                parent=self,
            )
            return
        try:
            raw_html = template_path.read_text(encoding="utf-8")
            rendered = (
                raw_html
                .replace("{CHROME_EXT_PATH}", html.escape(str(EXTENSION_DIR)))
                .replace("{FIREFOX_EXT_PATH}", html.escape(str(FIREFOX_EXTENSION_DIR)))
            )
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            out_path = DATA_DIR / "extension_guide_bn.html"
            out_path.write_text(rendered, encoding="utf-8")
            webbrowser.open(out_path.resolve().as_uri())
        except Exception as exc:
            messagebox.showerror("Open Guide Error", str(exc), parent=self)

    def action_toggle_drop_basket(self) -> None:
        if self.drop_basket and self.drop_basket.winfo_exists():
            self.drop_basket.destroy()
            self.drop_basket = None
        else:
            self.drop_basket = DropBasketWindow(
                self,
                on_url_dropped=lambda url: self.action_add_url(initial_url=url),
                on_batch_clipboard=self.action_batch_from_clipboard,
            )

    def action_toggle_dark_mode(self) -> None:
        dark = bool(self.dark_mode_var.get())
        self.settings["dark_mode"] = dark
        self.storage.save_settings(self.settings)
        self._apply_theme()

    def action_redownload(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        show_pw = bool(self.settings.get("show_progress_window", True))
        for item in sel:
            self.engine.stop_download(item)
            self.engine.cleanup_part_files(item)
            item.downloaded_size = 0
            item.segments = []
            item.status = "Queued"
            item.error_message = ""
            item.created_at = max(float(item.created_at or 0.0), time.time())
            self.storage.update_download(item)
            if hasattr(self.engine, "restart_download"):
                self.engine.restart_download(item)
            else:
                self.engine.start_download(item)
            if show_pw:
                self._open_progress_window(item)
        self._refresh_table()

    def action_find(self) -> None:
        q = simpledialog.askstring(
            "Find", "Enter filename, URL, or description to search:", initialvalue=self._find_query, parent=self
        )
        if q is not None:
            self._find_query = q.strip().lower()
            self.action_find_next()

    def action_find_next(self) -> None:
        if not self._find_query:
            self.action_find()
            return
        children = list(self.table.get_children())
        if not children:
            return
        sel = self.table.selection()
        start_idx = (children.index(sel[0]) + 1) if sel and sel[0] in children else 0
        ordered = children[start_idx:] + children[:start_idx]
        for iid in ordered:
            item = self.downloads.get(int(iid))
            if item and (
                self._find_query in item.filename.lower()
                or self._find_query in item.url.lower()
                or self._find_query in (item.description or "").lower()
            ):
                self.table.selection_set(iid)
                self.table.see(iid)
                return
        messagebox.showinfo("Find", f"No match found for '{self._find_query}'.", parent=self)

    def action_set_speed_limit(self, kbps: int, enabled: bool) -> None:
        self.settings["speed_limiter_enabled"] = enabled
        if kbps > 0 or not enabled:
            self.settings["speed_limit_kbps"] = kbps
        self.storage.save_settings(self.settings)
        self._update_statusbar()

    def action_turn_on_saved_speed_limit(self) -> None:
        cur = int(self.settings.get("speed_limit_kbps") or 0)
        if cur <= 0:
            cur = 512
        self.action_set_speed_limit(cur, True)

    def action_speed_limiter_dialog(self) -> None:
        def on_apply(en: bool, kbps: int) -> None:
            self.action_set_speed_limit(kbps, en)

        SpeedLimiterDialog(self, self.settings, on_apply)

    def action_select_columns(self) -> None:
        def on_apply(cols: list[str]) -> None:
            self.settings["visible_columns"] = cols
            self.storage.save_settings(self.settings)
            self._apply_visible_columns()

        ColumnsDialog(self, self.settings.get("visible_columns", DEFAULT_VISIBLE_COLUMNS), on_apply)

    def action_toggle_categories(self) -> None:
        if self._categories_visible:
            self.paned.forget(self.sidebar_frame)
            self._categories_visible = False
            self.view_menu.entryconfigure(0, label="Show categories")
        else:
            self.paned.insert(0, self.sidebar_frame, weight=0)
            self._categories_visible = True
            self.view_menu.entryconfigure(0, label="Hide categories")
        self.settings["categories_visible"] = self._categories_visible
        self.storage.save_settings(self.settings)

    def action_toggle_toolbar(self) -> None:
        if self._toolbar_visible:
            self.toolbar_frame.pack_forget()
            self._toolbar_visible = False
        else:
            self.toolbar_frame.pack(side="top", fill="x", before=self.paned)
            self._toolbar_visible = True
        self.settings["toolbar_visible"] = self._toolbar_visible
        self.storage.save_settings(self.settings)

    def action_set_toolbar_style(self, style_name: str) -> None:
        self._toolbar_compact = style_name == "Compact"
        self.settings["toolbar_style"] = style_name
        self.storage.save_settings(self.settings)
        for key, btn in self.tb_buttons.items():
            btn.config(text="" if self._toolbar_compact else self.tb_labels[key])

    def action_arrange_files(self, key: str) -> None:
        if self._sort_key == key:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_key = key
            self._sort_reverse = key in ("id", "last_try", "size", "rate")
        self._refresh_table()

    # ------------------------------------------------------------------
    # Categories Management
    # ------------------------------------------------------------------
    def action_add_category(self) -> None:
        def on_save(cat_data: dict) -> None:
            custom = list(self.settings.get("custom_categories") or [])
            if any(c["name"].lower() == cat_data["name"].lower() for c in get_all_categories(self.settings)):
                messagebox.showwarning("Duplicate", "Category already exists.", parent=self)
                return
            custom.append({
                "name": cat_data["name"],
                "extensions": cat_data["extensions"],
                "save_dir": cat_data["save_dir"],
            })
            self.settings["custom_categories"] = custom
            self.storage.save_settings(self.settings)
            self._rebuild_sidebar()

        CategoryDialog(self, self.settings["download_dir"], existing=None, on_save=on_save)

    def action_edit_selected_category(self) -> None:
        sel = self.cat_tree.selection()
        if not sel or not sel[0].startswith("cat:"):
            messagebox.showinfo("Categories", "Select a category in the left panel first.", parent=self)
            return
        self._edit_category(sel[0][4:])

    def _edit_category(self, cname: str) -> None:
        target = next((c for c in get_all_categories(self.settings) if c["name"] == cname), None)
        if not target:
            return

        def on_save(cat_data: dict) -> None:
            if target["builtin"]:
                cdirs = dict(self.settings.get("category_dirs") or {})
                cdirs[cname] = cat_data["save_dir"]
                self.settings["category_dirs"] = cdirs
            else:
                custom = list(self.settings.get("custom_categories") or [])
                for c in custom:
                    if c["name"] == cname:
                        c["name"] = cat_data["name"]
                        c["extensions"] = cat_data["extensions"]
                        c["save_dir"] = cat_data["save_dir"]
                self.settings["custom_categories"] = custom
            self.storage.save_settings(self.settings)
            self._rebuild_sidebar()

        CategoryDialog(self, self.settings["download_dir"], existing=target, on_save=on_save)

    def action_delete_selected_category(self) -> None:
        sel = self.cat_tree.selection()
        if not sel or not sel[0].startswith("cat:"):
            messagebox.showinfo("Categories", "Select a custom category in the left panel first.", parent=self)
            return
        self._delete_category(sel[0][4:])

    def _delete_category(self, cname: str) -> None:
        if any(c["name"] == cname and c["builtin"] for c in get_all_categories(self.settings)):
            messagebox.showinfo("Built-in Category", "Built-in categories cannot be deleted.", parent=self)
            return
        if not messagebox.askyesno("Delete Category", f"Delete custom category '{cname}'?", parent=self):
            return
        custom = [c for c in (self.settings.get("custom_categories") or []) if c.get("name") != cname]
        self.settings["custom_categories"] = custom
        self.storage.save_settings(self.settings)
        self._rebuild_sidebar()

    def action_open_selected_category_folder(self) -> None:
        sel = self.cat_tree.selection()
        cname = sel[0][4:] if sel and sel[0].startswith("cat:") else "General"
        self._open_category_folder(cname)

    def _open_category_folder(self, cname: str) -> None:
        folder = get_category_save_dir(cname, self.settings)
        os.makedirs(folder, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["xdg-open", folder])

    def action_restore_categories(self) -> None:
        if messagebox.askyesno("Restore Built-in Categories", "Reset built-in category folders to defaults?", parent=self):
            self.settings["category_dirs"] = {}
            self.storage.save_settings(self.settings)
            self._rebuild_sidebar()

    # ------------------------------------------------------------------
    # Batch / Bridge / Scheduler / Export / Import
    # ------------------------------------------------------------------
    def _enqueue_many(
        self, urls: list[str], save_dir: str, start_now: bool, queue_name: str = "Main download queue"
    ) -> None:
        for u in urls:
            fname = extract_filename_from_headers_or_url({}, u)
            cat = categorize_filename(fname, self.settings)
            dest_dir = save_dir or get_category_save_dir(cat, self.settings)
            item = DownloadItem(
                id=None,
                url=u,
                filename=fname,
                save_dir=dest_dir,
                category=cat,
                connections=int(self.settings.get("max_connections", 8)),
                status="Queued",
                in_queue=True,
                queue_name=queue_name,
            )
            self.storage.add_download(item)
            if item.id is not None:
                self.downloads[item.id] = item
        self._refresh_table()
        if start_now:
            self.action_start_queue(queue_name)

    def _handle_bridge_add(self, payload: dict) -> None:
        url = (payload.get("url") or "").strip()
        if not url:
            return
        fname = (payload.get("filename") or "").strip() or extract_filename_from_headers_or_url({}, url)
        referer = str(payload.get("referrer") or payload.get("referer") or "").strip()
        fmt_spec = str(payload.get("format_spec") or "")

        dedupe_key = (url, fmt_spec)
        now_mono = time.monotonic()
        # Drop duplicate bridge interceptions for the exact same download arriving back-to-back
        last_ts = self._recent_bridge_adds.get(dedupe_key)
        if last_ts is not None and (now_mono - last_ts) < 3.5:
            existing = self._active_add_dialogs.get(dedupe_key)
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                except Exception:
                    pass
            return
        self._recent_bridge_adds[dedupe_key] = now_mono
        for k, ts in list(self._recent_bridge_adds.items()):
            if now_mono - ts > 30.0:
                self._recent_bridge_adds.pop(k, None)

        if self.settings.get("show_start_dialog", True) and not payload.get("silent", False):
            self.action_add_url(
                initial_url=url,
                initial_filename=fname,
                initial_referer=referer,
                initial_format_spec=fmt_spec,
                from_browser=True,
            )
            return

        cat = categorize_filename(fname, self.settings)
        item = DownloadItem(
            id=None,
            url=url,
            filename=fname,
            save_dir=get_category_save_dir(cat, self.settings),
            category=cat,
            connections=int(self.settings.get("max_connections", 8)),
            status="Queued",
            in_queue=True,
            referer=referer,
            format_spec=fmt_spec,
        )
        self.storage.add_download(item)
        if item.id is not None:
            self.downloads[item.id] = item
        self._refresh_table()
        if payload.get("start_now", True):
            self.engine.start_download(item)
            if self.settings.get("show_progress_window", True):
                self._open_progress_window(item, from_browser=True)

    def _handle_bridge_batch(self, urls: list[str]) -> None:
        self.action_batch_download(initial_urls=urls, from_browser=True)

    def action_scheduler(self, initial_queue: str = "Main download queue") -> None:
        def on_save(new_settings: dict) -> None:
            self.settings = new_settings
            self.storage.save_settings(new_settings)
            self._rebuild_sidebar()

        def on_reorder() -> None:
            for it in self.downloads.values():
                self.storage.update_download(it)
            self._refresh_table()

        SchedulerDialog(
            self,
            self.settings,
            on_save=on_save,
            all_items=list(self.downloads.values()),
            on_start_queue=self.action_start_queue,
            on_stop_queue=self.action_stop_queue,
            active_queues=self.engine.active_queues,
            on_reorder_items=on_reorder,
            initial_queue=initial_queue,
        )

    def action_batch_from_clipboard(self) -> None:
        urls: list[str] = []
        try:
            clip = self.clipboard_get()
            for line in clip.splitlines():
                u = line.strip()
                if u.startswith(("http://", "https://")):
                    urls.append(u)
        except Exception:
            pass
        if not urls:
            messagebox.showinfo("Clipboard", "No http/https URLs found in clipboard.", parent=self)
            return
        self.action_batch_download(initial_urls=urls)

    def action_export_list(self, fmt: str = "txt") -> None:
        ext = ".ef2" if fmt == "ef2" else ".txt"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Download Links",
            defaultextension=ext,
            filetypes=[(f"{ext.upper()} files", f"*{ext}"), ("All files", "*.*")],
        )
        if not path:
            return
        lines: list[str] = []
        for item in self.downloads.values():
            if fmt == "ef2":
                block = ["<", item.url]
                if item.referer:
                    block.append(f"referer: {item.referer}")
                if item.description:
                    block.append(f"description: {item.description}")
                block.append(">")
                lines.append("\n".join(block))
            else:
                lines.append(item.url)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        messagebox.showinfo("Export Complete", f"Exported {len(self.downloads)} link(s) to:\n{path}", parent=self)

    def action_import_list(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Import Download Links",
            filetypes=[("Link files", "*.txt *.ef2"), ("All files", "*.*")],
        )
        if not path:
            return
        urls: list[str] = []
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                u = line.strip()
                if u.startswith(("http://", "https://")):
                    urls.append(u)
        if not urls:
            messagebox.showinfo("Import", "No valid http/https URLs found in file.", parent=self)
            return
        self.action_batch_download(initial_urls=urls)

    def action_show_progress(self) -> None:
        sel = self._selected_items()
        if sel:
            self._open_progress_window(sel[0])

    def action_open_file(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        path = sel[0].full_path
        if not os.path.exists(path):
            messagebox.showwarning("File Not Found", f"File does not exist:\n{path}", parent=self)
            return
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])

    def action_open_with(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        path = sel[0].full_path
        if not os.path.exists(path):
            messagebox.showwarning("File Not Found", f"File does not exist:\n{path}", parent=self)
            return
        if sys.platform == "win32":
            subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", os.path.normpath(path)])

    def action_open_folder(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        item = sel[0]
        if sys.platform == "win32" and os.path.exists(item.full_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(item.full_path)])
        elif os.path.isdir(item.save_dir):
            if sys.platform == "win32":
                os.startfile(item.save_dir)
            else:
                subprocess.Popen(["xdg-open", item.save_dir])

    def action_copy_url(self) -> None:
        sel = self._selected_items()
        if sel:
            self.clipboard_clear()
            self.clipboard_append(sel[0].url)

    def action_copy_filepath(self) -> None:
        sel = self._selected_items()
        if sel:
            self.clipboard_clear()
            self.clipboard_append(sel[0].full_path)

    def action_verify_checksum(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        path = sel[0].full_path
        if not os.path.isfile(path):
            messagebox.showwarning("File Not Found", f"File does not exist on disk:\n{path}", parent=self)
            return
        ChecksumDialog(self, path)

    def _on_ctrl_v(self, _event=None) -> None:
        if self.focus_get() is self.search_entry:
            return
        try:
            clip = self.clipboard_get().strip()
        except Exception:
            return
        lines = [ln.strip() for ln in clip.splitlines() if ln.strip().startswith(("http://", "https://"))]
        if len(lines) > 1:
            self.action_batch_download(initial_urls=lines)
        elif len(lines) == 1:
            self.action_add_url(initial_url=lines[0])

    def _on_ctrl_a(self, _event=None) -> None:
        if self.focus_get() is self.search_entry:
            return
        children = self.table.get_children()
        if children:
            self.table.selection_set(children)

    def action_properties(self) -> None:
        sel = self._selected_items()
        if not sel:
            return
        PropertiesDialog(
            self,
            sel[0],
            settings=self.settings,
            on_save=lambda it: (self.storage.update_download(it), self._refresh_table()),
            on_move=self._move_download_item,
        )

    def action_show_shortcuts(self) -> None:
        messagebox.showinfo(
            "Keyboard Shortcuts",
            "Ctrl+N   Add new download\n"
            "Ctrl+B   Add batch download\n"
            "Ctrl+V   Smart paste URL / batch from clipboard\n"
            "Ctrl+A   Select all downloads in current view\n"
            "Ctrl+F   Find in downloads list\n"
            "F3       Find next match\n"
            "F5       Refresh downloads table\n"
            "Del      Remove selected download(s)\n"
            "Double-Click   File Properties (or Progress Window while downloading)",
            parent=self,
        )

    def action_check_updates(self) -> None:
        if self._update_dialog is not None:
            try:
                if self._update_dialog.winfo_exists():
                    self._update_dialog.deiconify()
                    self._update_dialog.lift()
                    self._update_dialog.focus_force()
                    return
            except Exception:
                self._update_dialog = None
        self._check_updates_async(manual=True)

    def _cancel_checking_updates(self) -> None:
        self._checking_cancelled = True
        self._checking_dialog = None

    def _close_checking_dialog(self) -> None:
        dlg = self._checking_dialog
        self._checking_dialog = None
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.progress.stop()
                    dlg.destroy()
            except Exception:
                pass

    def _check_updates_async(self, manual: bool = False) -> None:
        if not manual:
            # Re-check periodically in case PIDM stays running in the tray across days.
            self.after(6 * 3600 * 1000, lambda: self._check_updates_async(manual=False))
            if not bool(self.settings.get("auto_check_updates", True)):
                return
            last_ts = float(self.settings.get("last_update_check") or 0.0)
            if last_ts > 0.0 and (time.time() - last_ts) < 24 * 3600:
                return

        if manual:
            self._checking_cancelled = False
            if self._checking_dialog is not None:
                try:
                    if self._checking_dialog.winfo_exists():
                        self._checking_dialog.lift()
                        self._checking_dialog.focus_force()
                        return
                except Exception:
                    self._checking_dialog = None
            if not self._update_check_inflight:
                self._checking_dialog = CheckingUpdatesDialog(
                    self, on_cancel=self._cancel_checking_updates
                )

        if self._update_check_inflight:
            return
        self._update_check_inflight = True
        started_at = time.monotonic()
        settings_snap = dict(self.settings)

        def _worker() -> None:
            info = check_for_app_update(settings=settings_snap)
            try:
                self.after(
                    0,
                    lambda res=info: self._on_update_check_done(
                        res, manual=manual, started_at=started_at
                    ),
                )
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="check-app-updates").start()

    def _on_update_check_done(
        self, info: dict, manual: bool = False, started_at: float = 0.0
    ) -> None:
        self._update_check_inflight = False
        if manual and self._checking_cancelled:
            self._close_checking_dialog()
            return

        if manual and started_at > 0.0:
            elapsed_ms = (time.monotonic() - started_at) * 1000.0
            if elapsed_ms < 700.0 and self._checking_dialog is not None:
                delay_ms = max(1, int(700.0 - elapsed_ms))
                self.after(
                    delay_ms,
                    lambda res=info: self._on_update_check_done(
                        res, manual=True, started_at=0.0
                    ),
                )
                return

        self._close_checking_dialog()

        if not info.get("ok"):
            if manual:
                err = str(info.get("error") or "Unable to reach GitHub Releases.")
                messagebox.showwarning(
                    "Check for Updates",
                    f"Could not check for updates right now.\n\nDetails: {err}",
                    parent=self,
                )
            return

        self.settings["last_update_check"] = time.time()
        self.storage.save_settings(self.settings)

        latest = str(info.get("latest_version") or APP_VERSION).strip()
        if not info.get("update_available"):
            if manual:
                messagebox.showinfo(
                    "Check for Updates",
                    f"You are running the latest version of {APP_NAME} (v{APP_VERSION}).\n\n"
                    f"Latest release on GitHub: v{latest}",
                    parent=self,
                )
            return

        skipped = str(self.settings.get("skip_update_version") or "").strip()
        if not manual and skipped and skipped == latest:
            return

        try:
            self.tray.show_notification(
                f"{APP_NAME} Update Available",
                f"Version v{latest} is ready to download and install.",
            )
        except Exception:
            pass

        self._show_update_dialog(info, allow_skip=not manual)

    def _skip_update_version(self, version: str) -> None:
        self.settings["skip_update_version"] = str(version or "").strip()
        self.storage.save_settings(self.settings)

    def _show_update_dialog(self, info: dict, allow_skip: bool = True) -> None:
        if self._update_dialog is not None:
            try:
                if self._update_dialog.winfo_exists():
                    self._update_dialog.deiconify()
                    self._update_dialog.lift()
                    self._update_dialog.focus_force()
                    return
            except Exception:
                self._update_dialog = None

        dlg = UpdateAvailableDialog(
            self,
            update_info=info,
            settings=self.settings,
            on_skip_version=self._skip_update_version,
            on_install_started=self._force_exit,
            allow_skip=allow_skip,
        )
        self._update_dialog = dlg
        dlg.bind("<Destroy>", lambda _e: self._on_update_dialog_closed(dlg), add="+")

    def _on_update_dialog_closed(self, dlg: object) -> None:
        if self._update_dialog is dlg:
            self._update_dialog = None

    def _cleanup_temp_updater(self) -> None:
        import tempfile

        base = os.path.join(
            tempfile.gettempdir(), "Polly_IT_Download_Manager_Setup_update.exe"
        )
        for p in (base, f"{base}.part"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Tray & Lifecycle
    # ------------------------------------------------------------------
    def _on_main_unmap(self, event: tk.Event) -> None:
        if event.widget is not self or self._exiting or self._tray_suppress_unmap:
            return
        if sys.platform == "win32" and self.settings.get("minimize_to_tray", True):
            self.after(20, self._check_minimize_to_tray)

    def _check_minimize_to_tray(self) -> None:
        if not self.winfo_exists() or self._exiting or self._tray_suppress_unmap:
            return
        try:
            if self.state() == "iconic" and self.settings.get("minimize_to_tray", True):
                self._tray_suppress_unmap = True
                self.withdraw()
                self.after(150, lambda: setattr(self, "_tray_suppress_unmap", False))
        except Exception:
            pass

    def _restore_from_tray(self) -> None:
        self._tray_suppress_unmap = True
        self.deiconify()
        try:
            self.state("normal")
        except Exception:
            pass
        self.lift()
        self.focus_force()
        for pw in list(self.progress_windows.values()):
            try:
                if pw.winfo_exists() and getattr(pw, "_hidden_to_tray", False):
                    pw._restore_win()
            except Exception:
                pass
        self.after(200, lambda: setattr(self, "_tray_suppress_unmap", False))

    def _tray_add_url(self) -> None:
        self._restore_from_tray()
        self.action_add_url()

    def _on_window_close(self) -> None:
        if not self._exiting and self.settings.get("close_to_tray", True) and sys.platform == "win32":
            self.withdraw()
            return
        self._force_exit()

    def _force_exit(self) -> None:
        self._exiting = True
        self.tray.stop()
        self.bridge.stop()
        self.engine.stop_all(list(self.downloads.values()))
        self.storage.close()
        self.destroy()


def _activate_existing_instance() -> bool:
    """If an instance is already listening on BRIDGE_PORT, bring it to front and return True."""
    try:
        import urllib.request

        req = urllib.request.Request(f"http://{BRIDGE_HOST}:{BRIDGE_PORT}/api/show", method="GET")
        with urllib.request.urlopen(req, timeout=0.6) as resp:
            return resp.status == 200
    except Exception:
        return False


def run_native_messaging_host() -> None:
    """Handle Chrome/Edge/Firefox Native Messaging requests so extensions know install state."""
    import json
    import struct

    try:
        raw_len = sys.stdin.buffer.read(4)
        if len(raw_len) < 4:
            return
        msg_len = struct.unpack("<I", raw_len)[0]
        raw_msg = sys.stdin.buffer.read(min(msg_len, 1024 * 64))
        req = json.loads(raw_msg.decode("utf-8") or "{}")
    except Exception:
        req = {}

    action = str(req.get("action") or "status")
    installed = bool(
        (not getattr(sys, "frozen", False)) or os.path.isfile(sys.executable)
    )
    if action == "launch" and installed and not _activate_existing_instance():
        try:
            subprocess.Popen(
                [sys.executable],
                cwd=str(Path(sys.executable).parent),
                env=clean_subprocess_env(),
            )
        except Exception:
            pass

    resp = json.dumps({"installed": installed, "version": APP_VERSION}).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(resp)))
    sys.stdout.buffer.write(resp)
    sys.stdout.buffer.flush()


def main() -> None:
    if "--native-host" in sys.argv or any(
        a.startswith("chrome-extension://") or a in ("pollyit-dlm@pollyit.local", "pollyit-dlm-self@pollyit.local")
        for a in sys.argv[1:]
    ):
        run_native_messaging_host()
        return
    if _activate_existing_instance():
        return
    app = PollyITDownloadManager(start_minimized=("--minimized" in sys.argv))
    app.mainloop()


if __name__ == "__main__":
    main()
