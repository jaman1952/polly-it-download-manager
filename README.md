# Polly IT Download Manager

A fast, lightweight, multi-threaded desktop download manager for Windows inspired by classic Internet Download Manager (IDM), with full Chrome/Edge and Firefox browser integration and universal web video capture.

## Key Features

- **Multi-Threaded Segmented HTTP/HTTPS Engine:** Splits large files into parallel segments with automatic resume, retry, speed limiter, and live merge progress tracking.
- **Browser Extensions (Chrome MV3 & Firefox MV2):**
  - First-priority download interception (`Alt` force key / `Ctrl` bypass key).
  - Universal network media sniffing (`MP4`, `WebM`, `MOV`, `HLS .m3u8`, `DASH .mpd`) and `blob:` / `data:` direct capture.
  - Floating **"Download this video"** toolbar on web video players.
  - Automatic browser cookie synchronization for authenticated CDN downloads.
- **On-Demand Media Tools:** Powered by `yt-dlp` and on-demand `FFmpeg` download for high-resolution adaptive stream merging (up to 4K/8K).
- **Queue & Scheduler:** Download queues, drag-and-drop basket, system tray minimization, category folders, and batch URL grabbing.
- **Native Windows Setup Wizard:** Compact native C# WinForms installer (~16 MB) with uninstaller, Start Menu shortcuts, and browser native messaging host registration.

## Download & Install

Pre-built Windows installers and packages are published on the [GitHub Releases](https://github.com/jaman1952/polly-it-download-manager/releases/latest) page (direct download links below):

- **[Polly_IT_Download_Manager_Setup.exe](https://github.com/jaman1952/polly-it-download-manager/releases/latest/download/Polly_IT_Download_Manager_Setup.exe)** — Windows Setup Wizard (recommended)
- **[PollyITDownloadManager.exe](https://github.com/jaman1952/polly-it-download-manager/releases/latest/download/PollyITDownloadManager.exe)** — Portable standalone executable
- **Microsoft Edge Extension:** [Install from Microsoft Edge Add-ons Store](https://microsoftedge.microsoft.com/addons/detail/polly-it-download-manager/adhfnkeapaimlkfndoaeonkkbbhpdlob)
- **Firefox Extension:** [Install PIDM Integration from Mozilla Add-ons](https://addons.mozilla.org/en-US/firefox/addon/pidm-integration/) (or [`pollyit_firefox.xpi`](https://github.com/jaman1952/polly-it-download-manager/releases/latest/download/pollyit_firefox.xpi))

> **Note for Windows SmartScreen / Smart App Control:** Unsigned community builds may trigger a Windows warning until code-signing approval is active. You can always verify the source code here and run directly via Python below.

## Code Signing Policy

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

## Running from Source

1. Install **Python 3.12+** from [python.org](https://www.python.org/downloads/).
2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Launch the application:
   ```powershell
   pythonw main.py
   ```
   Or double-click `run.bat`.

## Building from Source (Windows)

Requirements: Windows 10/11, Python 3.12+, `.NET Framework 4.x` (`csc.exe`, built into Windows), and `tar.exe` (built into Windows 10/11).

```powershell
powershell -ExecutionPolicy Bypass -File build_release.ps1
```

## License

This project is licensed under the [MIT License](LICENSE).
