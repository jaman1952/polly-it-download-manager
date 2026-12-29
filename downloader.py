"""Multi-threaded segmented HTTP/HTTPS & yt-dlp download engine."""

from __future__ import annotations

import copy
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests

from app_config import (
    APP_VERSION,
    BASE_DIR,
    DATA_DIR,
    GITHUB_RELEASES_API,
    GITHUB_RELEASES_WEB,
    GITHUB_REPO,
    RESOURCE_DIR,
    categorize_filename,
    get_temp_dir,
    play_sound_event,
)
from storage import DownloadItem, StorageManager

VIDEO_PAGE_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "dailymotion.com",
    "twitch.tv",
    "tiktok.com",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "twitter.com",
    "x.com",
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def is_video_page_url(url: str) -> bool:
    """Return True if URL belongs to a known video platform (handled via yt-dlp)."""
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return any(domain in host for domain in VIDEO_PAGE_DOMAINS)
    except Exception:
        return False


_MEDIA_MIME_TO_EXT: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "video/x-flv": ".flv",
    "video/mp2t": ".ts",
    "video/3gpp": ".3gp",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".weba",
    "application/vnd.apple.mpegurl": ".m3u8",
    "application/x-mpegurl": ".m3u8",
    "audio/mpegurl": ".m3u8",
    "application/dash+xml": ".mpd",
}

_DIRECT_MEDIA_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".flv", ".mp3", ".m4a", ".ogg", ".wav", ".aac", ".opus")
_STREAM_MANIFEST_EXTS = (".m3u8", ".mpd")


def _ext_from_mime(mime: str) -> str:
    """Return dotted file extension for a MIME type if recognized."""
    base = (mime or "").split(";")[0].strip().lower()
    if not base:
        return ""
    if base in _MEDIA_MIME_TO_EXT:
        return _MEDIA_MIME_TO_EXT[base]
    import mimetypes
    guessed = mimetypes.guess_extension(base) or ""
    if guessed == ".jpe":
        return ".jpg"
    return guessed


_GENERIC_MEDIA_STEMS = {
    "downloaded_file",
    "video",
    "videoplayback",
    "media",
    "master",
    "index",
    "playlist",
    "stream",
    "streams",
    "manifest",
    "chunklist",
    "file",
    "download",
    "export",
    "watch",
    "play",
    "embed",
    "player",
    "output",
    "clip",
    "source",
    "hd",
    "sd",
    "fhd",
    "uhd",
    "4k",
    "2160p",
    "1440p",
    "1080p",
    "720p",
    "480p",
    "360p",
    "240p",
    "audio",
}


def _is_generic_media_stem(stem: str) -> bool:
    """Return True if filename stem is a generic/meaningless placeholder rather than a real title."""
    s = (stem or "").strip().lower()
    if not s or len(s) <= 2:
        return True
    if s in _GENERIC_MEDIA_STEMS:
        return True
    if re.fullmatch(r"[\d_-]+", s):
        return True
    if re.fullmatch(r"[0-9a-f]{12,}", s):
        return True
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", s):
        return True
    if re.fullmatch(r"(?:index|master|playlist|chunklist|seg|segment|part|vid|v)[_-]?\d*", s):
        return True
    return False


def _parse_content_disposition(cd: str) -> str:
    """Extract clean decoded filename from a Content-Disposition header value (handles unquoted spaces)."""
    if not cd:
        return ""
    match_star = re.search(
        r"filename\*\s*=\s*(?:[a-zA-Z0-9_-]+''[^'\"]*''|[a-zA-Z0-9_-]+'')?([^;]+)",
        cd,
        re.IGNORECASE,
    )
    if match_star:
        raw = match_star.group(1).strip().strip('"\'').strip()
        if raw:
            return urllib.parse.unquote(raw)
    match = re.search(
        r"""filename\s*=\s*(?:"([^"]+)"|'([^']+)'|([^;]+))""",
        cd,
        re.IGNORECASE,
    )
    if match:
        raw = (match.group(1) or match.group(2) or match.group(3) or "").strip().strip('"\'').strip()
        if raw:
            return urllib.parse.unquote(raw)
    return ""


def _extract_query_filename(url: str) -> tuple[str, bool]:
    """Return (filename_candidate, is_explicit) from signed URL query parameters."""
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    except Exception:
        return "", False

    for key in (
        "response-content-disposition",
        "rscd",
        "content-disposition",
    ):
        vals = qs.get(key)
        if vals:
            cd_name = _parse_content_disposition(urllib.parse.unquote_plus(vals[0]))
            if cd_name:
                return cd_name, True

    for key in ("filename", "file", "name", "download", "dn", "attname"):
        vals = qs.get(key)
        if vals:
            cand = os.path.basename(urllib.parse.unquote_plus(vals[0]).strip().strip('"\''))
            if cand:
                return cand, True

    for key in ("title",):
        vals = qs.get(key)
        if vals:
            cand = urllib.parse.unquote_plus(vals[0]).strip().strip('"\'')
            if cand and not _is_generic_media_stem(cand):
                return cand, False
    return "", False


def extract_filename_from_headers_or_url(headers: dict, url: str) -> str:
    """Determine a clean filename from Content-Disposition, query params, URL path, or Content-Type."""
    cd = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    ctype = headers.get("Content-Type") or headers.get("content-type") or ""
    media_ext = _MEDIA_MIME_TO_EXT.get(ctype.split(";")[0].strip().lower(), "")

    name_cand = _parse_content_disposition(cd)
    if name_cand:
        name_cand = re.sub(r"^[a-zA-Z0-9._-]+'[a-zA-Z0-9_-]*'", "", name_cand)
    if not name_cand:
        q_cand, _ = _extract_query_filename(url)
        if q_cand:
            name_cand = q_cand

    if not name_cand:
        parsed = urllib.parse.urlparse(url)
        path_name = urllib.parse.unquote(os.path.basename(parsed.path))
        if path_name:
            name_cand = path_name

    clean = _sanitize_filename(name_cand) if name_cand else ("video" + media_ext if media_ext else "downloaded_file")
    doc_ext = media_ext or _ext_from_mime(ctype)
    _SAFE_MIME_EXTS = {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".csv", ".rtf", ".odt", ".ods", ".odp", ".epub",
        ".zip", ".rar", ".7z", ".gz", ".tar", ".xz",
        ".exe", ".msi", ".apk", ".png", ".jpg", ".webp", ".svg",
    }
    if media_ext or doc_ext in _SAFE_MIME_EXTS:
        stem, cur_ext = os.path.splitext(clean)
        if not cur_ext or cur_ext.lower() in (".php", ".asp", ".aspx", ".jsp", ".bin", ".cgi", ".do", ".action"):
            clean = f"{stem or 'downloaded_file'}{doc_ext}"
    return clean


def _sanitize_filename(name: str, max_len: int = 150) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip().rstrip(" .")
    if max_len > 16 and len(cleaned) > max_len:
        stem, ext = os.path.splitext(cleaned)
        if ext and len(ext) <= 16:
            keep = max(8, max_len - len(ext))
            cleaned = stem[:keep].rstrip(" ._") + ext
        else:
            cleaned = cleaned[:max_len].rstrip(" ._")
    return cleaned or "downloaded_file"


def unique_filepath(directory: str, filename: str) -> str:
    """Return a non-colliding file path in directory within Windows path limits."""
    os.makedirs(directory, exist_ok=True)
    safe_name = _sanitize_filename(filename, max_len=160)
    if sys.platform == "win32":
        max_name_len = max(24, min(160, 240 - len(directory) - 1))
        if len(safe_name) > max_name_len:
            safe_name = _sanitize_filename(safe_name, max_len=max_name_len)
    candidate = os.path.join(directory, safe_name)
    if not os.path.exists(candidate):
        return candidate
    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix
    idx = 1
    while True:
        tag = f"_{idx}"
        trim_stem = stem[: max(8, len(stem) - len(tag))] if len(stem) + len(tag) + len(suffix) > 160 else stem
        candidate = os.path.join(directory, f"{trim_stem}{tag}{suffix}")
        if not os.path.exists(candidate):
            return candidate
        idx += 1


_FFMPEG_INSTALL_LOCK = threading.Lock()


def _user_ffmpeg_path() -> Path:
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    return DATA_DIR / "bin" / exe_name


def find_ffmpeg() -> str | None:
    """Locate ffmpeg executable on PATH, bundled alongside app, user cache, or imageio-ffmpeg."""
    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        return which_ffmpeg
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    for root in (BASE_DIR, RESOURCE_DIR):
        for candidate in (root / exe_name, root / "bin" / exe_name):
            if candidate.is_file():
                return str(candidate)
    user_ff = _user_ffmpeg_path()
    if user_ff.is_file() and user_ff.stat().st_size > 1_000_000:
        return str(user_ff)
    try:
        import imageio_ffmpeg

        ff = imageio_ffmpeg.get_ffmpeg_exe()
        if ff and os.path.isfile(ff):
            return ff
    except Exception:
        pass
    return None


def ensure_ffmpeg(status_cb: Callable[[str], None] | None = None) -> str | None:
    """Return path to ffmpeg, auto-downloading the official win_amd64 wheel binary once on demand."""
    existing = find_ffmpeg()
    if existing:
        return existing
    if sys.platform != "win32":
        return None
    with _FFMPEG_INSTALL_LOCK:
        existing = find_ffmpeg()
        if existing:
            return existing
        import json
        import zipfile
        try:
            if status_cb:
                status_cb("Fetching media merger info (first HD video only)...")
            meta_req = urllib.request.Request(
                "https://pypi.org/pypi/imageio-ffmpeg/json",
                headers={"User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(meta_req, timeout=15) as resp:
                meta = json.loads(resp.read().decode("utf-8", errors="ignore"))
            whl_url = None
            for u in meta.get("urls", []):
                fn = str(u.get("filename") or "").lower()
                if fn.endswith(".whl") and "win_amd64" in fn:
                    whl_url = str(u.get("url") or "")
                    break
            if not whl_url:
                return None

            dest_bin = _user_ffmpeg_path()
            dest_bin.parent.mkdir(parents=True, exist_ok=True)
            tmp_whl = dest_bin.parent / "imageio_ffmpeg.whl.tmp"
            tmp_exe = dest_bin.with_suffix(".exe.tmp")

            dl_req = urllib.request.Request(whl_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(dl_req, timeout=120) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with open(tmp_whl, "wb") as out_f:
                    while True:
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        done += len(chunk)
                        if status_cb and total > 0:
                            pct = int(done * 100 / total)
                            status_cb(f"Downloading FFmpeg HD merger... {pct}%")

            if status_cb:
                status_cb("Extracting FFmpeg HD merger...")
            with zipfile.ZipFile(tmp_whl, "r") as zf:
                member = next(
                    (m for m in zf.namelist() if m.lower().endswith(".exe") and "ffmpeg" in m.lower()),
                    None,
                )
                if not member:
                    return None
                with zf.open(member, "r") as src_f, open(tmp_exe, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f, length=524288)
            os.replace(tmp_exe, dest_bin)
            try:
                tmp_whl.unlink(missing_ok=True)
            except OSError:
                pass
            return str(dest_bin) if dest_bin.is_file() else None
        except Exception:
            for leftover in (_user_ffmpeg_path().parent / "imageio_ffmpeg.whl.tmp", _user_ffmpeg_path().with_suffix(".exe.tmp")):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            return None


def find_js_runtime() -> tuple[str, str] | None:
    """Locate a JavaScript runtime supported by yt-dlp EJS, preferring fast JIT runtimes first."""
    for rt_name, exe in (("deno", "deno"), ("node", "node"), ("bun", "bun")):
        found = shutil.which(exe)
        if found:
            return (rt_name, found)
    qjs_names = ("qjs.exe", "qjs") if sys.platform == "win32" else ("qjs",)
    for root in (BASE_DIR, RESOURCE_DIR):
        for name in qjs_names:
            for candidate in (root / "bin" / name, root / name):
                if candidate.is_file():
                    return ("quickjs", str(candidate))
    found_qjs = shutil.which("qjs")
    if found_qjs:
        return ("quickjs", found_qjs)
    return None


BROWSER_COOKIES_FILE = DATA_DIR / "browser_cookies.txt"
_COOKIES_WRITE_LOCK = threading.Lock()


def save_browser_cookies_netscape(netscape_text: str) -> str | None:
    """Persist and merge Netscape-formatted cookies exported by the browser extension."""
    text = (netscape_text or "").strip()
    if not text:
        return None
    with _COOKIES_WRITE_LOCK:
        try:
            merged: dict[tuple[str, str, str], str] = {}
            if BROWSER_COOKIES_FILE.is_file():
                try:
                    for old_line in BROWSER_COOKIES_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                        s = old_line.strip()
                        if not s or s.startswith("#"):
                            continue
                        parts = old_line.split("\t")
                        if len(parts) >= 7:
                            merged[(parts[0], parts[2], parts[5])] = old_line
                except Exception:
                    pass
            for line in text.splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    merged[(parts[0], parts[2], parts[5])] = line
            if not merged:
                return None
            # Keep newest entries bounded so the cookie jar stays lean and fast
            items = list(merged.values())[-4000:]
            out_text = "# Netscape HTTP Cookie File\n" + "\n".join(items) + "\n"
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            old_text = ""
            if BROWSER_COOKIES_FILE.is_file():
                try:
                    old_text = BROWSER_COOKIES_FILE.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    old_text = ""
            if old_text != out_text:
                tmp = BROWSER_COOKIES_FILE.with_suffix(".tmp")
                tmp.write_text(out_text, encoding="utf-8")
                os.replace(tmp, BROWSER_COOKIES_FILE)
                global _YT_BAD_COOKIEFILE_MTIME
                _YT_BAD_COOKIEFILE_MTIME = 0.0
            return str(BROWSER_COOKIES_FILE)
        except Exception:
            return None


_COOKIE_JAR_LOCK = threading.Lock()
_COOKIE_JAR_CACHE: tuple[str, int, int, list] | None = None
_MEM_COOKIES_DIGEST: bytes | None = None
_MEM_COOKIES_LIST: list = []
_MEM_COOKIES_MAP: dict[tuple[str, str, str], Any] = {}


def _load_disk_cookies_list() -> list:
    """Load persisted Netscape cookies from disk with mtime/size caching."""
    global _COOKIE_JAR_CACHE
    import http.cookiejar

    cookiefile = get_browser_cookiefile()
    if not cookiefile:
        return []
    st = os.stat(cookiefile)
    sig = (cookiefile, int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))), int(st.st_size))
    with _COOKIE_JAR_LOCK:
        if _COOKIE_JAR_CACHE and _COOKIE_JAR_CACHE[:3] == sig:
            return list(_COOKIE_JAR_CACHE[3])
    jar = http.cookiejar.MozillaCookieJar(cookiefile)
    jar.load(ignore_discard=True, ignore_expires=True)
    cookies_list = list(jar)
    with _COOKIE_JAR_LOCK:
        _COOKIE_JAR_CACHE = (*sig, cookies_list)
    return list(cookies_list)


def stage_extension_cookies_fast(netscape_text: str) -> None:
    """Merge Netscape cookies in memory immediately (<1ms) and persist to disk in background."""
    global _MEM_COOKIES_DIGEST, _MEM_COOKIES_LIST, _MEM_COOKIES_MAP
    text = (netscape_text or "").strip()
    if not text:
        return
    try:
        import hashlib
        import http.cookiejar

        digest = hashlib.sha256(text.encode("utf-8", "ignore")).digest()
        with _COOKIE_JAR_LOCK:
            if _MEM_COOKIES_DIGEST == digest:
                return
            _MEM_COOKIES_DIGEST = digest
        lines = text.splitlines()
        parsed: list = []
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, domain_specified, path, secure, expires, name, value = parts[:7]
            try:
                exp_val = int(float(expires)) if expires else None
            except Exception:
                exp_val = None
            c = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=(domain_specified.upper() == "TRUE"),
                domain_initial_dot=domain.startswith("."),
                path=path or "/",
                path_specified=True,
                secure=(secure.upper() == "TRUE"),
                expires=exp_val,
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
            parsed.append(c)
        if parsed:
            with _COOKIE_JAR_LOCK:
                need_seed = not _MEM_COOKIES_MAP
            seed_list = _load_disk_cookies_list() if need_seed else []
            with _COOKIE_JAR_LOCK:
                if seed_list and not _MEM_COOKIES_MAP:
                    for sc in seed_list:
                        _MEM_COOKIES_MAP[(sc.domain, sc.path or "/", sc.name)] = sc
                for c in parsed:
                    key = (c.domain, c.path or "/", c.name)
                    if key in _MEM_COOKIES_MAP:
                        del _MEM_COOKIES_MAP[key]
                    _MEM_COOKIES_MAP[key] = c
                while len(_MEM_COOKIES_MAP) > 4000:
                    _MEM_COOKIES_MAP.pop(next(iter(_MEM_COOKIES_MAP)))
                _MEM_COOKIES_LIST = list(_MEM_COOKIES_MAP.values())
        threading.Thread(target=save_browser_cookies_netscape, args=(text,), daemon=True).start()
    except Exception:
        pass


def _load_browser_cookies_into_session(sess: requests.Session) -> None:
    """Attach merged synced browser cookies to a requests.Session when available."""
    global _MEM_COOKIES_LIST, _MEM_COOKIES_MAP
    try:
        import copy

        with _COOKIE_JAR_LOCK:
            mem_list = list(_MEM_COOKIES_LIST)
        if mem_list:
            for c in mem_list:
                sess.cookies.set_cookie(copy.copy(c))
            return

        cookies_list = _load_disk_cookies_list()
        if not cookies_list:
            return
        with _COOKIE_JAR_LOCK:
            if not _MEM_COOKIES_MAP:
                for sc in cookies_list:
                    _MEM_COOKIES_MAP[(sc.domain, sc.path or "/", sc.name)] = sc
                _MEM_COOKIES_LIST = list(_MEM_COOKIES_MAP.values())
        for c in cookies_list:
            sess.cookies.set_cookie(copy.copy(c))
    except Exception:
        pass


def get_browser_cookiefile() -> str | None:
    """Return path to synced browser cookies file if available and non-empty."""
    try:
        if BROWSER_COOKIES_FILE.is_file() and BROWSER_COOKIES_FILE.stat().st_size > 24:
            return str(BROWSER_COOKIES_FILE)
    except OSError:
        pass
    return None


_EJS_CACHE_PATCHED = False
_YTDLP_CACHE_PRUNE_AT = 0.0


def _get_ytdlp_cache_dir() -> str:
    """Return persistent yt-dlp cache directory and prune old challenge-solver entries."""
    global _YTDLP_CACHE_PRUNE_AT
    cache_dir = DATA_DIR / "ytdlp_cache"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        now = time.monotonic()
        if now - _YTDLP_CACHE_PRUNE_AT > 300.0:
            _YTDLP_CACHE_PRUNE_AT = now
            cs_dir = cache_dir / "challenge-solver"
            if cs_dir.is_dir():
                files = sorted(cs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                for old in files[10:]:
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:
                        pass
    except Exception:
        pass
    return str(cache_dir)


def _apply_ytdlp_runtime_opts(opts: dict) -> None:
    """Attach bundled QuickJS/Deno JS runtime, EJS challenge scripts, player cache, and synced cookies."""
    global _EJS_CACHE_PATCHED
    rt = find_js_runtime()
    if rt:
        rt_name, rt_path = rt
        opts["js_runtimes"] = {rt_name: {"path": rt_path}}
        try:
            import yt_dlp_ejs  # noqa: F401
        except Exception:
            opts["remote_components"] = ["ejs:github"]
    if not _EJS_CACHE_PATCHED:
        try:
            from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
            EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True
            _EJS_CACHE_PATCHED = True
        except Exception:
            pass
    opts.setdefault("cachedir", _get_ytdlp_cache_dir())
    ex_args = dict(opts.get("extractor_args") or {})
    yt_args = dict(ex_args.get("youtube") or {})
    yt_args.setdefault("skip", ["hls", "translated_subs"])
    ex_args["youtube"] = yt_args
    opts["extractor_args"] = ex_args
    cookiefile = get_browser_cookiefile()
    if cookiefile:
        opts["cookiefile"] = cookiefile


_YTDLP_INFO_CACHE: dict[str, tuple[float, dict]] = {}
_YTDLP_INFO_LOCK = threading.Lock()
_YTDLP_INFO_TTL = 1200.0
YT_STREAM_CACHE_FILE = DATA_DIR / "yt_stream_cache.json"
_YT_CACHE_DISK_LOADED = False
_PREWARM_INFLIGHT: set[str] = set()
_YTDLP_RESOLVE_EVENTS: dict[str, threading.Event] = {}
_YT_BAD_COOKIEFILE_MTIME: float = 0.0
_YT_LAST_GOOD_STRATEGY: str = ""


def _canonical_video_cache_key(url: str) -> str:
    """Normalize YouTube watch/shorts/live URLs (ignoring &t=, &pp=, etc.) to a shared cache key."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        p = urllib.parse.urlparse(raw)
        host = (p.hostname or "").lower()
        if "youtube.com" in host or "youtube-nocookie.com" in host or host == "youtu.be":
            vid = ""
            if host == "youtu.be":
                vid = p.path.lstrip("/").split("/")[0]
            else:
                qs = urllib.parse.parse_qs(p.query)
                if qs.get("v"):
                    vid = qs["v"][0]
                else:
                    m = re.search(r"/(?:shorts|live|embed|v)/([A-Za-z0-9_-]{6,})", p.path)
                    if m:
                        vid = m.group(1)
            if vid:
                return f"yt:{vid}"
    except Exception:
        pass
    return raw


def _extract_min_expiry(formats: list[dict]) -> float:
    now_wall = time.time()
    expiries: list[float] = []
    for fmt in formats:
        su = str(fmt.get("url") or "")
        if "expire=" in su:
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(su).query)
                val = int((qs.get("expire") or ["0"])[0])
                if val > now_wall:
                    expiries.append(float(val))
            except Exception:
                pass
    return min(expiries) if expiries else (now_wall + 14400.0)


def _compact_info_for_cache(info: dict) -> dict | None:
    fmts = info.get("formats") or []
    keep_keys = (
        "format_id", "ext", "height", "width", "fps", "tbr", "abr",
        "vcodec", "acodec", "filesize", "filesize_approx", "protocol",
        "url", "http_headers", "format_note", "language",
    )
    compact_fmts = []
    for f in fmts:
        su = str(f.get("url") or "")
        proto = str(f.get("protocol") or "").lower()
        if not su.startswith(("http://", "https://")) or proto not in ("https", "http"):
            continue
        compact_fmts.append({k: f[k] for k in keep_keys if k in f and f[k] is not None})
    if not compact_fmts:
        return None
    return {
        "id": info.get("id") or "video",
        "title": info.get("title") or "video",
        "ext": info.get("ext") or "mp4",
        "webpage_url": info.get("webpage_url") or "",
        "extractor": info.get("extractor") or "youtube",
        "extractor_key": info.get("extractor_key") or "Youtube",
        "formats": compact_fmts,
    }


def _load_disk_yt_cache_locked() -> None:
    global _YT_CACHE_DISK_LOADED
    if _YT_CACHE_DISK_LOADED:
        return
    _YT_CACHE_DISK_LOADED = True
    try:
        if not YT_STREAM_CACHE_FILE.is_file():
            return
        import json
        raw = json.loads(YT_STREAM_CACHE_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return
        now_wall = time.time()
        now_mono = time.monotonic()
        for u, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            exp = float(entry.get("expires") or 0)
            info = entry.get("info")
            if exp > now_wall + 120 and isinstance(info, dict) and info.get("formats"):
                _YTDLP_INFO_CACHE[u] = (now_mono, info, exp)  # type: ignore[assignment]
    except Exception:
        pass


def _save_disk_yt_cache_locked() -> None:
    try:
        import json
        now_wall = time.time()
        payload = {}
        items = list(_YTDLP_INFO_CACHE.items())[-35:]
        for u, tup in items:
            info_obj = tup[1]
            exp = float(tup[2]) if len(tup) > 2 else (now_wall + 14400.0)
            if exp <= now_wall + 120:
                continue
            comp = _compact_info_for_cache(info_obj)
            if comp:
                payload[u] = {"expires": exp, "info": comp}
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = YT_STREAM_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, YT_STREAM_CACHE_FILE)
    except Exception:
        pass


def _store_cached_ytdlp_info(url: str, info: dict | None) -> None:
    if not info or not info.get("formats"):
        return
    ckey = _canonical_video_cache_key(url)
    exp = _extract_min_expiry(info.get("formats") or [])
    with _YTDLP_INFO_LOCK:
        _load_disk_yt_cache_locked()
        _YTDLP_INFO_CACHE[ckey] = (time.monotonic(), copy.deepcopy(info), exp)  # type: ignore[assignment]
        _save_disk_yt_cache_locked()


def _get_cached_ytdlp_info(url: str) -> dict | None:
    ckey = _canonical_video_cache_key(url)
    raw = (url or "").strip()
    with _YTDLP_INFO_LOCK:
        _load_disk_yt_cache_locked()
        key_found = ckey if ckey in _YTDLP_INFO_CACHE else (raw if raw in _YTDLP_INFO_CACHE else "")
        if not key_found:
            return None
        entry = _YTDLP_INFO_CACHE.get(key_found)
        if not entry:
            return None
        ts, info = entry[0], entry[1]
        exp = float(entry[2]) if len(entry) > 2 else (time.time() + 14400.0)
        if time.time() >= exp - 120 or time.monotonic() - ts > 14400.0:
            _YTDLP_INFO_CACHE.pop(key_found, None)
            _save_disk_yt_cache_locked()
            return None
        return copy.deepcopy(info)


def _invalidate_cached_ytdlp_info(url: str) -> None:
    ckey = _canonical_video_cache_key(url)
    raw = (url or "").strip()
    with _YTDLP_INFO_LOCK:
        _load_disk_yt_cache_locked()
        changed = False
        for k in (ckey, raw):
            if k and k in _YTDLP_INFO_CACHE:
                _YTDLP_INFO_CACHE.pop(k, None)
                changed = True
        if changed:
            _save_disk_yt_cache_locked()


def _detect_installed_cookie_browsers() -> list[str]:
    """Return local browsers whose cookie DB can be read reliably by yt-dlp on fallback."""
    browsers: list[str] = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        if appdata and os.path.isdir(os.path.join(appdata, "Mozilla", "Firefox", "Profiles")):
            browsers.append("firefox")
    elif sys.platform == "darwin":
        ff_dir = os.path.expanduser("~/Library/Application Support/Firefox/Profiles")
        if os.path.isdir(ff_dir):
            browsers.append("firefox")
    else:
        ff_dir = os.path.expanduser("~/.mozilla/firefox")
        if os.path.isdir(ff_dir):
            browsers.append("firefox")
    return browsers


def _info_has_video_heights(info: dict | None) -> bool:
    if not isinstance(info, dict):
        return False
    for f in info.get("formats") or []:
        try:
            if int(f.get("height") or 0) >= 144 and f.get("url"):
                return True
        except Exception:
            pass
    return False


def _extract_ytdlp_info_with_fallback(
    url: str,
    base_opts: dict,
    download: bool = False,
    need_video_heights: bool = True,
    max_seconds: float = 16.0,
) -> dict:
    """Run yt-dlp extract_info, skipping known-stale cookiefile and falling back cleanly."""
    import yt_dlp
    global _YT_BAD_COOKIEFILE_MTIME, _YT_LAST_GOOD_STRATEGY

    deadline = time.monotonic() + max_seconds if max_seconds > 0 else 0.0
    cookiefile_strategy = ("primary", dict(base_opts))
    browser_strategies: list[tuple[str, dict]] = []
    avr_strategy: list[tuple[str, dict]] = []

    if is_video_page_url(url):
        for br in _detect_installed_cookie_browsers():
            br_opts = dict(base_opts)
            br_opts.pop("cookiefile", None)
            br_opts["cookiesfrombrowser"] = (br,)
            browser_strategies.append((f"browser:{br}", br_opts))
        avr_opts = dict(base_opts)
        avr_opts.pop("cookiefile", None)
        avr_opts.pop("cookiesfrombrowser", None)
        ex_args = copy.deepcopy(avr_opts.get("extractor_args") or {})
        yt_args = dict(ex_args.get("youtube") or {})
        yt_args["player_client"] = ["android_vr"]
        ex_args["youtube"] = yt_args
        avr_opts["extractor_args"] = ex_args
        avr_strategy.append(("android_vr", avr_opts))

    cur_cookie_mtime = 0.0
    if base_opts.get("cookiefile"):
        try:
            cur_cookie_mtime = os.path.getmtime(str(base_opts["cookiefile"]))
        except OSError:
            cur_cookie_mtime = 0.0

    skip_stale_cookiefile = (
        is_video_page_url(url)
        and cur_cookie_mtime > 0.0
        and abs(cur_cookie_mtime - _YT_BAD_COOKIEFILE_MTIME) < 0.001
        and bool(browser_strategies)
    )
    if skip_stale_cookiefile:
        strategies = browser_strategies + [cookiefile_strategy] + avr_strategy
    else:
        strategies = [cookiefile_strategy] + browser_strategies + avr_strategy

    best_info: dict | None = None
    last_exc: Exception | None = None
    primary_failed_bot = False
    for idx, (strat_name, run_opts) in enumerate(strategies):
        if idx > 0 and deadline > 0 and time.monotonic() >= deadline:
            break
        try:
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                info = ydl.extract_info(url, download=download)
            if isinstance(info, dict):
                if best_info is None or (not _info_has_video_heights(best_info) and _info_has_video_heights(info)):
                    best_info = info
                if not need_video_heights or _info_has_video_heights(info):
                    if strat_name.startswith("browser:") and primary_failed_bot and cur_cookie_mtime > 0.0:
                        _YT_BAD_COOKIEFILE_MTIME = cur_cookie_mtime
                        _YT_LAST_GOOD_STRATEGY = strat_name
                    return info
        except Exception as exc:
            last_exc = exc
            msg_l = str(exc).lower()
            if strat_name == "primary" and ("not a bot" in msg_l or "cookies are no longer valid" in msg_l or "sign in" in msg_l):
                primary_failed_bot = True
            if idx == 0 and not is_video_page_url(url):
                raise

    if best_info is not None:
        return best_info
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No downloadable formats found.")


def _resolve_and_cache_ytdlp_info(
    url: str,
    base_opts: dict,
    need_video_heights: bool = True,
    max_seconds: float = 20.0,
) -> dict:
    """Coalesce concurrent yt-dlp lookups for the same video ID and populate the shared cache."""
    cached = _get_cached_ytdlp_info(url)
    if cached is not None and (not need_video_heights or _info_has_video_heights(cached)):
        return cached

    ckey = _canonical_video_cache_key(url)
    wait_ev: threading.Event | None = None
    is_owner = False
    with _YTDLP_INFO_LOCK:
        if ckey in _YTDLP_INFO_CACHE:
            entry = _YTDLP_INFO_CACHE[ckey]
            exp = float(entry[2]) if len(entry) > 2 else (time.time() + 14400.0)
            if time.time() < exp - 120 and time.monotonic() - entry[0] <= 14400.0:
                if not need_video_heights or _info_has_video_heights(entry[1]):
                    return copy.deepcopy(entry[1])
        if ckey in _YTDLP_RESOLVE_EVENTS:
            wait_ev = _YTDLP_RESOLVE_EVENTS[ckey]
        else:
            wait_ev = threading.Event()
            _YTDLP_RESOLVE_EVENTS[ckey] = wait_ev
            is_owner = True

    if not is_owner and wait_ev is not None:
        wait_ev.wait(timeout=max(max_seconds, 32.0))
        resolved = _get_cached_ytdlp_info(url)
        if resolved is not None and (not need_video_heights or _info_has_video_heights(resolved)):
            return resolved
        # In-flight worker didn't satisfy need_video_heights or failed; acquire ownership below
        return _extract_ytdlp_info_with_fallback(
            url, base_opts, download=False, need_video_heights=need_video_heights, max_seconds=max_seconds
        )

    try:
        info = _extract_ytdlp_info_with_fallback(
            url, base_opts, download=False, need_video_heights=need_video_heights, max_seconds=max_seconds
        )
        if isinstance(info, dict) and info.get("formats"):
            _store_cached_ytdlp_info(url, info)
        return info
    finally:
        if is_owner:
            with _YTDLP_INFO_LOCK:
                ev = _YTDLP_RESOLVE_EVENTS.pop(ckey, None)
                if ev is not None:
                    ev.set()


def _prewarm_ytdlp_stream_cache(url: str) -> None:
    """Silently extract & persist signed stream URLs in background after instant browser format load."""
    if not is_video_page_url(url) or _get_cached_ytdlp_info(url) is not None:
        return
    ckey = _canonical_video_cache_key(url)
    with _YTDLP_INFO_LOCK:
        if ckey in _PREWARM_INFLIGHT or ckey in _YTDLP_RESOLVE_EVENTS:
            return
        _PREWARM_INFLIGHT.add(ckey)

    def worker() -> None:
        try:
            opts: dict = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "socket_timeout": 5,
                "retries": 1,
                "extractor_retries": 1,
                "ignore_no_formats_error": True,
            }
            _apply_ytdlp_runtime_opts(opts)
            _resolve_and_cache_ytdlp_info(
                url, opts, need_video_heights=True, max_seconds=20.0
            )
        except Exception:
            pass
        finally:
            with _YTDLP_INFO_LOCK:
                _PREWARM_INFLIGHT.discard(ckey)

    threading.Thread(target=worker, daemon=True).start()


def _resolve_non_merging_format(fmt_spec: str) -> str:
    if "+" not in fmt_spec:
        return fmt_spec
    height_match = re.search(r"height\s*<=\s*(\d+)", fmt_spec)
    if height_match:
        h = int(height_match.group(1))
        return f"best[height<={h}][ext=mp4]/best[height<={h}]/best[ext=mp4]/best"
    return "best[ext=mp4]/best"


def _unpack_format_spec(raw_spec: str) -> tuple[str, dict | None]:
    """Decode optional __DIRECT__ JSON metadata wrapped around a yt-dlp format spec."""
    if raw_spec and raw_spec.startswith("__DIRECT__"):
        try:
            import json
            meta = json.loads(raw_spec[len("__DIRECT__"):])
            if isinstance(meta, dict):
                return str(meta.get("spec") or ""), meta
        except Exception:
            pass
    return raw_spec, None


_VIDEO_FORMAT_CACHE: dict[str, tuple[float, dict]] = {}
_VIDEO_FORMAT_INFLIGHT: dict[str, threading.Event] = {}
_VIDEO_FORMAT_LOCK = threading.Lock()
_VIDEO_CACHE_TTL = 600.0


def _fmt_size_mb(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return ""
    mb = float(num_bytes) / (1024.0 * 1024.0)
    if mb >= 1024.0:
        return f"~{mb / 1024.0:.2f} GB"
    if mb >= 1.0:
        return f"~{mb:.1f} MB"
    return f"~{int(num_bytes / 1024)} KB"


def _build_options_from_formats(
    title: str,
    duration: float,
    formats: list[dict],
    has_ffmpeg: bool,
    default_spec: str,
    sniffed_streams: dict | None = None,
    subtitles: list[dict] | None = None,
) -> dict:
    """Convert raw yt-dlp/player formats + sniffed CDN URLs into rich IDM-style options."""
    sniffed = sniffed_streams if isinstance(sniffed_streams, dict) else {}

    best_audio_bytes = 0
    best_audio_kbps = 0
    best_audio_url = ""
    for fmt in formats:
        acodec = fmt.get("acodec")
        vcodec = fmt.get("vcodec")
        mime = str(fmt.get("mimeType") or "").lower()
        is_audio = (acodec not in (None, "none") and vcodec in (None, "none")) or mime.startswith("audio/")
        if not is_audio:
            continue
        sz = int(fmt.get("filesize") or fmt.get("filesize_approx") or fmt.get("contentLength") or 0)
        abr = float(fmt.get("abr") or (float(fmt.get("bitrate") or 0) / 1000.0) or 0)
        if not sz and duration > 0 and abr > 0:
            sz = int((abr * 1000.0 / 8.0) * duration)
        itag_key = str(fmt.get("format_id") or fmt.get("itag") or "")
        s_entry = sniffed.get(itag_key) if itag_key else None
        cand_url = fmt.get("url") or (s_entry.get("url") if isinstance(s_entry, dict) else "") or ""
        if sz >= best_audio_bytes:
            best_audio_bytes = sz
            best_audio_kbps = max(best_audio_kbps, int(round(abr)))
            if cand_url and (not best_audio_url or "audio/mp4" in mime or fmt.get("ext") == "m4a"):
                best_audio_url = cand_url

    if not best_audio_url:
        for _itag, s_entry in sniffed.items():
            if isinstance(s_entry, dict) and "audio/" in str(s_entry.get("mime") or "").lower():
                best_audio_url = s_entry.get("url") or ""
                if not best_audio_bytes and s_entry.get("clen"):
                    best_audio_bytes = int(s_entry["clen"])
                break

    height_meta: dict[int, dict] = {}
    for fmt in formats:
        h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        mime = str(fmt.get("mimeType") or "").lower()
        if mime and not vcodec:
            vcodec = "avc" if mime.startswith("video/") else "none"
        if mime and not acodec:
            acodec = "mp4a" if (mime.startswith("audio/") or "mp4a" in mime) else "none"
        if not (h and vcodec and vcodec != "none"):
            continue
        is_progressive = bool(acodec and acodec != "none")
        if not has_ffmpeg and not is_progressive:
            continue
        h_int = int(h)
        if h_int < 144:
            continue
        sz = int(fmt.get("filesize") or fmt.get("filesize_approx") or fmt.get("contentLength") or 0)
        tbr = float(fmt.get("tbr") or (float(fmt.get("bitrate") or 0) / 1000.0) or 0)
        if not sz and duration > 0 and tbr > 0:
            sz = int((tbr * 1000.0 / 8.0) * duration)
        total_est = sz + (best_audio_bytes if not is_progressive else 0)
        kbps = int(round(tbr)) if tbr > 0 else 0
        itag_key = str(fmt.get("format_id") or fmt.get("itag") or "")
        s_entry = sniffed.get(itag_key) if itag_key else None
        cand_url = fmt.get("url") or (s_entry.get("url") if isinstance(s_entry, dict) else "") or ""

        prev = height_meta.get(h_int)
        prefer_mp4 = "mp4" in str(fmt.get("ext") or mime).lower()
        if prev is None or (total_est > prev["size"]) or (cand_url and not prev["video_url"]) or (prefer_mp4 and not prev["prefer_mp4"] and total_est >= prev["size"] * 0.85):
            height_meta[h_int] = {
                "size": total_est,
                "kbps": max(kbps, prev["kbps"] if prev else 0),
                "video_url": cand_url or (prev["video_url"] if prev else ""),
                "audio_url": ("" if is_progressive else best_audio_url) or (prev["audio_url"] if prev else ""),
                "prefer_mp4": prefer_mp4,
            }

    options: list[dict] = []
    for h in sorted(height_meta.keys(), reverse=True):
        meta = height_meta[h]
        if h >= 2160:
            badge, tag = "4K", " 4K UHD"
        elif h >= 1440:
            badge, tag = "2K", " 2K QHD"
        elif h >= 720:
            badge, tag = "HD", " HD"
        else:
            badge, tag = "SD", ""
        sz_str = _fmt_size_mb(meta["size"])
        kbps_str = f", {meta['kbps']} kbps" if meta["kbps"] > 0 else ""
        label = f"MP4 • {h}p{tag}{kbps_str}" + (f" ({sz_str})" if sz_str else "")
        if has_ffmpeg:
            spec = (
                f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/"
                f"bestvideo+bestaudio/best"
            )
        else:
            spec = f"best[height<={h}][ext=mp4]/best[height<={h}]/best[ext=mp4]/best"

        if meta["video_url"]:
            import json
            spec = "__DIRECT__" + json.dumps({
                "spec": spec,
                "video_url": meta["video_url"],
                "audio_url": meta["audio_url"] or "",
                "ext": "mp4",
            })

        options.append({
            "label": label,
            "height": h,
            "ext": "mp4",
            "badge": badge,
            "size_str": sz_str,
            "kbps": meta["kbps"],
            "format_spec": spec,
        })

    if not options:
        options.append({
            "label": "MP4 • Best Quality",
            "height": 0,
            "ext": "mp4",
            "badge": "HD",
            "size_str": "",
            "format_spec": default_spec,
        })

    audio_sz = _fmt_size_mb(best_audio_bytes)
    akbps = f", {best_audio_kbps} kbps" if best_audio_kbps > 0 else ""
    m4a_spec = "bestaudio[ext=m4a]/bestaudio/best"
    if best_audio_url:
        import json
        m4a_spec = "__DIRECT__" + json.dumps({
            "spec": m4a_spec,
            "video_url": best_audio_url,
            "audio_url": "",
            "ext": "m4a",
        })
    options.append({
        "label": f"M4A • Audio Only{akbps}" + (f" ({audio_sz})" if audio_sz else ""),
        "height": -1,
        "ext": "m4a",
        "badge": "AUDIO",
        "size_str": audio_sz,
        "format_spec": m4a_spec,
    })
    if has_ffmpeg:
        mp3_spec = "__MP3__bestaudio/best"
        if best_audio_url:
            import json
            mp3_spec = "__DIRECT__" + json.dumps({
                "spec": mp3_spec,
                "video_url": best_audio_url,
                "audio_url": "",
                "ext": "mp3",
            })
        options.append({
            "label": "MP3 • Audio (High Quality)" + (f" ({audio_sz})" if audio_sz else ""),
            "height": -2,
            "ext": "mp3",
            "badge": "MP3",
            "size_str": audio_sz,
            "format_spec": mp3_spec,
        })

    for sub in (subtitles or [])[:2]:
        sub_url = sub.get("url") or ""
        if sub_url.startswith(("http://", "https://")):
            lang_lbl = sub.get("label") or "Subtitles"
            sub_ext = sub.get("ext") or "vtt"
            options.append({
                "label": f"{sub_ext.upper()} • {lang_lbl}",
                "height": -3,
                "ext": sub_ext,
                "badge": "SUB",
                "size_str": "",
                "direct_http_url": sub_url,
                "format_spec": "",
            })

    return {"title": title, "options": options}


def _page_data_to_formats(page_data: dict) -> tuple[str, float, list[dict], list[dict]]:
    """Normalize browser player streamingData payload into format dicts."""
    title = _sanitize_filename(str(page_data.get("title") or "video"))
    duration = float(page_data.get("duration") or 0)
    raw_fmts = page_data.get("formats") or []
    fmts: list[dict] = []
    for f in raw_fmts:
        if not isinstance(f, dict):
            continue
        mime = str(f.get("mimeType") or "")
        ext = "mp4"
        if "webm" in mime:
            ext = "webm"
        elif "mp4a" in mime or mime.startswith("audio/mp4"):
            ext = "m4a"
        fmts.append({
            "format_id": str(f.get("itag") or ""),
            "height": f.get("height"),
            "bitrate": f.get("bitrate"),
            "filesize": int(f.get("contentLength") or 0),
            "mimeType": mime,
            "ext": ext,
            "url": f.get("url") or "",
        })
    subs = [s for s in (page_data.get("subtitles") or []) if isinstance(s, dict)]
    return title, duration, fmts, subs


def _media_ext_from_url_or_mime(url: str, mime: str = "") -> str:
    ext = _ext_from_mime(mime).lstrip(".").lower()
    if ext and ext not in ("bin", "html", "htm", "json", "txt"):
        return ext
    path_lower = urllib.parse.urlparse(url).path.lower()
    sfx = Path(path_lower).suffix.lstrip(".")
    if sfx in ("mp4", "webm", "mkv", "mov", "m4v", "avi", "flv", "ts", "3gp", "mp3", "m4a", "ogg", "wav", "aac", "opus", "m3u8", "mpd"):
        return sfx
    return ""


def _best_url_media_title(url: str, cd_filename: str = "", preferred_title: str = "") -> tuple[str, bool]:
    """Return (best_title_stem, is_explicit_server_title) from Content-Disposition, query params, or URL path."""
    if cd_filename:
        cd_clean = _sanitize_filename(cd_filename)
        cd_stem = Path(cd_clean).stem
        if not _is_generic_media_stem(cd_stem):
            return cd_stem, True

    q_cand, q_explicit = _extract_query_filename(url)
    if q_cand:
        q_clean = _sanitize_filename(q_cand)
        q_stem = Path(q_clean).stem or q_clean
        if not _is_generic_media_stem(q_stem):
            return q_stem, bool(q_explicit)

    parsed = urllib.parse.urlparse(url)
    path_parts = [urllib.parse.unquote(p) for p in parsed.path.split("/") if p]
    if path_parts:
        leaf = _sanitize_filename(path_parts[-1])
        leaf_sfx = Path(leaf).suffix.lower()
        leaf_stem = Path(leaf).stem
        is_media_leaf = leaf_sfx in (_DIRECT_MEDIA_EXTS + _STREAM_MANIFEST_EXTS)
        is_opaque_id = bool(re.fullmatch(r"[0-9a-f]{12,}|[A-Za-z0-9_-]{20,}", leaf_stem)) and " " not in leaf_stem
        if not _is_generic_media_stem(leaf_stem) and (is_media_leaf or not is_opaque_id) and is_media_leaf:
            return leaf_stem, True
        # Check meaningful parent folder name when leaf is generic or an opaque CDN token
        for parent in reversed(path_parts[:-1]):
            p_clean = _sanitize_filename(parent)
            if not _is_generic_media_stem(p_clean) and not re.fullmatch(r"[0-9a-f]{12,}|[A-Za-z0-9_-]{20,}|resource|media|video|videos|stream|files?|assets?", p_clean, re.I):
                return p_clean, False

    if preferred_title:
        return _sanitize_filename(preferred_title), False
    return "video", False


def _build_sniffed_media_options(
    sniffed_streams: dict | list | None,
    exclude_urls: set[str] | None = None,
    preferred_title: str = "",
) -> list[dict]:
    """Convert sniffed network media URLs (MP4/WebM/HLS/DASH) into downloadable dropdown options."""
    items: list[dict] = []
    if isinstance(sniffed_streams, dict):
        if isinstance(sniffed_streams.get("_media"), list):
            items.extend([x for x in sniffed_streams["_media"] if isinstance(x, dict)])
        for k, v in sniffed_streams.items():
            if k == "_media" or not isinstance(v, dict):
                continue
            if v.get("is_media") or not str(k).isdigit():
                items.append(v)
    elif isinstance(sniffed_streams, list):
        items.extend([x for x in sniffed_streams if isinstance(x, dict)])

    seen: set[str] = set(exclude_urls or set())
    opts: list[dict] = []
    for entry in items:
        s_url = str(entry.get("url") or "").strip()
        if not s_url.startswith(("http://", "https://")) or s_url in seen:
            continue
        mime = str(entry.get("mime") or "").lower()
        path_lower = urllib.parse.urlparse(s_url).path.lower()
        is_manifest = (
            path_lower.endswith(_STREAM_MANIFEST_EXTS)
            or "mpegurl" in mime
            or "dash+xml" in mime
        )
        # Skip raw DASH/HLS tiny segment files when a manifest is likely present
        if not is_manifest and path_lower.endswith((".m4s", ".ts")) and not mime.startswith("video/mp4"):
            continue
        seen.add(s_url)
        clen = int(entry.get("clen") or 0)
        sz_str = _fmt_size_mb(clen) if clen > 0 else ""
        cd_fname = str(entry.get("cd_filename") or "").strip()
        opt_title, opt_explicit = _best_url_media_title(
            s_url, cd_filename=cd_fname, preferred_title=preferred_title
        )
        if is_manifest:
            opts.append({
                "label": "MP4 • HLS/DASH Stream",
                "height": 720,
                "ext": "mp4",
                "badge": "HD",
                "size_str": "",
                "title": opt_title,
                "filename": f"{opt_title}.mp4",
                "explicit_title": opt_explicit,
                "direct_http_url": s_url,
                "format_spec": "__YTDLP__",
            })
            continue
        ext_clean = _media_ext_from_url_or_mime(s_url, mime) or "mp4"
        is_audio = mime.startswith("audio/") or ext_clean in ("mp3", "m4a", "ogg", "wav", "aac", "opus", "weba")
        opts.append({
            "label": f"{ext_clean.upper()} • Video Stream" if not is_audio else f"{ext_clean.upper()} • Audio Stream",
            "height": -1 if is_audio else 720,
            "ext": ext_clean,
            "badge": "AUDIO" if is_audio else "HD",
            "size_str": sz_str,
            "title": opt_title,
            "filename": f"{opt_title}.{ext_clean}",
            "explicit_title": opt_explicit,
            "direct_http_url": s_url,
            "format_spec": "__HTTP__",
        })
        if sz_str:
            opts[-1]["label"] += f" ({sz_str})"
    return opts


def _probe_direct_media_option(
    cand_url: str,
    referer: str = "",
    preferred_title: str = "",
    allow_opaque_media: bool = False,
) -> tuple[str, dict | None, bool]:
    """Probe a candidate HTTP(S) URL; return (clean_title, option_dict, is_explicit) for direct media or HLS/DASH."""
    if not cand_url.startswith(("http://", "https://")):
        return "", None, False
    parsed_cand = urllib.parse.urlparse(cand_url)
    path_lower = parsed_cand.path.lower()
    pq_lower = (path_lower + "?" + parsed_cand.query).lower()
    ext_match = Path(path_lower).suffix
    if path_lower.endswith(_STREAM_MANIFEST_EXTS) or ".m3u8" in pq_lower or ".mpd" in pq_lower:
        title, is_explicit = _best_url_media_title(cand_url, preferred_title=preferred_title)
        return title, {
            "label": "MP4 • HLS/DASH Stream",
            "height": 720,
            "ext": "mp4",
            "badge": "HD",
            "size_str": "",
            "title": title,
            "filename": f"{title}.mp4",
            "explicit_title": is_explicit,
            "direct_http_url": cand_url,
            "format_spec": "__YTDLP__",
        }, is_explicit

    info = probe_url(cand_url, timeout=6, referer=referer)
    ctype = str(info.get("content_type") or "").lower()
    is_manifest_ct = ("mpegurl" in ctype) or ("dash+xml" in ctype)
    if is_manifest_ct:
        cd_hint = info.get("filename") if info.get("has_content_disposition") else ""
        title, is_explicit = _best_url_media_title(cand_url, cd_filename=cd_hint or "", preferred_title=preferred_title)
        return title, {
            "label": "MP4 • HLS/DASH Stream",
            "height": 720,
            "ext": "mp4",
            "badge": "HD",
            "size_str": "",
            "title": title,
            "filename": f"{title}.mp4",
            "explicit_title": is_explicit,
            "direct_http_url": cand_url,
            "format_spec": "__YTDLP__",
        }, is_explicit

    is_media_ct = ctype.startswith(("video/", "audio/"))
    is_oct_ct = ctype in ("application/octet-stream", "binary/octet-stream", "")
    is_non_media_ct = ctype.startswith(("text/", "image/")) or any(
        tok in ctype for tok in ("json", "javascript", "ecmascript", "html", "xml", "pdf", "zip", "font")
    )
    is_oct_media = is_oct_ct and (
        ext_match in _DIRECT_MEDIA_EXTS
        or allow_opaque_media
        or int(info.get("total_size") or 0) >= 65536
        or bool(info.get("has_content_disposition"))
    )
    if not (is_media_ct or is_oct_media or (ext_match in _DIRECT_MEDIA_EXTS and not is_non_media_ct)):
        return "", None, False

    ext_clean = _media_ext_from_url_or_mime(cand_url, ctype) or ext_match.lstrip(".") or "mp4"
    cd_hint = info.get("filename") if info.get("has_content_disposition") else ""
    title, is_explicit = _best_url_media_title(cand_url, cd_filename=cd_hint or "", preferred_title=preferred_title)
    if not is_explicit and info.get("filename"):
        probed_stem = Path(str(info["filename"])).stem
        if not _is_generic_media_stem(probed_stem):
            title = _sanitize_filename(probed_stem)
            is_explicit = True
    sz_str = _fmt_size_mb(info.get("total_size"))
    is_audio = ctype.startswith("audio/") or ext_clean in ("mp3", "m4a", "ogg", "wav", "aac", "opus", "weba")
    return title, {
        "label": (f"{ext_clean.upper()} • Direct Audio" if is_audio else f"{ext_clean.upper()} • Direct Video") + (f" ({sz_str})" if sz_str else ""),
        "height": -1 if is_audio else 720,
        "ext": ext_clean,
        "badge": "AUDIO" if is_audio else "HD",
        "size_str": sz_str,
        "title": title,
        "filename": f"{title}.{ext_clean}",
        "explicit_title": is_explicit,
        "direct_http_url": cand_url,
        "format_spec": "__HTTP__",
    }, is_explicit


def get_video_formats(
    url: str,
    force_refresh: bool = False,
    page_data: dict | None = None,
    sniffed_streams: dict | None = None,
    page_url: str = "",
    page_title: str = "",
    media_src: str = "",
    blob_meta: dict | None = None,
    is_warmup: bool = False,
) -> dict:
    """Return video title and IDM-style quality choices using yt-dlp, browser media data, or CDN probes."""
    now = time.monotonic()
    has_browser_data = bool(page_data and isinstance(page_data.get("formats"), list) and page_data.get("formats"))
    is_yt_or_known = is_video_page_url(url)
    clean_page_title = _sanitize_filename(page_title) if page_title and page_title.strip() else ""

    fmt_cache_key = _canonical_video_cache_key(url) if is_yt_or_known else url

    if not force_refresh and not has_browser_data and is_yt_or_known:
        with _VIDEO_FORMAT_LOCK:
            if fmt_cache_key in _VIDEO_FORMAT_CACHE:
                ts, cached = _VIDEO_FORMAT_CACHE[fmt_cache_key]
                if now - ts < _VIDEO_CACHE_TTL and len(cached.get("options") or []) > 3:
                    return cached

    blob_opts: list[dict] = []
    if isinstance(blob_meta, dict) and blob_meta.get("ok") and int(blob_meta.get("size") or 0) > 0:
        b_url = str(blob_meta.get("url") or "")
        if b_url.startswith(("blob:", "data:")):
            b_mime = str(blob_meta.get("mime") or "video/mp4")
            b_ext = _media_ext_from_url_or_mime("", b_mime) or "mp4"
            b_sz = _fmt_size_mb(blob_meta.get("size"))
            is_aud = b_mime.lower().startswith("audio/") or b_ext in ("mp3", "m4a", "ogg", "wav", "aac", "opus")
            blob_opts.append({
                "label": (f"{b_ext.upper()} • Captured Audio" if is_aud else f"{b_ext.upper()} • Captured Video") + (f" ({b_sz})" if b_sz else ""),
                "height": -1 if is_aud else 720,
                "ext": b_ext,
                "badge": "AUDIO" if is_aud else "HD",
                "size_str": b_sz,
                "is_blob": True,
                "blob_url": b_url,
                "format_spec": "",
            })

    if not is_yt_or_known:
        seen_direct: set[str] = set()
        direct_opts: list[dict] = []
        resolved_title = clean_page_title or "video"
        explicit_server_title = ""

        for cand in (media_src, url):
            cand_clean = (cand or "").strip()
            if not cand_clean or cand_clean in seen_direct:
                continue
            if (
                is_warmup
                and cand_clean != (media_src or "").strip()
                and page_url
                and cand_clean == page_url.strip()
                and not Path(urllib.parse.urlparse(cand_clean).path.lower()).suffix in (_DIRECT_MEDIA_EXTS + _STREAM_MANIFEST_EXTS)
            ):
                continue
            t_cand, opt_cand, is_exp = _probe_direct_media_option(
                cand_clean,
                referer=page_url or url,
                preferred_title=clean_page_title,
                allow_opaque_media=(cand_clean == (media_src or "").strip()),
            )
            if opt_cand:
                seen_direct.add(cand_clean)
                direct_opts.append(opt_cand)
                if t_cand and is_exp and not explicit_server_title:
                    explicit_server_title = t_cand
                    resolved_title = t_cand
                elif t_cand and not clean_page_title:
                    resolved_title = t_cand

        sniffed_opts = _build_sniffed_media_options(
            sniffed_streams, exclude_urls=seen_direct, preferred_title=resolved_title
        )
        if (
            not explicit_server_title
            and not direct_opts
            and sniffed_opts
            and sniffed_opts[0].get("format_spec") == "__HTTP__"
            and not sniffed_opts[0].get("explicit_title")
        ):
            _, opt_probed, exp_probed = _probe_direct_media_option(
                sniffed_opts[0]["direct_http_url"],
                referer=page_url or url,
                preferred_title=resolved_title,
            )
            if opt_probed and exp_probed:
                sniffed_opts[0] = opt_probed
        if not explicit_server_title:
            for s_opt in sniffed_opts:
                if s_opt.get("explicit_title") and s_opt.get("title"):
                    explicit_server_title = str(s_opt["title"])
                    resolved_title = explicit_server_title
                    break
        combined_non_yt = direct_opts + blob_opts + sniffed_opts
        # If the URL itself is a direct video/audio file, or we already captured concrete media on this page,
        # return immediately unless there are no direct/blob captures yet and yt-dlp might extract better formats.
        url_is_direct = url in seen_direct
        if url_is_direct or direct_opts or blob_opts or sniffed_opts:
            res = {"title": resolved_title, "options": combined_non_yt}
            if url_is_direct:
                with _VIDEO_FORMAT_LOCK:
                    _VIDEO_FORMAT_CACHE[url] = (time.monotonic(), res)
            return res
        if is_warmup:
            return {"title": resolved_title, "options": []}

    # Show full HD/4K/MP3 formats always; ensure_ffmpeg() auto-fetches ffmpeg on first HD merge.
    has_ffmpeg = True
    default_spec = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"

    # Fast path: if browser already provided live player streamingData, build immediate options
    # (and only enrich with yt-dlp if player data had no video heights).
    browser_result: dict | None = None
    if has_browser_data and page_data is not None:
        b_title, b_dur, b_fmts, b_subs = _page_data_to_formats(page_data)
        browser_result = _build_options_from_formats(
            b_title, b_dur, b_fmts, has_ffmpeg, default_spec,
            sniffed_streams=sniffed_streams, subtitles=b_subs,
        )
        if any(o.get("height", 0) >= 144 for o in browser_result["options"]):
            with _VIDEO_FORMAT_LOCK:
                _VIDEO_FORMAT_CACHE[fmt_cache_key] = (time.monotonic(), browser_result)
            _prewarm_ytdlp_stream_cache(url)
            return browser_result

    wait_event: threading.Event | None = None
    is_owner = False
    with _VIDEO_FORMAT_LOCK:
        if not force_refresh and fmt_cache_key in _VIDEO_FORMAT_CACHE:
            ts, cached = _VIDEO_FORMAT_CACHE[fmt_cache_key]
            if now - ts < _VIDEO_CACHE_TTL and len(cached.get("options") or []) > 3:
                return cached
        if fmt_cache_key in _VIDEO_FORMAT_INFLIGHT:
            wait_event = _VIDEO_FORMAT_INFLIGHT[fmt_cache_key]
        else:
            wait_event = threading.Event()
            _VIDEO_FORMAT_INFLIGHT[fmt_cache_key] = wait_event
            is_owner = True

    if not is_owner and wait_event is not None:
        wait_event.wait(timeout=15.0)
        with _VIDEO_FORMAT_LOCK:
            if fmt_cache_key in _VIDEO_FORMAT_CACHE:
                return _VIDEO_FORMAT_CACHE[fmt_cache_key][1]

    try:
        ydl_opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "socket_timeout": 5,
            "retries": 1,
            "extractor_retries": 1,
            "ignore_no_formats_error": True,
        }
        _apply_ytdlp_runtime_opts(ydl_opts)

        info = _resolve_and_cache_ytdlp_info(
            url, ydl_opts, need_video_heights=is_yt_or_known, max_seconds=15.0 if is_yt_or_known else 8.0
        )
        title = _sanitize_filename(info.get("title") or clean_page_title or "video")
        duration = float(info.get("duration") or 0)
        formats = info.get("formats") or []

        result = _build_options_from_formats(
            title, duration, formats, has_ffmpeg, default_spec,
            sniffed_streams=sniffed_streams,
        )
        has_real_heights = any(o.get("height", 0) >= 144 for o in result["options"])
        if not has_real_heights and browser_result:
            return browser_result
        if not has_real_heights and not is_yt_or_known:
            fallback_sniffed = blob_opts + _build_sniffed_media_options(sniffed_streams)
            return {"title": clean_page_title or title, "options": fallback_sniffed}
        if has_real_heights:
            with _VIDEO_FORMAT_LOCK:
                _VIDEO_FORMAT_CACHE[fmt_cache_key] = (time.monotonic(), result)
        return result
    except Exception:
        if browser_result:
            return browser_result
        fallback_sniffed = blob_opts + _build_sniffed_media_options(sniffed_streams)
        if not is_yt_or_known:
            return {"title": clean_page_title or "video", "options": fallback_sniffed}
        return {
            "title": clean_page_title or "video",
            "options": [{
                "label": "MP4 • Best Quality",
                "height": 0,
                "ext": "mp4",
                "badge": "HD",
                "size_str": "",
                "format_spec": default_spec,
            }],
        }
    finally:
        if is_owner:
            with _VIDEO_FORMAT_LOCK:
                ev = _VIDEO_FORMAT_INFLIGHT.pop(fmt_cache_key, None)
                if ev:
                    ev.set()


_SSL_CTX_LOCK = threading.Lock()
_SHARED_SSL_CTX = None


def _get_shared_ssl_context():
    """Return a cached SSLContext so multi-connection sessions never re-parse certifi CA bundles."""
    global _SHARED_SSL_CTX
    if _SHARED_SSL_CTX is not None:
        return _SHARED_SSL_CTX
    with _SSL_CTX_LOCK:
        if _SHARED_SSL_CTX is None:
            import ssl
            try:
                import certifi
                _SHARED_SSL_CTX = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                _SHARED_SSL_CTX = ssl.create_default_context()
    return _SHARED_SSL_CTX


class _FastHTTPAdapter(requests.adapters.HTTPAdapter):
    """HTTPAdapter reusing a shared SSLContext across threads to cut TLS setup overhead on low-spec PCs."""

    def __init__(self, ssl_ctx, *args, **kwargs):
        self._ssl_ctx = ssl_ctx
        super().__init__(*args, **kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        if self._ssl_ctx is not None:
            pool_kwargs["ssl_context"] = self._ssl_ctx
        return super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        if self._ssl_ctx is not None:
            proxy_kwargs["ssl_context"] = self._ssl_ctx
        return super().proxy_manager_for(proxy, **proxy_kwargs)


def build_session_and_proxies(url: str, settings: dict | None) -> tuple[requests.Session, dict | None]:
    """Create a requests.Session with browser cookies, cached SSLContext, and IDM Proxy/Socks settings."""
    sess = requests.Session()
    try:
        adapter = _FastHTTPAdapter(_get_shared_ssl_context(), pool_connections=16, pool_maxsize=16)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
    except Exception:
        pass
    _load_browser_cookies_into_session(sess)
    if not settings:
        return sess, None
    mode = settings.get("proxy_mode")
    if not mode:
        mode = "manual" if settings.get("proxy_enabled") else "none"
    if mode == "none":
        sess.trust_env = False
        return sess, None
    if mode == "system":
        sess.trust_env = True
        return sess, None
    sess.trust_env = False
    return sess, build_proxies(url, settings)


def build_proxies(url: str, settings: dict | None) -> dict | None:
    """Resolve requests-compatible proxies dictionary based on IDM Proxy/Socks settings."""
    if not settings:
        return None
    mode = settings.get("proxy_mode")
    if not mode:
        mode = "manual" if settings.get("proxy_enabled") else "none"

    if mode != "manual":
        return None

    host = urllib.parse.urlparse(url).hostname or ""
    if settings.get("proxy_bypass_local", True) and host in ("localhost", "127.0.0.1", "::1"):
        return {"http": None, "https": None}

    exceptions_raw = settings.get("proxy_exceptions") or ""
    for pat in re.split(r"[,;\s]+", exceptions_raw):
        pat = pat.strip().lower()
        if pat and (host.lower() == pat or host.lower().endswith("." + pat.lstrip("*."))):
            return {"http": None, "https": None}

    auth_prefix = ""
    if settings.get("proxy_auth_enabled") and settings.get("proxy_user"):
        u = urllib.parse.quote(settings["proxy_user"], safe="")
        p = urllib.parse.quote(settings.get("proxy_pass") or "", safe="")
        auth_prefix = f"{u}:{p}@"

    def _fmt(scheme: str, h: str, port: str) -> str:
        h = (h or "").strip()
        if not h:
            return ""
        if "://" in h:
            return h
        p_part = f":{port.strip()}" if (port or "").strip() else ""
        return f"{scheme}://{auth_prefix}{h}{p_part}"

    http_p = _fmt("http", settings.get("proxy_http_host", ""), settings.get("proxy_http_port", ""))
    https_p = _fmt("http", settings.get("proxy_https_host", ""), settings.get("proxy_https_port", ""))
    socks_h = (settings.get("proxy_socks_host") or "").strip()
    socks_port = (settings.get("proxy_socks_port") or "").strip()
    socks_scheme = settings.get("proxy_socks_type") or "socks5"
    socks_p = _fmt(socks_scheme, socks_h, socks_port) if socks_h else ""

    proxies: dict[str, str] = {}
    if http_p:
        proxies["http"] = http_p
    if https_p:
        proxies["https"] = https_p
    elif http_p:
        proxies["https"] = http_p
    if not proxies and socks_p:
        proxies = {"http": socks_p, "https": socks_p}
    if not proxies and settings.get("proxy_url"):
        legacy = settings["proxy_url"].strip()
        proxies = {"http": legacy, "https": legacy}
    return proxies or None


def resolve_site_auth(url: str, settings: dict | None, user: str = "", password: str = "") -> tuple[str, str] | None:
    """Return (username, password) from explicit creds or matching Site Logins entry."""
    if user:
        return (user, password)
    if not settings:
        return None
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for entry in settings.get("site_logins") or []:
        site = (entry.get("site") or "").strip().lower()
        if site and (site in host or host in site):
            u = (entry.get("user") or "").strip()
            p = entry.get("password") or ""
            if u:
                return (u, p)
    return None


def resolve_max_connections(url: str, requested_conns: int, settings: dict | None) -> int:
    """Apply Site Rules per-domain connection cap and clamp to 1..32."""
    conns = max(1, min(32, int(requested_conns or 8)))
    if settings:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        for rule in settings.get("site_rules") or []:
            dom = (rule.get("domain") or "").strip().lower()
            if dom and (host == dom or host.endswith("." + dom)):
                cap = max(1, min(32, int(rule.get("max_connections") or conns)))
                conns = min(conns, cap)
    return conns


def get_dialup_connections() -> list[str]:
    """List Windows RAS/Dial-Up connection names if available."""
    if sys.platform != "win32":
        return []
    try:
        import winreg

        names: list[str] = []
        pbk = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Network" / "Connections" / "Pbk" / "rasphone.pbk"
        if pbk.is_file():
            for line in pbk.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    names.append(line[1:-1])
        return names
    except Exception:
        return []


def dial_connection(settings: dict) -> bool:
    if sys.platform != "win32" or not settings.get("dialup_enabled"):
        return True
    conn = (settings.get("dialup_connection") or "").strip()
    if not conn:
        return True
    attempts = max(1, int(settings.get("dialup_redial_attempts") or 1))
    delay = max(1, int(settings.get("dialup_redial_delay") or 5))
    user = settings.get("dialup_user") or ""
    pw = settings.get("dialup_pass") or ""
    cmd = ["rasdial", conn]
    if user:
        cmd.extend([user, pw])
    for idx in range(attempts):
        try:
            res = subprocess.run(
                cmd,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass
        if idx < attempts - 1:
            time.sleep(delay)
    return False


def hangup_dialup(settings: dict) -> None:
    if sys.platform != "win32":
        return
    conn = (settings.get("dialup_connection") or "").strip()
    cmd = ["rasdial", conn, "/DISCONNECT"] if conn else ["rasdial", "/DISCONNECT"]
    try:
        subprocess.run(
            cmd,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass


_NO_HEAD_LOCK = threading.Lock()
_NO_HEAD_HOSTS: set[str] = set()
_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_META_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_PREFETCH_STREAMS: dict[tuple[str, str], "_PrefetchedStream"] = {}
_PREFETCH_MAX_BYTES = 16 * 1024 * 1024
_PROBE_META_TTL = 60.0
_PREFETCH_TTL = 120.0


def _url_host(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    except Exception:
        return ""


def _should_skip_head(url: str) -> bool:
    host = _url_host(url)
    if host.endswith(".googleusercontent.com") or host in ("docs.google.com", "drive.google.com"):
        return True
    with _NO_HEAD_LOCK:
        if host in _NO_HEAD_HOSTS:
            return True
    try:
        p = urllib.parse.urlparse(url)
        pq = (p.path + "?" + p.query).lower()
        if "/pdf/" in pq or "exportformat=pdf" in pq or "format=pdf" in pq:
            return True
    except Exception:
        pass
    return False


def _is_dynamic_single_get_url(url: str) -> bool:
    host = _url_host(url)
    if host.endswith(".googleusercontent.com"):
        return True
    if host in ("docs.google.com", "drive.google.com"):
        try:
            p = urllib.parse.urlparse(url)
            pq = (p.path + "?" + p.query).lower()
            if "/export" in pq or "/pdf/" in pq or "exportformat=" in pq or "format=" in pq:
                return True
        except Exception:
            pass
    return False


def _mark_no_head_host(url: str) -> None:
    host = _url_host(url)
    if not host:
        return
    with _NO_HEAD_LOCK:
        if len(_NO_HEAD_HOSTS) >= 256:
            _NO_HEAD_HOSTS.clear()
        _NO_HEAD_HOSTS.add(host)


class _PrefetchedStream:
    """Drains a single-GET non-range response into a temp file so AddUrlDialog + Start Download use 1 request."""

    def __init__(
        self,
        url: str,
        referer: str,
        meta: dict,
        resp: requests.Response,
        sess: requests.Session,
        temp_dir: Path,
    ) -> None:
        self.url = url
        self.referer = referer or ""
        self.meta = dict(meta)
        self.created_at = time.monotonic()
        self.done_event = threading.Event()
        self.abort_event = threading.Event()
        self.written = 0
        self.ok = False
        temp_dir.mkdir(parents=True, exist_ok=True)
        self.temp_path = temp_dir / f"prefetch_{uuid.uuid4().hex[:12]}.part"
        self.temp_path.touch()
        self._thread = threading.Thread(target=self._drain, args=(resp, sess), daemon=True)
        self._thread.start()

    def _drain(self, resp: requests.Response, sess: requests.Session) -> None:
        try:
            with open(self.temp_path, "wb", buffering=262144) as fh:
                for chunk in resp.iter_content(chunk_size=16384):
                    if self.abort_event.is_set():
                        self.ok = False
                        return
                    if not chunk:
                        continue
                    if self.written + len(chunk) > _PREFETCH_MAX_BYTES:
                        self.ok = False
                        return
                    fh.write(chunk)
                    self.written += len(chunk)
            if not self.abort_event.is_set():
                self.ok = True
        except Exception:
            self.ok = False
        finally:
            try:
                resp.close()
            except Exception:
                pass
            try:
                sess.close()
            except Exception:
                pass
            if not self.ok:
                self.cleanup()
            self.done_event.set()

    def abort(self) -> None:
        self.abort_event.set()
        self.cleanup()

    def cleanup(self) -> None:
        try:
            self.temp_path.unlink(missing_ok=True)
        except Exception:
            pass


def _purge_expired_caches_locked(now: float) -> None:
    for k, (ts, _) in list(_PROBE_META_CACHE.items()):
        if now - ts > _PROBE_META_TTL:
            _PROBE_META_CACHE.pop(k, None)
    for k, st in list(_PREFETCH_STREAMS.items()):
        if now - st.created_at > _PREFETCH_TTL:
            _PREFETCH_STREAMS.pop(k, None)
            st.abort()


def _cache_probe_meta(url: str, referer: str, meta: dict) -> None:
    now = time.monotonic()
    with _PROBE_CACHE_LOCK:
        _purge_expired_caches_locked(now)
        _PROBE_META_CACHE[(url, referer or "")] = (now, dict(meta))


def _get_cached_probe_meta(url: str, referer: str = "") -> dict | None:
    now = time.monotonic()
    with _PROBE_CACHE_LOCK:
        _purge_expired_caches_locked(now)
        entry = _PROBE_META_CACHE.get((url, referer or ""))
        if not entry and referer:
            entry = _PROBE_META_CACHE.get((url, ""))
        if entry:
            return dict(entry[1])
    return None


def _should_prefetch_resp(resp: requests.Response, meta: dict) -> bool:
    if getattr(resp, "status_code", 0) != 200:
        return False
    if meta.get("is_video"):
        return False
    accept_ranges = (resp.headers.get("Accept-Ranges") or "").strip().lower()
    if accept_ranges == "bytes":
        return False
    ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype in ("text/html", "application/xhtml+xml"):
        return False
    clen = int(meta.get("total_size") or 0)
    return 0 <= clen <= _PREFETCH_MAX_BYTES


def _start_prefetched_stream(
    url: str,
    referer: str,
    meta: dict,
    resp: requests.Response,
    sess: requests.Session,
    settings: dict | None,
) -> None:
    now = time.monotonic()
    key = (url, referer or "")
    stream = _PrefetchedStream(url, referer or "", meta, resp, sess, get_temp_dir(settings or {}))
    with _PROBE_CACHE_LOCK:
        _purge_expired_caches_locked(now)
        old = _PREFETCH_STREAMS.pop(key, None)
        if old is not None:
            old.abort()
        while len(_PREFETCH_STREAMS) >= 8:
            oldest_k = min(_PREFETCH_STREAMS, key=lambda k: _PREFETCH_STREAMS[k].created_at)
            oldest = _PREFETCH_STREAMS.pop(oldest_k, None)
            if oldest is not None:
                oldest.abort()
        _PREFETCH_STREAMS[key] = stream


def _pop_prefetched_stream(url: str, referer: str = "") -> _PrefetchedStream | None:
    now = time.monotonic()
    with _PROBE_CACHE_LOCK:
        _purge_expired_caches_locked(now)
        st = _PREFETCH_STREAMS.pop((url, referer or ""), None)
        if st is None and referer:
            st = _PREFETCH_STREAMS.pop((url, ""), None)
        return st


def discard_prefetched_probe(url: str, referer: str = "") -> None:
    """Abort and clean up any prefetched stream if the user cancels AddUrlDialog."""
    if not url:
        return
    with _PROBE_CACHE_LOCK:
        st = _PREFETCH_STREAMS.pop((url, referer or ""), None)
        if st is not None:
            st.abort()
        if not referer:
            for k in [k for k in _PREFETCH_STREAMS if k[0] == url]:
                old = _PREFETCH_STREAMS.pop(k, None)
                if old is not None:
                    old.abort()


def probe_url(
    url: str,
    timeout: int = 12,
    settings: dict | None = None,
    auth: tuple[str, str] | None = None,
    referer: str = "",
) -> dict:
    """Probe URL for filename, total_size, range support, ETag, and Last-Modified."""
    if is_video_page_url(url):
        try:
            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "socket_timeout": 5,
                "retries": 1,
                "extractor_retries": 1,
            }
            _apply_ytdlp_runtime_opts(ydl_opts)
            info = _resolve_and_cache_ytdlp_info(
                url, ydl_opts, need_video_heights=True, max_seconds=16.0
            )
            title = _sanitize_filename(info.get("title") or "video")
            ext = info.get("ext") or "mp4"
            size = info.get("filesize") or info.get("filesize_approx") or 0
            return {
                "filename": f"{title}.{ext}",
                "total_size": int(size),
                "supports_range": False,
                "is_video": True,
                "etag": "",
                "last_modified": "",
            }
        except Exception:
            return {
                "filename": "video.mp4",
                "total_size": 0,
                "supports_range": False,
                "is_video": True,
                "etag": "",
                "last_modified": "",
            }

    ua = (settings or {}).get("custom_user_agent") or USER_AGENT
    headers = {"User-Agent": ua}
    if referer:
        headers["Referer"] = referer
    sess, proxies = build_session_and_proxies(url, settings)
    resolved_auth = auth or resolve_site_auth(url, settings)
    def _result_from_resp(r_obj) -> dict:
        hdrs = r_obj.headers
        ctype = (hdrs.get("Content-Type") or "").split(";")[0].strip().lower()
        cr = hdrs.get("Content-Range", "")
        total_val = 0
        if r_obj.status_code == 206 and "/" in cr:
            try:
                total_val = int(cr.split("/")[-1])
            except ValueError:
                total_val = 0
        if total_val <= 0:
            try:
                total_val = int(hdrs.get("Content-Length") or 0)
            except ValueError:
                total_val = 0
        accept_ranges = hdrs.get("Accept-Ranges", "").lower() == "bytes" or r_obj.status_code == 206
        filename = extract_filename_from_headers_or_url(hdrs, r_obj.url)
        has_cd = bool(_parse_content_disposition(hdrs.get("Content-Disposition") or hdrs.get("content-disposition") or ""))
        if not has_cd:
            _, q_exp = _extract_query_filename(r_obj.url)
            has_cd = q_exp
        return {
            "filename": filename,
            "has_content_disposition": has_cd,
            "total_size": total_val,
            "supports_range": accept_ranges and total_val > 0,
            "is_video": ctype.startswith(("video/", "audio/")),
            "content_type": ctype,
            "etag": hdrs.get("ETag", ""),
            "last_modified": hdrs.get("Last-Modified", ""),
        }

    try:
        if _is_dynamic_single_get_url(url):
            r_dyn = sess.get(
                url, headers=headers, stream=True, allow_redirects=True, timeout=timeout, proxies=proxies, auth=resolved_auth
            )
            if r_dyn.status_code in (200, 206):
                res = _result_from_resp(r_dyn)
                _cache_probe_meta(url, referer, res)
                if _should_prefetch_resp(r_dyn, res):
                    _start_prefetched_stream(url, referer, res, r_dyn, sess, settings)
                else:
                    r_dyn.close()
                return res
            r_dyn.close()

        need_get_probe = _should_skip_head(url)
        if not need_get_probe:
            resp = sess.head(
                url, headers=headers, allow_redirects=True, timeout=timeout, proxies=proxies, auth=resolved_auth
            )
            if resp.status_code >= 400:
                _mark_no_head_host(url)
            need_get_probe = (
                resp.status_code in (403, 405, 501)
                or ("Content-Length" not in resp.headers and "Content-Type" not in resp.headers)
                or resp.status_code >= 400
            )
            if not need_get_probe:
                res = _result_from_resp(resp)
                _cache_probe_meta(url, referer, res)
                return res

        range_hdrs = {**headers, "Range": "bytes=0-0"}
        r2 = sess.get(
            url,
            headers=range_hdrs,
            stream=True,
            allow_redirects=True,
            timeout=timeout,
            proxies=proxies,
            auth=resolved_auth,
        )
        if r2.status_code in (200, 206):
            res = _result_from_resp(r2)
            _cache_probe_meta(url, referer, res)
            if _should_prefetch_resp(r2, res):
                _start_prefetched_stream(url, referer, res, r2, sess, settings)
            else:
                r2.close()
            return res
        r2.close()
        with sess.get(
            url,
            headers=headers,
            stream=True,
                allow_redirects=True,
                timeout=timeout,
                proxies=proxies,
                auth=resolved_auth,
            ) as r3:
                return _result_from_resp(r3)
        return _result_from_resp(resp)
    except Exception:
        return {
            "filename": extract_filename_from_headers_or_url({}, url),
            "total_size": 0,
            "supports_range": False,
            "is_video": False,
            "content_type": "",
            "etag": "",
            "last_modified": "",
        }


class DownloadTask:
    """Manages execution, pause/resume, throttling, retries, and speed tracking for one DownloadItem."""

    def __init__(
        self,
        item: DownloadItem,
        storage: StorageManager,
        get_settings: Callable[[], dict],
        on_update: Callable[[DownloadItem], None],
        active_count_fn: Callable[[], int] | None = None,
    ) -> None:
        self.item = item
        self.storage = storage
        self.get_settings = get_settings
        self.on_update = on_update
        self.active_count_fn = active_count_fn
        self._stop_event = threading.Event()
        self._superseded = False
        self._lock = threading.Lock()
        self._throttle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._bytes_since_tick = 0
        self._last_tick = time.monotonic()
        self._bucket_bytes = 0
        self._bucket_start = time.monotonic()
        self._start_time = time.monotonic()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._start_time = time.monotonic()
        self.item.merge_pct = -1.0
        self.item.merge_done_bytes = 0
        self.item.merge_total_bytes = 0
        self.item.status = "Downloading"
        self.item.error_message = ""
        self.item.last_try = datetime.now().strftime("%b %d")
        self.storage.update_download(self.item)
        self.on_update(self.item)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        play_sound_event("start", self.get_settings())

    def stop(self) -> None:
        self._stop_event.set()

    def _effective_speed_limit_kbps(self, settings: dict) -> int:
        item_cap = int(self.item.speed_limit_kbps or 0)
        global_on = bool(settings.get("speed_limiter_enabled", False))
        global_raw = int(settings.get("speed_limit_kbps") or 0)
        # Support both explicit speed_limiter_enabled flag and direct speed_limit_kbps > 0
        global_cap = global_raw if (global_on or global_raw > 0) and global_raw > 0 else 0
        if global_cap > 0 and self.active_count_fn:
            active = max(1, self.active_count_fn())
            global_cap = max(8, global_cap // active)
        if item_cap > 0 and global_cap > 0:
            return min(item_cap, global_cap)
        return item_cap or global_cap

    def _check_and_update_quota(self, count: int, settings: dict) -> None:
        if not settings.get("quota_enabled"):
            return
        now = time.time()
        window_sec = max(1, int(settings.get("quota_hours") or 24)) * 3600
        win_start = float(settings.get("quota_window_start") or 0.0)
        if now - win_start > window_sec:
            settings["quota_window_start"] = now
            settings["quota_used_bytes"] = 0
        used = int(settings.get("quota_used_bytes") or 0) + count
        settings["quota_used_bytes"] = used
        limit_bytes = max(1, int(settings.get("quota_mb") or 5000)) * 1024 * 1024
        if used > limit_bytes:
            raise RuntimeError("Download quota limit reached (Connection > Download Limits)")

    def _record_bytes(self, count: int) -> None:
        with self._lock:
            self.item.downloaded_size += count
            self._bytes_since_tick += count

        settings = self.get_settings()
        self._check_and_update_quota(count, settings)
        limit_kbps = self._effective_speed_limit_kbps(settings)
        if limit_kbps > 0:
            max_bps = limit_kbps * 1024
            with self._throttle_lock:
                self._bucket_bytes += count
                elapsed = max(0.001, time.monotonic() - self._bucket_start)
                expected = self._bucket_bytes / max_bps
                if expected > elapsed:
                    time.sleep(min(0.35, expected - elapsed))
                if elapsed >= 1.0:
                    self._bucket_bytes = 0
                    self._bucket_start = time.monotonic()

    def _speed_monitor_loop(self, done_event: threading.Event) -> None:
        last_persist = time.monotonic()
        while not done_event.is_set() and not self._stop_event.is_set():
            time.sleep(0.45)
            now = time.monotonic()
            with self._lock:
                dt = max(0.05, now - self._last_tick)
                speed = self._bytes_since_tick / dt
                self._bytes_since_tick = 0
                self._last_tick = now
                self.item.elapsed_seconds = max(0.0, now - self._start_time)
                if self.item.merge_pct < 0.0:
                    self.item.speed = speed
                    if self.item.total_size > 0 and speed > 0:
                        remaining = max(0, self.item.total_size - self.item.downloaded_size)
                        self.item.eta = remaining / speed
                    else:
                        self.item.eta = None

            if now - last_persist >= 2.0:
                self.storage.update_download(self.item)
                last_persist = now

            if not done_event.is_set() and self.item.status == "Downloading":
                self.on_update(self.item)

    def _run_av_scan(self, filepath: str) -> None:
        if sys.platform != "win32" or not os.path.exists(filepath):
            return
        settings = self.get_settings()
        scanner = (settings.get("av_scanner_path") or r"C:\Program Files\Windows Defender\MpCmdRun.exe").strip()
        args_tmpl = (settings.get("av_scanner_args") or '-Scan -ScanType 3 -File "%1"').strip()
        if not os.path.exists(scanner):
            return
        try:
            if "%1" in args_tmpl:
                raw_args = shlex.split(args_tmpl.replace("%1", filepath), posix=False)
                raw_args = [a.strip('"') for a in raw_args]
            else:
                raw_args = shlex.split(args_tmpl, posix=False) + [filepath]
            subprocess.Popen(
                [scanner] + raw_args,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass

    def _run(self) -> None:
        done_event = threading.Event()
        monitor = threading.Thread(target=self._speed_monitor_loop, args=(done_event,), daemon=True)
        monitor.start()
        settings = self.get_settings()
        max_retries = max(0, int(settings.get("max_retries") if settings.get("max_retries") is not None else 2))
        retry_delay = max(1, int(settings.get("retry_delay") or 3))
        try:
            if settings.get("dialup_enabled"):
                dial_connection(settings)

            attempt = 0
            fmt_val = (self.item.format_spec or "").strip()
            url_path_lower = urllib.parse.urlparse(self.item.url).path.lower()
            use_ytdlp = (
                not fmt_val.startswith("__STAGE__")
                and fmt_val != "__HTTP__"
                and (
                    is_video_page_url(self.item.url)
                    or url_path_lower.endswith(_STREAM_MANIFEST_EXTS)
                    or bool(fmt_val)
                )
            )
            while True:
                try:
                    if fmt_val.startswith("__STAGE__"):
                        self._run_staged_blob()
                    elif use_ytdlp:
                        self._run_ytdlp()
                    else:
                        self._run_http()
                    break
                except Exception as exc:
                    if self._stop_event.is_set():
                        raise
                    if "quota limit" in str(exc).lower() or attempt >= max_retries:
                        raise
                    attempt += 1
                    self.item.error_message = f"Retry {attempt}/{max_retries}: {exc}"
                    self.on_update(self.item)
                    for _ in range(retry_delay * 4):
                        if self._stop_event.is_set():
                            return
                        time.sleep(0.25)

            if self.item.status == "Complete":
                done_event.set()
                if settings.get("av_scan_enabled"):
                    self._run_av_scan(self.item.full_path)
                play_sound_event("complete", settings)
                if settings.get("dialup_enabled") and settings.get("dialup_hangup_done"):
                    hangup_dialup(settings)
                if self.item.hangup_on_complete:
                    hangup_dialup(settings)
        except Exception as exc:
            if not self._stop_event.is_set() and not self._superseded:
                self.item.status = "Error"
                self.item.error_message = str(exc)
                play_sound_event("error", settings)
        finally:
            done_event.set()
            if self._superseded:
                return
            self._reset_merge_progress()
            self.item.speed = 0.0
            self.item.eta = None
            self.item.elapsed_seconds = max(0.0, time.monotonic() - self._start_time)
            if self._stop_event.is_set() and self.item.status == "Downloading":
                self.item.status = "Paused"
            self.storage.update_download(self.item)
            self.on_update(self.item)

    def _try_segmented_ytdlp(
        self,
        info: dict,
        want_mp3: bool,
        ffmpeg_path: str | None,
        settings: dict,
    ) -> bool:
        """Download direct HTTPS video/audio streams using multi-connection segments + ffmpeg merge."""
        streams = info.get("requested_formats") or [info]
        if not streams or len(streams) > 2:
            return False
        if (len(streams) == 2 or want_mp3) and not ffmpeg_path:
            return False

        timeout = max(8, int(settings.get("connection_timeout") or 30))
        stream_meta: list[dict] = []
        for s in streams:
            su = s.get("url") or ""
            proto = (s.get("protocol") or "").lower()
            if not su.startswith(("http://", "https://")) or proto not in ("https", "http"):
                return False
            hdrs = dict(s.get("http_headers") or {"User-Agent": USER_AGENT})
            cl = int(s.get("filesize") or s.get("filesize_approx") or 0)
            if cl <= 0 and "clen=" in su:
                try:
                    qs_clen = urllib.parse.parse_qs(urllib.parse.urlparse(su).query).get("clen")
                    if qs_clen and qs_clen[0].isdigit():
                        cl = int(qs_clen[0])
                except Exception:
                    pass
            ar = cl > 0
            if cl <= 0:
                try:
                    sess_p, proxies_p = build_session_and_proxies(su, settings)
                    with sess_p.get(
                        su,
                        headers={**hdrs, "Range": "bytes=0-0"},
                        stream=True,
                        allow_redirects=True,
                        timeout=10,
                        proxies=proxies_p,
                    ) as r_probe:
                        cr = r_probe.headers.get("Content-Range", "")
                        if r_probe.status_code == 206 and "/" in cr:
                            cl = int(cr.split("/")[-1])
                            ar = True
                        elif r_probe.headers.get("Accept-Ranges", "").lower() == "bytes":
                            cl = int(r_probe.headers.get("Content-Length") or 0)
                            ar = cl > 0
                except Exception:
                    return False
            if cl <= 0 or not ar:
                return False
            stream_meta.append({"url": su, "headers": hdrs, "size": cl, "ext": s.get("ext") or "mp4"})

        total_bytes = sum(m["size"] for m in stream_meta)
        if total_bytes <= 0:
            return False

        yt_title_raw = str(info.get("title") or "").strip()
        item_stem = Path(self.item.filename or "").stem
        if item_stem and (not yt_title_raw or _is_generic_media_stem(yt_title_raw)):
            title = _sanitize_filename(item_stem)
        else:
            title = _sanitize_filename(yt_title_raw or item_stem or "video")
        if want_mp3:
            ext_out = "mp3"
        elif len(stream_meta) == 2:
            ext_out = "mp4"
        else:
            ext_out = stream_meta[0]["ext"] or "mp4"

        self.item.filename = f"{title}.{ext_out}"
        self.item.category = categorize_filename(self.item.filename, settings)
        self.item.supports_range = True
        temp_dir = get_temp_dir(settings)

        num_conns = resolve_max_connections(self.item.url, self.item.connections, settings)
        if total_bytes <= 256 * 1024:
            num_conns = 1

        # Check if we can resume existing segments
        can_resume = (
            bool(self.item.segments)
            and self.item.total_size == total_bytes
            and all("stream_idx" in sg for sg in self.item.segments)
            and max(sg["stream_idx"] for sg in self.item.segments) < len(stream_meta)
        )

        if not can_resume:
            self.item.total_size = total_bytes
            segments: list[dict] = []
            if len(stream_meta) == 1:
                conns_per = [num_conns]
            else:
                # Audio stream is typically small (<10% of video); keep most connections on video
                v_sz = max(1, stream_meta[0]["size"])
                a_sz = stream_meta[1]["size"]
                if num_conns >= 4 and a_sz >= v_sz * 0.35:
                    a_conns = max(1, min(2, num_conns // 3))
                else:
                    a_conns = 1
                v_conns = max(1, num_conns - a_conns)
                conns_per = [v_conns, a_conns]

            seg_idx = 0
            for s_idx, m in enumerate(stream_meta):
                s_total = m["size"]
                n_c = conns_per[s_idx]
                if s_total <= 128 * 1024:
                    n_c = 1
                chunk = s_total // n_c
                for j in range(n_c):
                    start = j * chunk
                    end = s_total - 1 if j == n_c - 1 else (start + chunk - 1)
                    part_file = str(temp_dir / f"dl_{self.item.id}_yt_{seg_idx}.part")
                    segments.append({
                        "index": seg_idx,
                        "stream_idx": s_idx,
                        "start": start,
                        "end": end,
                        "downloaded": 0,
                        "file": part_file,
                    })
                    seg_idx += 1
            self.item.segments = segments
            self.item.downloaded_size = 0
            self.storage.update_download(self.item)
        else:
            total_dl = 0
            for seg in self.item.segments:
                p = Path(seg["file"])
                actual = p.stat().st_size if p.exists() else 0
                expected_max = seg["end"] - seg["start"] + 1
                seg["downloaded"] = min(actual, expected_max)
                total_dl += seg["downloaded"]
            self.item.downloaded_size = total_dl

        errors: list[Exception] = []

        def download_yt_seg(seg: dict) -> None:
            meta = stream_meta[seg["stream_idx"]]
            # Keep-alive <=8 MiB sub-ranges prevent googlevideo.com's >10 MB single-Range throttle (~0.4 MB/s -> 70+ MB/s)
            self._download_segment_ranges(
                seg=seg,
                url=meta["url"],
                headers=meta["headers"],
                settings=settings,
                sub_range_bytes=8 * 1024 * 1024,
                errors=errors,
            )

        with ThreadPoolExecutor(max_workers=max(1, len(self.item.segments))) as pool:
            futures = [pool.submit(download_yt_seg, seg) for seg in self.item.segments]
            for fut in futures:
                fut.result()

        if self._stop_event.is_set():
            return True
        if errors:
            raise errors[0]

        # Assemble per-stream part files with live merge progress
        stream_parts = [
            [sg["file"] for sg in self.item.segments if sg["stream_idx"] == s_idx]
            for s_idx in range(len(stream_meta))
        ]
        total_merge = sum(
            os.path.getsize(pf) for plist in stream_parts for pf in plist if os.path.exists(pf)
        )
        assembled: list[Path] = []
        done_so_far = 0
        for s_idx, m in enumerate(stream_meta):
            out_part = temp_dir / f"dl_{self.item.id}_stream_{s_idx}.{m['ext']}"
            done_so_far = self._merge_parts_with_progress(
                stream_parts[s_idx], out_part, base_done=done_so_far, total_bytes=total_merge
            )
            assembled.append(out_part)

        dest = unique_filepath(self.item.save_dir, self.item.filename)
        self.item.filename = os.path.basename(dest)
        cf_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        if want_mp3 and ffmpeg_path:
            self.item.merge_pct = 99.0
            self.on_update(self.item)
            merged_tmp = temp_dir / f"dl_{self.item.id}_merged{Path(dest).suffix or '.mp3'}"
            res = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y", "-i", str(assembled[0]), "-vn", "-ab", "320k", str(merged_tmp)],
                creationflags=cf_flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=False,
            )
            if res.returncode != 0:
                merged_tmp.unlink(missing_ok=True)
                err_tail = res.stderr.decode(errors="ignore").strip()[-350:]
                raise RuntimeError(f"FFmpeg audio conversion failed: {err_tail}")
            shutil.move(str(merged_tmp), dest)
        elif len(assembled) == 2 and ffmpeg_path:
            self.item.merge_pct = 99.0
            self.on_update(self.item)
            merged_tmp = temp_dir / f"dl_{self.item.id}_merged{Path(dest).suffix or '.mp4'}"
            res = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y", "-i", str(assembled[0]), "-i", str(assembled[1]), "-c", "copy", str(merged_tmp)],
                creationflags=cf_flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=False,
            )
            if res.returncode != 0:
                merged_tmp.unlink(missing_ok=True)
                err_tail = res.stderr.decode(errors="ignore").strip()[-350:]
                raise RuntimeError(f"FFmpeg merge failed: {err_tail}")
            shutil.move(str(merged_tmp), dest)
        else:
            shutil.move(str(assembled[0]), dest)

        self._reset_merge_progress()

        for seg in self.item.segments:
            try:
                os.remove(seg["file"])
            except OSError:
                pass
        for ap in assembled:
            try:
                if ap.exists():
                    ap.unlink()
            except OSError:
                pass

        self.item.total_size = os.path.getsize(dest)
        self.item.downloaded_size = self.item.total_size
        self.item.status = "Complete"
        return True

    def _run_staged_blob(self) -> None:
        import json

        raw = (self.item.format_spec or "")[len("__STAGE__"):]
        meta = json.loads(raw)
        stage_path = meta.get("path") or ""
        if not stage_path or not os.path.isfile(stage_path):
            raise FileNotFoundError("Captured browser blob data is no longer available.")
        actual_size = int(os.path.getsize(stage_path))
        self.item.total_size = actual_size
        self.item.downloaded_size = actual_size
        self.item.supports_range = False
        dest = unique_filepath(self.item.save_dir, self.item.filename or "downloaded_file")
        self.item.filename = os.path.basename(dest)
        self._merge_parts_with_progress([stage_path], dest, base_done=0, total_bytes=actual_size)
        self._reset_merge_progress()
        try:
            os.remove(stage_path)
        except OSError:
            pass
        self.item.downloaded_size = actual_size
        self.item.status = "Complete"

    def _run_ytdlp(self) -> None:
        import yt_dlp

        os.makedirs(self.item.save_dir, exist_ok=True)
        outtmpl = os.path.join(self.item.save_dir, "%(title).140s.%(ext)s")

        def progress_hook(d: dict) -> None:
            if self._stop_event.is_set():
                raise RuntimeError("Download paused by user")
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                if total:
                    self.item.total_size = int(total)
                delta = max(0, int(downloaded) - self.item.downloaded_size)
                if delta:
                    with self._lock:
                        self.item.downloaded_size = int(downloaded)
                        self._bytes_since_tick += delta
            elif status == "finished":
                fname = d.get("filename")
                if fname:
                    self.item.filename = os.path.basename(fname)
                    self.item.category = categorize_filename(self.item.filename, self.get_settings())

        ffmpeg_path = find_ffmpeg()
        settings = self.get_settings()
        raw_spec, direct_meta = _unpack_format_spec(self.item.format_spec or "")
        if raw_spec == "__YTDLP__":
            raw_spec = ""
        if not raw_spec:
            raw_spec = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        want_mp3 = raw_spec.startswith("__MP3__")
        if want_mp3:
            raw_spec = raw_spec[len("__MP3__"):]
        needs_ffmpeg = (
            want_mp3
            or ("+" in raw_spec)
            or bool(direct_meta and direct_meta.get("audio_url"))
            or urllib.parse.urlparse(self.item.url).path.lower().endswith(_STREAM_MANIFEST_EXTS)
        )
        if not ffmpeg_path and needs_ffmpeg:
            def _ff_status(msg: str) -> None:
                self.item.error_message = msg
                self.on_update(self.item)

            ffmpeg_path = ensure_ffmpeg(status_cb=_ff_status)
            self.item.error_message = ""
            self.on_update(self.item)
        fmt_spec = raw_spec if ffmpeg_path else _resolve_non_merging_format(raw_spec)
        ydl_headers = {"User-Agent": settings.get("custom_user_agent") or USER_AGENT}
        if self.item.referer:
            ydl_headers["Referer"] = self.item.referer
        if self.item.cookies:
            ydl_headers["Cookie"] = self.item.cookies
        ytdlp_conns = resolve_max_connections(self.item.url, self.item.connections, settings)
        ydl_opts = {
            "outtmpl": outtmpl,
            "format": fmt_spec,
            "http_headers": ydl_headers,
            "progress_hooks": [progress_hook],
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "socket_timeout": 8,
            "retries": 2,
            "fragment_retries": 3,
            "http_chunk_size": 8 * 1024 * 1024,
            "concurrent_fragment_downloads": min(16, max(4, ytdlp_conns)),
            "buffersize": 262144,
            "windowsfilenames": True,
        }
        _apply_ytdlp_runtime_opts(ydl_opts)
        if ffmpeg_path:
            ydl_opts["ffmpeg_location"] = ffmpeg_path
            if want_mp3:
                ydl_opts["postprocessors"] = [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }]
            elif "bestaudio" in fmt_spec and "bestvideo" in fmt_spec:
                ydl_opts["merge_output_format"] = "mp4"
        proxies = build_proxies(self.item.url, settings)
        if proxies:
            proxy_val = proxies.get("https") or proxies.get("http")
            if proxy_val:
                ydl_opts["proxy"] = proxy_val

        def _build_direct_fallback_info() -> dict | None:
            if not direct_meta or not direct_meta.get("video_url"):
                return None
            base_title = Path(self.item.filename or "video").stem or "video"
            v_url = str(direct_meta["video_url"])
            a_url = str(direct_meta.get("audio_url") or "")
            v_ext = "m4a" if str(direct_meta.get("ext") or "") in ("m4a", "mp3") else "mp4"
            hdrs = {"User-Agent": settings.get("custom_user_agent") or USER_AGENT}
            if self.item.referer:
                hdrs["Referer"] = self.item.referer
            req_streams = [{"url": v_url, "protocol": "https", "http_headers": hdrs, "ext": v_ext}]
            if a_url and v_ext == "mp4":
                req_streams.append({"url": a_url, "protocol": "https", "http_headers": hdrs, "ext": "m4a"})
            return {"title": base_title, "requested_formats": req_streams}

        def _resolve_from_cache(opts: dict) -> dict | None:
            cached = _get_cached_ytdlp_info(self.item.url)
            if not cached:
                return None
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.process_video_result(cached, download=False)
            except Exception:
                return None

        def _extract_info_only(opts: dict) -> dict:
            return _resolve_and_cache_ytdlp_info(
                self.item.url,
                opts,
                need_video_heights=True,
                max_seconds=25.0,
            )

        def _extract_and_dl(opts: dict) -> None:
            run_opts = dict(opts)
            item_stem = Path(self.item.filename or "").stem
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                info = ydl.extract_info(self.item.url, download=True)
                if info:
                    prepared = ydl.prepare_filename(info)
                    ext_target = ".mp3" if want_mp3 else ".mp4"
                    base_target = os.path.splitext(prepared)[0] + ext_target
                    final_path = base_target if os.path.exists(base_target) else prepared
                    if os.path.exists(final_path):
                        yt_stem = Path(final_path).stem
                        if (
                            item_stem
                            and not is_video_page_url(self.item.url)
                            and _is_generic_media_stem(yt_stem)
                            and not _is_generic_media_stem(item_stem)
                        ):
                            desired = unique_filepath(self.item.save_dir, f"{_sanitize_filename(item_stem)}{Path(final_path).suffix or ext_target}")
                            try:
                                shutil.move(final_path, desired)
                                final_path = desired
                            except OSError:
                                pass
                        self.item.filename = os.path.basename(final_path)
                        self.item.total_size = os.path.getsize(final_path)
                        self.item.downloaded_size = self.item.total_size
                        self.item.category = categorize_filename(self.item.filename, settings)

        try:
            active_opts = dict(ydl_opts)
            handled = False

            # Fast path 1: browser-captured direct HTTPS CDN streams (starts in <0.5s)
            direct_info = _build_direct_fallback_info()
            if direct_info and not self._stop_event.is_set():
                try:
                    handled = self._try_segmented_ytdlp(direct_info, want_mp3, ffmpeg_path, settings)
                except Exception:
                    handled = False

            # Fast path 2: cached yt-dlp info from recent format fetch (~78ms)
            info = None
            ytdlp_exc: Exception | None = None
            used_cache = False
            if not handled and not self._stop_event.is_set():
                info = _resolve_from_cache(active_opts)
                if info:
                    used_cache = True
                    try:
                        handled = self._try_segmented_ytdlp(info, want_mp3, ffmpeg_path, settings)
                    except Exception:
                        handled = False
                    if not handled and not self._stop_event.is_set():
                        _invalidate_cached_ytdlp_info(self.item.url)
                        info = None
                        used_cache = False

            # Full extraction path if direct/cached paths could not handle it
            if not handled and not self._stop_event.is_set():
                try:
                    info = _extract_info_only(active_opts)
                except Exception as first_exc:
                    if self._stop_event.is_set():
                        raise
                    if "requested format is not available" in str(first_exc).lower():
                        active_opts["format"] = (
                            "bestaudio/best" if want_mp3 else ("bestvideo+bestaudio/best" if ffmpeg_path else "best")
                        )
                        try:
                            info = _extract_info_only(active_opts)
                        except Exception as second_exc:
                            ytdlp_exc = second_exc
                    else:
                        ytdlp_exc = first_exc

                if info and not self._stop_event.is_set():
                    handled = self._try_segmented_ytdlp(info, want_mp3, ffmpeg_path, settings)

            if not handled and not self._stop_event.is_set():
                if ytdlp_exc is not None:
                    raise ytdlp_exc
                _extract_and_dl(active_opts)

            if not self._stop_event.is_set():
                self.item.status = "Complete"
        except Exception as exc:
            if self._stop_event.is_set():
                self.item.status = "Paused"
            else:
                raise exc

    def _build_request_headers(self, settings: dict) -> dict[str, str]:
        ua = settings.get("custom_user_agent") or USER_AGENT
        headers = {"User-Agent": ua}
        if self.item.referer:
            headers["Referer"] = self.item.referer
        if self.item.cookies:
            headers["Cookie"] = self.item.cookies
        if not settings.get("permanent_connection", True):
            headers["Connection"] = "close"
        return headers

    def _apply_cached_probe_to_item(self) -> bool:
        """Apply recently probed metadata so _run_http avoids redundant probe roundtrips."""
        meta = _get_cached_probe_meta(self.item.url, self.item.referer)
        if not meta:
            return False
        if meta.get("total_size") and self.item.total_size <= 0:
            self.item.total_size = int(meta["total_size"])
        self.item.supports_range = bool(meta.get("supports_range", self.item.supports_range))
        if meta.get("etag") and not self.item.etag:
            self.item.etag = str(meta["etag"])
        if meta.get("last_modified") and not self.item.last_modified:
            self.item.last_modified = str(meta["last_modified"])
        probed_name = str(meta.get("filename") or "").strip()
        cur_stem, cur_ext = os.path.splitext(self.item.filename or "")
        if probed_name and (
            not self.item.filename
            or not cur_ext
            or _is_generic_media_stem(cur_stem)
            or cur_stem.lower() in ("export", "print", "pdf", "view")
        ):
            self.item.filename = probed_name
            self.item.category = categorize_filename(probed_name, self.get_settings())
        self.storage.update_download(self.item)
        self.on_update(self.item)
        return True

    def _consume_prefetched_stream(self, stream: _PrefetchedStream, settings: dict) -> bool:
        """Consume a single-GET prefetched non-range stream directly into destination file."""
        meta = stream.meta or {}
        if meta.get("total_size") and self.item.total_size <= 0:
            self.item.total_size = int(meta["total_size"])
        self.item.supports_range = bool(meta.get("supports_range", False))
        if meta.get("etag") and not self.item.etag:
            self.item.etag = str(meta["etag"])
        if meta.get("last_modified") and not self.item.last_modified:
            self.item.last_modified = str(meta["last_modified"])

        probed_name = str(meta.get("filename") or "").strip()
        cur_stem, cur_ext = os.path.splitext(self.item.filename or "")
        if probed_name and (
            not self.item.filename
            or not cur_ext
            or _is_generic_media_stem(cur_stem)
            or cur_stem.lower() in ("export", "print", "pdf", "view")
        ):
            self.item.filename = probed_name
            self.item.category = categorize_filename(probed_name, settings)

        temp_dir = get_temp_dir(settings)
        temp_dir.mkdir(parents=True, exist_ok=True)
        part_path = temp_dir / f"dl_{self.item.id or 'tmp'}_single.part"
        offset = 0
        try:
            with open(part_path, "wb", buffering=1024 * 1024) as out_f, open(stream.temp_path, "rb") as in_f:
                while True:
                    if self._stop_event.is_set():
                        stream.abort()
                        part_path.unlink(missing_ok=True)
                        with self._lock:
                            self.item.downloaded_size = 0
                        return True
                    avail = stream.written
                    if avail > offset:
                        in_f.seek(offset)
                        chunk = in_f.read(min(262144, avail - offset))
                        if chunk:
                            out_f.write(chunk)
                            offset += len(chunk)
                            self._record_bytes(len(chunk))
                            continue
                    if stream.done_event.is_set():
                        avail = stream.written
                        if avail > offset:
                            in_f.seek(offset)
                            chunk = in_f.read(avail - offset)
                            if chunk:
                                out_f.write(chunk)
                                offset += len(chunk)
                                self._record_bytes(len(chunk))
                        break
                    stream.done_event.wait(0.03)
            if not stream.ok or offset <= 0:
                part_path.unlink(missing_ok=True)
                with self._lock:
                    self.item.downloaded_size = 0
                return False
            os.makedirs(self.item.save_dir, exist_ok=True)
            dest = unique_filepath(self.item.save_dir, self.item.filename)
            self.item.filename = os.path.basename(dest)
            shutil.move(str(part_path), dest)
            self.item.total_size = max(int(self.item.total_size or 0), offset)
            self.item.downloaded_size = offset
            self.item.status = "Complete"
            self.storage.update_download(self.item)
            self.on_update(self.item)
            return True
        except Exception:
            part_path.unlink(missing_ok=True)
            with self._lock:
                self.item.downloaded_size = 0
            return False
        finally:
            stream.cleanup()

    def _run_http(self) -> None:
        settings = self.get_settings()
        headers = self._build_request_headers(settings)
        auth = resolve_site_auth(self.item.url, settings, self.item.auth_user, self.item.auth_pass)

        if self.item.downloaded_size == 0:
            prefetched = _pop_prefetched_stream(self.item.url, self.item.referer)
            if prefetched is not None and self._consume_prefetched_stream(prefetched, settings):
                return
        if self.item.total_size <= 0 and not self._apply_cached_probe_to_item() and self.item.supports_range:
            info = probe_url(
                self.item.url,
                timeout=int(settings.get("connection_timeout") or 15),
                settings=settings,
                auth=auth,
                referer=self.item.referer,
            )
            self.item.total_size = info["total_size"]
            self.item.supports_range = info["supports_range"]
            self.item.etag = info.get("etag") or self.item.etag
            self.item.last_modified = info.get("last_modified") or self.item.last_modified
            cur_stem = Path(self.item.filename or "").stem
            if (
                not self.item.filename
                or _is_generic_media_stem(cur_stem)
                or (info.get("has_content_disposition") and info.get("filename") and not _is_generic_media_stem(Path(info["filename"]).stem))
            ):
                self.item.filename = info["filename"]
                self.item.category = categorize_filename(self.item.filename, settings)
            elif not os.path.splitext(self.item.filename)[1] and info.get("content_type"):
                ext_m = _ext_from_mime(info["content_type"])
                if ext_m:
                    self.item.filename += ext_m
                    self.item.category = categorize_filename(self.item.filename, settings)

        if self.item.downloaded_size == 0:
            prefetched_after = _pop_prefetched_stream(self.item.url, self.item.referer)
            if prefetched_after is not None and self._consume_prefetched_stream(prefetched_after, settings):
                return
        num_conns = resolve_max_connections(self.item.url, self.item.connections, settings)
        if not self.item.supports_range or self.item.total_size <= 256 * 1024:
            num_conns = 1

        if num_conns == 1:
            self._download_single_stream(headers, auth, settings)
        else:
            self._download_segmented(headers, auth, settings, num_conns)

    def _download_single_stream(self, headers: dict, auth: tuple[str, str] | None, settings: dict) -> None:
        temp_dir = get_temp_dir(settings)
        part_path = temp_dir / f"dl_{self.item.id}_single.part"
        existing = part_path.stat().st_size if part_path.exists() else 0
        req_headers = dict(headers)
        mode = "wb"
        if existing > 0 and self.item.supports_range:
            req_headers["Range"] = f"bytes={existing}-"
            mode = "ab"
            self.item.downloaded_size = existing
        else:
            self.item.downloaded_size = 0

        timeout = max(5, int(settings.get("connection_timeout") or 30))
        sess, proxies = build_session_and_proxies(self.item.url, settings)
        with sess.get(
            self.item.url,
            headers=req_headers,
            stream=True,
            allow_redirects=True,
            timeout=timeout,
            proxies=proxies,
            auth=auth,
        ) as resp:
            resp.raise_for_status()
            if mode == "ab" and resp.status_code != 206:
                mode = "wb"
                self.item.downloaded_size = 0
            if self.item.total_size <= 0:
                cl = resp.headers.get("Content-Length")
                if cl:
                    self.item.total_size = int(cl) + (existing if mode == "ab" else 0)
            self.item.etag = resp.headers.get("ETag") or self.item.etag
            self.item.last_modified = resp.headers.get("Last-Modified") or self.item.last_modified

            with open(part_path, mode, buffering=1024 * 1024) as f:
                for chunk in resp.iter_content(chunk_size=32768):
                    if self._stop_event.is_set():
                        return
                    if chunk:
                        f.write(chunk)
                        self._record_bytes(len(chunk))

        if self._stop_event.is_set():
            return

        dest = unique_filepath(self.item.save_dir, self.item.filename)
        self.item.filename = os.path.basename(dest)
        shutil.move(str(part_path), dest)
        if self.item.total_size <= 0:
            self.item.total_size = os.path.getsize(dest)
        self.item.downloaded_size = self.item.total_size
        self.item.status = "Complete"

    def _download_segment_ranges(
        self,
        seg: dict,
        url: str,
        headers: dict,
        settings: dict,
        auth: tuple[str, str] | None = None,
        sub_range_bytes: int = 8 * 1024 * 1024,
        errors: list[Exception] | None = None,
    ) -> None:
        """Stream a byte-range segment using persistent keep-alive sub-ranges to avoid CDN throttling."""
        if seg["start"] + seg["downloaded"] > seg["end"]:
            return
        timeout = max(5, int(settings.get("connection_timeout") or 30))
        mode = "ab" if seg["downloaded"] > 0 else "wb"
        try:
            t_sess, t_proxies = build_session_and_proxies(url, settings)
            with open(seg["file"], mode, buffering=1024 * 1024) as f:
                while not self._stop_event.is_set():
                    cur = seg["start"] + seg["downloaded"]
                    if cur > seg["end"]:
                        break
                    sub_end = (
                        min(seg["end"], cur + sub_range_bytes - 1)
                        if sub_range_bytes > 0
                        else seg["end"]
                    )
                    last_exc: Exception | None = None
                    for attempt in range(3):
                        if self._stop_event.is_set():
                            f.flush()
                            return
                        cur = seg["start"] + seg["downloaded"]
                        if cur > sub_end:
                            last_exc = None
                            break
                        seg_headers = dict(headers)
                        seg_headers["Range"] = f"bytes={cur}-{sub_end}"
                        try:
                            with t_sess.get(
                                url,
                                headers=seg_headers,
                                stream=True,
                                allow_redirects=True,
                                timeout=timeout,
                                proxies=t_proxies,
                                auth=auth,
                            ) as resp:
                                resp.raise_for_status()
                                if resp.status_code != 206 and not (cur == 0 and resp.status_code == 200):
                                    raise RuntimeError(
                                        f"Expected HTTP 206 Partial Content for range {cur}-{sub_end}, got {resp.status_code}"
                                    )
                                sub_limit = sub_end + 1
                                for chunk in resp.iter_content(chunk_size=32768):
                                    if self._stop_event.is_set():
                                        f.flush()
                                        return
                                    if not chunk:
                                        continue
                                    rem = sub_limit - (seg["start"] + seg["downloaded"])
                                    if rem <= 0:
                                        break
                                    if len(chunk) > rem:
                                        chunk = chunk[:rem]
                                    f.write(chunk)
                                    seg["downloaded"] += len(chunk)
                                    self._record_bytes(len(chunk))
                            if seg["start"] + seg["downloaded"] <= sub_end:
                                raise RuntimeError(
                                    f"Incomplete range read ({seg['start'] + seg['downloaded']}/{sub_end})"
                                )
                            last_exc = None
                            break
                        except Exception as exc:
                            last_exc = exc
                            if self._stop_event.is_set() or attempt >= 2:
                                raise
                            time.sleep(0.2 * (attempt + 1))
                    if last_exc is not None:
                        raise last_exc
        except Exception as exc:
            if not self._stop_event.is_set() and errors is not None:
                errors.append(exc)

    def _download_segmented(
        self, headers: dict, auth: tuple[str, str] | None, settings: dict, num_conns: int
    ) -> None:
        total = self.item.total_size
        temp_dir = get_temp_dir(settings)
        if not self.item.segments or len(self.item.segments) != num_conns:
            chunk_size = total // num_conns
            segments = []
            for i in range(num_conns):
                start = i * chunk_size
                end = total - 1 if i == num_conns - 1 else (start + chunk_size - 1)
                part_file = str(temp_dir / f"dl_{self.item.id}_seg_{i}.part")
                segments.append({
                    "index": i,
                    "start": start,
                    "end": end,
                    "downloaded": 0,
                    "file": part_file,
                })
            self.item.segments = segments
            self.item.downloaded_size = 0
            self.storage.update_download(self.item)
        else:
            total_dl = 0
            for seg in self.item.segments:
                p = Path(seg["file"])
                actual = p.stat().st_size if p.exists() else 0
                expected_max = seg["end"] - seg["start"] + 1
                seg["downloaded"] = min(actual, expected_max)
                total_dl += seg["downloaded"]
            self.item.downloaded_size = total_dl

        errors: list[Exception] = []
        url_l = self.item.url.lower()
        sub_bytes = 8 * 1024 * 1024 if ("googlevideo.com" in url_l or "/videoplayback" in url_l) else 16 * 1024 * 1024

        def download_segment(seg: dict) -> None:
            self._download_segment_ranges(
                seg=seg,
                url=self.item.url,
                headers=headers,
                settings=settings,
                auth=auth,
                sub_range_bytes=sub_bytes,
                errors=errors,
            )

        with ThreadPoolExecutor(max_workers=num_conns) as pool:
            futures = [pool.submit(download_segment, seg) for seg in self.item.segments]
            for fut in futures:
                fut.result()

        if self._stop_event.is_set():
            return
        if errors:
            raise errors[0]

        dest = unique_filepath(self.item.save_dir, self.item.filename)
        self.item.filename = os.path.basename(dest)
        part_files = [seg["file"] for seg in self.item.segments]
        total_merge = sum(os.path.getsize(pf) for pf in part_files if os.path.exists(pf))
        self._merge_parts_with_progress(part_files, dest, base_done=0, total_bytes=total_merge)
        self._reset_merge_progress()

        for seg in self.item.segments:
            try:
                os.remove(seg["file"])
            except OSError:
                pass

        self.item.downloaded_size = self.item.total_size
        self.item.status = "Complete"

    def _reset_merge_progress(self) -> None:
        self.item.merge_pct = -1.0
        self.item.merge_done_bytes = 0
        self.item.merge_total_bytes = 0

    def _merge_parts_with_progress(
        self,
        part_files: list[str | Path],
        dest_path: str | Path,
        base_done: int = 0,
        total_bytes: int | None = None,
    ) -> int:
        """Assemble part files into dest_path while emitting live merge percentage, rate, and ETA."""
        if total_bytes is None or total_bytes <= 0:
            total_bytes = max(1, sum(os.path.getsize(pf) for pf in part_files if os.path.exists(pf)))
        done = base_done
        self.item.merge_total_bytes = int(total_bytes)
        self.item.merge_done_bytes = int(done)
        self.item.merge_pct = min(100.0, (done / total_bytes) * 100.0)
        self.item.speed = 0.0
        self.item.eta = None
        self.on_update(self.item)

        t_start = time.monotonic()
        last_emit = t_start
        chunk_bytes = 4 * 1024 * 1024
        with open(dest_path, "wb", buffering=chunk_bytes) as out_f:
            for pf in part_files:
                with open(pf, "rb") as part_f:
                    while True:
                        if self._stop_event.is_set():
                            out_f.close()
                            try:
                                if os.path.exists(dest_path):
                                    os.remove(dest_path)
                            except OSError:
                                pass
                            raise RuntimeError("Download cancelled during file merge")
                        buf = part_f.read(chunk_bytes)
                        if not buf:
                            break
                        out_f.write(buf)
                        done += len(buf)
                        now = time.monotonic()
                        if now - last_emit >= 0.12:
                            elapsed = max(0.05, now - t_start)
                            copied_here = max(0, done - base_done)
                            rate = copied_here / elapsed
                            rem = max(0, total_bytes - done)
                            self.item.merge_done_bytes = int(done)
                            self.item.merge_pct = min(100.0, (done / total_bytes) * 100.0)
                            self.item.speed = rate
                            self.item.eta = (rem / rate) if rate > 0 else None
                            self.on_update(self.item)
                            last_emit = now

        self.item.merge_done_bytes = int(done)
        self.item.merge_pct = min(100.0, (done / total_bytes) * 100.0)
        self.item.eta = 0.0
        self.on_update(self.item)
        return done


class DownloadManagerEngine:
    """Coordinates active DownloadTasks and multi-queue Download Queues."""

    def __init__(
        self,
        storage: StorageManager,
        get_settings: Callable[[], dict],
        on_item_update: Callable[[DownloadItem], None],
        on_item_complete: Callable[[DownloadItem], None] | None = None,
        on_queue_complete: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.storage = storage
        self.get_settings = get_settings
        self.on_item_update = on_item_update
        self.on_item_complete = on_item_complete
        self.on_queue_complete = on_queue_complete
        self.tasks: dict[int, DownloadTask] = {}
        self.active_queues: set[str] = set()
        self._items_provider: Callable[[], list[DownloadItem]] | None = None
        self._completed_notified: set[int] = set()
        self._lock = threading.RLock()

    def set_items_provider(self, provider: Callable[[], list[DownloadItem]]) -> None:
        self._items_provider = provider

    @property
    def queue_running(self) -> bool:
        return len(self.active_queues) > 0

    @queue_running.setter
    def queue_running(self, val: bool) -> None:
        if not val:
            self.active_queues.clear()
        elif not self.active_queues:
            self.active_queues.add("Main download queue")

    def active_download_count(self) -> int:
        with self._lock:
            return sum(1 for t in self.tasks.values() if t.is_running)

    def _get_queue_cfg(self, queue_name: str) -> dict:
        for q in self.get_settings().get("queues") or []:
            if q.get("name") == queue_name:
                return q
        return {"name": queue_name, "mode": "onetime", "max_concurrent": self.get_settings().get("max_concurrent_queue", 3)}

    def _handle_update(self, item: DownloadItem) -> None:
        self.on_item_update(item)
        if item.status == "Complete" and self.on_item_complete and item.id is not None:
            should_notify = False
            with self._lock:
                if item.id not in self._completed_notified:
                    self._completed_notified.add(item.id)
                    should_notify = True
            if should_notify:
                self.on_item_complete(item)
        if item.status in ("Complete", "Error", "Paused") and self.active_queues:
            self._pump_all_queues()

    def start_download(self, item: DownloadItem) -> None:
        if item.id is None or item.status == "Complete":
            return
        with self._lock:
            self._completed_notified.discard(item.id)
            task = self.tasks.get(item.id)
            if task is None:
                task = DownloadTask(
                    item,
                    self.storage,
                    self.get_settings,
                    self._handle_update,
                    active_count_fn=self.active_download_count,
                )
                self.tasks[item.id] = task
            task.start()

    def stop_download(self, item: DownloadItem) -> None:
        if item.id is None:
            return
        with self._lock:
            task = self.tasks.get(item.id)
            if task and task.is_running:
                task.stop()
            elif item.status in ("Queued", "Downloading"):
                item.status = "Paused"
                self.storage.update_download(item)
                self.on_item_update(item)

    def restart_download(self, item: DownloadItem) -> None:
        """Stop/supersede any existing task and start a clean DownloadTask immediately."""
        if item.id is None:
            return
        with self._lock:
            old_task = self.tasks.pop(item.id, None)
            if old_task:
                old_task._superseded = True
                old_task.stop()
            self._completed_notified.discard(item.id)
            task = DownloadTask(
                item,
                self.storage,
                self.get_settings,
                self._handle_update,
                active_count_fn=self.active_download_count,
            )
            self.tasks[item.id] = task
            task.start()

    def stop_all(self, items: list[DownloadItem]) -> None:
        self.active_queues.clear()
        for item in items:
            if item.status in ("Downloading", "Queued"):
                self.stop_download(item)

    def start_queue(self, items: list[DownloadItem], queue_name: str = "Main download queue") -> None:
        self.active_queues.add(queue_name)
        qcfg = self._get_queue_cfg(queue_name)
        # If periodic synchronization queue, check for updates on completed items too
        if qcfg.get("mode") == "periodic":
            for it in items:
                if it.in_queue and it.queue_name == queue_name and it.status == "Complete":
                    if self._check_sync_changed(it):
                        it.status = "Queued"
                        it.downloaded_size = 0
                        it.segments = []
                        self.storage.update_download(it)
        self._pump_queue(items, queue_name)

    def stop_queue(self, items: list[DownloadItem], queue_name: str | None = None) -> None:
        if queue_name is None:
            self.active_queues.clear()
            targets = items
        else:
            self.active_queues.discard(queue_name)
            targets = [i for i in items if i.queue_name == queue_name]
        for item in targets:
            if item.in_queue and item.status == "Downloading":
                self.stop_download(item)

    def _check_sync_changed(self, item: DownloadItem) -> bool:
        if not os.path.exists(item.full_path):
            return True
        info = probe_url(item.url, settings=self.get_settings())
        if info.get("etag") and item.etag and info["etag"] != item.etag:
            return True
        if info.get("last_modified") and item.last_modified and info["last_modified"] != item.last_modified:
            return True
        if info.get("total_size") and item.total_size and info["total_size"] != item.total_size:
            return True
        return False

    def _pump_all_queues(self) -> None:
        items = self._items_provider() if self._items_provider else self.storage.get_all_downloads()
        for qname in list(self.active_queues):
            self._pump_queue(items, qname)

    def _pump_queue(self, items: list[DownloadItem] | None = None, queue_name: str = "Main download queue") -> None:
        if queue_name not in self.active_queues:
            return
        if items is None:
            items = self._items_provider() if self._items_provider else self.storage.get_all_downloads()
        qcfg = self._get_queue_cfg(queue_name)
        max_concurrent = max(1, int(qcfg.get("max_concurrent") or self.get_settings().get("max_concurrent_queue") or 3))

        q_items = sorted(
            [i for i in items if i.in_queue and (i.queue_name or "Main download queue") == queue_name],
            key=lambda x: x.queue_order,
        )

        with self._lock:
            active_in_q = sum(
                1 for i in q_items if (i.id in self.tasks and self.tasks[i.id].is_running) or i.status == "Downloading"
            )
            started_any = False
            for item in q_items:
                if active_in_q >= max_concurrent:
                    break
                if item.status == "Queued":
                    self.start_download(item)
                    active_in_q += 1
                    started_any = True

            remaining_pending = any(i.status in ("Queued", "Downloading") for i in q_items)
            if not remaining_pending and not started_any and active_in_q == 0:
                self.active_queues.discard(queue_name)
                play_sound_event("queue_complete", self.get_settings())
                if self.on_queue_complete:
                    self.on_queue_complete(queue_name, qcfg)

    def cleanup_part_files(self, item: DownloadItem) -> None:
        if item.id is None:
            return
        temp_dir = get_temp_dir(self.get_settings())
        for p in temp_dir.glob(f"dl_{item.id}_*"):
            try:
                p.unlink()
            except OSError:
                pass
        if item.status != "Complete" and item.full_path:
            for extra in (f"{item.full_path}.part", f"{item.full_path}.ytdl"):
                try:
                    if os.path.exists(extra):
                        os.remove(extra)
                except OSError:
                    pass


def _parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """Parse a semantic version string such as 'v2.1.2' into a comparable int tuple."""
    import re

    clean = str(version_str or "").strip().lstrip("vV")
    parts = [int(x) for x in re.findall(r"\d+", clean)[:4]]
    return tuple(parts) if parts else (0,)


def _is_newer_version(candidate: str, current: str) -> bool:
    """Return True if candidate version is strictly greater than current version."""
    c_parts = list(_parse_version_tuple(candidate))
    cur_parts = list(_parse_version_tuple(current))
    max_len = max(len(c_parts), len(cur_parts))
    c_parts.extend([0] * (max_len - len(c_parts)))
    cur_parts.extend([0] * (max_len - len(cur_parts)))
    return tuple(c_parts) > tuple(cur_parts)


def check_for_app_update(settings: dict | None = None, timeout: int = 12) -> dict:
    """Check GitHub Releases for a newer version of Polly IT Download Manager."""
    import re

    result = {
        "ok": False,
        "update_available": False,
        "current_version": APP_VERSION,
        "latest_version": APP_VERSION,
        "release_name": "",
        "notes": "",
        "published_at": "",
        "html_url": GITHUB_RELEASES_WEB,
        "installer_url": "",
        "installer_name": "Polly_IT_Download_Manager_Setup.exe",
        "installer_size": 0,
        "error": "",
    }

    session, proxies = build_session_and_proxies(GITHUB_RELEASES_API, settings)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    api_error = ""
    try:
        resp = session.get(
            GITHUB_RELEASES_API,
            headers=headers,
            proxies=proxies,
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = resp.json() if resp.content else {}
            tag = str(data.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV").strip() or APP_VERSION
            assets = data.get("assets") or []
            installer_url = ""
            installer_name = "Polly_IT_Download_Manager_Setup.exe"
            installer_size = 0
            fallback_exe = None
            for asset in assets:
                a_name = str(asset.get("name") or "")
                a_url = str(asset.get("browser_download_url") or "")
                a_size = int(asset.get("size") or 0)
                if not a_url:
                    continue
                if a_name.lower() == "polly_it_download_manager_setup.exe" or (
                    a_name.lower().endswith(".exe") and "setup" in a_name.lower()
                ):
                    installer_url = a_url
                    installer_name = a_name
                    installer_size = a_size
                    break
                if a_name.lower().endswith(".exe") and fallback_exe is None:
                    fallback_exe = (a_url, a_name, a_size)
            if not installer_url and fallback_exe:
                installer_url, installer_name, installer_size = fallback_exe
            if not installer_url and tag:
                installer_url = f"{GITHUB_RELEASES_WEB}/download/{tag}/Polly_IT_Download_Manager_Setup.exe"

            result.update(
                {
                    "ok": True,
                    "latest_version": latest_ver,
                    "update_available": _is_newer_version(latest_ver, APP_VERSION),
                    "release_name": str(data.get("name") or f"v{latest_ver}"),
                    "notes": str(data.get("body") or "").strip(),
                    "published_at": str(data.get("published_at") or ""),
                    "html_url": str(data.get("html_url") or GITHUB_RELEASES_WEB),
                    "installer_url": installer_url,
                    "installer_name": installer_name,
                    "installer_size": installer_size,
                    "error": "",
                }
            )
            return result
        api_error = f"HTTP {resp.status_code}"
    except Exception as exc:
        api_error = str(exc)

    # Fallback via GitHub /releases/latest redirect (resilient against API rate limits)
    try:
        web_session, web_proxies = build_session_and_proxies(GITHUB_RELEASES_WEB, settings)
        w_resp = web_session.get(
            f"{GITHUB_RELEASES_WEB}/latest",
            headers={"User-Agent": USER_AGENT},
            proxies=web_proxies,
            timeout=timeout,
            allow_redirects=True,
        )
        m = re.search(r"/releases/tag/([^/?#]+)", str(w_resp.url or ""))
        if m:
            tag = m.group(1).strip()
            latest_ver = tag.lstrip("vV").strip() or APP_VERSION
            installer_url = f"{GITHUB_RELEASES_WEB}/download/{tag}/Polly_IT_Download_Manager_Setup.exe"
            installer_size = 0
            try:
                head_r = web_session.head(
                    installer_url,
                    headers={"User-Agent": USER_AGENT},
                    proxies=web_proxies,
                    timeout=8,
                    allow_redirects=True,
                )
                if head_r.ok and head_r.headers.get("Content-Length"):
                    installer_size = int(head_r.headers["Content-Length"])
            except Exception:
                pass
            result.update(
                {
                    "ok": True,
                    "latest_version": latest_ver,
                    "update_available": _is_newer_version(latest_ver, APP_VERSION),
                    "release_name": f"v{latest_ver}",
                    "notes": "",
                    "html_url": str(w_resp.url or GITHUB_RELEASES_WEB),
                    "installer_url": installer_url,
                    "installer_name": "Polly_IT_Download_Manager_Setup.exe",
                    "installer_size": installer_size,
                    "error": "",
                }
            )
            return result
        result["error"] = api_error or f"Unexpected redirect URL: {w_resp.url}"
    except Exception as exc:
        result["error"] = api_error or str(exc)

    return result


def download_app_update_installer(
    url: str,
    dest_path: str | None = None,
    settings: dict | None = None,
    progress_cb=None,
    cancel_check=None,
) -> str:
    """Download the Windows setup executable update to a local file and verify PE magic bytes."""
    import os
    import tempfile

    if not url:
        raise ValueError("Missing installer download URL.")

    if not dest_path:
        dest_path = os.path.join(
            tempfile.gettempdir(), "Polly_IT_Download_Manager_Setup_update.exe"
        )
    part_path = f"{dest_path}.part"
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)

    session, proxies = build_session_and_proxies(url, settings)
    try:
        with session.get(
            url,
            headers={"User-Agent": USER_AGENT},
            proxies=proxies,
            stream=True,
            timeout=(15, 60),
            allow_redirects=True,
        ) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with open(part_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=128 * 1024):
                    if cancel_check and cancel_check():
                        raise InterruptedError("Update download cancelled.")
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)

        if not os.path.exists(part_path) or os.path.getsize(part_path) < 1024:
            raise ValueError("Downloaded installer file is empty or incomplete.")
        with open(part_path, "rb") as check_fh:
            magic = check_fh.read(2)
        if magic != b"MZ":
            raise ValueError("Downloaded file is not a valid Windows executable (.exe).")

        os.replace(part_path, dest_path)
        return dest_path
    except Exception:
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except Exception:
            pass
        raise
