"""Modern Smart Windows Setup Wizard for Polly IT Download Manager."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Polly IT Download Manager"
APP_VERSION = "2.1.1"
EXE_NAME = "PollyITDownloadManager.exe"
FIXED_EXT_ID = "ideopdejjhnnmbjipfjkodlafkpniofm"
EDGE_STORE_EXT_ID = "adhfnkeapaimlkfndoaeonkkbbhpdlob"
CHROME_STORE_EXT_ID = ""  # Set after publishing on Chrome Web Store
FIREFOX_EXT_ID = "pollyit-dlm@pollyit.local"
FIREFOX_SELF_EXT_ID = "pollyit-dlm-self@pollyit.local"
NATIVE_HOST_NAME = "com.pollyit.dlm"

BROWSER_PATHS = {
    "Google Chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
    ],
    "Microsoft Edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "Brave": [
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        str(Path.home() / r"AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ],
    "Opera": [
        str(Path.home() / r"AppData\Local\Programs\Opera\opera.exe"),
    ],
    "Mozilla Firefox": [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    ],
}


def _resource_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def detect_installed_browsers() -> list[str]:
    found = []
    for name, paths in BROWSER_PATHS.items():
        if any(os.path.exists(p) for p in paths):
            found.append(name)
    return found


def detect_installed_extension_ids() -> dict:
    """Detect whether Polly IT browser extension is already loaded in Chrome/Edge/Brave profiles."""
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    roots = [
        ("Google Chrome", local_app / "Google" / "Chrome" / "User Data"),
        ("Microsoft Edge", local_app / "Microsoft" / "Edge" / "User Data"),
        ("Brave", local_app / "BraveSoftware" / "Brave-Browser" / "User Data"),
    ]
    found_browsers: list[str] = []
    found_ids: list[str] = [FIXED_EXT_ID]
    for bname, udata in roots:
        if not udata.is_dir():
            continue
        matched_this = False
        for prof in ("Default", "Profile 1", "Profile 2"):
            pref_file = udata / prof / "Preferences"
            if not pref_file.is_file():
                continue
            try:
                data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
                ext_settings = (data.get("extensions") or {}).get("settings") or {}
                for eid, info in ext_settings.items():
                    if not isinstance(info, dict):
                        continue
                    man_name = ((info.get("manifest") or {}).get("name") or "")
                    if eid in (FIXED_EXT_ID, EDGE_STORE_EXT_ID) or "polly it download manager" in man_name.lower():
                        if eid not in found_ids:
                            found_ids.append(eid)
                        matched_this = True
            except Exception:
                pass
        if matched_this and bname not in found_browsers:
            found_browsers.append(bname)
    return {"browsers": found_browsers, "ids": found_ids}


def _register_native_messaging(install_dir: Path, exe_path: Path, ext_ids: list[str] | None = None) -> None:
    base_ids = [FIXED_EXT_ID, EDGE_STORE_EXT_ID]
    if CHROME_STORE_EXT_ID:
        base_ids.append(CHROME_STORE_EXT_ID)
    ids = list(dict.fromkeys(base_ids + (ext_ids or [])))
    cr_manifest = install_dir / "native_host_chromium.json"
    ff_manifest = install_dir / "native_host_firefox.json"
    cr_manifest.write_text(
        json.dumps({
            "name": NATIVE_HOST_NAME,
            "description": f"{APP_NAME} Native Host",
            "path": str(exe_path),
            "type": "stdio",
            "allowed_origins": [f"chrome-extension://{eid}/" for eid in ids],
        }, indent=2),
        encoding="utf-8",
    )
    ff_manifest.write_text(
        json.dumps({
            "name": NATIVE_HOST_NAME,
            "description": f"{APP_NAME} Native Host",
            "path": str(exe_path),
            "type": "stdio",
            "allowed_extensions": [FIREFOX_EXT_ID, FIREFOX_SELF_EXT_ID],
        }, indent=2),
        encoding="utf-8",
    )
    if sys.platform != "win32":
        return
    try:
        import winreg

        for reg_root in (
            rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{NATIVE_HOST_NAME}",
        ):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_root) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(cr_manifest))

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Mozilla\NativeMessagingHosts\{NATIVE_HOST_NAME}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(ff_manifest))

        if EDGE_STORE_EXT_ID:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Edge\Extensions\{EDGE_STORE_EXT_ID}") as k:
                winreg.SetValueEx(k, "update_url", 0, winreg.REG_SZ, "https://edge.microsoft.com/extensionwebstorebase/v1/crx")
        if CHROME_STORE_EXT_ID:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Google\Chrome\Extensions\{CHROME_STORE_EXT_ID}") as k:
                winreg.SetValueEx(k, "update_url", 0, winreg.REG_SZ, "https://clients2.google.com/service/update2/crx")
    except Exception:
        pass


def _unregister_native_messaging() -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg

        keys = [
            rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\Mozilla\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            rf"Software\Microsoft\Edge\Extensions\{EDGE_STORE_EXT_ID}",
        ]
        if CHROME_STORE_EXT_ID:
            keys.append(rf"Software\Google\Chrome\Extensions\{CHROME_STORE_EXT_ID}")
        for reg_root in keys:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_root)
            except OSError:
                pass
    except Exception:
        pass


def detect_existing_installation() -> dict | None:
    """Detect prior Polly IT Download Manager installation via Registry or default Programs folder."""
    default_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / APP_NAME
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PollyITDownloadManager"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            loc, _ = winreg.QueryValueEx(key, "InstallLocation")
            try:
                ver, _ = winreg.QueryValueEx(key, "DisplayVersion")
            except OSError:
                ver = "Unknown"
            loc_path = Path(str(loc))
            if (loc_path / EXE_NAME).is_file():
                return {"path": loc_path, "version": str(ver or "Unknown")}
    except Exception:
        pass
    if (default_dir / EXE_NAME).is_file():
        return {"path": default_dir, "version": "Installed"}
    return None


def _is_startup_registered() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except Exception:
        return False


def _create_shortcut(target: str, shortcut_path: str, icon_path: str, work_dir: str) -> None:
    ps = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$s = $ws.CreateShortcut("{shortcut_path}"); '
        f'$s.TargetPath = "{target}"; '
        f'$s.WorkingDirectory = "{work_dir}"; '
        f'$s.IconLocation = "{icon_path}"; '
        f'$s.Save()'
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )


def _register_uninstall(install_dir: Path, icon_path: Path, exe_size_kb: int) -> None:
    uninstall_bat = install_dir / "uninstall.bat"
    uninstall_vbs = install_dir / "uninstall.vbs"
    desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
    start_lnk = (
        Path(os.environ.get("APPDATA", ""))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / f"{APP_NAME}.lnk"
    )

    inst_escaped = str(install_dir).replace('"', '""')
    desk_escaped = str(desktop_lnk).replace('"', '""')
    start_escaped = str(start_lnk).replace('"', '""')

    uninstall_vbs.write_text(
        'Option Explicit\r\n'
        'Dim sh, fso, tempDir, tempScript, ans\r\n'
        'Set sh = CreateObject("WScript.Shell")\r\n'
        'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
        'tempDir = sh.ExpandEnvironmentStrings("%TEMP%")\r\n'
        'sh.CurrentDirectory = tempDir\r\n'
        'tempScript = fso.BuildPath(tempDir, "polly_uninstall.vbs")\r\n'
        'If LCase(WScript.ScriptFullName) <> LCase(tempScript) Then\r\n'
        '    fso.CopyFile WScript.ScriptFullName, tempScript, True\r\n'
        '    sh.Run "wscript.exe """ & tempScript & """", 1, False\r\n'
        '    WScript.Quit\r\n'
        'End If\r\n'
        f'ans = MsgBox("Are you sure you want to uninstall {APP_NAME}?", vbYesNo + vbQuestion, "Uninstall {APP_NAME}")\r\n'
        'If ans <> vbYes Then\r\n'
        '    On Error Resume Next\r\n'
        '    fso.DeleteFile WScript.ScriptFullName, True\r\n'
        '    WScript.Quit\r\n'
        'End If\r\n'
        'On Error Resume Next\r\n'
        'Dim http\r\n'
        'Set http = CreateObject("MSXML2.XMLHTTP")\r\n'
        'http.Open "POST", "http://127.0.0.1:45920/api/uninstall_notify", False\r\n'
        'http.Send "{}"\r\n'
        'WScript.Sleep 350\r\n'
        f'sh.Run "taskkill /F /IM {EXE_NAME}", 0, True\r\n'
        'WScript.Sleep 600\r\n'
        f'If fso.FileExists("{desk_escaped}") Then fso.DeleteFile "{desk_escaped}", True\r\n'
        f'If fso.FileExists("{start_escaped}") Then fso.DeleteFile "{start_escaped}", True\r\n'
        'sh.Run "reg delete ""HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\PollyITDownloadManager"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"" /v ""{APP_NAME}"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\{NATIVE_HOST_NAME}"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\Microsoft\\Edge\\NativeMessagingHosts\\{NATIVE_HOST_NAME}"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\BraveSoftware\\Brave-Browser\\NativeMessagingHosts\\{NATIVE_HOST_NAME}"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\Mozilla\\NativeMessagingHosts\\{NATIVE_HOST_NAME}"" /f", 0, True\r\n'
        f'sh.Run "reg delete ""HKCU\\Software\\Microsoft\\Edge\\Extensions\\{EDGE_STORE_EXT_ID}"" /f", 0, True\r\n'
        + (f'sh.Run "reg delete ""HKCU\\Software\\Google\\Chrome\\Extensions\\{CHROME_STORE_EXT_ID}"" /f", 0, True\r\n' if CHROME_STORE_EXT_ID else "")
        + f'If fso.FolderExists("{inst_escaped}") Then fso.DeleteFolder "{inst_escaped}", True\r\n'
        f'If fso.FolderExists("{inst_escaped}") Then sh.Run "cmd /c rmdir /S /Q ""{inst_escaped}""", 0, True\r\n'
        f'MsgBox "{APP_NAME} has been successfully uninstalled.", vbInformation, "Uninstall Complete"\r\n'
        'fso.DeleteFile WScript.ScriptFullName, True\r\n',
        encoding="mbcs" if sys.platform == "win32" else "utf-8",
    )

    uninstall_bat.write_text(
        '@echo off\r\n'
        'cd /d "%TEMP%"\r\n'
        'copy /Y "%~dp0uninstall.vbs" "%TEMP%\\polly_uninstall.vbs" >nul 2>&1\r\n'
        'start "" wscript.exe "%TEMP%\\polly_uninstall.vbs"\r\n'
        'exit /b 0\r\n',
        encoding="utf-8",
    )

    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PollyITDownloadManager"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Polly IT")
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'wscript.exe "{uninstall_vbs}"')
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, exe_size_kb)
    except Exception:
        pass


def _register_startup(exe_path: Path, enabled: bool) -> None:
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{exe_path}" --minimized')
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


class ModernSetupWizard(tk.Tk):
    """Modern multi-step Windows Setup Wizard with smart browser & process detection."""

    STEPS = ["Welcome", "Options", "Installing", "Complete"]

    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} Setup v{APP_VERSION}")
        self.geometry("620x450")
        self.resizable(False, False)
        self.configure(bg="#FFFFFF")

        ico = _resource_root() / "app_icon.ico"
        if ico.exists():
            try:
                self.iconbitmap(str(ico))
            except Exception:
                pass

        self.detected_browsers = detect_installed_browsers()
        self.existing_install = detect_existing_installation()
        default_dir = str(
            self.existing_install["path"]
            if self.existing_install
            else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / APP_NAME
        )

        self.install_mode_var = tk.StringVar(value="upgrade" if self.existing_install else "fresh")
        self.dir_var = tk.StringVar(value=default_dir)
        desktop_exists = (Path.home() / "Desktop" / f"{APP_NAME}.lnk").exists()
        start_exists = (
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"
        ).exists()
        self.desktop_var = tk.BooleanVar(value=desktop_exists if self.existing_install else True)
        self.startmenu_var = tk.BooleanVar(value=start_exists if self.existing_install else True)
        self.startup_var = tk.BooleanVar(value=_is_startup_registered() if self.existing_install else True)
        self.launch_var = tk.BooleanVar(value=True)
        self.open_ext_var = tk.BooleanVar(value=False)
        self._installed_exe: Path | None = None
        self._installed_ext_dir: Path | None = None

        self._build_layout()
        self._show_step(0)

        self.update_idletasks()
        x = (self.winfo_screenwidth() - self.winfo_width()) // 2
        y = (self.winfo_screenheight() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _build_layout(self) -> None:
        # Left Sidebar (Modern emerald gradient feel)
        self.sidebar = tk.Frame(self, bg="#0F5132", width=185)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        tk.Label(
            self.sidebar,
            text="Polly IT",
            bg="#0F5132",
            fg="#FFFFFF",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", padx=18, pady=(22, 0))
        tk.Label(
            self.sidebar,
            text="Download Manager",
            bg="#0F5132",
            fg="#A7F3D0",
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=18, pady=(0, 24))

        self.step_labels: list[tk.Label] = []
        for idx, name in enumerate(self.STEPS):
            lbl = tk.Label(
                self.sidebar,
                text=f"  {idx + 1}. {name}",
                bg="#0F5132",
                fg="#A7F3D0",
                anchor="w",
                font=("Segoe UI", 9),
                pady=6,
            )
            lbl.pack(fill="x", padx=12)
            self.step_labels.append(lbl)

        tk.Label(
            self.sidebar,
            text=f"v{APP_VERSION} • Windows",
            bg="#0F5132",
            fg="#6EE7B7",
            font=("Segoe UI", 8),
        ).pack(side="bottom", anchor="w", padx=18, pady=14)

        # Right Main Content + Footer
        right = tk.Frame(self, bg="#FFFFFF")
        right.pack(side="left", fill="both", expand=True)

        self.content = tk.Frame(right, bg="#FFFFFF", padx=24, pady=22)
        self.content.pack(fill="both", expand=True)

        tk.Frame(right, bg="#E2E8F0", height=1).pack(fill="x")
        footer = tk.Frame(right, bg="#F8FAFC", height=54, padx=18)
        footer.pack(fill="x")
        footer.pack_propagate(False)

        self.cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        self.cancel_btn.pack(side="right", pady=12)

        self.next_btn = tk.Button(
            footer,
            text="Next >",
            bg="#159957",
            fg="#FFFFFF",
            activebackground="#128048",
            activeforeground="#FFFFFF",
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padx=16,
            pady=4,
            cursor="hand2",
            command=self._on_next,
        )
        self.next_btn.pack(side="right", padx=(0, 8), pady=12)

        self.back_btn = ttk.Button(footer, text="< Back", command=self._on_back)
        self.back_btn.pack(side="right", padx=(0, 8), pady=12)

        self._current_step = 0

    def _clear_content(self) -> None:
        for w in self.content.winfo_children():
            w.destroy()

    def _update_sidebar(self, step: int) -> None:
        for i, lbl in enumerate(self.step_labels):
            if i == step:
                lbl.config(bg="#15803D", fg="#FFFFFF", font=("Segoe UI", 9, "bold"))
            elif i < step:
                lbl.config(bg="#0F5132", fg="#6EE7B7", font=("Segoe UI", 9))
            else:
                lbl.config(bg="#0F5132", fg="#A7F3D0", font=("Segoe UI", 9))

    def _show_step(self, step: int) -> None:
        self._current_step = step
        self._update_sidebar(step)
        self._clear_content()

        if step == 0:
            if self.existing_install:
                old_ver = self.existing_install["version"]
                old_path = self.existing_install["path"]
                tk.Label(
                    self.content,
                    text=f"Upgrade or Manage {APP_NAME}",
                    bg="#FFFFFF",
                    fg="#0F172A",
                    font=("Segoe UI", 13, "bold"),
                ).pack(anchor="w", pady=(0, 8))

                info_card = tk.Frame(
                    self.content, bg="#EFF6FF", highlightbackground="#BFDBFE", highlightthickness=1, padx=10, pady=8
                )
                info_card.pack(fill="x", pady=(0, 12))
                tk.Label(
                    info_card,
                    text=(
                        f"Existing installation detected (v{old_ver})\n"
                        f"Location: {old_path}\n"
                        "Upgrading updates the app & browser extension while keeping all downloads and settings."
                    ),
                    bg="#EFF6FF",
                    fg="#1E3A8A",
                    font=("Segoe UI", 8),
                    justify="left",
                    wraplength=365,
                ).pack(anchor="w")

                tk.Label(
                    self.content,
                    text="Choose an action:",
                    bg="#FFFFFF",
                    fg="#334155",
                    font=("Segoe UI", 9, "bold"),
                ).pack(anchor="w", pady=(0, 4))

                for val, txt in [
                    ("upgrade", f"Upgrade / Update to v{APP_VERSION} (Recommended — keep settings & history)"),
                    ("fresh", "Clean Reinstall / Choose custom folder"),
                    ("uninstall", f"Uninstall {APP_NAME} from this PC"),
                ]:
                    tk.Radiobutton(
                        self.content,
                        text=txt,
                        variable=self.install_mode_var,
                        value=val,
                        bg="#FFFFFF",
                        activebackground="#FFFFFF",
                        font=("Segoe UI", 9),
                        command=self._update_welcome_next_btn,
                    ).pack(anchor="w", pady=3)

                tk.Frame(self.content, bg="#FFFFFF", height=6).pack()
            else:
                tk.Label(
                    self.content,
                    text=f"Welcome to {APP_NAME}",
                    bg="#FFFFFF",
                    fg="#0F172A",
                    font=("Segoe UI", 14, "bold"),
                ).pack(anchor="w", pady=(0, 8))
                tk.Label(
                    self.content,
                    text=(
                        "This wizard will install Polly IT Download Manager on your computer.\n\n"
                        "Included features:\n"
                        "  • Up to 32x multi-threaded segmented download acceleration\n"
                        "  • Pause & Resume recovery, Speed Limiter & System Tray\n"
                        "  • Site Grabber, Batch Downloader & Multi-Queue Scheduler\n"
                        "  • Chrome / Edge / Brave browser integration + Video Quality Bar"
                    ),
                    bg="#FFFFFF",
                    fg="#334155",
                    justify="left",
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=(0, 14))

            browsers_txt = ", ".join(self.detected_browsers) if self.detected_browsers else "None detected"
            box = tk.Frame(self.content, bg="#F0FDF4", highlightbackground="#BBF7D0", highlightthickness=1, padx=10, pady=8)
            box.pack(fill="x")
            tk.Label(
                box,
                text=f"Smart Scan — Detected Browsers: {browsers_txt}",
                bg="#F0FDF4",
                fg="#166534",
                font=("Segoe UI", 8, "bold"),
                wraplength=360,
                justify="left",
            ).pack(anchor="w")

            self.back_btn.config(state="disabled")
            self._update_welcome_next_btn()

        elif step == 1:
            is_upg = self.install_mode_var.get() == "upgrade"
            tk.Label(
                self.content,
                text="Upgrade Options" if is_upg else "Installation Options",
                bg="#FFFFFF",
                fg="#0F172A",
                font=("Segoe UI", 13, "bold"),
            ).pack(anchor="w", pady=(0, 10))

            tk.Label(
                self.content,
                text="Existing Install Folder:" if is_upg else "Install Folder:",
                bg="#FFFFFF",
                fg="#334155",
                font=("Segoe UI", 9),
            ).pack(anchor="w")
            drow = tk.Frame(self.content, bg="#FFFFFF")
            drow.pack(fill="x", pady=(4, 14))
            ttk.Entry(drow, textvariable=self.dir_var).pack(side="left", fill="x", expand=True)
            ttk.Button(drow, text="Browse...", command=self._browse).pack(side="left", padx=(6, 0))

            for text, var in [
                ("Create Desktop shortcut", self.desktop_var),
                ("Create Start Menu shortcut", self.startmenu_var),
                (f"Launch {APP_NAME} automatically on Windows startup", self.startup_var),
            ]:
                tk.Checkbutton(
                    self.content,
                    text=text,
                    variable=var,
                    bg="#FFFFFF",
                    activebackground="#FFFFFF",
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=3)

            self.back_btn.config(state="normal")
            self.next_btn.config(text="Upgrade Now" if is_upg else "Install", state="normal")

        elif step == 2:
            mode = self.install_mode_var.get()
            if mode == "uninstall":
                hdr = f"Uninstalling {APP_NAME}..."
                init_msg = "Removing application files..."
                worker = self._run_uninstall
            elif mode == "upgrade":
                hdr = f"Upgrading {APP_NAME} to v{APP_VERSION}..."
                init_msg = "Preparing upgrade..."
                worker = self._run_install
            else:
                hdr = f"Installing {APP_NAME}..."
                init_msg = "Preparing installation..."
                worker = self._run_install

            tk.Label(
                self.content,
                text=hdr,
                bg="#FFFFFF",
                fg="#0F172A",
                font=("Segoe UI", 13, "bold"),
            ).pack(anchor="w", pady=(0, 12))

            self.status_lbl = tk.Label(
                self.content, text=init_msg, bg="#FFFFFF", fg="#475569", font=("Segoe UI", 9)
            )
            self.status_lbl.pack(anchor="w", pady=(10, 6))

            self.progress = ttk.Progressbar(self.content, mode="determinate", maximum=100)
            self.progress.pack(fill="x", pady=(0, 12))

            self.back_btn.config(state="disabled")
            self.next_btn.config(state="disabled")
            self.cancel_btn.config(state="disabled")
            threading.Thread(target=worker, daemon=True).start()

        elif step == 3:
            mode = self.install_mode_var.get()
            if mode == "uninstall":
                done_title = "Uninstall Complete!"
                done_msg = f"{APP_NAME} has been successfully removed from your computer."
            elif mode == "upgrade":
                done_title = f"Upgrade to v{APP_VERSION} Complete!"
                done_msg = f"{APP_NAME} and browser extension have been upgraded. All your downloads and settings were preserved."
            else:
                done_title = "Installation Complete!"
                done_msg = f"{APP_NAME} has been successfully installed on your computer."

            tk.Label(
                self.content,
                text=done_title,
                bg="#FFFFFF",
                fg="#15803D",
                font=("Segoe UI", 14, "bold"),
            ).pack(anchor="w", pady=(0, 8))
            tk.Label(
                self.content,
                text=done_msg,
                bg="#FFFFFF",
                fg="#334155",
                wraplength=375,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=(0, 14))

            if mode != "uninstall":
                ext_info = getattr(self, "_ext_info", None) or detect_installed_extension_ids()
                installed_browsers = ext_info.get("browsers") or []
                if installed_browsers:
                    ext_banner = tk.Frame(
                        self.content, bg="#F0FDF4", highlightbackground="#BBF7D0", highlightthickness=1, padx=10, pady=6
                    )
                    ext_banner.pack(fill="x", pady=(0, 8))
                    tk.Label(
                        ext_banner,
                        text=f"Extension detected ({', '.join(installed_browsers)}) — auto-enabled!",
                        bg="#F0FDF4",
                        fg="#166534",
                        font=("Segoe UI", 8, "bold"),
                        wraplength=365,
                        justify="left",
                    ).pack(anchor="w")
                    self.open_ext_var.set(False)
                    ext_chk_txt = "Open Browser Extension folder (re-add or update manually)"
                else:
                    self.open_ext_var.set(True)
                    ext_chk_txt = "Open browser extension setup now (1-click Load unpacked)"

                tk.Checkbutton(
                    self.content,
                    text=f"Launch {APP_NAME} now",
                    variable=self.launch_var,
                    bg="#FFFFFF",
                    activebackground="#FFFFFF",
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=3)
                tk.Checkbutton(
                    self.content,
                    text=ext_chk_txt,
                    variable=self.open_ext_var,
                    bg="#FFFFFF",
                    activebackground="#FFFFFF",
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=3)

            self.back_btn.config(state="disabled")
            self.cancel_btn.config(state="disabled")
            self.next_btn.config(text="Finish", state="normal")

    def _update_welcome_next_btn(self) -> None:
        mode = self.install_mode_var.get()
        if mode == "uninstall":
            self.next_btn.config(text="Uninstall >", state="normal")
        elif mode == "upgrade":
            self.next_btn.config(text="Next (Upgrade) >", state="normal")
        else:
            self.next_btn.config(text="Next >", state="normal")

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(str(Path(chosen) / APP_NAME))

    def _on_back(self) -> None:
        if self._current_step > 0:
            self._show_step(self._current_step - 1)

    def _on_next(self) -> None:
        if self._current_step == 0:
            if self.install_mode_var.get() == "uninstall":
                if not messagebox.askyesno(
                    f"Uninstall {APP_NAME}",
                    f"Are you sure you want to uninstall {APP_NAME} from:\n{self.dir_var.get()}?",
                    parent=self,
                ):
                    return
                self._show_step(2)
            else:
                self._show_step(1)
        elif self._current_step == 1:
            self._show_step(2)
        elif self._current_step == 3:
            if self.install_mode_var.get() != "uninstall":
                if self.launch_var.get() and self._installed_exe and self._installed_exe.exists():
                    subprocess.Popen([str(self._installed_exe)], cwd=str(self._installed_exe.parent))
                if self.open_ext_var.get() and self._installed_ext_dir and self._installed_ext_dir.exists():
                    os.startfile(str(self._installed_ext_dir))
                    self._open_browser_extensions_page()
            self.destroy()

    def _open_browser_extensions_page(self) -> None:
        url_by_browser = [
            ("Google Chrome", "chrome://extensions"),
            ("Microsoft Edge", "edge://extensions"),
            ("Brave", "brave://extensions"),
        ]
        for bname, ext_url in url_by_browser:
            for p in BROWSER_PATHS.get(bname, []):
                if os.path.exists(p):
                    try:
                        subprocess.Popen([p, ext_url])
                        return
                    except Exception:
                        pass

    def _set_progress(self, pct: int, msg: str) -> None:
        self.after(0, lambda: (self.progress.configure(value=pct), self.status_lbl.configure(text=msg)))

    def _run_uninstall(self) -> None:
        try:
            self._set_progress(10, "Notifying browser extension to auto-disable...")
            try:
                import urllib.request
                req = urllib.request.Request("http://127.0.0.1:45920/api/uninstall_notify", data=b"{}", method="POST")
                urllib.request.urlopen(req, timeout=0.8).close()
                time.sleep(0.3)
            except Exception:
                pass
            self._set_progress(20, "Stopping running instances...")
            subprocess.run(
                ["taskkill", "/F", "/IM", EXE_NAME],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.5)

            self._set_progress(45, "Removing shortcuts, startup & browser native host...")
            for lnk in (
                Path.home() / "Desktop" / f"{APP_NAME}.lnk",
                Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk",
            ):
                if lnk.exists():
                    try:
                        lnk.unlink()
                    except OSError:
                        pass
            _register_startup(Path("unused"), False)
            _unregister_native_messaging()
            try:
                import winreg
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PollyITDownloadManager")
            except Exception:
                pass

            self._set_progress(75, "Removing application files...")
            install_dir = Path(self.dir_var.get().strip())
            if install_dir.exists():
                shutil.rmtree(install_dir, ignore_errors=True)

            self._set_progress(100, "Uninstall complete!")
            self.after(300, lambda: self._show_step(3))
        except Exception as exc:
            self.after(0, lambda: (
                messagebox.showerror("Uninstall Error", str(exc), parent=self),
                self.cancel_btn.config(state="normal"),
                self._show_step(0),
            ))

    def _run_install(self) -> None:
        try:
            mode = self.install_mode_var.get()
            self._set_progress(10, "Closing running instances...")
            subprocess.run(
                ["taskkill", "/F", "/IM", EXE_NAME],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.5)

            install_dir = Path(self.dir_var.get().strip())
            if mode == "fresh" and install_dir.exists() and self.existing_install and install_dir == self.existing_install["path"]:
                self._set_progress(20, "Cleaning previous program files...")
                shutil.rmtree(install_dir, ignore_errors=True)
            install_dir.mkdir(parents=True, exist_ok=True)
            src_root = _resource_root()

            self._set_progress(35, f"{'Upgrading' if mode == 'upgrade' else 'Installing'} {EXE_NAME}...")
            src_exe = src_root / EXE_NAME
            if not src_exe.exists():
                src_exe = src_root / "dist_final" / EXE_NAME
            dst_exe = install_dir / EXE_NAME
            for attempt in range(4):
                try:
                    shutil.copy2(src_exe, dst_exe)
                    break
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.5)
            self._installed_exe = dst_exe

            self._set_progress(55, "Installing icons and browser extension...")
            src_ico = src_root / "app_icon.ico"
            dst_ico = install_dir / "app_icon.ico"
            if src_ico.exists():
                shutil.copy2(src_ico, dst_ico)

            for ext_folder in ("browser_extension", "browser_extension_firefox"):
                src_ext = src_root / ext_folder
                dst_ext = install_dir / ext_folder
                if src_ext.exists():
                    if dst_ext.exists():
                        shutil.rmtree(dst_ext)
                    shutil.copytree(src_ext, dst_ext)
            self._installed_ext_dir = install_dir / "browser_extension"

            self._set_progress(75, "Creating shortcuts...")
            if self.desktop_var.get():
                desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
                _create_shortcut(str(dst_exe), str(desktop_lnk), str(dst_ico), str(install_dir))

            if self.startmenu_var.get():
                start_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                start_dir.mkdir(parents=True, exist_ok=True)
                _create_shortcut(str(dst_exe), str(start_dir / f"{APP_NAME}.lnk"), str(dst_ico), str(install_dir))

            self._set_progress(90, "Configuring startup, browser host & uninstaller...")
            _register_startup(dst_exe, self.startup_var.get())
            self._ext_info = detect_installed_extension_ids()
            _register_native_messaging(install_dir, dst_exe, self._ext_info["ids"])
            exe_kb = max(1024, int(dst_exe.stat().st_size // 1024))
            _register_uninstall(install_dir, dst_ico, exe_kb)

            self._set_progress(100, "Done!")
            self.after(300, lambda: self._show_step(3))
        except Exception as exc:
            self.after(0, lambda: (
                messagebox.showerror("Installation Error", str(exc), parent=self),
                self.cancel_btn.config(state="normal"),
                self._show_step(1),
            ))


if __name__ == "__main__":
    ModernSetupWizard().mainloop()
