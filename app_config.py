"""Application configuration, constants, and formatting helpers for Polly IT Download Manager."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "Polly IT Download Manager"
APP_VERSION = "2.1.17"
GITHUB_REPO = "jaman1952/polly-it-download-manager"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_WEB = f"https://github.com/{GITHUB_REPO}/releases"

IS_FROZEN = getattr(sys, "frozen", False)
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))

if IS_FROZEN:
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
else:
    DATA_DIR = BASE_DIR / "data"

DB_PATH = DATA_DIR / "downloads.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
TEMP_DIR = DATA_DIR / "temp"
EXTENSION_DIR = (
    (BASE_DIR / "browser_extension")
    if (BASE_DIR / "browser_extension").exists()
    else (RESOURCE_DIR / "browser_extension")
)
FIREFOX_EXTENSION_DIR = (
    (BASE_DIR / "browser_extension_firefox")
    if (BASE_DIR / "browser_extension_firefox").exists()
    else (RESOURCE_DIR / "browser_extension_firefox")
)

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 45920

DEFAULT_DOWNLOAD_DIR = str(Path.home() / "Downloads" / "Polly IT Downloads")

DEFAULT_FILE_TYPES = (
    "3GP 7Z AAC ACE AIF APK APPX ARJ ASF AVI BIN BZ2 CAB CER CRT CSV "
    "DEB DMG DOC DOCX DOTX EPUB EXE FLAC FLV GZ GZIP IMG ISO JAR "
    "KEY LZH M4A M4V MD5 MDB MIDI MKV MOV MP3 MP4 MPA MPE MPEG "
    "MPG MSI MSU ODP ODS ODT OGG OGV OPUS OTF PDF PEM PFX PLJ PPS "
    "PPSX PPT PPTX PSD RAR RM RMVB RPM RTF SEA SH SIT SITX SQL SRT "
    "SWF TAR TBZ TGZ TIF TIFF TORRENT TS TTF VHD VHDX VOB VTT WAV "
    "WEBM WMA WMV WOFF WOFF2 XAPK XLS XLSX XLTX XZ Z ZIP ZST"
)

CATEGORIES: dict[str, set[str]] = {
    "Compressed": {".zip", ".rar", ".7z", ".tar", ".gz", ".gzip", ".bz2", ".xz", ".iso", ".cab", ".z", ".zst", ".tbz", ".tgz", ".img", ".vhd", ".vhdx"},
    "Documents": {".pdf", ".doc", ".docx", ".dotx", ".xls", ".xlsx", ".xltx", ".ppt", ".pptx", ".pps", ".ppsx", ".txt", ".csv", ".rtf", ".odt", ".ods", ".odp", ".epub", ".json", ".xml", ".sql", ".srt", ".vtt"},
    "Music": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus", ".midi", ".aif"},
    "Programs": {".exe", ".msi", ".msu", ".apk", ".xapk", ".appx", ".dmg", ".deb", ".rpm", ".bat", ".sh", ".jar", ".bin"},
    "Video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".3gp", ".mpg", ".mpeg", ".mpe", ".ts", ".vob", ".ogv"},
}

BUILTIN_CATEGORY_ORDER = ["Compressed", "Documents", "Music", "Programs", "Video", "General"]

CONNECTION_TYPES = [
    "Low speed: Dial-up / 56K",
    "Medium speed: ISDN / ADSL 256K-2M",
    "High speed: LAN / Cable / Fiber / Wi-Fi",
]

DEFAULT_QUEUES = [
    {
        "name": "Main download queue",
        "mode": "onetime",
        "max_concurrent": 3,
        "start_on_startup": False,
        "start_enabled": False,
        "start_time": "23:00",
        "stop_enabled": False,
        "stop_time": "06:00",
        "days": ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
        "periodic_interval_min": 60,
        "exit_when_done": False,
        "shutdown_when_done": False,
        "hangup_when_done": False,
    },
    {
        "name": "Synchronization queue",
        "mode": "periodic",
        "max_concurrent": 2,
        "start_on_startup": False,
        "start_enabled": False,
        "start_time": "02:00",
        "stop_enabled": False,
        "stop_time": "05:00",
        "days": ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
        "periodic_interval_min": 60,
        "exit_when_done": False,
        "shutdown_when_done": False,
        "hangup_when_done": False,
    },
]

ALL_COLUMNS = [
    ("q", "Q", 36, "center"),
    ("size", "Size", 95, "e"),
    ("status", "Status", 130, "w"),
    ("time_left", "Time Left", 90, "w"),
    ("rate", "Transfer rate", 105, "e"),
    ("last_try", "Last Try Date", 95, "w"),
    ("description", "Description", 160, "w"),
    ("save_dir", "Save To", 180, "w"),
    ("category", "Category", 95, "w"),
]

DEFAULT_VISIBLE_COLUMNS = ["q", "size", "status", "time_left", "rate", "last_try", "description"]

DEFAULT_SETTINGS: dict[str, Any] = {
    # Save To & Categories
    "download_dir": DEFAULT_DOWNLOAD_DIR,
    "temp_dir": str(TEMP_DIR),
    "category_dirs": {},
    "last_save_dirs": {},
    "remember_last_path": True,
    "custom_categories": [],

    # Connection
    "connection_type": "High speed: LAN / Cable / Fiber / Wi-Fi",
    "max_connections": 8,
    "permanent_connection": True,
    "connection_timeout": 30,
    "custom_user_agent": "",
    "quota_enabled": False,
    "quota_mb": 5000,
    "quota_hours": 24,
    "quota_used_bytes": 0,
    "quota_window_start": 0.0,
    "site_rules": [],

    # Downloads & Queue
    "max_concurrent_queue": 3,
    "max_retries": 3,
    "retry_delay": 5,
    "speed_limiter_enabled": False,
    "speed_limit_kbps": 0,
    "show_start_dialog": True,
    "show_complete_dialog": True,
    "show_progress_window": True,
    "minimize_progress_on_start": False,
    "auto_close_progress": True,
    "auto_resume_on_startup": False,
    "av_scan_enabled": False,
    "av_scanner_path": r"C:\Program Files\Windows Defender\MpCmdRun.exe",
    "av_scanner_args": '-Scan -ScanType 3 -File "%1"',

    # General & Browser Integration
    "bridge_enabled": True,
    "intercept_all_downloads": True,
    "first_priority_capture": True,
    "launch_on_startup": True,
    "auto_check_updates": True,
    "skip_update_version": "",
    "last_update_check": 0.0,
    "start_minimized": False,
    "minimize_to_tray": True,
    "close_to_tray": True,
    "clipboard_monitor": False,
    "captured_browsers": [
        "Google Chrome",
        "Microsoft Edge",
        "Brave",
        "Mozilla Firefox",
        "Opera",
    ],
    "custom_browsers": [],
    "force_download_key": "Alt",
    "prevent_download_key": "Ctrl",
    "panel_enabled": True,
    "panel_min_size_kb": 100,
    "panel_extensions": "MP4 MKV WEBM FLV AVI MOV MP3 M4A OGG WAV",
    "panel_excluded_sites": "",

    # File Types
    "file_types": DEFAULT_FILE_TYPES,
    "excluded_sites": "",

    # Scheduler & Queues
    "scheduler_enabled": False,
    "scheduler_start_time": "23:00",
    "scheduler_stop_time": "06:00",
    "scheduler_on_startup": False,
    "scheduler_exit_done": False,
    "scheduler_shutdown": False,
    "queues": [dict(q) for q in DEFAULT_QUEUES],

    # Proxy / Socks
    "proxy_mode": "none",  # none, system, manual
    "proxy_enabled": False,
    "proxy_url": "",
    "proxy_http_host": "",
    "proxy_http_port": "",
    "proxy_https_host": "",
    "proxy_https_port": "",
    "proxy_socks_host": "",
    "proxy_socks_port": "",
    "proxy_socks_type": "socks5",
    "proxy_auth_enabled": False,
    "proxy_user": "",
    "proxy_pass": "",
    "proxy_bypass_local": True,
    "proxy_exceptions": "localhost, 127.0.0.1",

    # Site Logins
    "site_logins": [],

    # Dial-Up / Network
    "dialup_enabled": False,
    "dialup_connection": "",
    "dialup_user": "",
    "dialup_pass": "",
    "dialup_redial_attempts": 3,
    "dialup_redial_delay": 10,
    "dialup_hangup_done": False,

    # Sounds
    "sounds_disabled": False,
    "sound_on_complete": True,
    "sound_events": {
        "start": {"enabled": False, "path": ""},
        "complete": {"enabled": True, "path": ""},
        "error": {"enabled": True, "path": ""},
        "queue_complete": {"enabled": True, "path": ""},
    },

    # View & Appearance
    "dark_mode": False,
    "toolbar_visible": True,
    "categories_visible": True,
    "toolbar_style": "Standard",
    "visible_columns": list(DEFAULT_VISIBLE_COLUMNS),
}


def is_windows_startup_enabled() -> bool:
    """Return True if the HKCU Windows Run startup entry exists."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except Exception:
        return False


def set_windows_startup(enabled: bool) -> None:
    """Register or unregister Polly IT Download Manager in Windows HKCU Run key."""
    if sys.platform != "win32":
        return
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = f'"{sys.executable}" --minimized' if IS_FROZEN else f'"{sys.executable}" "{BASE_DIR / "main.py"}" --minimized'
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def ensure_dirs(settings: dict[str, Any] | None = None) -> None:
    """Create required application data, temp, and download directories with safe fallback."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temp_raw = (settings or {}).get("temp_dir") or str(TEMP_DIR)
    try:
        Path(temp_raw).mkdir(parents=True, exist_ok=True)
    except OSError:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        if settings is not None:
            settings["temp_dir"] = str(TEMP_DIR)

    dl_dir = (settings or {}).get("download_dir") or DEFAULT_DOWNLOAD_DIR
    try:
        os.makedirs(dl_dir, exist_ok=True)
    except OSError:
        os.makedirs(DEFAULT_DOWNLOAD_DIR, exist_ok=True)
        if settings is not None:
            settings["download_dir"] = DEFAULT_DOWNLOAD_DIR


def get_temp_dir(settings: dict[str, Any] | None = None) -> Path:
    """Return configured temporary folder Path with safe fallback."""
    raw = (settings or {}).get("temp_dir") or str(TEMP_DIR)
    p = Path(raw)
    try:
        p.mkdir(parents=True, exist_ok=True)
        return p
    except OSError:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        return TEMP_DIR


def get_all_categories(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return built-in + custom categories with extensions and save paths."""
    s = settings or {}
    cat_dirs = s.get("category_dirs") or {}
    base_dir = s.get("download_dir") or DEFAULT_DOWNLOAD_DIR

    result: list[dict[str, Any]] = []
    for name in BUILTIN_CATEGORY_ORDER:
        exts = sorted(CATEGORIES.get(name, set()))
        default_sub = os.path.join(base_dir, name) if name != "General" else base_dir
        result.append({
            "name": name,
            "builtin": True,
            "extensions": exts,
            "save_dir": cat_dirs.get(name) or default_sub,
        })

    for custom in s.get("custom_categories") or []:
        cname = str(custom.get("name") or "").strip()
        if not cname or any(c["name"].lower() == cname.lower() for c in result):
            continue
        raw_exts = custom.get("extensions") or []
        if isinstance(raw_exts, str):
            raw_exts = [e.strip() for e in raw_exts.replace(",", " ").split() if e.strip()]
        exts = [e.lower() if e.startswith(".") else f".{e.lower()}" for e in raw_exts]
        result.append({
            "name": cname,
            "builtin": False,
            "extensions": exts,
            "save_dir": custom.get("save_dir") or os.path.join(base_dir, cname),
        })
    return result


def get_category_names(settings: dict[str, Any] | None = None) -> list[str]:
    return [c["name"] for c in get_all_categories(settings)]


def get_category_save_dir(category: str, settings: dict[str, Any] | None = None) -> str:
    """Return the default (or remembered) save directory for a category."""
    s = settings or {}
    if s.get("remember_last_path"):
        last_dirs = s.get("last_save_dirs") or {}
        if category in last_dirs and last_dirs[category]:
            return last_dirs[category]
    for cat in get_all_categories(s):
        if cat["name"] == category:
            return cat["save_dir"]
    return s.get("download_dir") or DEFAULT_DOWNLOAD_DIR


def categorize_filename(filename: str, settings: dict[str, Any] | None = None) -> str:
    """Return the IDM-style category name for a given filename."""
    ext = Path(filename).suffix.lower()
    if settings:
        for custom in settings.get("custom_categories") or []:
            raw_exts = custom.get("extensions") or []
            if isinstance(raw_exts, str):
                raw_exts = [e.strip() for e in raw_exts.replace(",", " ").split() if e.strip()]
            norm = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in raw_exts}
            if ext and ext in norm:
                return str(custom.get("name") or "General")

    for category, extensions in CATEGORIES.items():
        if ext in extensions:
            return category
    return "Documents" if ext in {".html", ".htm", ".json", ".xml"} else "General"


def play_sound_event(event_name: str, settings: dict[str, Any] | None = None) -> None:
    """Play configured sound for a download event (start, complete, error, queue_complete)."""
    s = settings or {}
    if s.get("sounds_disabled"):
        return
    if event_name == "complete" and not s.get("sound_on_complete", True):
        return
    ev_cfg = (s.get("sound_events") or {}).get(event_name) or {}
    if ev_cfg and not ev_cfg.get("enabled", True):
        return
    wav_path = str(ev_cfg.get("path") or "").strip()
    try:
        import winsound

        if wav_path and os.path.isfile(wav_path):
            winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        elif event_name == "error":
            winsound.MessageBeep(winsound.MB_ICONHAND)
        else:
            winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


def format_size(num_bytes: int | float | None) -> str:
    """Format byte count into human-readable string like IDM (e.g. '20.71 MB')."""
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
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def format_speed(bytes_per_sec: float) -> str:
    """Format transfer rate into human-readable string."""
    if bytes_per_sec <= 0:
        return ""
    return f"{format_size(bytes_per_sec)}/s"


def format_eta(seconds: float | None) -> str:
    """Format remaining seconds into HH:MM:SS or MM:SS."""
    if seconds is None or seconds < 0 or seconds > 86400 * 30:
        return ""
    secs = int(seconds)
    hours, rem = divmod(secs, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}h {minutes:02d}m {secs:02d}s"
    if minutes > 0:
        return f"{minutes:d}m {secs:02d}s"
    return f"{secs:d}s"


_PYI_ENV_KEYS = (
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_ARCHIVE_FILE",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
    "_MEIPASS",
    "_MEIPASS2",
    "PYTHONHOME",
    "PYTHONPATH",
    "TCL_LIBRARY",
    "TK_LIBRARY",
)


def clean_subprocess_env() -> dict[str, str]:
    """Return environment without PyInstaller/Python overrides so child EXEs boot cleanly."""
    env = os.environ.copy()
    for key in _PYI_ENV_KEYS:
        env.pop(key, None)
    return env
