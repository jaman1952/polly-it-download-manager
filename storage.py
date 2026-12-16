"""SQLite and JSON persistence for Polly IT Download Manager."""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app_config import DB_PATH, DEFAULT_SETTINGS, SETTINGS_PATH, categorize_filename, ensure_dirs


@dataclass
class DownloadItem:
    id: int | None
    url: str
    filename: str
    save_dir: str
    category: str
    total_size: int = 0
    downloaded_size: int = 0
    status: str = "Queued"  # Downloading, Paused, Complete, Queued, Error
    speed: float = 0.0
    eta: float | None = None
    in_queue: bool = True
    queue_name: str = "Main download queue"
    queue_order: int = 0
    connections: int = 8
    last_try: str = ""
    error_message: str = ""
    supports_range: bool = True
    segments: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    format_spec: str = ""
    description: str = ""
    referer: str = ""
    auth_user: str = ""
    auth_pass: str = ""
    cookies: str = ""
    speed_limit_kbps: int = 0
    open_on_complete: bool = False
    shutdown_on_complete: bool = False
    hangup_on_complete: bool = False
    etag: str = ""
    last_modified: str = ""
    elapsed_seconds: float = 0.0
    # Transient UI state during multi-part file rebuilding/merging (not persisted in SQLite)
    merge_pct: float = -1.0
    merge_done_bytes: int = 0
    merge_total_bytes: int = 0

    @property
    def full_path(self) -> str:
        import os

        return os.path.join(self.save_dir, self.filename)

    @property
    def progress_pct(self) -> float:
        if self.total_size <= 0:
            return 100.0 if self.status == "Complete" else 0.0
        return min(100.0, (self.downloaded_size / self.total_size) * 100.0)


@dataclass
class GrabberProject:
    id: int | None
    name: str
    start_url: str
    template: str = "All Downloadable Files"
    depth: int = 1
    max_pages: int = 25
    filter_mode: str = "All Downloadable Files"
    custom_exts: str = ".pdf, .zip, .mp4"
    exclude_patterns: str = ""
    same_domain: bool = True
    preserve_structure: bool = False
    save_dir: str = ""
    auth_user: str = ""
    auth_pass: str = ""
    urls: list[str] = field(default_factory=list)
    last_run: str = ""


class StorageManager:
    """Thread-safe SQLite + JSON storage for downloads, grabber projects, and settings."""

    def __init__(self) -> None:
        ensure_dirs()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA temp_store=MEMORY")
            self._conn.execute("PRAGMA cache_size=-4000")
            self._conn.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    save_dir TEXT NOT NULL,
                    category TEXT NOT NULL,
                    total_size INTEGER DEFAULT 0,
                    downloaded_size INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'Paused',
                    in_queue INTEGER DEFAULT 1,
                    queue_name TEXT DEFAULT 'Main download queue',
                    queue_order INTEGER DEFAULT 0,
                    connections INTEGER DEFAULT 8,
                    last_try TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    supports_range INTEGER DEFAULT 1,
                    segments_json TEXT DEFAULT '[]',
                    created_at REAL DEFAULT 0,
                    format_spec TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    referer TEXT DEFAULT '',
                    auth_user TEXT DEFAULT '',
                    auth_pass TEXT DEFAULT '',
                    cookies TEXT DEFAULT '',
                    speed_limit_kbps INTEGER DEFAULT 0,
                    etag TEXT DEFAULT '',
                    last_modified TEXT DEFAULT ''
                )
                """
            )
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(downloads)").fetchall()}
            migrations = [
                ("format_spec", "TEXT DEFAULT ''"),
                ("queue_name", "TEXT DEFAULT 'Main download queue'"),
                ("queue_order", "INTEGER DEFAULT 0"),
                ("description", "TEXT DEFAULT ''"),
                ("referer", "TEXT DEFAULT ''"),
                ("auth_user", "TEXT DEFAULT ''"),
                ("auth_pass", "TEXT DEFAULT ''"),
                ("cookies", "TEXT DEFAULT ''"),
                ("speed_limit_kbps", "INTEGER DEFAULT 0"),
                ("etag", "TEXT DEFAULT ''"),
                ("last_modified", "TEXT DEFAULT ''"),
            ]
            for col_name, col_def in migrations:
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE downloads ADD COLUMN {col_name} {col_def}")

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS grabber_projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    start_url TEXT NOT NULL,
                    template TEXT DEFAULT 'All Downloadable Files',
                    depth INTEGER DEFAULT 1,
                    max_pages INTEGER DEFAULT 25,
                    filter_mode TEXT DEFAULT 'All Downloadable Files',
                    custom_exts TEXT DEFAULT '',
                    exclude_patterns TEXT DEFAULT '',
                    same_domain INTEGER DEFAULT 1,
                    preserve_structure INTEGER DEFAULT 0,
                    save_dir TEXT DEFAULT '',
                    auth_user TEXT DEFAULT '',
                    auth_pass TEXT DEFAULT '',
                    urls_json TEXT DEFAULT '[]',
                    last_run TEXT DEFAULT ''
                )
                """
            )
            self._conn.commit()

    def load_settings(self) -> dict[str, Any]:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    for k, v in saved.items():
                        if k == "sound_events" and isinstance(v, dict):
                            merged = copy.deepcopy(DEFAULT_SETTINGS["sound_events"])
                            for ev, ev_cfg in v.items():
                                if isinstance(ev_cfg, dict):
                                    merged[ev] = ev_cfg
                            settings["sound_events"] = merged
                        else:
                            settings[k] = v
            except Exception:
                pass
        # Backwards compatibility: sync legacy proxy_enabled/proxy_url with proxy_mode
        if settings.get("proxy_enabled") and settings.get("proxy_mode") == "none":
            settings["proxy_mode"] = "manual"
        if not settings.get("queues"):
            settings["queues"] = copy.deepcopy(DEFAULT_SETTINGS["queues"])
        return settings

    def save_settings(self, settings: dict[str, Any]) -> None:
        with self._lock:
            ensure_dirs(settings)
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=2)

    def add_download(self, item: DownloadItem) -> DownloadItem:
        if not item.last_try:
            item.last_try = datetime.now().strftime("%b %d")
        if not item.category:
            item.category = categorize_filename(item.filename)
        if not item.queue_name:
            item.queue_name = "Main download queue"
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO downloads (
                    url, filename, save_dir, category, total_size, downloaded_size,
                    status, in_queue, queue_name, queue_order, connections, last_try,
                    error_message, supports_range, segments_json, created_at, format_spec,
                    description, referer, auth_user, auth_pass, cookies,
                    speed_limit_kbps, etag, last_modified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.url,
                    item.filename,
                    item.save_dir,
                    item.category,
                    item.total_size,
                    item.downloaded_size,
                    item.status,
                    1 if item.in_queue else 0,
                    item.queue_name,
                    item.queue_order,
                    item.connections,
                    item.last_try,
                    item.error_message,
                    1 if item.supports_range else 0,
                    json.dumps(item.segments),
                    item.created_at,
                    item.format_spec,
                    item.description,
                    item.referer,
                    item.auth_user,
                    item.auth_pass,
                    item.cookies,
                    item.speed_limit_kbps,
                    item.etag,
                    item.last_modified,
                ),
            )
            item.id = cur.lastrowid
            if item.queue_order == 0 and item.id is not None:
                item.queue_order = item.id
                self._conn.execute("UPDATE downloads SET queue_order = ? WHERE id = ?", (item.queue_order, item.id))
            self._conn.commit()
        return item

    def update_download(self, item: DownloadItem) -> None:
        if item.id is None:
            return
        with self._lock:
            self._conn.execute(
                """
                UPDATE downloads SET
                    url = ?, filename = ?, save_dir = ?, category = ?,
                    total_size = ?, downloaded_size = ?, status = ?,
                    in_queue = ?, queue_name = ?, queue_order = ?, connections = ?,
                    last_try = ?, error_message = ?, supports_range = ?,
                    segments_json = ?, created_at = ?, format_spec = ?, description = ?,
                    referer = ?, auth_user = ?, auth_pass = ?, cookies = ?,
                    speed_limit_kbps = ?, etag = ?, last_modified = ?
                WHERE id = ?
                """,
                (
                    item.url,
                    item.filename,
                    item.save_dir,
                    item.category,
                    item.total_size,
                    item.downloaded_size,
                    item.status,
                    1 if item.in_queue else 0,
                    item.queue_name,
                    item.queue_order,
                    item.connections,
                    item.last_try,
                    item.error_message,
                    1 if item.supports_range else 0,
                    json.dumps(item.segments),
                    item.created_at,
                    item.format_spec,
                    item.description,
                    item.referer,
                    item.auth_user,
                    item.auth_pass,
                    item.cookies,
                    item.speed_limit_kbps,
                    item.etag,
                    item.last_modified,
                    item.id,
                ),
            )
            self._conn.commit()

    def delete_download(self, download_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads WHERE id = ?", (download_id,))
            self._conn.commit()

    def delete_completed(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads WHERE status = 'Complete'")
            self._conn.commit()

    def get_all_downloads(self) -> list[DownloadItem]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM downloads ORDER BY COALESCE(created_at, 0) DESC, id DESC").fetchall()
        items: list[DownloadItem] = []
        for row in rows:
            keys = set(row.keys())
            status = row["status"]
            if status == "Downloading":
                status = "Paused"
            try:
                segments = json.loads(row["segments_json"] or "[]")
            except Exception:
                segments = []
            cat = row["category"]
            if cat == "Other":
                cat = "General"
            items.append(
                DownloadItem(
                    id=row["id"],
                    url=row["url"],
                    filename=row["filename"],
                    save_dir=row["save_dir"],
                    category=cat,
                    total_size=row["total_size"],
                    downloaded_size=row["downloaded_size"],
                    status=status,
                    in_queue=bool(row["in_queue"]),
                    queue_name=(row["queue_name"] if "queue_name" in keys and row["queue_name"] else "Main download queue"),
                    queue_order=int(row["queue_order"]) if "queue_order" in keys and row["queue_order"] else int(row["id"]),
                    connections=row["connections"],
                    last_try=row["last_try"],
                    error_message=row["error_message"],
                    supports_range=bool(row["supports_range"]),
                    segments=segments,
                    created_at=row["created_at"],
                    format_spec=row["format_spec"] if "format_spec" in keys else "",
                    description=row["description"] if "description" in keys else "",
                    referer=row["referer"] if "referer" in keys else "",
                    auth_user=row["auth_user"] if "auth_user" in keys else "",
                    auth_pass=row["auth_pass"] if "auth_pass" in keys else "",
                    cookies=row["cookies"] if "cookies" in keys else "",
                    speed_limit_kbps=int(row["speed_limit_kbps"]) if "speed_limit_kbps" in keys and row["speed_limit_kbps"] else 0,
                    etag=row["etag"] if "etag" in keys else "",
                    last_modified=row["last_modified"] if "last_modified" in keys else "",
                )
            )
        return items

    # ------------------------------------------------------------------
    # Grabber Projects
    # ------------------------------------------------------------------
    def get_grabber_projects(self) -> list[GrabberProject]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM grabber_projects ORDER BY id DESC").fetchall()
        out: list[GrabberProject] = []
        for r in rows:
            try:
                urls = json.loads(r["urls_json"] or "[]")
            except Exception:
                urls = []
            out.append(
                GrabberProject(
                    id=r["id"],
                    name=r["name"],
                    start_url=r["start_url"],
                    template=r["template"],
                    depth=r["depth"],
                    max_pages=r["max_pages"],
                    filter_mode=r["filter_mode"],
                    custom_exts=r["custom_exts"],
                    exclude_patterns=r["exclude_patterns"],
                    same_domain=bool(r["same_domain"]),
                    preserve_structure=bool(r["preserve_structure"]),
                    save_dir=r["save_dir"],
                    auth_user=r["auth_user"],
                    auth_pass=r["auth_pass"],
                    urls=urls,
                    last_run=r["last_run"],
                )
            )
        return out

    def save_grabber_project(self, proj: GrabberProject) -> GrabberProject:
        with self._lock:
            if proj.id is None:
                cur = self._conn.execute(
                    """
                    INSERT INTO grabber_projects (
                        name, start_url, template, depth, max_pages, filter_mode,
                        custom_exts, exclude_patterns, same_domain, preserve_structure,
                        save_dir, auth_user, auth_pass, urls_json, last_run
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        proj.name,
                        proj.start_url,
                        proj.template,
                        proj.depth,
                        proj.max_pages,
                        proj.filter_mode,
                        proj.custom_exts,
                        proj.exclude_patterns,
                        1 if proj.same_domain else 0,
                        1 if proj.preserve_structure else 0,
                        proj.save_dir,
                        proj.auth_user,
                        proj.auth_pass,
                        json.dumps(proj.urls),
                        proj.last_run,
                    ),
                )
                proj.id = cur.lastrowid
            else:
                self._conn.execute(
                    """
                    UPDATE grabber_projects SET
                        name = ?, start_url = ?, template = ?, depth = ?, max_pages = ?,
                        filter_mode = ?, custom_exts = ?, exclude_patterns = ?,
                        same_domain = ?, preserve_structure = ?, save_dir = ?,
                        auth_user = ?, auth_pass = ?, urls_json = ?, last_run = ?
                    WHERE id = ?
                    """,
                    (
                        proj.name,
                        proj.start_url,
                        proj.template,
                        proj.depth,
                        proj.max_pages,
                        proj.filter_mode,
                        proj.custom_exts,
                        proj.exclude_patterns,
                        1 if proj.same_domain else 0,
                        1 if proj.preserve_structure else 0,
                        proj.save_dir,
                        proj.auth_user,
                        proj.auth_pass,
                        json.dumps(proj.urls),
                        proj.last_run,
                        proj.id,
                    ),
                )
            self._conn.commit()
        return proj

    def delete_grabber_project(self, project_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM grabber_projects WHERE id = ?", (project_id,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
