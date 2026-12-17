"""Local HTTP Bridge Server for Browser Extension Integration and Single-Instance Activation."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from app_config import APP_NAME, APP_VERSION, BRIDGE_HOST, BRIDGE_PORT, DATA_DIR, TEMP_DIR
from downloader import (
    _prewarm_ytdlp_stream_cache,
    get_video_formats,
    is_video_page_url,
    save_browser_cookies_netscape,
    stage_extension_cookies_fast,
)

_MIME_EXT_MAP = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/x-rar-compressed": ".rar",
    "application/vnd.rar": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/gzip": ".gz",
    "application/json": ".json",
    "text/csv": ".csv",
    "application/csv": ".csv",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/octet-stream": ".bin",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "video/x-flv": ".flv",
    "video/mp2t": ".ts",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".weba",
}


def _resolve_blob_filename(raw_name: str, mime: str, source_url: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (raw_name or "").strip()).strip(". ")
    mime_base = (mime or "").split(";")[0].strip().lower()
    ext = _MIME_EXT_MAP.get(mime_base) or (mimetypes.guess_extension(mime_base) if mime_base else "") or ""
    if ext == ".jpe":
        ext = ".jpg"
    if not clean:
        clean = "downloaded_file"
    # Replace bare UUID filenames when MIME gives a real document/archive extension
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", clean, re.I) and ext:
        clean = "document"
    stem, cur_ext = os.path.splitext(clean)
    if not cur_ext and ext:
        clean = f"{stem}{ext}"
    return clean[:180]


class BrowserBridgeServer:
    """Runs a local 127.0.0.1 HTTP API so the Chrome/Edge extension can send downloads and query status."""

    def __init__(
        self,
        on_add_url: Callable[[dict], None],
        on_add_batch: Callable[[list[str]], None],
        get_settings: Callable[[], dict] | None = None,
        on_show_window: Callable[[], None] | None = None,
        get_status: Callable[[], dict] | None = None,
    ) -> None:
        self.on_add_url = on_add_url
        self.on_add_batch = on_add_batch
        self.get_settings = get_settings
        self.on_show_window = on_show_window
        self.get_status = get_status
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.running = False
        self._uninstalling = False

    def start(self) -> bool:
        if self.running:
            return True
        outer = self

        class BridgeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename, X-Mime, X-Referrer, X-Source-Url")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._send_json(204, {})

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/api/ping":
                    self._send_json(200, {
                        "status": "uninstalling" if outer._uninstalling else "ok",
                        "installed": not outer._uninstalling,
                        "app": APP_NAME,
                        "version": APP_VERSION,
                    })
                elif parsed.path == "/api/uninstall_notify":
                    outer._uninstalling = True
                    self._send_json(200, {"status": "uninstalling", "installed": False})
                elif parsed.path == "/api/status":
                    payload = outer.get_status() if outer.get_status else {"active": [], "total": 0}
                    self._send_json(200, payload)
                elif parsed.path == "/api/show":
                    if outer.on_show_window:
                        outer.on_show_window()
                    self._send_json(200, {"status": "shown"})
                elif parsed.path == "/api/config":
                    s = outer.get_settings() if outer.get_settings else {}
                    self._send_json(200, {
                        "installed": not outer._uninstalling,
                        "file_types": s.get("file_types", ""),
                        "excluded_sites": s.get("excluded_sites", ""),
                        "intercept_all_downloads": bool(s.get("intercept_all_downloads", True)),
                        "first_priority_capture": bool(s.get("first_priority_capture", True)),
                        "force_download_key": s.get("force_download_key", "Alt"),
                        "prevent_download_key": s.get("prevent_download_key", "Ctrl"),
                        "panel_enabled": bool(s.get("panel_enabled", True)),
                        "panel_min_size_kb": int(s.get("panel_min_size_kb", 100)),
                        "panel_extensions": s.get("panel_extensions", ""),
                        "panel_excluded_sites": s.get("panel_excluded_sites", ""),
                    })
                elif parsed.path == "/api/video_formats":
                    qs = urllib.parse.parse_qs(parsed.query)
                    url = (qs.get("url") or [""])[0].strip()
                    if not url.startswith(("http://", "https://")):
                        self._send_json(400, {"error": "Invalid URL"})
                        return
                    info = get_video_formats(url)
                    self._send_json(200, info)
                else:
                    self._send_json(404, {"error": "Not found"})

            def do_POST(self):
                parsed_path = urllib.parse.urlparse(self.path).path
                if parsed_path == "/api/show":
                    if outer.on_show_window:
                        outer.on_show_window()
                    self._send_json(200, {"status": "shown"})
                    return
                if parsed_path == "/api/uninstall_notify":
                    outer._uninstalling = True
                    self._send_json(200, {"status": "uninstalling", "installed": False})
                    return
                if parsed_path == "/api/blob_download":
                    length = int(self.headers.get("Content-Length") or 0)
                    if length <= 0 or length > 200 * 1024 * 1024:
                        self._send_json(400, {"error": "Invalid blob content length"})
                        return
                    raw_name = urllib.parse.unquote(self.headers.get("X-Filename") or "")
                    mime = (self.headers.get("X-Mime") or "").strip()
                    referrer = urllib.parse.unquote(self.headers.get("X-Referrer") or "")
                    source_url = urllib.parse.unquote(self.headers.get("X-Source-Url") or "") or "blob://captured"
                    fname = _resolve_blob_filename(raw_name, mime, source_url)

                    stage_dir = TEMP_DIR if TEMP_DIR else (DATA_DIR / "temp")
                    stage_dir.mkdir(parents=True, exist_ok=True)
                    stage_path = stage_dir / f"blob_{uuid.uuid4().hex[:12]}.stage"
                    remaining = length
                    total_written = 0
                    try:
                        with open(stage_path, "wb") as out_f:
                            while remaining > 0:
                                chunk = self.rfile.read(min(262144, remaining))
                                if not chunk:
                                    break
                                out_f.write(chunk)
                                remaining -= len(chunk)
                                total_written += len(chunk)
                    except Exception as exc:
                        try:
                            stage_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        self._send_json(500, {"error": str(exc)})
                        return

                    if total_written <= 0:
                        try:
                            stage_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        self._send_json(400, {"error": "Empty blob payload"})
                        return

                    outer.on_add_url({
                        "url": source_url,
                        "filename": fname,
                        "referrer": referrer,
                        "format_spec": "__STAGE__" + json.dumps({"path": str(stage_path), "size": total_written}),
                        "start_now": True,
                    })
                    self._send_json(200, {"status": "queued", "filename": fname, "size": total_written})
                    return

                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"error": "Invalid JSON"})
                    return

                if self.path == "/api/cookies":
                    cookies_txt = str(data.get("cookies_txt") or "")
                    saved = save_browser_cookies_netscape(cookies_txt)
                    self._send_json(200, {"status": "ok" if saved else "empty"})
                elif self.path == "/api/video_formats":
                    url = str(data.get("url") or "").strip()
                    page_url = str(data.get("page_url") or "").strip()
                    media_src = str(data.get("media_src") or "").strip()
                    effective_url = url if url.startswith(("http://", "https://")) else page_url
                    if not effective_url.startswith(("http://", "https://")):
                        self._send_json(400, {"error": "Invalid URL"})
                        return
                    if data.get("cookies_txt"):
                        stage_extension_cookies_fast(str(data["cookies_txt"]))
                    info = get_video_formats(
                        effective_url,
                        page_data=data.get("page_data"),
                        sniffed_streams=data.get("sniffed_streams"),
                        page_url=page_url,
                        page_title=str(data.get("page_title") or ""),
                        media_src=media_src,
                        blob_meta=data.get("blob_meta"),
                        is_warmup=bool(data.get("is_warmup")),
                    )
                    self._send_json(200, info)
                elif self.path == "/api/add":
                    url = (data.get("url") or "").strip()
                    if not url.startswith(("http://", "https://")):
                        self._send_json(400, {"error": "Invalid URL"})
                        return
                    if data.get("cookies_txt"):
                        stage_extension_cookies_fast(str(data["cookies_txt"]))
                    fmt_spec = str(data.get("format_spec") or "")
                    if is_video_page_url(url) and not fmt_spec.startswith(("__DIRECT__", "__STAGE__")):
                        _prewarm_ytdlp_stream_cache(url)
                    outer.on_add_url(data)
                    self._send_json(200, {"status": "queued", "url": url})
                elif self.path == "/api/add_batch":
                    urls = [
                        u.strip()
                        for u in (data.get("urls") or [])
                        if isinstance(u, str) and u.strip().startswith(("http://", "https://"))
                    ]
                    if not urls:
                        self._send_json(400, {"error": "No valid URLs"})
                        return
                    outer.on_add_batch(urls)
                    self._send_json(200, {"status": "queued", "count": len(urls)})
                else:
                    self._send_json(404, {"error": "Not found"})

        try:
            self._server = ThreadingHTTPServer((BRIDGE_HOST, BRIDGE_PORT), BridgeHandler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            self.running = True
            return True
        except OSError:
            self.running = False
            return False

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        self.running = False
