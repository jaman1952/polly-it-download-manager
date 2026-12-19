# Privacy Policy for Polly IT Download Manager Integration

**Effective Date:** December 19, 2026  
**Product:** Polly IT Download Manager Integration (Microsoft Edge, Google Chrome, and Mozilla Firefox Browser Extension)  
**Publisher:** Jaman (Polly IT)  
**Repository:** https://github.com/jaman1952/polly-it-download-manager

## 1. Overview
Polly IT Download Manager Integration connects your web browser with the Polly IT Download Manager desktop application installed locally on your own Windows computer (`http://127.0.0.1:45920`). We respect your privacy and do **not** collect, store, sell, or transmit your personal information to any external server operated by us.

## 2. Information Handled Locally
All processing performed by the extension happens strictly **on your device** between your browser and the local Polly IT Download Manager desktop app:

- **Download URLs and File Metadata:** When you initiate a download or click "Download this video", the target URL, page referrer, and suggested filename are sent exclusively to the local desktop app on `127.0.0.1:45920` so it can perform the download on your machine.
- **Cookies for Authenticated Downloads:** If you download a file from a website where you are signed in (such as Google Sheets or video platforms), the extension reads relevant session cookies solely to pass them to the local desktop app on `127.0.0.1:45920` so your download succeeds with your own session. These cookies are never sent to any third-party server or developer server.
- **Detected Media Streams:** The extension temporarily inspects media response headers (`video/*`, `audio/*`, `.m3u8`, `.mpd`, and downloadable file headers) in browser memory to display downloadable video/audio options for the active tab. This list is cleared when the tab closes.
- **Extension Preferences:** Settings such as download interception toggle, priority capture, and cached configuration are stored locally using the browser's `storage.local` API.

## 3. Data We Do Not Collect
- No analytics, telemetry, or usage tracking.
- No remote logging or crash reporting to external servers.
- No browsing history collection or profiling.
- No advertising identifiers or data sharing with third parties.
- No cloud storage of user files, URLs, or cookies.

## 4. Permissions Explanation
- `downloads`: Intercepts browser downloads to hand them off to the local Polly IT Download Manager app.
- `cookies`: Passes session cookies locally to `127.0.0.1:45920` so authenticated downloads work properly.
- `webRequest`: Detects downloadable files and streaming media (`MP4`, `WebM`, `HLS`, `DASH`, `PDF`) in the active tab.
- `tabs` / `activeTab` / `scripting`: Displays the floating "Download this video" button and supports grabbing links or exporting the active Google Sheet tab as PDF.
- `storage`: Stores local extension preferences.
- `contextMenus`: Adds "Download with Polly IT Download Manager" menu options.
- `nativeMessaging`: Detects whether the Polly IT Download Manager desktop application is installed locally.
- `<all_urls>` / `http://127.0.0.1:45920/*`: Required to intercept downloads and media across websites and communicate with the local desktop app.

## 5. Third-Party Services
The extension itself does not communicate with any third-party analytics, advertising, or remote API services. Downloads you initiate connect directly from your computer to the original website/host you chose to download from.

## 6. Changes to This Policy
If we update this Privacy Policy, the revised version will be published at this same URL with an updated effective date.

## 7. Contact
If you have questions or concerns about this Privacy Policy, please open an issue on GitHub:  
https://github.com/jaman1952/polly-it-download-manager/issues
