const BRIDGE_URL = "http://127.0.0.1:45920";
const NATIVE_HOST = "com.pollyit.dlm";

const DEFAULT_EXTENSIONS = new Set([
  ".3gp", ".7z", ".aac", ".ace", ".aif", ".apk", ".appx", ".arj", ".asf", ".avi",
  ".bin", ".bmp", ".bz2", ".cab", ".cer", ".crt", ".csv", ".deb", ".dmg", ".doc",
  ".docx", ".dotx", ".epub", ".exe", ".flac", ".flv", ".gif", ".gz", ".gzip",
  ".ico", ".img", ".iso", ".jar", ".json", ".key", ".lzh", ".m4a", ".m4v",
  ".md5", ".mdb", ".mht", ".midi", ".mkv", ".mov", ".mp3", ".mp4", ".mpa",
  ".mpe", ".mpeg", ".mpg", ".msi", ".msu", ".odp", ".ods", ".odt", ".ogg",
  ".ogv", ".opus", ".otf", ".pdf", ".pem", ".pfx", ".plj", ".png", ".pps",
  ".ppsx", ".ppt", ".pptx", ".psd", ".rar", ".rm", ".rmvb", ".rpm", ".rtf",
  ".sea", ".sh", ".sit", ".sitx", ".sql", ".srt", ".svg", ".swf", ".tar",
  ".tbz", ".tgz", ".tif", ".tiff", ".torrent", ".ts", ".ttf", ".txt", ".vhd",
  ".vhdx", ".vob", ".vtt", ".wav", ".webm", ".webp", ".wma", ".wmv", ".woff",
  ".woff2", ".xapk", ".xls", ".xlsx", ".xltx", ".xml", ".xz", ".z", ".zip", ".zst"
]);

let cachedConfig = {
  intercept_all_downloads: true,
  first_priority_capture: true,
  force_download_key: "Alt",
  prevent_download_key: "Ctrl",
  panel_enabled: true
};
let lastConfigFetch = 0;
let memAutoIntercept = true;
let memFirstPriority = true;
let memBridgeOnline = true;
let memSoftwareInstalled = true;
let lastNativeCheck = 0;
let preventInterceptUntil = 0;
const handledDownloadIds = new Set();
const recentlySentUrls = new Map();
const bgFormatCache = new Map();
const streamsByTab = new Map();
const mediaByTab = new Map();
const _cookieSyncTs = new Map();
const recentBlobCache = new Map();
const recentBlobNames = new Map();

function syncLocalPrefs() {
  try {
    chrome.storage.local.get(["autoIntercept", "firstPriority", "softwareInstalled", "bridgeCfgCache"], (res) => {
      if (chrome.runtime.lastError || !res) return;
      if (typeof res.softwareInstalled === "boolean") memSoftwareInstalled = res.softwareInstalled;
      if (typeof res.autoIntercept === "boolean") memAutoIntercept = res.autoIntercept;
      if (typeof res.firstPriority === "boolean") memFirstPriority = res.firstPriority;
      if (res.bridgeCfgCache && typeof res.bridgeCfgCache === "object") {
        cachedConfig = Object.assign({}, cachedConfig, res.bridgeCfgCache);
      }
    });
  } catch {}
}
syncLocalPrefs();

function ensureContextMenus() {
  try {
    chrome.contextMenus.removeAll(() => {
      void chrome.runtime.lastError;
      try {
        chrome.contextMenus.create({
          id: "polly-download-link",
          title: "Download with Polly IT Download Manager",
          contexts: ["link", "video", "audio", "image"]
        });
        chrome.contextMenus.create({
          id: "polly-download-all",
          title: "Download All Links on Page with Polly IT",
          contexts: ["page"]
        });
        chrome.contextMenus.create({
          id: "polly-export-gsheet-pdf",
          title: "Download Current Google Sheet as PDF (Polly IT)",
          contexts: ["page", "frame"],
          documentUrlPatterns: ["https://docs.google.com/spreadsheets/*"]
        });
      } catch {}
    });
  } catch {}
}

function broadcastExtensionState(active) {
  try {
    if (!chrome.tabs || !chrome.tabs.query) return;
    chrome.tabs.query({}, (tabs) => {
      if (chrome.runtime.lastError || !Array.isArray(tabs)) return;
      tabs.forEach((t) => {
        if (t && t.id >= 0) {
          try {
            chrome.tabs.sendMessage(t.id, { type: "POLLY_EXTENSION_STATE", active }, () => {
              void chrome.runtime.lastError;
            });
          } catch {}
        }
      });
    });
  } catch {}
}

function applySoftwareInstalledState(isInstalled) {
  const wasInstalled = memSoftwareInstalled;
  memSoftwareInstalled = Boolean(isInstalled);
  if (!isInstalled) {
    memAutoIntercept = false;
    memBridgeOnline = false;
    try {
      chrome.storage.local.set({ softwareInstalled: false });
      chrome.contextMenus.removeAll(() => { void chrome.runtime.lastError; });
      const extAct = chrome.action || chrome.browserAction;
      if (extAct && extAct.setBadgeText) {
        extAct.setBadgeText({ text: "OFF" });
        if (extAct.setBadgeBackgroundColor) extAct.setBadgeBackgroundColor({ color: "#64748B" });
      }
    } catch {}
    if (wasInstalled) broadcastExtensionState(false);
  } else {
    const extAct = chrome.action || chrome.browserAction;
    if (!wasInstalled) {
      memAutoIntercept = true;
      memFirstPriority = true;
      try {
        chrome.storage.local.set({ softwareInstalled: true, autoIntercept: true, firstPriority: true });
        ensureContextMenus();
        if (extAct && extAct.setBadgeText) {
          extAct.setBadgeText({ text: "" });
        }
      } catch {}
      broadcastExtensionState(true);
    } else {
      try {
        if (extAct && extAct.setBadgeText) {
          extAct.setBadgeText({ text: "" });
        }
      } catch {}
    }
  }
}

function checkNativeHostInstalled() {
  return new Promise((resolve) => {
    try {
      if (!chrome.runtime || typeof chrome.runtime.sendNativeMessage !== "function") {
        resolve(null);
        return;
      }
      chrome.runtime.sendNativeMessage(NATIVE_HOST, { action: "status" }, (resp) => {
        if (chrome.runtime.lastError) {
          const msg = (chrome.runtime.lastError.message || "").toLowerCase();
          if (
            msg.includes("not found") ||
            msg.includes("forbidden") ||
            msg.includes("does not exist") ||
            msg.includes("cannot find")
          ) {
            resolve(false);
          } else {
            resolve(null);
          }
          return;
        }
        resolve(resp && resp.installed !== false ? true : false);
      });
    } catch {
      resolve(null);
    }
  });
}

async function verifyInstallationState(forceNative = false) {
  try {
    const r = await fetch(`${BRIDGE_URL}/api/ping`);
    if (r.ok) {
      let data = {};
      try { data = await r.json(); } catch {}
      if (data && (data.installed === false || data.status === "uninstalling")) {
        applySoftwareInstalledState(false);
        return false;
      }
      memBridgeOnline = true;
      applySoftwareInstalledState(true);
      return true;
    }
  } catch {}
  memBridgeOnline = false;
  if (forceNative || Date.now() - lastNativeCheck > 12000) {
    lastNativeCheck = Date.now();
    const nat = await checkNativeHostInstalled();
    if (nat === false) {
      applySoftwareInstalledState(false);
      return false;
    }
    if (nat === true) {
      applySoftwareInstalledState(true);
      return true;
    }
  }
  return memSoftwareInstalled;
}

try {
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    if (changes.softwareInstalled) memSoftwareInstalled = changes.softwareInstalled.newValue !== false;
    if (changes.autoIntercept) memAutoIntercept = changes.autoIntercept.newValue !== false;
    if (changes.firstPriority) memFirstPriority = changes.firstPriority.newValue !== false;
  });
} catch {}

async function probeBridgeConfig() {
  try {
    const resp = await fetch(`${BRIDGE_URL}/api/config`);
    if (resp.ok) {
      const cfg = await resp.json();
      if (cfg && cfg.installed === false) {
        applySoftwareInstalledState(false);
        return cachedConfig;
      }
      cachedConfig = Object.assign({}, cachedConfig, cfg);
      lastConfigFetch = Date.now();
      memBridgeOnline = true;
      applySoftwareInstalledState(true);
      try {
        chrome.storage.local.set({ bridgeCfgCache: cachedConfig });
      } catch {}
      return cachedConfig;
    }
  } catch {}
  await verifyInstallationState(false);
  return cachedConfig;
}
verifyInstallationState(true);
probeBridgeConfig();
setInterval(() => {
  verifyInstallationState(false);
  if (Date.now() - lastConfigFetch > 8000) {
    probeBridgeConfig();
  }
}, 10000);

try {
  if (chrome.runtime.onStartup) {
    chrome.runtime.onStartup.addListener(() => {
      verifyInstallationState(true);
      probeBridgeConfig();
    });
  }
  if (chrome.tabs && chrome.tabs.onActivated) {
    chrome.tabs.onActivated.addListener(() => {
      if (!memSoftwareInstalled) verifyInstallationState(true);
    });
  }
} catch {}

function stripRangeParams(rawUrl) {
  try {
    const u = new URL(rawUrl);
    u.searchParams.delete("range");
    u.searchParams.delete("rn");
    u.searchParams.delete("rbuf");
    return u.toString();
  } catch {
    return rawUrl;
  }
}

try {
  chrome.webRequest.onBeforeRequest.addListener(
    (details) => {
      if (details.tabId < 0 || !details.url) return;
      try {
        const u = new URL(details.url);
        const itag = u.searchParams.get("itag");
        if (!itag) return;
        const mime = u.searchParams.get("mime") || "";
        const clen = Number(u.searchParams.get("clen") || 0) || 0;
        let map = streamsByTab.get(details.tabId);
        if (!map) {
          map = new Map();
          streamsByTab.set(details.tabId, map);
        }
        map.set(itag, {
          url: stripRangeParams(details.url),
          mime,
          clen,
          ts: Date.now()
        });
      } catch {}
    },
    { urls: ["https://*.googlevideo.com/videoplayback*"] }
  );

function parseContentDisposition(cd) {
  if (!cd) return "";
  const safeDecode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };
  const mStar = /filename\*\s*=\s*(?:[a-z0-9_-]*'[^']*'|utf-8'')?([^;]+)/i.exec(cd);
  if (mStar && mStar[1]) {
    const raw = mStar[1].trim().replace(/^["']|["']$/g, "").trim();
    if (raw) return safeDecode(raw);
  }
  const mPlain = /filename\s*=\s*(?:"([^"]+)"|'([^']+)'|([^;]+))/i.exec(cd);
  if (mPlain) {
    const raw = (mPlain[1] || mPlain[2] || mPlain[3] || "").trim().replace(/^["']|["']$/g, "").trim();
    if (raw) return safeDecode(raw);
  }
  return "";
}

  // Universal media sniffer across all websites (MP4, WebM, MOV, HLS .m3u8, DASH .mpd, Audio CDN)
  if (chrome.webRequest && chrome.webRequest.onHeadersReceived) {
    chrome.webRequest.onHeadersReceived.addListener(
      (details) => {
        if (details.tabId < 0 || !details.url || !details.url.startsWith("http")) return;
        if (details.method && details.method !== "GET") return;
        try {
          const u = new URL(details.url);
          const host = u.hostname.toLowerCase();
          if (host === "127.0.0.1" || host.endsWith(".googlevideo.com")) return;
          const hdrs = details.responseHeaders || [];
          let ctype = "";
          let clen = 0;
          let crTotal = 0;
          let cdFilename = "";
          for (const h of hdrs) {
            const n = (h.name || "").toLowerCase();
            if (n === "content-type") ctype = (h.value || "").split(";")[0].trim().toLowerCase();
            else if (n === "content-length") clen = Number(h.value || 0) || 0;
            else if (n === "content-disposition") cdFilename = parseContentDisposition(h.value || "");
            else if (n === "content-range") {
              const m = /\/(\d+)/.exec(h.value || "");
              if (m && m[1]) crTotal = Number(m[1]) || 0;
            }
          }
          const totalLen = crTotal > 0 ? crTotal : clen;
          const pathLower = (u.pathname || "").toLowerCase();
          const searchLower = (u.search || "").toLowerCase();
          const isBlockedCt =
            ctype.startsWith("text/") ||
            ctype.startsWith("image/") ||
            ctype.includes("json") ||
            ctype.includes("javascript") ||
            ctype.includes("ecmascript") ||
            ctype.includes("html") ||
            ctype.includes("css") ||
            ctype.includes("pdf") ||
            ctype.includes("zip");
          const isManifest = (
            pathLower.endsWith(".m3u8") ||
            pathLower.endsWith(".mpd") ||
            ctype.includes("mpegurl") ||
            ctype.includes("dash+xml") ||
            ((pathLower.includes(".m3u8") || pathLower.includes(".mpd") || searchLower.includes(".m3u8") || searchLower.includes(".mpd")) && !isBlockedCt)
          );
          const isMediaCt = ctype.startsWith("video/") || ctype.startsWith("audio/");
          const isMediaExt = /\.(mp4|m4v|webm|mov|mkv|flv|mp3|m4a|ogg|opus|aac|wav)$/i.test(pathLower);
          const isPlayerMediaReq = details.type === "media" && !isBlockedCt && (totalLen === 0 || totalLen >= 16384);
          const isOctStream =
            (ctype === "application/octet-stream" || ctype === "binary/octet-stream" || !ctype) &&
            (totalLen >= 262144 || Boolean(cdFilename)) &&
            !isNonDownloadableSystemUrl(details.url);
          if (!isManifest && !isMediaCt && !(isMediaExt && !isBlockedCt) && !isPlayerMediaReq && !isOctStream) return;
          if (!isManifest && totalLen > 0 && totalLen < 12288) return;
          if (!isManifest && /\.(ts|m4s|vtt|srt)$/i.test(pathLower) && !isMediaCt) return;

          let mMap = mediaByTab.get(details.tabId);
          if (!mMap) {
            mMap = new Map();
            mediaByTab.set(details.tabId, mMap);
          }
          // Keep newest stream at tail so getSniffedStreamsObject reverse() surfaces latest episode first
          if (mMap.has(details.url)) mMap.delete(details.url);
          mMap.set(details.url, {
            url: details.url,
            mime: ctype,
            clen: totalLen,
            cd_filename: cdFilename,
            is_manifest: isManifest,
            ts: Date.now()
          });
          while (mMap.size > 16) {
            mMap.delete(mMap.keys().next().value);
          }
        } catch {}
      },
      { urls: ["<all_urls>"], types: ["media", "xmlhttprequest", "sub_frame", "object", "other"] },
      ["responseHeaders"]
    );
  }

  chrome.tabs.onRemoved.addListener((tabId) => {
    streamsByTab.delete(tabId);
    mediaByTab.delete(tabId);
  });
} catch {}

async function exportNetscapeCookies(targetUrlOrList) {
  try {
    if (!chrome.cookies || !chrome.cookies.getAll) return "";
    const urlList = (Array.isArray(targetUrlOrList) ? targetUrlOrList : [targetUrlOrList])
      .filter((u) => typeof u === "string" && u.startsWith("http"));
    if (urlList.length === 0) return "";
    const nowSec = Math.floor(Date.now() / 1000);
    const seen = new Map();
    const collect = async (query) => {
      try {
        const list = await chrome.cookies.getAll(query);
        for (const c of list || []) {
          const key = `${c.domain}|${c.path}|${c.name}`;
          seen.set(key, c);
        }
      } catch {}
    };
    const tasks = [];
    for (const targetUrl of urlList) {
      tasks.push(collect({ url: targetUrl }));
      if (/youtube\.com|youtu\.be|google\.|googleusercontent\.com|googleapis\.com/i.test(targetUrl)) {
        tasks.push(collect({ domain: "google.com" }));
        tasks.push(collect({ domain: "googleusercontent.com" }));
        if (/youtube\.com|youtu\.be/i.test(targetUrl)) {
          tasks.push(collect({ domain: "youtube.com" }));
        }
      }
    }
    await Promise.all(tasks);
    const lines = ["# Netscape HTTP Cookie File"];
    for (const c of seen.values()) {
      const dom = c.domain.startsWith(".") ? c.domain : (c.hostOnly ? c.domain : `.${c.domain}`);
      const sub = dom.startsWith(".") ? "TRUE" : "FALSE";
      const sec = c.secure ? "TRUE" : "FALSE";
      const exp = c.expirationDate ? Math.floor(c.expirationDate) : nowSec + 86400 * 30;
      lines.push(`${dom}\t${sub}\t${c.path || "/"}\t${sec}\t${exp}\t${c.name}\t${c.value}`);
    }
    return lines.length > 1 ? lines.join("\n") : "";
  } catch {
    return "";
  }
}

function getSniffedStreamsObject(tabId) {
  const now = Date.now();
  const out = {};
  const map = streamsByTab.get(tabId);
  if (map) {
    for (const [k, v] of map.entries()) {
      if (now - v.ts < 1800000) {
        out[k] = { url: v.url, mime: v.mime, clen: v.clen };
      }
    }
  }
  const mMap = mediaByTab.get(tabId);
  if (mMap && mMap.size > 0) {
    const mediaList = [];
    for (const v of mMap.values()) {
      if (now - v.ts < 1800000) {
        mediaList.push({
          url: v.url,
          mime: v.mime,
          clen: v.clen,
          cd_filename: v.cd_filename || "",
          is_manifest: Boolean(v.is_manifest),
          is_media: true
        });
      }
    }
    if (mediaList.length > 0) {
      mediaList.reverse();
      out._media = mediaList;
    }
  }
  return out;
}

async function getBridgeConfig() {
  if (lastConfigFetch > 0 && Date.now() - lastConfigFetch < 10000) {
    return cachedConfig;
  }
  return probeBridgeConfig();
}

function injectHooksIntoOpenTabs() {
  try {
    if (!chrome.tabs || !chrome.tabs.query) return;
    chrome.tabs.query({}, (tabs) => {
      if (chrome.runtime.lastError || !Array.isArray(tabs)) return;
      tabs.forEach((t) => {
        if (!t || t.id < 0 || !t.url || !t.url.startsWith("http")) return;
        if (_isSheetUrl(t.url)) _trackSheetTabUrl(t.id, t.url);
        try {
          if (chrome.scripting && chrome.scripting.executeScript) {
            chrome.scripting.executeScript({ target: { tabId: t.id, allFrames: true }, world: "MAIN", files: ["blob_hook.js"] }, () => { void chrome.runtime.lastError; });
            chrome.scripting.executeScript({ target: { tabId: t.id, allFrames: true }, files: ["content.js"] }, () => { void chrome.runtime.lastError; });
          } else if (chrome.tabs.executeScript) {
            chrome.tabs.executeScript(t.id, { file: "main_world_injector.js", allFrames: true, runAt: "document_start" }, () => { void chrome.runtime.lastError; });
            chrome.tabs.executeScript(t.id, { file: "content.js", allFrames: true, runAt: "document_idle" }, () => { void chrome.runtime.lastError; });
          }
        } catch {}
      });
    });
  } catch {}
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.set({ softwareInstalled: true, autoIntercept: true, firstPriority: true });
  ensureContextMenus();
  injectHooksIntoOpenTabs();
});
injectHooksIntoOpenTabs();

async function sendToPollyIT(payload) {
  try {
    if (payload && payload.url && !payload.cookies_txt) {
      let syncKey = payload.url;
      try { syncKey = new URL(payload.url).hostname || payload.url; } catch {}
      const lastTs = _cookieSyncTs.get(syncKey) || 0;
      if (Date.now() - lastTs > 120000) {
        const cookiePromise = exportNetscapeCookies([payload.url, payload.referrer || ""]);
        const ck = await Promise.race([
          cookiePromise,
          new Promise((r) => setTimeout(() => r(""), 50))
        ]);
        if (ck) {
          payload = Object.assign({}, payload, { cookies_txt: ck });
          _cookieSyncTs.set(syncKey, Date.now());
        } else {
          cookiePromise.then((lateCk) => {
            if (lateCk) {
              _cookieSyncTs.set(syncKey, Date.now());
              fetch(`${BRIDGE_URL}/api/cookies`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cookies_txt: lateCk })
              }).catch(() => {});
            }
          }).catch(() => {});
        }
      } else if (Date.now() - lastTs > 45000) {
        _cookieSyncTs.set(syncKey, Date.now());
        exportNetscapeCookies([payload.url, payload.referrer || ""])
          .then((bgCk) => {
            if (bgCk) {
              fetch(`${BRIDGE_URL}/api/cookies`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cookies_txt: bgCk })
              }).catch(() => {});
            }
          })
          .catch(() => {});
      }
    }
  } catch {}
  const resp = await fetch(`${BRIDGE_URL}/api/add`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  return resp.ok;
}

async function sendBatchToPollyIT(urls) {
  const resp = await fetch(`${BRIDGE_URL}/api/add_batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ urls })
  });
  return resp.ok;
}

function getExtension(urlOrPath) {
  try {
    const clean = urlOrPath.split("?")[0].split("#")[0].toLowerCase();
    const dot = clean.lastIndexOf(".");
    return dot !== -1 ? clean.slice(dot) : "";
  } catch {
    return "";
  }
}

function isHostExcluded(url, excludedRaw) {
  if (!excludedRaw) return false;
  try {
    const host = new URL(url).hostname.toLowerCase();
    const lines = excludedRaw.split(/[\r\n,;]+/).map(s => s.trim().toLowerCase()).filter(Boolean);
    return lines.some(pat => host === pat || host.endsWith("." + pat.replace(/^\*\./, "")) || url.toLowerCase().includes(pat));
  } catch {
    return false;
  }
}

function getAllowedExtensions(cfg) {
  if (!cfg || !cfg.file_types) return DEFAULT_EXTENSIONS;
  const set = new Set();
  cfg.file_types.split(/[\s,;]+/).forEach(ext => {
    const clean = ext.trim().toLowerCase();
    if (clean) set.add(clean.startsWith(".") ? clean : `.${clean}`);
  });
  return set.size > 0 ? set : DEFAULT_EXTENSIONS;
}

function isNonDownloadableSystemUrl(url) {
  try {
    const u = new URL(url);
    const host = u.hostname.toLowerCase();
    const path = (u.pathname || "").toLowerCase();
    if (host === "127.0.0.1" && String(u.port) === "45920") return true;
    if (host === "clients2.google.com" || host === "update.googleapis.com") return true;
    if (host === "addons.mozilla.org" && path.includes("/downloads/")) return true;
    if (host === "addons.cdn.mozilla.net" || path.endsWith(".xpi") || path.endsWith(".crx")) return true;
    return false;
  } catch {
    return false;
  }
}

function recordRecentlySent(url) {
  if (!url) return;
  const now = Date.now();
  recentlySentUrls.set(url, now);
  for (const [k, ts] of recentlySentUrls.entries()) {
    if (now - ts > 6000) recentlySentUrls.delete(k);
  }
}

function wasRecentlySent(url) {
  const ts = recentlySentUrls.get(url);
  return Boolean(ts && Date.now() - ts < 4500);
}

function getInnerBlobOrigin(blobUrl) {
  try {
    if (!blobUrl || !blobUrl.startsWith("blob:")) return "";
    const inner = blobUrl.slice(5);
    return new URL(inner).origin;
  } catch {
    return "";
  }
}

function cacheBlobEntry(entry) {
  if (!entry || !entry.url) return;
  if (entry.nameHint) {
    recentBlobNames.set(entry.url, entry.nameHint);
    while (recentBlobNames.size > 30) {
      recentBlobNames.delete(recentBlobNames.keys().next().value);
    }
  }
  if (entry.dataUrl) {
    recentBlobCache.set(entry.url, {
      dataUrl: entry.dataUrl,
      mime: entry.mime || "",
      size: Number(entry.size || 0),
      nameHint: entry.nameHint || recentBlobNames.get(entry.url) || "",
      pageTitle: entry.pageTitle || "",
      pageUrl: entry.pageUrl || "",
      ts: Date.now()
    });
    const now = Date.now();
    for (const [k, v] of recentBlobCache.entries()) {
      if (now - v.ts > 300000) recentBlobCache.delete(k);
    }
    while (recentBlobCache.size > 10) {
      recentBlobCache.delete(recentBlobCache.keys().next().value);
    }
  }
}

function dataUrlToUint8Array(dataUrl) {
  const comma = dataUrl.indexOf(",");
  if (comma === -1) return null;
  const meta = dataUrl.slice(0, comma);
  const body = dataUrl.slice(comma + 1);
  const mimeMatch = /^data:([^;,]+)/i.exec(meta);
  const mime = mimeMatch ? mimeMatch[1] : "";
  if (/;base64$/i.test(meta)) {
    const binStr = atob(body);
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
    return { bytes, mime };
  }
  const decoded = decodeURIComponent(body);
  const enc = new TextEncoder().encode(decoded);
  return { bytes: enc, mime };
}

async function resolveBlobOrDataPayload(url, downloadItem) {
  if (url.startsWith("data:")) {
    try {
      const resp = await fetch(url);
      const ab = await resp.arrayBuffer();
      const mime = resp.headers.get("content-type") || "";
      return {
        bytes: new Uint8Array(ab),
        mime,
        nameHint: recentBlobNames.get(url) || "",
        pageTitle: "",
        pageUrl: downloadItem?.referrer || ""
      };
    } catch {
      const parsed = dataUrlToUint8Array(url);
      if (parsed) {
        return {
          bytes: parsed.bytes,
          mime: parsed.mime,
          nameHint: recentBlobNames.get(url) || "",
          pageTitle: "",
          pageUrl: downloadItem?.referrer || ""
        };
      }
      return null;
    }
  }

async function dataUrlToBytesFast(dataUrl) {
  try {
    const r = await fetch(dataUrl);
    const ab = await r.arrayBuffer();
    if (ab.byteLength > 0) {
      return { bytes: new Uint8Array(ab), mime: r.headers.get("content-type") || "" };
    }
  } catch {}
  return dataUrlToUint8Array(dataUrl);
}

  // 1) Fast path: cached right when website called URL.createObjectURL(blob) or POLLY_DIRECT_BLOB
  const cached = recentBlobCache.get(url);
  if (cached && cached.dataUrl) {
    const parsed = await dataUrlToBytesFast(cached.dataUrl);
    if (parsed && parsed.bytes.length > 0) {
      return {
        bytes: parsed.bytes,
        mime: cached.mime || parsed.mime,
        nameHint: cached.nameHint || recentBlobNames.get(url) || "",
        pageTitle: cached.pageTitle || "",
        pageUrl: cached.pageUrl || ""
      };
    }
  }

  // 2) Ask matching origin tab(s) via content message first (works in both Firefox MV2 & Chrome MV3), then executeScript fallback
  const innerOrigin = getInnerBlobOrigin(url);
  const candidateTabIds = [];
  const seenTabs = new Set();
  const pushTab = (tid) => {
    if (typeof tid === "number" && tid >= 0 && !seenTabs.has(tid)) {
      seenTabs.add(tid);
      candidateTabIds.push(tid);
    }
  };
  if (downloadItem && typeof downloadItem.tabId === "number") pushTab(downloadItem.tabId);

  try {
    const tabs = await new Promise((resolve) => {
      chrome.tabs.query({}, (list) => resolve(chrome.runtime.lastError ? [] : (list || [])));
    });
    if (innerOrigin) {
      tabs.forEach((t) => {
        if (t.active && t.url && t.url.startsWith(innerOrigin)) pushTab(t.id);
      });
      tabs.forEach((t) => {
        if (t.url && t.url.startsWith(innerOrigin)) pushTab(t.id);
      });
    }
    tabs.forEach((t) => {
      if (t.active && t.url && t.url.startsWith("http")) pushTab(t.id);
    });
  } catch {}

  for (const tabId of candidateTabIds) {
    try {
      const msgRes = await new Promise((resolve) => {
        try {
          chrome.tabs.sendMessage(tabId, { type: "POLLY_READ_BLOB_IN_TAB", url }, (r) => {
            if (chrome.runtime.lastError) resolve(null);
            else resolve(r || null);
          });
        } catch { resolve(null); }
      });
      if (msgRes && msgRes.ok && msgRes.dataUrl) {
        const parsed = await dataUrlToBytesFast(msgRes.dataUrl);
        if (parsed && parsed.bytes.length > 0) {
          return {
            bytes: parsed.bytes,
            mime: msgRes.mime || parsed.mime,
            nameHint: msgRes.nameHint || recentBlobNames.get(url) || "",
            pageTitle: msgRes.pageTitle || "",
            pageUrl: msgRes.pageUrl || ""
          };
        }
      }
    } catch {}
  }

  for (const tabId of candidateTabIds) {
    try {
      let res = null;
      if (chrome.scripting && chrome.scripting.executeScript) {
        const resArr = await chrome.scripting.executeScript({
          target: { tabId },
          world: "MAIN",
          args: [url],
          func: async (bUrl) => {
            try {
              let blob = null;
              const store = window.__pollyBlobStore;
              if (store && store.get && store.get(bUrl)?.blob) {
                blob = store.get(bUrl).blob;
              }
              if (!blob) {
                const r = await fetch(bUrl);
                if (!r.ok) return null;
                blob = await r.blob();
              }
              if (!blob || !blob.size) return null;
              const dataUrl = await new Promise((resolve, reject) => {
                const fr = new FileReader();
                fr.onload = () => resolve(fr.result);
                fr.onerror = () => reject(new Error("read failed"));
                fr.readAsDataURL(blob);
              });
              const names = window.__pollyBlobNames;
              const nameHint = (names && names.get && names.get(bUrl)) || "";
              return {
                ok: true,
                dataUrl,
                mime: blob.type || "",
                size: blob.size || 0,
                nameHint,
                pageTitle: document.title || "",
                pageUrl: window.location.href || ""
              };
            } catch {
              return null;
            }
          }
        });
        res = resArr && resArr[0] && resArr[0].result;
      } else if (chrome.tabs && chrome.tabs.executeScript) {
        const mv2Code = `(async () => {
          try {
            const bUrl = ${JSON.stringify(url)};
            let blob = null;
            try {
              const store = window.wrappedJSObject && window.wrappedJSObject.__pollyBlobStore;
              if (store && store.get && store.get(bUrl) && store.get(bUrl).blob) {
                blob = store.get(bUrl).blob;
              }
            } catch {}
            if (!blob) {
              const r = await fetch(bUrl);
              if (!r.ok) return null;
              blob = await r.blob();
            }
            if (!blob || !blob.size) return null;
            const dataUrl = await new Promise((resolve, reject) => {
              const fr = new FileReader();
              fr.onload = () => resolve(fr.result);
              fr.onerror = () => reject(new Error("read failed"));
              fr.readAsDataURL(blob);
            });
            return {
              ok: true,
              dataUrl,
              mime: blob.type || "",
              size: blob.size || 0,
              nameHint: "",
              pageTitle: document.title || "",
              pageUrl: window.location.href || ""
            };
          } catch { return null; }
        })()`;
        res = await new Promise((resolve) => {
          chrome.tabs.executeScript(tabId, { code: mv2Code }, (arr) => {
            if (chrome.runtime.lastError || !arr || !arr.length) resolve(null);
            else resolve(arr[0]);
          });
        });
      }
      if (res && res.ok && res.dataUrl) {
        const parsed = dataUrlToUint8Array(res.dataUrl);
        if (parsed && parsed.bytes.length > 0) {
          return {
            bytes: parsed.bytes,
            mime: res.mime || parsed.mime,
            nameHint: res.nameHint || recentBlobNames.get(url) || "",
            pageTitle: res.pageTitle || "",
            pageUrl: res.pageUrl || ""
          };
        }
      }
    } catch {}
  }

  // 3) Final fallback: direct fetch inside background worker (supported in some contexts/browsers)
  try {
    const r = await fetch(url);
    if (r.ok) {
      const ab = await r.arrayBuffer();
      if (ab.byteLength > 0) {
        return {
          bytes: new Uint8Array(ab),
          mime: r.headers.get("content-type") || "",
          nameHint: recentBlobNames.get(url) || "",
          pageTitle: "",
          pageUrl: innerOrigin
        };
      }
    }
  } catch {}

  return null;
}

async function sendBlobToPollyIT(url, downloadItem, explicitName = "") {
  const resolved = await resolveBlobOrDataPayload(url, downloadItem);
  if (!resolved || !resolved.bytes || resolved.bytes.length === 0) return false;

  const effMime = resolved.mime || detectMimeFromBytes(resolved.bytes);
  const dlFilename = explicitName || (downloadItem?.filename ? downloadItem.filename.split(/[\\/]/).pop() : "");
  const nameHint = dlFilename || resolved.nameHint || resolved.pageTitle || "";
  const resp = await fetch(`${BRIDGE_URL}/api/blob_download`, {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Filename": encodeURIComponent(nameHint),
      "X-Mime": effMime || "",
      "X-Referrer": encodeURIComponent(downloadItem?.referrer || resolved.pageUrl || getInnerBlobOrigin(url) || ""),
      "X-Source-Url": encodeURIComponent(url)
    },
    body: resolved.bytes
  });
  return resp.ok;
}

const sheetsRespCache = new Map();
const _sheetTabUrlById = new Map();
const _sheetTabUrlBySheetId = new Map();
const _sheetTabIdBySheetId = new Map();
const _sheetExportParamsBySheetId = new Map();
let _lastSheetTabUrl = "";

const _ALLOWED_SHEET_EXPORT_KEYS = new Set([
  "gid", "portrait", "size", "fitw", "fith", "scale",
  "gridlines", "printtitle", "sheetnames", "pagenumbers", "fzr", "fzc",
  "top_margin", "bottom_margin", "left_margin", "right_margin",
  "horizontal_alignment", "vertical_alignment", "r1", "c1", "r2", "c2",
  "pageorder", "ir", "ic", "repeat_row_headers", "repeat_col_headers"
]);

function _recordSheetExportParams(url, requestBody) {
  try {
    const sid = _extractSheetIdFromUrl(url);
    if (!sid) return;
    const params = {};
    const absorbKV = (k, v) => {
      const kl = String(k || "").trim().toLowerCase();
      if (!kl || v === undefined || v === null) return;
      const vs = String(v).trim();
      if (!vs) return;
      if (_ALLOWED_SHEET_EXPORT_KEYS.has(kl)) {
        params[kl] = vs;
      } else if (kl === "print_settings" || kl === "pc" || kl === "exportoptions") {
        // Google Sheets often sends a JSON array/object string containing gid & layout flags
        const gm = vs.match(/"gid"\s*:\s*"?([0-9]+)"?/i);
        if (gm && gm[1] && !params.gid) params.gid = gm[1];
        const pm = vs.match(/"portrait"\s*:\s*(true|false)/i);
        if (pm && pm[1] && !params.portrait) params.portrait = pm[1];
        const fm = vs.match(/"fitw"\s*:\s*(true|false)/i);
        if (fm && fm[1] && !params.fitw) params.fitw = fm[1];
      }
    };
    const u = new URL(url);
    for (const [k, v] of u.searchParams.entries()) absorbKV(k, v);
    if (requestBody) {
      if (requestBody.formData && typeof requestBody.formData === "object") {
        for (const [k, arr] of Object.entries(requestBody.formData)) {
          if (Array.isArray(arr) && arr.length > 0) absorbKV(k, arr[0]);
        }
      }
      if (Array.isArray(requestBody.raw) && requestBody.raw.length > 0 && typeof TextDecoder !== "undefined") {
        const parts = [];
        for (const chunk of requestBody.raw) {
          if (chunk && chunk.bytes) {
            try { parts.push(new TextDecoder("utf-8").decode(new Uint8Array(chunk.bytes))); } catch {}
          }
        }
        const rawStr = parts.join("");
        if (rawStr) {
          if (rawStr.includes("=")) {
            try {
              const sp = new URLSearchParams(rawStr);
              for (const [k, v] of sp.entries()) absorbKV(k, v);
            } catch {}
          }
          const gm = rawStr.match(/(?:^|[&?"'{\s,])gid["']?\s*[:=]\s*["']?([0-9]{1,12})/i);
          if (gm && gm[1] && !params.gid) params.gid = gm[1];
        }
      }
    }
    if (Object.keys(params).length > 0) {
      const prev = _sheetExportParamsBySheetId.get(sid);
      const merged = (prev && Date.now() - prev.ts < 120000) ? { ...prev.params, ...params } : params;
      _sheetExportParamsBySheetId.set(sid, { params: merged, ts: Date.now() });
    }
  } catch {}
}

try {
  if (chrome.webRequest && chrome.webRequest.onBeforeRequest) {
    chrome.webRequest.onBeforeRequest.addListener(
      (details) => {
        if (!details || !details.url) return;
        _recordSheetExportParams(details.url, details.requestBody);
      },
      {
        urls: [
          "https://docs.google.com/spreadsheets/d/*/pdf*",
          "https://docs.google.com/spreadsheets/d/*/export*"
        ]
      },
      ["requestBody"]
    );
  }
} catch {}

function _isSheetUrl(url) {
  return /^https:\/\/docs\.google\.com\/spreadsheets\/d\//i.test(url || "");
}

function _extractSheetIdFromUrl(url) {
  if (!url) return "";
  try {
    const u = new URL(url);
    const m = u.pathname.match(/\/spreadsheets\/d\/([a-zA-Z0-9_-]+)/);
    if (m) return m[1];
    if (u.hostname.endsWith("googleusercontent.com")) {
      const qId = u.searchParams.get("id");
      if (qId) return qId;
      const pm = u.pathname.match(/\/pdf\/(?:[^/]+\/)+([a-zA-Z0-9_-]{15,})/);
      if (pm) return pm[1];
    }
  } catch {}
  return "";
}

function _hasSheetGid(url) {
  return /(?:[?#&])gid=[0-9]+/i.test(url || "");
}

function prewarmGoogleSheetsCookies(sheetUrl) {
  if (!_isSheetUrl(sheetUrl) || !memBridgeOnline) return;
  const now = Date.now();
  const lastTs = _cookieSyncTs.get("docs.google.com") || 0;
  if (now - lastTs < 35000) return;
  _cookieSyncTs.set("docs.google.com", now);
  exportNetscapeCookies([sheetUrl, "https://docs.google.com/"])
    .then((ck) => {
      if (!ck) return;
      _cookieSyncTs.set("docs.google.com", Date.now());
      _cookieSyncTs.set("googleusercontent.com", Date.now());
      fetch(`${BRIDGE_URL}/api/cookies`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cookies_txt: ck })
      }).catch(() => {});
    })
    .catch(() => {});
}

function _trackSheetTabUrl(tabId, url) {
  if (!_isSheetUrl(url)) return;
  if (typeof tabId === "number" && tabId >= 0) {
    _sheetTabUrlById.set(tabId, url);
  }
  const sid = _extractSheetIdFromUrl(url);
  if (sid) {
    if (typeof tabId === "number" && tabId >= 0) {
      _sheetTabIdBySheetId.set(sid, tabId);
    }
    const prev = _sheetTabUrlBySheetId.get(sid) || "";
    if (_hasSheetGid(url) || !_hasSheetGid(prev)) {
      _sheetTabUrlBySheetId.set(sid, url);
    }
  }
  _lastSheetTabUrl = url;
  prewarmGoogleSheetsCookies(url);
}

function isGoogleSheetsPdfUrl(url) {
  return /^https:\/\/doc-[^/]+-sheets\.googleusercontent\.com\/pdf\//i.test(url || "")
    || /^https:\/\/docs\.google\.com\/spreadsheets\/d\/[^/]+\/(?:export|pdf)\b/i.test(url || "");
}

function buildGoogleSheetPdfExportUrl(tabUrl) {
  try {
    const u = new URL(tabUrl);
    if (u.hostname !== "docs.google.com") return null;
    const m = u.pathname.match(/\/spreadsheets\/d\/([a-zA-Z0-9_-]+)/);
    if (!m) return null;
    const sheetId = m[1];
    let gid = "";
    if (u.hash) {
      const hm = u.hash.match(/gid=([0-9]+)/);
      if (hm) gid = hm[1];
    }
    if (!gid) {
      gid = u.searchParams.get("gid") || "";
    }
    const exportUrl = new URL(`https://docs.google.com/spreadsheets/d/${sheetId}/export`);
    exportUrl.searchParams.set("format", "pdf");
    if (gid) exportUrl.searchParams.set("gid", gid);
    return { exportUrl: exportUrl.toString(), sheetId, gid };
  } catch {
    return null;
  }
}

function looksLikeWorkbookPdfName(fname) {
  const s = String(fname || "").trim();
  if (!s) return true;
  if (/\.(xlsx?|xls|ods|csv)\.pdf$/i.test(s)) return true;
  return !/ - .+\.pdf$/i.test(s);
}

async function resolveActiveGoogleSheetsTabUrl(tabIdHint = -1, targetUrlHint = "") {
  const targetSheetId = _extractSheetIdFromUrl(targetUrlHint);
  const matchesTarget = (candidateUrl) => {
    if (!_isSheetUrl(candidateUrl)) return false;
    if (!targetSheetId) return true;
    return _extractSheetIdFromUrl(candidateUrl) === targetSheetId;
  };
  try {
    if (typeof tabIdHint === "number" && tabIdHint >= 0) {
      const cachedUrl = _sheetTabUrlById.get(tabIdHint);
      if (cachedUrl && matchesTarget(cachedUrl) && _hasSheetGid(cachedUrl)) {
        return cachedUrl;
      }
    }
    if (typeof tabIdHint === "number" && tabIdHint >= 0 && chrome.tabs && chrome.tabs.get) {
      const t = await new Promise((resolve) => {
        chrome.tabs.get(tabIdHint, (tab) => {
          if (chrome.runtime.lastError) resolve(null);
          else resolve(tab || null);
        });
      });
      if (t && matchesTarget(t.url)) {
        _trackSheetTabUrl(t.id, t.url);
        if (_hasSheetGid(t.url)) return t.url;
      }
    }
    if (targetSheetId) {
      const bySid = _sheetTabUrlBySheetId.get(targetSheetId);
      if (bySid && _hasSheetGid(bySid)) return bySid;
    } else if (_lastSheetTabUrl && _hasSheetGid(_lastSheetTabUrl)) {
      return _lastSheetTabUrl;
    }
    if (chrome.tabs && chrome.tabs.query) {
      const allSheetTabs = await new Promise((resolve) => {
        chrome.tabs.query({ url: "https://docs.google.com/spreadsheets/d/*" }, (list) => {
          if (chrome.runtime.lastError) resolve([]);
          else resolve(list || []);
        });
      });
      for (const t of allSheetTabs) {
        if (t && _isSheetUrl(t.url)) _trackSheetTabUrl(t.id, t.url);
      }
      const best =
        allSheetTabs.find((t) => t && t.active && matchesTarget(t.url) && _hasSheetGid(t.url)) ||
        allSheetTabs.find((t) => t && matchesTarget(t.url) && _hasSheetGid(t.url)) ||
        allSheetTabs.find((t) => t && t.active && matchesTarget(t.url)) ||
        allSheetTabs.find((t) => t && matchesTarget(t.url));
      if (best && best.url) return best.url;
    }
    if (targetSheetId && _sheetTabUrlBySheetId.get(targetSheetId)) {
      return _sheetTabUrlBySheetId.get(targetSheetId);
    }
    if (!targetSheetId && _lastSheetTabUrl) {
      return _lastSheetTabUrl;
    }
  } catch {}
  return "";
}

async function fetchSinglePdfPayload(targetUrl) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const r = await fetch(targetUrl, {
      credentials: "include",
      redirect: "follow",
      signal: controller.signal
    });
    if (!r.ok) return null;
    const ctype = (r.headers.get("content-type") || "").toLowerCase();
    const cd = r.headers.get("content-disposition") || "";
    const cdName = parseContentDisposition(cd);
    const ab = await r.arrayBuffer();
    const bytes = new Uint8Array(ab);
    if (!bytes.length || bytes.length > 32 * 1024 * 1024) return null;
    const magicMime = detectMimeFromBytes(bytes);
    if (magicMime !== "application/pdf" && !ctype.includes("pdf")) return null;
    return { cdName, bytes };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function fetchAndStagePdfToPollyIT(url, referrer, fallbackFilename = "", tabUrlHint = "", tabIdHint = -1) {
  let res = await fetchSinglePdfPayload(url);
  const cached = sheetsRespCache.get(url);
  let fname = (res && res.cdName) || cached?.cdFilename || fallbackFilename || "sheet.pdf";
  let sourceUrl = url;

  // If Google's /pdf/ token returned the whole workbook (e.g. BCNB-BILLING.xlsx.pdf) while a specific
  // sheet tab (#gid=...) is active, re-export that exact active sheet tab so filename + data match IDM.
  if (/^https:\/\/doc-[^/]+-sheets\.googleusercontent\.com\/pdf\//i.test(url)) {
    const effTabUrl = tabUrlHint || await resolveActiveGoogleSheetsTabUrl(tabIdHint, url);
    const parsedSheet = buildGoogleSheetPdfExportUrl(effTabUrl);
    if (parsedSheet && parsedSheet.gid && (!res || looksLikeWorkbookPdfName(fname))) {
      const sheetRes = await fetchSinglePdfPayload(parsedSheet.exportUrl);
      if (sheetRes && sheetRes.bytes && sheetRes.bytes.length) {
        res = sheetRes;
        fname = sheetRes.cdName || fname;
        sourceUrl = parsedSheet.exportUrl;
      }
    }
  }

  if (!res || !res.bytes || !res.bytes.length) return false;
  try {
    const bridgeResp = await fetch(`${BRIDGE_URL}/api/blob_download`, {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Filename": encodeURIComponent(fname),
        "X-Mime": "application/pdf",
        "X-Referrer": encodeURIComponent(referrer || "https://docs.google.com/"),
        "X-Source-Url": encodeURIComponent(sourceUrl)
      },
      body: res.bytes
    });
    if (bridgeResp.ok) {
      memBridgeOnline = true;
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

function _readActiveSheetDomInline() {
  let gid = "";
  let sheetName = "";
  try {
    const u = new URL(window.location.href);
    if (u.hash) {
      const hm = u.hash.match(/gid=([0-9]+)/);
      if (hm) gid = hm[1];
    }
    if (!gid) gid = u.searchParams.get("gid") || "";
    const tabEl =
      document.querySelector(".docs-sheet-active-tab .docs-sheet-tab-name") ||
      document.querySelector(".docs-sheet-tab[aria-selected='true'] .docs-sheet-tab-name") ||
      document.querySelector("[aria-selected='true'] .docs-sheet-tab-name");
    if (tabEl && tabEl.textContent) sheetName = tabEl.textContent.trim();
    if (!gid && sheetName) {
      // Search inline bootstrap scripts for the active sheet's numeric gid next to its exact tab name
      const escName = sheetName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const reBefore = new RegExp(`["']?([0-9]{1,12})["']?\\s*,\\s*\\[\\{\\s*["']1["']\\s*:\\s*\\[\\[0,0,["']${escName}["']`, "i");
      const reAfter = new RegExp(`["']${escName}["'][^\\n]{0,80}["']?gid["']?\\s*[:=]\\s*["']?([0-9]{1,12})`, "i");
      const reId = new RegExp(`\\[(?:0|1|null),\\s*0,\\s*["']([0-9]{1,12})["']\\s*,\\s*\\[\\{[^\\n]{0,60}["']${escName}["']`, "i");
      const scripts = document.querySelectorAll("script");
      for (let i = 0; i < scripts.length; i++) {
        const txt = scripts[i].textContent || "";
        if (!txt || txt.indexOf(sheetName) === -1) continue;
        const m = reBefore.exec(txt) || reId.exec(txt) || reAfter.exec(txt);
        if (m && m[1]) { gid = m[1]; break; }
      }
    }
    if (!gid && typeof performance !== "undefined" && performance.getEntriesByType) {
      const entries = performance.getEntriesByType("resource") || [];
      for (let i = entries.length - 1; i >= 0; i--) {
        const name = String((entries[i] && entries[i].name) || "");
        if (name.indexOf("docs.google.com/spreadsheets") === -1) continue;
        const gm = name.match(/[?#&]gid=([0-9]+)/i);
        if (gm && gm[1]) { gid = gm[1]; break; }
      }
    }
  } catch {}
  return { ok: true, href: window.location.href, gid, sheetName };
}

function queryActiveSheetInfo(tabId) {
  return new Promise((resolve) => {
    if (typeof tabId !== "number" || tabId < 0) {
      resolve(null);
      return;
    }
    let settled = false;
    const done = (val) => {
      if (settled) return;
      settled = true;
      resolve(val || null);
    };
    const tryExecuteScript = () => {
      try {
        if (typeof chrome !== "undefined" && chrome.scripting && chrome.scripting.executeScript) {
          chrome.scripting.executeScript(
            { target: { tabId }, func: _readActiveSheetDomInline },
            (results) => {
              if (chrome.runtime.lastError || !Array.isArray(results) || !results[0] || !results[0].result) {
                done(null);
              } else {
                done(results[0].result);
              }
            }
          );
          return;
        }
      } catch {}
      done(null);
    };
    setTimeout(() => done(null), 350);
    if (chrome.tabs && chrome.tabs.sendMessage) {
      let msgDone = false;
      const fallbackTimer = setTimeout(() => {
        if (!msgDone) { msgDone = true; tryExecuteScript(); }
      }, 120);
      try {
        chrome.tabs.sendMessage(tabId, { type: "POLLY_GET_ACTIVE_SHEET_INFO" }, (resp) => {
          if (msgDone) return;
          msgDone = true;
          clearTimeout(fallbackTimer);
          if (!chrome.runtime.lastError && resp && resp.ok && (resp.gid || resp.sheetName)) {
            done(resp);
          } else {
            tryExecuteScript();
          }
        });
      } catch {
        if (!msgDone) { msgDone = true; clearTimeout(fallbackTimer); tryExecuteScript(); }
      }
    } else {
      tryExecuteScript();
    }
  });
}

async function prepareGoogleSheetHandoff(url, referrer, fallbackFilename = "", tabUrlHint = "", tabIdHint = -1) {
  let targetUrl = url;
  let fname = fallbackFilename || "";
  let effReferrer = referrer || "https://docs.google.com/";
  if (/^https:\/\/doc-[^/]+-sheets\.googleusercontent\.com\/pdf\//i.test(url)) {
    const effTabUrl = tabUrlHint || await resolveActiveGoogleSheetsTabUrl(tabIdHint, url);
    const parsedSheet = buildGoogleSheetPdfExportUrl(effTabUrl);
    if (parsedSheet && looksLikeWorkbookPdfName(fname)) {
      let gid = parsedSheet.gid || "";
      let sheetName = "";
      let refUrl = effTabUrl || effReferrer;
      let sidTabId = (typeof tabIdHint === "number" && tabIdHint >= 0)
        ? tabIdHint
        : (_sheetTabIdBySheetId.get(parsedSheet.sheetId) ?? -1);
      if (sidTabId < 0 && chrome.tabs && chrome.tabs.query) {
        const tabs = await new Promise((resolve) => {
          chrome.tabs.query({ url: "https://docs.google.com/spreadsheets/d/*" }, (list) => {
            if (chrome.runtime.lastError) resolve([]);
            else resolve(list || []);
          });
        });
        const match =
          tabs.find((t) => t && t.active && _extractSheetIdFromUrl(t.url) === parsedSheet.sheetId) ||
          tabs.find((t) => t && _extractSheetIdFromUrl(t.url) === parsedSheet.sheetId);
        if (match && typeof match.id === "number") {
          sidTabId = match.id;
          _trackSheetTabUrl(match.id, match.url);
        }
      }
      const domInfo = await queryActiveSheetInfo(sidTabId);
      if (domInfo) {
        if (!gid && domInfo.gid) gid = String(domInfo.gid);
        if (domInfo.sheetName) sheetName = String(domInfo.sheetName).trim();
        if (domInfo.href) refUrl = domInfo.href;
      }
      const capEntry = _sheetExportParamsBySheetId.get(parsedSheet.sheetId);
      const capParams = (capEntry && Date.now() - capEntry.ts < 120000) ? capEntry.params : null;
      if (!gid && capParams && capParams.gid) gid = String(capParams.gid);
      if (gid) {
        const exportU = new URL(`https://docs.google.com/spreadsheets/d/${parsedSheet.sheetId}/export`);
        exportU.searchParams.set("format", "pdf");
        exportU.searchParams.set("gid", gid);
        if (capParams && Object.keys(capParams).length > 0) {
          for (const [k, v] of Object.entries(capParams)) {
            if (k === "gid") continue;
            exportU.searchParams.set(k, v);
          }
          if (!capParams.portrait) exportU.searchParams.set("portrait", "true");
          if (!capParams.fitw && !capParams.scale) exportU.searchParams.set("fitw", "true");
          if (!capParams.size) exportU.searchParams.set("size", "A4");
        } else {
          exportU.searchParams.set("portrait", "true");
          exportU.searchParams.set("fitw", "true");
          exportU.searchParams.set("size", "A4");
          exportU.searchParams.set("sheetnames", "false");
          exportU.searchParams.set("printtitle", "false");
          exportU.searchParams.set("pagenumbers", "false");
          exportU.searchParams.set("gridlines", "false");
          exportU.searchParams.set("fzr", "false");
        }
        targetUrl = exportU.toString();
        fname = sheetName && looksLikeWorkbookPdfName(fname) && fname.toLowerCase().endsWith(".pdf")
          ? `${fname.replace(/\.pdf$/i, "")} - ${sheetName}.pdf`
          : (fname && fname.toLowerCase().endsWith(".pdf") ? fname : "export.pdf");
        effReferrer = refUrl;
      } else if (sheetName && /\.pdf$/i.test(fname)) {
        fname = `${fname.replace(/\.pdf$/i, "")} - ${sheetName}.pdf`;
        effReferrer = refUrl;
      }
    }
  }
  return { url: targetUrl, filename: fname, referrer: effReferrer };
}

async function exportCurrentGoogleSheetPdf(tabUrl) {
  const parsed = buildGoogleSheetPdfExportUrl(tabUrl);
  if (!parsed) return false;
  return sendToPollyIT({ url: parsed.exportUrl, filename: "export.pdf", referrer: tabUrl, start_now: true });
}

try {
  if (chrome.webRequest && chrome.webRequest.onHeadersReceived) {
    chrome.webRequest.onHeadersReceived.addListener(
      (details) => {
        if (!details || !details.url || details.method !== "GET") return;
        const hdrs = details.responseHeaders || [];
        let cd = "";
        let ctype = "";
        let clen = 0;
        for (const h of hdrs) {
          const n = (h.name || "").toLowerCase();
          if (n === "content-disposition") cd = h.value || "";
          else if (n === "content-type") ctype = (h.value || "").toLowerCase();
          else if (n === "content-length") clen = parseInt(h.value || "0", 10) || 0;
        }
        const cdFilename = parseContentDisposition(cd);
        const now = Date.now();
        sheetsRespCache.set(details.url, { cdFilename, ctype, clen, ts: now });
        if (sheetsRespCache.size > 40) {
          for (const [k, v] of sheetsRespCache.entries()) {
            if (now - v.ts > 120000) sheetsRespCache.delete(k);
          }
        }
        // On Chrome/Edge MV3, capture BOTH Export attachments and inline Print -> Next PDFs immediately at 0ms
        const isAttach = /attachment/i.test(cd);
        const isPdfEndpoint = /^https:\/\/docs\.google\.com\/spreadsheets\/[^?]+\/pdf\b/i.test(details.url);
        const isExplicitDownload = isPdfEndpoint ? isAttach : (isAttach || ctype.includes("application/pdf"));
        const isAllowedType = isPdfEndpoint
          ? (details.type === "main_frame" || details.type === "sub_frame")
          : (details.type === "main_frame" || details.type === "sub_frame" || details.type === "other");
        if (
          chrome.downloads.onDeterminingFilename &&
          memSoftwareInstalled &&
          memAutoIntercept &&
          memBridgeOnline &&
          Date.now() >= preventInterceptUntil &&
          (cachedConfig || {}).first_priority_capture !== false &&
          (details.statusCode || 200) < 400 &&
          isAllowedType &&
          isExplicitDownload &&
          !wasRecentlySent(details.url)
        ) {
          recordRecentlySent(details.url);
          prepareGoogleSheetHandoff(
            details.url,
            details.initiator || details.documentUrl || "https://docs.google.com/",
            cdFilename || "sheet.pdf",
            "",
            typeof details.tabId === "number" ? details.tabId : -1
          ).then((handoff) => {
            return sendToPollyIT({ ...handoff, start_now: true });
          }).then((ok) => {
            if (!ok) recentlySentUrls.delete(details.url);
          }).catch(() => {
            recentlySentUrls.delete(details.url);
          });
        }
      },
      {
        urls: [
          "https://*.googleusercontent.com/pdf/*",
          "https://docs.google.com/spreadsheets/*/export*",
          "https://docs.google.com/spreadsheets/*/pdf*"
        ]
      },
      ["responseHeaders"]
    );
  }
} catch {}

function detectMimeFromBytes(u) {
  if (!u || u.length < 4) return "";
  if (u[0] === 0x25 && u[1] === 0x50 && u[2] === 0x44 && u[3] === 0x46) return "application/pdf";
  if (u[0] === 0x50 && u[1] === 0x4B && u[2] === 0x03 && u[3] === 0x04) return "application/zip";
  if (u[0] === 0x52 && u[1] === 0x61 && u[2] === 0x72 && u[3] === 0x21) return "application/x-rar-compressed";
  if (u[0] === 0x37 && u[1] === 0x7A && u[2] === 0xBC && u[3] === 0xAF) return "application/x-7z-compressed";
  if (u.length >= 8 && u[4] === 0x66 && u[5] === 0x74 && u[6] === 0x79 && u[7] === 0x70) return "video/mp4";
  if (u[0] === 0x1A && u[1] === 0x45 && u[2] === 0xDF && u[3] === 0xA3) return "video/webm";
  if ((u[0] === 0x49 && u[1] === 0x44 && u[2] === 0x33) || (u[0] === 0xFF && (u[1] & 0xE0) === 0xE0)) return "audio/mpeg";
  if (u[0] === 0x4F && u[1] === 0x67 && u[2] === 0x67 && u[3] === 0x53) return "audio/ogg";
  return "";
}

function isStrongDirectMime(mime) {
  const t = String(mime || "").toLowerCase();
  return (
    t.includes("pdf") ||
    t.includes("zip") ||
    t.includes("octet-stream") ||
    t.includes("excel") ||
    t.includes("spreadsheet") ||
    t.includes("word") ||
    t.includes("officedocument") ||
    t.includes("powerpoint") ||
    t.includes("csv") ||
    t.includes("rar") ||
    t.includes("7z") ||
    t.includes("gzip") ||
    t.includes("tar")
  );
}

function isStrongBlobDirectMime(mime) {
  const t = String(mime || "").toLowerCase();
  return isStrongDirectMime(t) || t.startsWith("video/") || t.startsWith("audio/");
}

// Intercept tabs that navigate directly to a downloadable blob: document (window.open('', '_blank'); win.location = blobUrl OR window.open(blobUrl))
const handledTabBlobs = new Set();
async function maybeCaptureBlobTab(tabId, rawUrl, openerTabId) {
  const tabUrl = rawUrl || "";
  if (!tabUrl.startsWith("blob:http")) return;
  if (!memSoftwareInstalled || !memAutoIntercept || !memBridgeOnline) return;
  if (Date.now() < preventInterceptUntil) return;
  if (handledTabBlobs.has(tabUrl) || wasRecentlySent(tabUrl)) return;
  const cfg = cachedConfig || {};
  if (cfg.first_priority_capture === false) return;
  if (isHostExcluded(tabUrl.slice(5), cfg.excluded_sites)) return;

  handledTabBlobs.add(tabUrl);
  setTimeout(() => handledTabBlobs.delete(tabUrl), 15000);

  try {
    const resolved = await resolveBlobOrDataPayload(tabUrl, {
      tabId: typeof openerTabId === "number" ? openerTabId : -1,
      referrer: getInnerBlobOrigin(tabUrl)
    });
    if (!resolved || !resolved.bytes || !resolved.bytes.length) return;
    const effMime = resolved.mime || detectMimeFromBytes(resolved.bytes);
    if (!isStrongBlobDirectMime(effMime)) return;

    const nameHint = resolved.nameHint || resolved.pageTitle || "";
    const resp = await fetch(`${BRIDGE_URL}/api/blob_download`, {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Filename": encodeURIComponent(nameHint),
        "X-Mime": effMime || "",
        "X-Referrer": encodeURIComponent(resolved.pageUrl || getInnerBlobOrigin(tabUrl) || ""),
        "X-Source-Url": encodeURIComponent(tabUrl)
      },
      body: resolved.bytes
    });
    if (resp.ok) {
      memBridgeOnline = true;
      recordRecentlySent(tabUrl);
      try {
        chrome.tabs.remove(tabId, () => { void chrome.runtime.lastError; });
      } catch {}
    }
  } catch {}
}

try {
  if (chrome.tabs && chrome.tabs.onCreated) {
    chrome.tabs.onCreated.addListener((tab) => {
      const u = tab?.pendingUrl || tab?.url || "";
      if (_isSheetUrl(u)) _trackSheetTabUrl(tab.id, u);
      if (u.startsWith("blob:http")) maybeCaptureBlobTab(tab.id, u, tab.openerTabId);
    });
  }
  if (chrome.tabs && chrome.tabs.onUpdated) {
    chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
      if (changeInfo?.status === "loading" && changeInfo?.url && changeInfo.url.startsWith("http")) {
        streamsByTab.delete(tabId);
        mediaByTab.delete(tabId);
      }
      const u = changeInfo?.url || tab?.pendingUrl || tab?.url || "";
      if (_isSheetUrl(u)) _trackSheetTabUrl(tabId, u);
      if (u.startsWith("blob:http")) maybeCaptureBlobTab(tabId, u, tab?.openerTabId);
    });
  }
  if (chrome.tabs && chrome.tabs.onActivated) {
    chrome.tabs.onActivated.addListener((activeInfo) => {
      if (!activeInfo || typeof activeInfo.tabId !== "number") return;
      try {
        chrome.tabs.get(activeInfo.tabId, (tab) => {
          if (chrome.runtime.lastError || !tab) return;
          if (_isSheetUrl(tab.url)) _trackSheetTabUrl(tab.id, tab.url);
        });
      } catch {}
    });
  }
} catch {}

function shouldClaimInDetermining(downloadItem) {
  if (!downloadItem || handledDownloadIds.has(downloadItem.id)) return false;
  if (!memSoftwareInstalled || !memAutoIntercept) return false;
  const url = downloadItem.finalUrl || downloadItem.url;
  if (!url) return false;
  const isBlobOrData = url.startsWith("blob:") || url.startsWith("data:");
  if (!isBlobOrData && (!url.startsWith("http") || isNonDownloadableSystemUrl(url))) return false;
  if (Date.now() < preventInterceptUntil) return false;

  const cfg = cachedConfig || {};
  const checkHostUrl = url.startsWith("blob:") ? url.slice(5) : url;
  if (isHostExcluded(checkHostUrl, cfg.excluded_sites) || isHostExcluded(downloadItem.referrer || "", cfg.excluded_sites)) {
    return false;
  }

  if (!isBlobOrData && cfg.intercept_all_downloads === false && !wasRecentlySent(url)) {
    const allowedExts = getAllowedExtensions(cfg);
    const ext = getExtension(downloadItem.filename || url);
    if (!allowedExts.has(ext) && !(downloadItem.fileSize && downloadItem.fileSize > 262144)) {
      return false;
    }
  }
  return true;
}

async function interceptBrowserDownload(downloadItem, isDetermining = false, suggestCb = null) {
  if (!downloadItem || handledDownloadIds.has(downloadItem.id)) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }
  if (!memSoftwareInstalled || !memAutoIntercept) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }
  const url = downloadItem.finalUrl || downloadItem.url;
  if (!url) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }
  const isBlobOrData = url.startsWith("blob:") || url.startsWith("data:");
  if (!isBlobOrData && (!url.startsWith("http") || isNonDownloadableSystemUrl(url))) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }
  if (Date.now() < preventInterceptUntil) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }
  if (wasRecentlySent(url)) {
    handledDownloadIds.add(downloadItem.id);
    chrome.downloads.cancel(downloadItem.id, () => {
      void chrome.runtime.lastError;
      chrome.downloads.erase({ id: downloadItem.id }, () => { void chrome.runtime.lastError; });
    });
    return;
  }

  const cfg = cachedConfig || {};
  const checkHostUrl = url.startsWith("blob:") ? url.slice(5) : url;
  if (isHostExcluded(checkHostUrl, cfg.excluded_sites) || isHostExcluded(downloadItem.referrer || "", cfg.excluded_sites)) {
    if (suggestCb) { try { suggestCb(); } catch {} }
    return;
  }

  if (isBlobOrData) {
    try {
      chrome.downloads.pause(downloadItem.id, () => {
        void chrome.runtime.lastError;
      });
    } catch {}

    handledDownloadIds.add(downloadItem.id);
    try {
      const ok = await sendBlobToPollyIT(url, downloadItem);
      if (ok) {
        memBridgeOnline = true;
        recordRecentlySent(url);
        chrome.downloads.cancel(downloadItem.id, () => {
          void chrome.runtime.lastError;
          chrome.downloads.erase({ id: downloadItem.id }, () => {
            void chrome.runtime.lastError;
          });
        });
        return;
      }
    } catch {
      memBridgeOnline = false;
    }

    handledDownloadIds.delete(downloadItem.id);
    if (suggestCb) { try { suggestCb(); } catch {} }
    try {
      chrome.downloads.resume(downloadItem.id, () => {
        void chrome.runtime.lastError;
      });
    } catch {}
    return;
  }

  const interceptAll = cfg.intercept_all_downloads !== false;
  if (!interceptAll) {
    const allowedExts = getAllowedExtensions(cfg);
    const ext = getExtension(downloadItem.filename || url);
    const shouldIntercept = allowedExts.has(ext) || (downloadItem.fileSize && downloadItem.fileSize > 262144);
    if (!shouldIntercept) {
      if (suggestCb) { try { suggestCb(); } catch {} }
      return;
    }
  }

  handledDownloadIds.add(downloadItem.id);
  recordRecentlySent(url);
  if (downloadItem.url && downloadItem.url !== url) {
    recordRecentlySent(downloadItem.url);
  }

  // Immediately pause Chrome download at 0ms so Polly IT wins race against IDM/other downloaders
  try {
    chrome.downloads.pause(downloadItem.id, () => {
      void chrome.runtime.lastError;
    });
  } catch {}

  try {
    const sheetFallbackName = (downloadItem.filename ? downloadItem.filename.split(/[\\/]/).pop() : "") || (sheetsRespCache.get(url)?.cdFilename || "");
    let handoff = {
      url,
      filename: sheetFallbackName,
      referrer: downloadItem.referrer || "",
      start_now: true
    };
    if (isGoogleSheetsPdfUrl(url)) {
      const sheetHandoff = await prepareGoogleSheetHandoff(
        url,
        downloadItem.referrer || "https://docs.google.com/",
        sheetFallbackName,
        "",
        typeof downloadItem.tabId === "number" ? downloadItem.tabId : -1
      );
      handoff = { ...sheetHandoff, start_now: true };
    }
    const ok = await sendToPollyIT(handoff);
    if (ok) {
      memBridgeOnline = true;
      recordRecentlySent(url);
      chrome.downloads.cancel(downloadItem.id, () => {
        void chrome.runtime.lastError;
        chrome.downloads.erase({ id: downloadItem.id }, () => {
          void chrome.runtime.lastError;
        });
      });
      return;
    }
  } catch {
    memBridgeOnline = false;
  }

  // App is offline: release suggest & resume Chrome download so user never loses the file
  recentlySentUrls.delete(url);
  handledDownloadIds.delete(downloadItem.id);
  if (suggestCb) { try { suggestCb(); } catch {} }
  try {
    chrome.downloads.resume(downloadItem.id, () => {
      void chrome.runtime.lastError;
    });
  } catch {}
}

// 1st-Priority interception: on Chromium let onDeterminingFilename synchronously hold Save-As
// without pausing in onCreated (pausing in onCreated stalls Chrome's determination pipeline).
chrome.downloads.onCreated.addListener((downloadItem) => {
  if (!downloadItem || !shouldClaimInDetermining(downloadItem)) return;
  const itemUrl = downloadItem.finalUrl || downloadItem.url || "";
  if (wasRecentlySent(itemUrl) || (downloadItem.url && wasRecentlySent(downloadItem.url))) {
    handledDownloadIds.add(downloadItem.id);
    chrome.downloads.cancel(downloadItem.id, () => {
      void chrome.runtime.lastError;
      chrome.downloads.erase({ id: downloadItem.id }, () => {
        void chrome.runtime.lastError;
      });
    });
    return;
  }

  if (!chrome.downloads.onDeterminingFilename) {
    try {
      chrome.downloads.pause(downloadItem.id, () => {
        void chrome.runtime.lastError;
      });
    } catch {}
    interceptBrowserDownload(downloadItem, false, null);
    return;
  }

  // Safety fallback only if Chrome doesn't fire onDeterminingFilename promptly
  const _fallbackDelayMs = isGoogleSheetsPdfUrl(itemUrl)
    ? 150
    : (/^https?:/i.test(itemUrl) ? 900 : 300);
  setTimeout(() => {
    if (!handledDownloadIds.has(downloadItem.id)) {
      chrome.downloads.search({ id: downloadItem.id }, (items) => {
        if (chrome.runtime.lastError || !items || !items.length) return;
        if (!handledDownloadIds.has(downloadItem.id) && items[0].state !== "interrupted") {
          interceptBrowserDownload(items[0], true, null);
        }
      });
    }
  }, _fallbackDelayMs);
});

if (chrome.downloads.onDeterminingFilename) {
  chrome.downloads.onDeterminingFilename.addListener((downloadItem, suggest) => {
    if (!shouldClaimInDetermining(downloadItem)) return false;
    interceptBrowserDownload(downloadItem, true, suggest);
    return true;
  });
}

// Firefox MV2: intercept direct HTTP PDF/attachment navigations (Content-Type: application/pdf or Content-Disposition: attachment)
try {
  if (!chrome.downloads.onDeterminingFilename && chrome.webRequest && chrome.webRequest.onHeadersReceived) {
    chrome.webRequest.onHeadersReceived.addListener(
      (details) => {
        if (!memSoftwareInstalled || !memAutoIntercept || !memBridgeOnline) return;
        if (Date.now() < preventInterceptUntil) return;
        if (details.method !== "GET" || !details.url || !details.url.startsWith("http")) return;
        if (isNonDownloadableSystemUrl(details.url)) return;
        if (wasRecentlySent(details.url)) return { cancel: true };

        const cfg = cachedConfig || {};
        if (cfg.first_priority_capture === false) return;
        if (isHostExcluded(details.url, cfg.excluded_sites) || isHostExcluded(details.originUrl || details.initiator || "", cfg.excluded_sites)) {
          return;
        }

        const hdrs = details.responseHeaders || [];
        let ctype = "";
        let cdisp = "";
        for (const h of hdrs) {
          const n = (h.name || "").toLowerCase();
          if (n === "content-type") ctype = (h.value || "").toLowerCase();
          else if (n === "content-disposition") cdisp = (h.value || "");
        }
        const isAttach = /attachment/i.test(cdisp);
        const isPdfOrBin = isStrongDirectMime(ctype);
        if (!isAttach && !isPdfOrBin) return;

        let fn = "";
        const mStar = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(cdisp);
        const mPlain = /filename\s*=\s*"?([^";]+)"?/i.exec(cdisp);
        if (mStar && mStar[1]) {
          try { fn = decodeURIComponent(mStar[1].trim()); } catch { fn = mStar[1].trim(); }
        } else if (mPlain && mPlain[1]) {
          fn = mPlain[1].trim();
        }
        recordRecentlySent(details.url);
        sendToPollyIT({
          url: details.url,
          filename: fn,
          referrer: details.originUrl || details.documentUrl || "",
          start_now: true
        }).catch(() => {});
        return { cancel: true };
      },
      { urls: ["<all_urls>"], types: ["main_frame", "sub_frame"] },
      ["blocking", "responseHeaders"]
    );
  }
} catch {}

// Context menu clicks
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId === "polly-download-link") {
    const targetUrl = info.linkUrl || info.srcUrl;
    if (targetUrl && (targetUrl.startsWith("blob:") || targetUrl.startsWith("data:"))) {
      try {
        await sendBlobToPollyIT(targetUrl, { tabId: tab?.id ?? -1, referrer: info.pageUrl || "" });
      } catch {}
    } else if (targetUrl && targetUrl.startsWith("http")) {
      try {
        await sendToPollyIT({ url: targetUrl, referrer: info.pageUrl || "", start_now: true });
      } catch {}
    }
  } else if (info.menuItemId === "polly-export-gsheet-pdf") {
    try {
      await exportCurrentGoogleSheetPdf(info.pageUrl || tab?.url || "");
    } catch {}
  } else if (info.menuItemId === "polly-download-all" && tab?.id) {
    try {
      const results = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => {
          const urls = new Set();
          document.querySelectorAll("a[href]").forEach(a => {
            if (a.href && a.href.startsWith("http")) urls.add(a.href);
          });
          return Array.from(urls);
        }
      });
      const links = results?.[0]?.result || [];
      if (links.length > 0) {
        await sendBatchToPollyIT(links.slice(0, 200));
      }
    } catch {}
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === "POLLY_EXPORT_SHEET_PDF") {
    exportCurrentGoogleSheetPdf(msg.tabUrl || _sender?.tab?.url || "")
      .then((ok) => sendResponse({ ok }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }
  if (msg.type === "POLLY_CACHE_BLOB") {
    cacheBlobEntry(msg);
    sendResponse({ ok: true });
    return false;
  }
  if (msg.type === "POLLY_DIRECT_BLOB") {
    cacheBlobEntry(msg);
    const targetUrl = msg.url || "";
    if (!memSoftwareInstalled || !memAutoIntercept || Date.now() < preventInterceptUntil) {
      sendResponse({ ok: false });
      return false;
    }
    if (wasRecentlySent(targetUrl)) {
      sendResponse({ ok: true });
      return false;
    }
    const cfg = cachedConfig || {};
    const checkHostUrl = targetUrl.startsWith("blob:") ? targetUrl.slice(5) : targetUrl;
    if (isHostExcluded(checkHostUrl, cfg.excluded_sites) || isHostExcluded(msg.pageUrl || "", cfg.excluded_sites)) {
      sendResponse({ ok: false });
      return false;
    }
    (async () => {
      try {
        const ok = await sendBlobToPollyIT(
          targetUrl,
          { tabId: _sender?.tab?.id ?? -1, referrer: msg.pageUrl || "", filename: msg.nameHint || "" },
          msg.nameHint || msg.pageTitle || ""
        );
        if (ok) {
          memBridgeOnline = true;
          recordRecentlySent(targetUrl);
          sendResponse({ ok: true });
        } else {
          sendResponse({ ok: false });
        }
      } catch {
        memBridgeOnline = false;
        sendResponse({ ok: false });
      }
    })();
    return true;
  }
  if (msg.type === "POLLY_GET_CONFIG") {
    syncLocalPrefs();
    getBridgeConfig()
      .then((cfg) => sendResponse({
        ok: true,
        online: memBridgeOnline,
        installed: memSoftwareInstalled,
        data: Object.assign({}, cfg, {
          softwareInstalled: memSoftwareInstalled,
          autoIntercept: memAutoIntercept,
          first_priority_capture: memFirstPriority && cfg.first_priority_capture !== false
        })
      }))
      .catch(() => sendResponse({ ok: false, online: false, installed: memSoftwareInstalled }));
    return true;
  }
  if (msg.type === "POLLY_PING") {
    fetch(`${BRIDGE_URL}/api/ping`)
      .then((r) => {
        memBridgeOnline = r.ok;
        sendResponse({ ok: r.ok, online: r.ok });
      })
      .catch(() => {
        memBridgeOnline = false;
        sendResponse({ ok: false, online: false });
      });
    return true;
  }
  if (msg.type === "POLLY_PREVENT_TEMP") {
    preventInterceptUntil = Date.now() + 3500;
    sendResponse({ ok: true });
    return false;
  }
  if (msg.type === "POLLY_SEND_URL") {
    const targetUrl = msg.payload?.url || "";
    const fmtSpec = msg.payload?.format_spec || "";
    const dedupeKey = fmtSpec ? `${targetUrl}|${fmtSpec}` : targetUrl;
    if (targetUrl && (wasRecentlySent(dedupeKey) || (msg.fromLinkClick && wasRecentlySent(targetUrl)))) {
      sendResponse({ ok: true, deduped: true });
      return false;
    }
    if (targetUrl) {
      recordRecentlySent(dedupeKey);
      if (msg.fromLinkClick) recordRecentlySent(targetUrl);
    }
    sendToPollyIT(msg.payload)
      .then((ok) => {
        if (!ok && targetUrl) {
          recentlySentUrls.delete(dedupeKey);
          if (msg.fromLinkClick) recentlySentUrls.delete(targetUrl);
        }
        memBridgeOnline = ok || memBridgeOnline;
        sendResponse({ ok });
      })
      .catch(() => {
        if (targetUrl) {
          recentlySentUrls.delete(dedupeKey);
          if (msg.fromLinkClick) recentlySentUrls.delete(targetUrl);
        }
        memBridgeOnline = false;
        sendResponse({ ok: false });
      });
    return true;
  }
  if (msg.type === "POLLY_SEND_BLOB_URL" && msg.url) {
    (async () => {
      try {
        const ok = await sendBlobToPollyIT(
          msg.url,
          { tabId: _sender?.tab?.id ?? -1, referrer: msg.pageUrl || "", filename: msg.filename || "" },
          msg.filename || msg.pageTitle || ""
        );
        if (ok) {
          memBridgeOnline = true;
          recordRecentlySent(msg.url);
        }
        sendResponse({ ok });
      } catch {
        memBridgeOnline = false;
        sendResponse({ ok: false });
      }
    })();
    return true;
  }
  if (msg.type === "POLLY_SEND_BATCH") {
    sendBatchToPollyIT(msg.urls)
      .then((ok) => sendResponse({ ok }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }
  if (msg.type === "POLLY_GET_TAB_MEDIA") {
    const tId = typeof msg.tabId === "number" ? msg.tabId : (_sender?.tab?.id ?? -1);
    const sniffed = getSniffedStreamsObject(tId);
    sendResponse({ ok: true, streams: Array.isArray(sniffed?._media) ? sniffed._media : [] });
    return false;
  }
  if (msg.type === "POLLY_GET_FORMATS") {
    const tabId = _sender?.tab?.id ?? -1;
    const sniffed = getSniffedStreamsObject(tabId);
    const latestSniffUrl = sniffed?._media?.[0]?.url || "";
    const hasPageFormats = Boolean(msg.pageData && Array.isArray(msg.pageData.formats) && msg.pageData.formats.length > 0);
    let ytVidKey = "";
    try {
      const uObj = new URL(msg.url || "");
      if (/youtube\.com|youtu\.be/i.test(uObj.hostname)) {
        const vParam = uObj.searchParams.get("v");
        const sMatch = uObj.pathname.match(/\/shorts\/([A-Za-z0-9_-]{6,})/);
        const bId = uObj.hostname === "youtu.be" ? uObj.pathname.slice(1).split("/")[0] : "";
        const vid = vParam || (sMatch && sMatch[1]) || bId || "";
        if (vid) ytVidKey = `yt:${vid}`;
      }
    } catch {}
    const cacheKey = ytVidKey || `${msg.blobMeta?.url || msg.mediaSrc || msg.url}|${latestSniffUrl}|${msg.pageTitle || ""}`;
    const cached = bgFormatCache.get(cacheKey);
    if (!msg.blobMeta?.ok && cached && Date.now() - cached.ts < 300000) {
      sendResponse({ ok: true, data: cached.data });
      return false;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 28000);
    (async () => {
      try {
        const cookiesTxt = await exportNetscapeCookies([msg.url, msg.pageUrl || ""]);
        const r = await fetch(`${BRIDGE_URL}/api/video_formats`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url: msg.url,
            page_url: msg.pageUrl || "",
            page_title: msg.pageTitle || "",
            media_src: msg.mediaSrc || "",
            blob_meta: msg.blobMeta || null,
            page_data: msg.pageData || null,
            sniffed_streams: sniffed,
            cookies_txt: cookiesTxt,
            is_warmup: Boolean(msg.isWarmup)
          }),
          signal: ctrl.signal
        });
        clearTimeout(timer);
        const data = r.ok ? await r.json() : null;
        if (data && Array.isArray(data.options)) {
          const hasHeights = data.options.some((o) => Number(o.height || 0) >= 144);
          const hasAny = data.options.length > 0;
          if (hasAny && (hasHeights || !/youtube\.com|youtu\.be/i.test(msg.url))) {
            bgFormatCache.set(cacheKey, { ts: Date.now(), data });
          }
          sendResponse({ ok: true, data });
        } else {
          sendResponse({ ok: false, offline: false, data: null });
        }
      } catch (err) {
        clearTimeout(timer);
        if (err && err.name === "AbortError") {
          sendResponse({ ok: false, timeout: true, data: null });
          return;
        }
        let isOffline = true;
        try {
          const pr = await fetch(`${BRIDGE_URL}/api/ping`);
          if (pr.ok) isOffline = false;
        } catch {}
        sendResponse({ ok: false, offline: isOffline, data: null });
      }
    })();
    return true;
  }
});
