// Polly IT Download Manager - Premium Floating Video Bar, Pre-fetch Cache, & Special Keys
(function () {
  const attached = new WeakSet();
  const formatCache = new Map();
  const inflightFetches = new Map();
  let activeDropdown = null;
  let activeTrigger = null;
  let lastPageUrl = window.location.href;
  let bridgeOnline = true;
  let softwareInstalled = true;
  let appConfig = {
    force_download_key: "Alt",
    prevent_download_key: "Ctrl",
    panel_enabled: true,
    panel_excluded_sites: "",
    excluded_sites: "",
    file_types: "",
    intercept_all_downloads: true,
    first_priority_capture: true,
    autoIntercept: true
  };

  const CORE_DL_EXTS = new Set([
    ".3gp", ".7z", ".aac", ".ace", ".aif", ".apk", ".appx", ".arj", ".asf", ".avi",
    ".bin", ".bz2", ".cab", ".cer", ".crt", ".csv", ".deb", ".dmg", ".doc",
    ".docx", ".dotx", ".epub", ".exe", ".flac", ".flv", ".gz", ".gzip",
    ".img", ".iso", ".jar", ".key", ".lzh", ".m4a", ".m4v", ".md5", ".mdb", ".midi",
    ".mkv", ".mov", ".mp3", ".mp4", ".mpa", ".mpe", ".mpeg", ".mpg", ".msi", ".msu",
    ".odp", ".ods", ".odt", ".ogg", ".ogv", ".opus", ".otf", ".pdf", ".pem", ".pfx",
    ".plj", ".pps", ".ppsx", ".ppt", ".pptx", ".psd", ".rar", ".rm", ".rmvb", ".rpm",
    ".rtf", ".sea", ".sh", ".sit", ".sitx", ".sql", ".srt", ".swf", ".tar", ".tbz",
    ".tgz", ".tif", ".tiff", ".torrent", ".ts", ".ttf", ".vhd", ".vhdx", ".vob",
    ".vtt", ".wav", ".webm", ".wma", ".wmv", ".woff", ".woff2", ".xapk", ".xls",
    ".xlsx", ".xltx", ".xz", ".z", ".zip", ".zst"
  ]);
  const PAGE_EXTS = new Set([".html", ".htm", ".php", ".asp", ".aspx", ".jsp", ".shtml", ".xhtml", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"]);

  function getDownloadableExtSet() {
    if (!appConfig.file_types) return CORE_DL_EXTS;
    const merged = new Set(CORE_DL_EXTS);
    appConfig.file_types.split(/[\s,;]+/).forEach((ext) => {
      const clean = ext.trim().toLowerCase();
      if (!clean) return;
      const dot = clean.startsWith(".") ? clean : `.${clean}`;
      if (!PAGE_EXTS.has(dot)) merged.add(dot);
    });
    return merged;
  }

  function getUrlFileExtension(urlStr) {
    try {
      const u = new URL(urlStr);
      const path = (u.pathname || "").toLowerCase();
      const base = path.split("/").pop() || "";
      const idx = base.lastIndexOf(".");
      return idx !== -1 ? base.slice(idx) : "";
    } catch {
      return "";
    }
  }

  function isDownloadExcludedHost(urlStr) {
    const raw = appConfig.excluded_sites || "";
    if (!raw.trim()) return false;
    try {
      const host = new URL(urlStr).hostname.toLowerCase();
      const lines = raw.split(/[\r\n,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);
      return lines.some((pat) => host === pat || host.endsWith("." + pat.replace(/^\*\./, "")) || urlStr.toLowerCase().includes(pat));
    } catch {
      return false;
    }
  }

  function syncDirectHookConfig() {
    try {
      const enabled =
        softwareInstalled &&
        bridgeOnline &&
        appConfig.autoIntercept !== false &&
        appConfig.first_priority_capture !== false &&
        !isDownloadExcludedHost(window.location.href);
      window.postMessage(
        {
          __pollyDirectCfg: {
            enabled: Boolean(enabled),
            preventKey: appConfig.prevent_download_key || "Ctrl",
            firstPriority: appConfig.first_priority_capture !== false
          }
        },
        "*"
      );
    } catch {}
  }

  function refreshConfig() {
    try {
      chrome.runtime.sendMessage({ type: "POLLY_GET_CONFIG" }, (resp) => {
        if (chrome.runtime.lastError) return;
        if (resp?.ok && resp.data) {
          appConfig = Object.assign(appConfig, resp.data);
          if (typeof resp.online === "boolean") bridgeOnline = resp.online;
          if (typeof resp.installed === "boolean") softwareInstalled = resp.installed;
          syncDirectHookConfig();
        }
      });
    } catch {}
  }
  try {
    if (chrome.runtime?.onMessage) {
      chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
        if (msg?.type === "POLLY_EXTENSION_STATE") {
          softwareInstalled = Boolean(msg.active);
          syncDirectHookConfig();
          if (!softwareInstalled) {
            closeDropdown();
            document.querySelectorAll(".polly-dl-bar").forEach((el) => { el.style.display = "none"; });
          } else {
            refreshConfig();
          }
          return false;
        }
        if (msg?.type === "POLLY_GET_ACTIVE_SHEET_INFO") {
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
              const escName = sheetName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
              const reBefore = new RegExp(`["']?([0-9]{1,12})["']?\\s*,\\s*\\[\\{\\s*["']1["']\\s*:\\s*\\[\\[0,0,["']${escName}["']`, "i");
              const reAfter = new RegExp(`["']${escName}["'][^\\n]{0,80}["']?gid["']?\\s*[:=]\\s*["']?([0-9]{1,12})`, "i");
              const scripts = document.querySelectorAll("script");
              for (let i = 0; i < scripts.length; i++) {
                const txt = scripts[i].textContent || "";
                if (!txt || txt.indexOf(sheetName) === -1) continue;
                const m = reBefore.exec(txt) || reAfter.exec(txt);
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
          sendResponse({ ok: true, href: window.location.href, gid, sheetName });
          return false;
        }
        if (msg?.type === "POLLY_READ_BLOB_IN_TAB" && msg.url) {
          const reqId = `rb_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
          let settled = false;
          const done = (payload) => {
            if (settled) return;
            settled = true;
            window.removeEventListener("message", onRes);
            try { sendResponse(payload || { ok: false }); } catch {}
          };
          const onRes = (ev) => {
            const d = ev?.data;
            if (d && typeof d === "object" && d.__pollyReadBlobRes === reqId) {
              done(d);
            }
          };
          window.addEventListener("message", onRes);
          setTimeout(() => done({ ok: false }), 2500);
          window.postMessage({ __pollyReadBlobReq: reqId, url: msg.url }, "*");
          return true;
        }
        return false;
      });
    }
  } catch {}
  refreshConfig();
  setInterval(refreshConfig, 30000);

  window.addEventListener("message", (ev) => {
    try {
      const d = ev?.data;
      if (!d || typeof d !== "object" || !d.__pollyBlobEvent || !chrome.runtime?.id) return;
      if (d.__pollyBlobEvent === "direct") {
        chrome.runtime.sendMessage({
          type: "POLLY_DIRECT_BLOB",
          url: d.url || "",
          dataUrl: d.dataUrl || "",
          mime: d.mime || "",
          size: d.size || 0,
          nameHint: d.nameHint || "",
          pageTitle: d.pageTitle || document.title || "",
          pageUrl: d.pageUrl || window.location.href || ""
        }, (resp) => {
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            // If PDM is offline, open the blob URL normally so user never loses the file
            if (d.url) {
              try {
                window.open(d.url, "_blank");
              } catch {}
            }
          }
        });
        return;
      }
      chrome.runtime.sendMessage({
        type: "POLLY_CACHE_BLOB",
        event: d.__pollyBlobEvent,
        url: d.url || "",
        dataUrl: d.dataUrl || "",
        mime: d.mime || "",
        size: d.size || 0,
        nameHint: d.nameHint || "",
        pageTitle: d.pageTitle || document.title || "",
        pageUrl: d.pageUrl || window.location.href || ""
      }, () => { void chrome.runtime.lastError; });
    } catch {}
  });

  function getMediaInfo(mediaEl) {
    let rawSrc = mediaEl.currentSrc || mediaEl.src || "";
    if (!rawSrc && mediaEl.querySelector) {
      const sourceEl = mediaEl.querySelector("source[src]");
      if (sourceEl) rawSrc = sourceEl.getAttribute("src") || sourceEl.src || "";
    }
    if (rawSrc && !rawSrc.startsWith("http") && !rawSrc.startsWith("blob:") && !rawSrc.startsWith("data:")) {
      try {
        rawSrc = new URL(rawSrc, window.location.href).href;
      } catch {}
    }

    if (window.location.hostname.includes("youtube.com")) {
      const card = mediaEl.closest(
        "ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer, ytd-reel-video-renderer, #inline-preview-player, #video-preview-container, ytd-video-preview"
      );
      if (card) {
        const link = card.querySelector('a[href*="/watch?v="], a[href*="/shorts/"]');
        if (link && link.href) {
          return { targetUrl: link.href, mediaSrc: rawSrc, blobUrl: "" };
        }
        // YouTube Home inline preview may render outside the underlying card DOM; inspect element under video center
        const vr = mediaEl.getBoundingClientRect();
        if (vr.width > 20 && vr.height > 20 && document.elementsFromPoint) {
          const stack = document.elementsFromPoint(vr.left + vr.width / 2, vr.top + vr.height / 2);
          for (const node of stack) {
            const underCard = node.closest && node.closest("ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer");
            const underLink = underCard && underCard.querySelector('a[href*="/watch?v="], a[href*="/shorts/"]');
            if (underLink && underLink.href) {
              return { targetUrl: underLink.href, mediaSrc: rawSrc, blobUrl: "" };
            }
          }
        }
      }
      return { targetUrl: window.location.href, mediaSrc: rawSrc, blobUrl: "" };
    }

    if (rawSrc.startsWith("http") && !rawSrc.startsWith("blob:")) {
      return { targetUrl: rawSrc, mediaSrc: rawSrc, blobUrl: "" };
    }
    if (rawSrc.startsWith("blob:") || rawSrc.startsWith("data:")) {
      return { targetUrl: window.location.href, mediaSrc: rawSrc, blobUrl: rawSrc };
    }
    return { targetUrl: window.location.href, mediaSrc: "", blobUrl: "" };
  }

  function probeBlobLocal(blobUrl) {
    return new Promise((resolve) => {
      if (!blobUrl || (!blobUrl.startsWith("blob:") && !blobUrl.startsWith("data:"))) {
        resolve(null);
        return;
      }
      const reqId = `pb_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
      let settled = false;
      const done = (payload) => {
        if (settled) return;
        settled = true;
        window.removeEventListener("message", onRes);
        resolve(payload && payload.ok ? payload : null);
      };
      const onRes = (ev) => {
        const d = ev?.data;
        if (d && typeof d === "object" && d.__pollyProbeBlobRes === reqId) {
          done(d);
        }
      };
      window.addEventListener("message", onRes);
      setTimeout(() => done(null), 350);
      try {
        window.postMessage({ __pollyProbeBlobReq: reqId, url: blobUrl }, "*");
      } catch {
        done(null);
      }
    });
  }

  function readYouTubePageData(targetUrl) {
    return new Promise((resolve) => {
      if (!/youtube\.com/i.test(window.location.hostname)) {
        resolve(null);
        return;
      }
      const reqId = `p_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
      let done = false;
      const finish = (data) => {
        if (done) return;
        done = true;
        window.removeEventListener("message", onRes);
        resolve(data || null);
      };
      const onRes = (ev) => {
        const d = ev?.data;
        if (!d || typeof d !== "object" || d.__pollyResYtData !== reqId) return;
        finish(d.data);
      };
      window.addEventListener("message", onRes);
      setTimeout(() => finish(null), 180);
      try {
        window.postMessage({ __pollyReqYtData: reqId, targetUrl }, "*");
      } catch {
        finish(null);
      }
    });
  }

  function detectRichPageTitle(mediaEl) {
    const rawDoc = (document.title || "").replace(/\s+/g, " ").trim();
    const host = (window.location.hostname || "").toLowerCase();
    if (/youtube\.com|youtu\.be/i.test(host)) {
      return rawDoc;
    }
    const epRegex = /(?:\bS\d+\s*[-_.]?\s*E\d+\b|\bEp(?:isode)?\.?\s*\d+\b)/i;
    const candidates = [];
    if (mediaEl) {
      candidates.push(
        mediaEl.getAttribute("data-title") || "",
        mediaEl.getAttribute("title") || "",
        mediaEl.getAttribute("aria-label") || ""
      );
    }
    if (!epRegex.test(rawDoc)) {
      try {
        const els = document.querySelectorAll(
          "h1, .episode-title, .active, .selected, .current, [aria-current='true'], [aria-current='page']"
        );
        for (let i = 0; i < els.length && i < 25; i++) {
          const t = (els[i].textContent || "").replace(/\s+/g, " ").trim();
          if (t && t.length <= 90 && epRegex.test(t)) {
            candidates.push(t);
            break;
          }
        }
      } catch {}
    }
    for (const c of candidates) {
      const cleanC = c.replace(/\s+/g, " ").trim();
      if (!cleanC || cleanC.length > 90) continue;
      if (epRegex.test(cleanC)) {
        if (!rawDoc) return cleanC;
        if (cleanC.toLowerCase().includes(rawDoc.toLowerCase())) return cleanC;
        const m = epRegex.exec(cleanC);
        if (m && m[0] && !rawDoc.toLowerCase().includes(m[0].toLowerCase())) {
          return `${rawDoc} - ${m[0].toUpperCase()}`;
        }
      }
    }
    return rawDoc;
  }

  function getYouTubeVideoId(urlStr) {
    try {
      const u = new URL(urlStr || window.location.href);
      if (/youtube\.com|youtu\.be/i.test(u.hostname || "")) {
        if (u.searchParams.get("v")) return u.searchParams.get("v");
        const m = u.pathname.match(/\/shorts\/([A-Za-z0-9_-]{6,})/);
        if (m && m[1]) return m[1];
        if (u.hostname === "youtu.be") {
          const p = u.pathname.replace(/^\/+/, "").split("/")[0];
          if (p) return p;
        }
      }
    } catch {}
    return "";
  }

  function getCanonicalCacheKey(info, richTitle) {
    const targetUrl = info.targetUrl || window.location.href;
    const ytId = getYouTubeVideoId(targetUrl);
    if (ytId) return `yt:${ytId}`;
    return `${info.blobUrl || targetUrl}|${info.mediaSrc || ""}|${richTitle}`;
  }

  function getYouTubeDomTitle(mediaEl, targetUrl) {
    const targetId = getYouTubeVideoId(targetUrl);
    try {
      if (mediaEl) {
        const card = mediaEl.closest(
          "ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer, ytd-reel-video-renderer"
        );
        if (card) {
          const tEl = card.querySelector("#video-title, #video-title-link, h3 a, span#video-title");
          const txt = (tEl?.textContent || tEl?.getAttribute?.("title") || tEl?.getAttribute?.("aria-label") || "").trim();
          if (txt) return txt;
        }
      }
      if (targetId) {
        const matchingLinks = document.querySelectorAll(`a[href*="${targetId}"]`);
        for (const a of matchingLinks) {
          const card = a.closest && a.closest("ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer");
          if (card) {
            const tEl = card.querySelector("#video-title, #video-title-link, h3 a, span#video-title");
            const txt = (tEl?.textContent || tEl?.getAttribute?.("title") || "").trim();
            if (txt) return txt;
          }
          const tAttr = (a.getAttribute("title") || "").trim();
          if (tAttr && tAttr.length > 3) return tAttr;
        }
      }
      const watchId = getYouTubeVideoId(window.location.href);
      if (!targetId || targetId === watchId) {
        const h1Txt = document.querySelector("h1.ytd-watch-metadata yt-formatted-string, h1.title yt-formatted-string")?.textContent?.trim();
        if (h1Txt) return h1Txt;
      }
    } catch {}
    const docClean = (document.title || "").replace(/\s*-\s*YouTube\s*$/i, "").trim();
    return (docClean && docClean.toLowerCase() !== "youtube") ? docClean : "YouTube Video";
  }

  function fmtSizeMb(bytes) {
    const b = Number(bytes || 0);
    if (!b || b <= 0) return "";
    const mb = b / (1024 * 1024);
    return mb >= 1024 ? `~${(mb / 1024).toFixed(2)} GB` : `~${mb.toFixed(1)} MB`;
  }

  function buildInstantMenuFromPageData(pageData) {
    if (!pageData || !Array.isArray(pageData.formats) || pageData.formats.length === 0) return null;
    const dur = Number(pageData.duration || 0) || 0;
    let bestAudBytes = 0;
    let bestAudKbps = 0;
    let bestAudUrl = "";
    for (const f of pageData.formats) {
      const mime = String(f.mimeType || "").toLowerCase();
      if (!mime.startsWith("audio/")) continue;
      let sz = Number(f.contentLength || 0) || 0;
      const abr = Number(f.bitrate || 0) / 1000.0;
      if (!sz && dur > 0 && abr > 0) sz = Math.floor((abr * 1000 / 8) * dur);
      if (sz >= bestAudBytes) {
        bestAudBytes = sz;
        bestAudKbps = Math.max(bestAudKbps, Math.round(abr));
        if (f.url && (!bestAudUrl || mime.includes("audio/mp4"))) bestAudUrl = f.url;
      }
    }
    const heights = new Map();
    for (const f of pageData.formats) {
      const h = Number(f.height || 0);
      const mime = String(f.mimeType || "").toLowerCase();
      if (!h || h < 144 || mime.startsWith("audio/")) continue;
      const isProg = mime.includes("mp4a") && mime.startsWith("video/");
      let sz = Number(f.contentLength || 0) || 0;
      const tbr = Number(f.bitrate || 0) / 1000.0;
      if (!sz && dur > 0 && tbr > 0) sz = Math.floor((tbr * 1000 / 8) * dur);
      const totalEst = sz + (isProg ? 0 : bestAudBytes);
      const kbps = tbr > 0 ? Math.round(tbr) : 0;
      const preferMp4 = mime.includes("mp4");
      const prev = heights.get(h);
      if (!prev || totalEst > prev.size || (f.url && !prev.videoUrl) || (preferMp4 && !prev.preferMp4 && totalEst >= prev.size * 0.85)) {
        heights.set(h, {
          size: totalEst,
          kbps: Math.max(kbps, prev ? prev.kbps : 0),
          videoUrl: f.url || (prev ? prev.videoUrl : ""),
          audioUrl: (isProg ? "" : bestAudUrl) || (prev ? prev.audioUrl : ""),
          preferMp4
        });
      }
    }
    if (heights.size === 0) return null;
    const options = [];
    Array.from(heights.keys()).sort((a, b) => b - a).forEach((h) => {
      const m = heights.get(h);
      const badge = h >= 2160 ? "4K" : (h >= 1440 ? "2K" : (h >= 720 ? "HD" : "SD"));
      const tag = h >= 2160 ? " 4K UHD" : (h >= 1440 ? " 2K QHD" : (h >= 720 ? " HD" : ""));
      const szStr = fmtSizeMb(m.size);
      const kbpsStr = m.kbps > 0 ? `, ${m.kbps} kbps` : "";
      let spec = `bestvideo[height<=${h}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=${h}]+bestaudio/best[height<=${h}]/bestvideo+bestaudio/best`;
      if (m.videoUrl) {
        spec = "__DIRECT__" + JSON.stringify({ spec, video_url: m.videoUrl, audio_url: m.audioUrl || "", ext: "mp4" });
      }
      options.push({
        label: `MP4 • ${h}p${tag}${kbpsStr}${szStr ? ` (${szStr})` : ""}`,
        height: h,
        ext: "mp4",
        badge,
        size_str: szStr,
        format_spec: spec
      });
    });
    const aSz = fmtSizeMb(bestAudBytes);
    const aKbps = bestAudKbps > 0 ? `, ${bestAudKbps} kbps` : "";
    let m4aSpec = "bestaudio[ext=m4a]/bestaudio/best";
    let mp3Spec = "__MP3__bestaudio/best";
    if (bestAudUrl) {
      m4aSpec = "__DIRECT__" + JSON.stringify({ spec: m4aSpec, video_url: bestAudUrl, audio_url: "", ext: "m4a" });
      mp3Spec = "__DIRECT__" + JSON.stringify({ spec: mp3Spec, video_url: bestAudUrl, audio_url: "", ext: "mp3" });
    }
    options.push({ label: `M4A • Audio Only${aKbps}${aSz ? ` (${aSz})` : ""}`, height: -1, ext: "m4a", badge: "AUDIO", size_str: aSz, format_spec: m4aSpec });
    options.push({ label: `MP3 • Audio (High Quality)${aSz ? ` (${aSz})` : ""}`, height: -2, ext: "mp3", badge: "MP3", size_str: aSz, format_spec: mp3Spec });
    if (Array.isArray(pageData.subtitles)) {
      pageData.subtitles.slice(0, 2).forEach((s) => {
        if (s && s.url) {
          options.push({ label: `${(s.ext || "vtt").toUpperCase()} • ${s.label || "Subtitles"}`, height: -3, ext: s.ext || "vtt", badge: "SUB", direct_http_url: s.url, format_spec: "" });
        }
      });
    }
    return { title: pageData.title || "video", options };
  }

  function buildInstantYouTubeMenuData(targetUrl, mediaEl) {
    const title = getYouTubeDomTitle(mediaEl, targetUrl);
    const presets = [
      { h: 2160, badge: "4K", tag: " 4K UHD" },
      { h: 1440, badge: "2K", tag: " 2K QHD" },
      { h: 1080, badge: "HD", tag: " HD" },
      { h: 720, badge: "HD", tag: " HD" },
      { h: 480, badge: "SD", tag: "" },
      { h: 360, badge: "SD", tag: "" }
    ];
    const options = presets.map((p) => ({
      label: `MP4 • ${p.h}p${p.tag}`,
      height: p.h,
      ext: "mp4",
      badge: p.badge,
      format_spec: `bestvideo[height<=${p.h}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=${p.h}]+bestaudio/best[height<=${p.h}]/bestvideo+bestaudio/best`
    }));
    options.push(
      { label: "M4A • Audio Only", height: -1, ext: "m4a", badge: "AUDIO", format_spec: "bestaudio[ext=m4a]/bestaudio/best" },
      { label: "MP3 • Audio (High Quality)", height: -2, ext: "mp3", badge: "MP3", format_spec: "__MP3__bestaudio/best" }
    );
    return { title, options, isInstantPlaceholder: true };
  }

  function fetchFormatsCached(mediaInfo, callback, mediaEl = null) {
    const info = typeof mediaInfo === "string"
      ? { targetUrl: mediaInfo, mediaSrc: "", blobUrl: "" }
      : (mediaInfo || { targetUrl: window.location.href, mediaSrc: "", blobUrl: "" });
    const targetUrl = info.targetUrl || window.location.href;
    const richTitle = detectRichPageTitle(mediaEl);
    const cacheKey = getCanonicalCacheKey(info, richTitle);
    const isYtTarget = Boolean(getYouTubeVideoId(targetUrl));
    const isDynamicStreamPage = Boolean(info.blobUrl) || !isYtTarget;

    if (!chrome.runtime || !chrome.runtime.id) {
      if (callback) callback({ ok: false, invalidated: true, data: null });
      return;
    }
    if (!isDynamicStreamPage && formatCache.has(cacheKey)) {
      const cached = formatCache.get(cacheKey);
      if (Date.now() - cached.ts < 300000) {
        if (callback) callback({ ok: true, data: cached.data });
        return;
      }
    }
    // Only coalesce inflight lookups for YouTube or warmup-to-warmup calls; active user clicks on
    // generic streaming pages should always fetch the latest sniffed streams immediately.
    if (inflightFetches.has(cacheKey) && (isYtTarget || !callback)) {
      if (callback) inflightFetches.get(cacheKey).push(callback);
      return;
    }
    if (!inflightFetches.has(cacheKey)) {
      inflightFetches.set(cacheKey, []);
    }
    if (callback) {
      inflightFetches.get(cacheKey).push(callback);
    }
    let settled = false;
    const finish = (resp) => {
      if (settled) return;
      settled = true;
      const waiters = inflightFetches.get(cacheKey) || [];
      inflightFetches.delete(cacheKey);
      const opts = resp?.data?.options;
      const hasHeights = Array.isArray(opts) && opts.some((o) => Number(o.height || 0) >= 144);
      const hasAnyOpts = Array.isArray(opts) && opts.length > 0;
      if (!isDynamicStreamPage && resp?.ok && hasAnyOpts && (hasHeights || !/youtube\.com|youtu\.be/i.test(targetUrl))) {
        formatCache.set(cacheKey, { ts: Date.now(), data: resp.data });
      }
      waiters.forEach((cb) => cb(resp));
    };
    const timer = setTimeout(() => finish({ ok: false, timeout: true, data: null }), 29000);
    Promise.all([
      readYouTubePageData(targetUrl),
      probeBlobLocal(info.blobUrl)
    ]).then(([pageData, blobMeta]) => {
      try {
        chrome.runtime.sendMessage({
          type: "POLLY_GET_FORMATS",
          url: targetUrl,
          pageUrl: window.location.href,
          pageTitle: richTitle || document.title || "",
          mediaSrc: info.mediaSrc || "",
          blobMeta,
          pageData,
          isWarmup: !callback
        }, (resp) => {
          clearTimeout(timer);
          if (chrome.runtime.lastError) {
            const msg = chrome.runtime.lastError.message || "";
            const inv = msg.toLowerCase().includes("invalidated");
            finish({ ok: false, invalidated: inv, offline: !inv, data: null });
            return;
          }
          finish(resp || { ok: false, offline: true, data: null });
        });
      } catch {
        clearTimeout(timer);
        finish({ ok: false, invalidated: !chrome.runtime?.id, data: null });
      }
    });
  }

  function isKeyHeld(ev, keyName) {
    if (!keyName || keyName === "None") return false;
    if (keyName === "Alt") return !!ev.altKey;
    if (keyName === "Ctrl") return !!ev.ctrlKey;
    if (keyName === "Shift") return !!ev.shiftKey;
    return false;
  }

  function isPanelExcluded() {
    if (!softwareInstalled || !appConfig.panel_enabled) return true;
    const raw = appConfig.panel_excluded_sites || "";
    if (!raw.trim()) return false;
    const host = window.location.hostname.toLowerCase();
    const lines = raw.split(/[\r\n,;]+/).map(s => s.trim().toLowerCase()).filter(Boolean);
    return lines.some(pat => host === pat || host.endsWith("." + pat.replace(/^\*\./, "")));
  }

  function closeDropdown() {
    if (activeDropdown) {
      activeDropdown.remove();
      activeDropdown = null;
    }
    activeTrigger = null;
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && activeDropdown) {
      closeDropdown();
    }
  });

  document.addEventListener("click", (e) => {
    const clickedTrigger = activeTrigger && activeTrigger.contains(e.target);
    if (activeDropdown && !activeDropdown.contains(e.target) && !clickedTrigger) {
      closeDropdown();
    }

    const anchor = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (anchor && anchor.href && anchor.href.startsWith("http")) {
      if (isKeyHeld(e, appConfig.prevent_download_key)) {
        chrome.runtime.sendMessage({ type: "POLLY_PREVENT_TEMP" });
        return;
      }
      const isForce = isKeyHeld(e, appConfig.force_download_key);
      const isLeftPlain = e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey;
      const ext = getUrlFileExtension(anchor.href);
      const isDlFileLink = (anchor.hasAttribute("download") || getDownloadableExtSet().has(ext)) && !PAGE_EXTS.has(ext);
      const isLocalBridge = anchor.href.startsWith("http://127.0.0.1:45920");
      const shouldFirstPriority =
        isLeftPlain &&
        softwareInstalled &&
        bridgeOnline &&
        appConfig.autoIntercept !== false &&
        appConfig.first_priority_capture !== false &&
        !isLocalBridge &&
        !isDownloadExcludedHost(anchor.href) &&
        !isDownloadExcludedHost(window.location.href) &&
        isDlFileLink;

      if (isForce || shouldFirstPriority) {
        e.preventDefault();
        e.stopPropagation();
        const dlName = (anchor.getAttribute("download") || "").trim();
        chrome.runtime.sendMessage(
          {
            type: "POLLY_SEND_URL",
            fromLinkClick: true,
            payload: {
              url: anchor.href,
              filename: dlName,
              referrer: window.location.href,
              start_now: true
            }
          },
          (resp) => {
            if (chrome.runtime.lastError || (resp && resp.ok === false && !isForce)) {
              bridgeOnline = false;
              try {
                window.location.assign(anchor.href);
              } catch {}
            }
          }
        );
      }
    }
  }, true);

  function badgeColors(badge) {
    switch (badge) {
      case "4K": return { bg: "#7c3aed", fg: "#ffffff" };
      case "2K": return { bg: "#2563eb", fg: "#ffffff" };
      case "HD": return { bg: "#16a34a", fg: "#ffffff" };
      case "MP3":
      case "AUDIO": return { bg: "#ea580c", fg: "#ffffff" };
      case "SUB": return { bg: "#0284c7", fg: "#ffffff" };
      default: return { bg: "#475569", fg: "#ffffff" };
    }
  }

  function renderDropdownMenu(menu, data, targetUrl, pageUrl) {
    const title = data.title || document.title || "video";
    const cleanTitle = title.replace(/\s+/g, " ").trim();
    menu.innerHTML = "";

    // Header
    const header = document.createElement("div");
    header.style.cssText = [
      "padding: 10px 14px 9px 14px",
      "border-bottom: 1px solid #e2e8f0",
      "background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%)",
      "color: #f8fafc",
      "border-radius: 8px 8px 0 0",
      "box-sizing: border-box"
    ].join(";");

    const brandEl = document.createElement("div");
    brandEl.style.cssText = "font-size:10px;font-weight:700;color:#4ade80;letter-spacing:0.4px;text-transform:uppercase;";
    brandEl.textContent = "Polly IT Download Manager";

    const titleEl = document.createElement("div");
    titleEl.style.cssText = [
      "font-size:12px",
      "font-weight:600",
      "color:#ffffff",
      "margin-top:3px",
      "line-height:1.35",
      "display:-webkit-box",
      "-webkit-line-clamp:2",
      "-webkit-box-orient:vertical",
      "overflow:hidden",
      "word-break:break-word"
    ].join(";");
    titleEl.textContent = cleanTitle;

    header.appendChild(brandEl);
    header.appendChild(titleEl);
    menu.appendChild(header);

    const listWrap = document.createElement("div");
    listWrap.style.cssText = "max-height: 360px; overflow-y: auto; padding: 4px 0; box-sizing: border-box;";

    data.options.forEach((opt) => {
      const bc = badgeColors(opt.badge);
      const row = document.createElement("div");
      row.style.cssText = [
        "display: flex",
        "justify-content: space-between",
        "align-items: center",
        "padding: 8px 14px",
        "cursor: pointer",
        "gap: 10px",
        "box-sizing: border-box",
        "transition: background 0.12s ease"
      ].join(";");

      const leftSide = document.createElement("div");
      leftSide.style.cssText = "display:flex;align-items:center;gap:8px;min-width:0;flex:1;";

      const badgeSpan = document.createElement("span");
      badgeSpan.style.cssText = `background:${bc.bg};color:${bc.fg};font-size:10px;font-weight:700;padding:2px 6px;border-radius:4px;min-width:38px;text-align:center;flex-shrink:0;`;
      badgeSpan.textContent = opt.badge || "MP4";

      const lblSpan = document.createElement("span");
      lblSpan.style.cssText = "color:#0f172a;font-weight:500;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;";
      const optTitleText = (opt.explicit_title && opt.title) ? String(opt.title).trim() : "";
      lblSpan.textContent = (optTitleText && optTitleText.toLowerCase() !== cleanTitle.toLowerCase())
        ? `${opt.label || ""} — ${optTitleText}`
        : (opt.label || "");

      leftSide.appendChild(badgeSpan);
      leftSide.appendChild(lblSpan);

      const dlIcon = document.createElement("span");
      dlIcon.style.cssText = "color:#16a34a;font-size:13px;font-weight:700;flex-shrink:0;";
      dlIcon.textContent = "⬇";

      row.appendChild(leftSide);
      row.appendChild(dlIcon);

      row.addEventListener("mouseenter", () => { row.style.background = "#f0fdf4"; });
      row.addEventListener("mouseleave", () => { row.style.background = "transparent"; });
      row.addEventListener("click", (ev) => {
        ev.stopPropagation();
        closeDropdown();
        const optBase = (opt.title || opt.filename || "").trim();
        const useTitle = (opt.explicit_title && optBase) ? optBase : (cleanTitle || optBase || "video");
        const cleanStem = useTitle.replace(/\.(mp4|webm|mov|mkv|m4v|avi|mp3|m4a|ogg|wav)$/i, "").trim() || "video";
        const outFilename = (opt.explicit_title && opt.filename) ? opt.filename : `${cleanStem}.${opt.ext || "mp4"}`;
        if (opt.is_blob && opt.blob_url) {
          chrome.runtime.sendMessage({
            type: "POLLY_SEND_BLOB_URL",
            url: opt.blob_url,
            filename: outFilename,
            pageTitle: cleanStem,
            pageUrl: pageUrl
          });
          return;
        }
        const sendUrl = opt.direct_http_url || targetUrl;
        chrome.runtime.sendMessage({
          type: "POLLY_SEND_URL",
          payload: {
            url: sendUrl,
            filename: outFilename,
            format_spec: opt.direct_http_url ? (opt.format_spec || "") : (opt.format_spec || ""),
            referrer: pageUrl,
            start_now: true
          }
        });
      });
      listWrap.appendChild(row);
    });

    menu.appendChild(listWrap);
  }

  function createVideoBar(mediaEl) {
    if (attached.has(mediaEl) || isPanelExcluded()) return;
    attached.add(mediaEl);

    const wrap = document.createElement("div");
    wrap.className = "polly-dl-bar";
    wrap.style.cssText = [
      "position: fixed",
      "z-index: 2147483647",
      "display: none",
      "align-items: center",
      "background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%)",
      "border: 1px solid rgba(74, 222, 128, 0.55)",
      "border-radius: 8px",
      "box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35)",
      "font-family: 'Segoe UI', Tahoma, sans-serif",
      "user-select: none",
      "overflow: hidden"
    ].join(";");

    const mainBtn = document.createElement("button");
    mainBtn.type = "button";
    mainBtn.innerHTML = `
      <span style="display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;border-radius:50%;background:#16a34a;color:#fff;font-size:10px;margin-right:7px;">⬇</span>
      <span style="color:#f8fafc;font-weight:600;font-size:12px;letter-spacing:0.2px;">Download this video</span>
    `;
    mainBtn.style.cssText = [
      "display: flex",
      "align-items: center",
      "background: transparent",
      "border: none",
      "padding: 6px 10px",
      "cursor: pointer"
    ].join(";");

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.textContent = "×";
    closeBtn.title = "Hide";
    closeBtn.style.cssText = [
      "background: rgba(255,255,255,0.06)",
      "border: none",
      "border-left: 1px solid rgba(255,255,255,0.12)",
      "color: #cbd5e1",
      "font-size: 14px",
      "font-weight: 700",
      "padding: 5px 8px",
      "cursor: pointer"
    ].join(";");

    wrap.appendChild(mainBtn);
    wrap.appendChild(closeBtn);
    ["mousedown", "pointerdown", "mouseup"].forEach((evName) => {
      wrap.addEventListener(evName, (ev) => {
        ev.stopPropagation();
      });
    });
    // Always mount in document.body so CSS transform/overflow on YouTube preview containers never clips position:fixed
    document.body.appendChild(wrap);

    let dismissed = false;
    let hideTimer = null;
    let wrapHovered = false;
    let lastValidInfo = null;
    const isAudioOnly = mediaEl.tagName === "AUDIO";

    function resolveStableInfo() {
      const fresh = getMediaInfo(mediaEl);
      const isYtHome = /youtube\.com/i.test(window.location.hostname || "") && (window.location.pathname === "/" || window.location.pathname === "");
      if (fresh && fresh.targetUrl && (!isYtHome || fresh.targetUrl !== window.location.href)) {
        lastValidInfo = fresh;
        return fresh;
      }
      return lastValidInfo || fresh;
    }

    function isMediaVisibleEnough(rect) {
      if (isAudioOnly) {
        return rect.width >= 150 && rect.height >= 24 && rect.bottom > 20 && rect.top < window.innerHeight - 20;
      }
      return rect.width >= 150 && rect.height >= 100 && rect.bottom > 40 && rect.top < window.innerHeight - 30;
    }

    function warmup() {
      const rect = mediaEl.getBoundingClientRect();
      const isYtWatch = /youtube\.com\/(?:watch|shorts)/i.test(window.location.href || "");
      if (isMediaVisibleEnough(rect) || wrapHovered || isYtWatch) {
        fetchFormatsCached(resolveStableInfo(), null, mediaEl);
      }
    }

    function positionBar() {
      if (dismissed || isPanelExcluded()) return;
      const isMenuOpenHere = Boolean(activeDropdown && activeTrigger === mainBtn);
      // Never move or hide the bar while user cursor is on it or quality menu is open (prevents YouTube Home flicker)
      if (wrapHovered || isMenuOpenHere) {
        if (wrap.style.display === "none") wrap.style.display = "flex";
        return;
      }
      const rect = mediaEl.getBoundingClientRect();
      if (!isMediaVisibleEnough(rect)) {
        scheduleHide(300);
        return;
      }
      clearTimeout(hideTimer);
      const topPos = rect.top < 58 ? Math.min(rect.bottom - 38, 64) : rect.top + 8;
      wrap.style.top = `${Math.max(8, topPos)}px`;
      wrap.style.left = `${Math.max(8, Math.min(window.innerWidth - 210, rect.right - 205))}px`;
      wrap.style.display = "flex";
    }

    function scheduleHide(delayMs) {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => {
        if (!wrapHovered && (!activeDropdown || activeTrigger !== mainBtn)) {
          wrap.style.display = "none";
        }
      }, delayMs);
    }

    trackedPlayers.push({
      el: mediaEl,
      wrap,
      show: () => {
        clearTimeout(hideTimer);
        positionBar();
        warmup();
      },
      scheduleHide: () => scheduleHide(900),
      resetOnNav: () => {
        dismissed = false;
        lastValidInfo = null;
        closeDropdown();
        setTimeout(warmup, 150);
      }
    });

    closeBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      dismissed = true;
      wrap.style.display = "none";
      closeDropdown();
    });

    mediaEl.addEventListener("mouseenter", () => {
      clearTimeout(hideTimer);
      positionBar();
      warmup();
    });
    mediaEl.addEventListener("mouseleave", () => scheduleHide(1200));
    mediaEl.addEventListener("playing", () => { lastValidInfo = null; positionBar(); });
    mediaEl.addEventListener("loadstart", () => { lastValidInfo = null; });
    mediaEl.addEventListener("loadeddata", () => { lastValidInfo = null; positionBar(); setTimeout(warmup, 200); });
    mediaEl.addEventListener("canplay", () => { lastValidInfo = null; positionBar(); });
    mediaEl.addEventListener("loadedmetadata", () => { lastValidInfo = null; positionBar(); setTimeout(warmup, 200); });
    try {
      new MutationObserver(() => {
        lastValidInfo = null;
        positionBar();
      }).observe(mediaEl, { attributes: true, attributeFilter: ["src"] });
    } catch {}
    wrap.addEventListener("mouseenter", () => {
      wrapHovered = true;
      clearTimeout(hideTimer);
      warmup();
    });
    wrap.addEventListener("mouseleave", () => {
      wrapHovered = false;
      scheduleHide(900);
    });

    // Show & pre-fetch immediately when preview/player mounts under cursor
    setTimeout(positionBar, 60);
    setTimeout(warmup, 100);

    mainBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (activeDropdown) {
        const sameBtn = activeTrigger === mainBtn;
        closeDropdown();
        if (sameBtn) return;
      }

      const rect = wrap.getBoundingClientRect();
      const menuW = Math.min(440, Math.max(300, window.innerWidth - 20));
      const topY = Math.min(Math.max(8, window.innerHeight - 160), rect.bottom + 4);
      const maxH = Math.max(120, Math.min(360, window.innerHeight - topY - 12));
      const menu = document.createElement("div");
      menu.style.cssText = [
        "position: fixed",
        `top: ${topY}px`,
        `left: ${Math.max(8, Math.min(window.innerWidth - menuW - 10, rect.right - menuW))}px`,
        `width: ${menuW}px`,
        `max-height: ${maxH}px`,
        "box-sizing: border-box",
        "overflow-y: auto",
        "background: #ffffff",
        "border: 1px solid #cbd5e1",
        "border-radius: 8px",
        "box-shadow: 0 12px 32px rgba(15, 23, 42, 0.28)",
        "z-index: 2147483647",
        "font-family: 'Segoe UI', Tahoma, sans-serif",
        "font-size: 12px",
        "color: #0f172a"
      ].join(";");

      document.body.appendChild(menu);
      activeDropdown = menu;
      activeTrigger = mainBtn;

      const pageUrl = window.location.href;
      const mediaInfo = resolveStableInfo();
      const targetUrl = mediaInfo.targetUrl;
      const cacheKey = getCanonicalCacheKey(mediaInfo, detectRichPageTitle(mediaEl));

      const loadFormats = () => {
        const freshInfo = resolveStableInfo();
        const freshKey = getCanonicalCacheKey(freshInfo, detectRichPageTitle(mediaEl));
        const cachedEntry = formatCache.get(freshKey) || formatCache.get(cacheKey);
        if (cachedEntry && (Date.now() - cachedEntry.ts < 300000)) {
          renderDropdownMenu(menu, cachedEntry.data, freshInfo.targetUrl, pageUrl);
          return;
        }

        let gotRealFormats = false;
        let instantTimer = null;
        menu.innerHTML = `<div style="padding:12px 14px;color:#475569;font-weight:500;">⏳ Loading available video qualities...</div>`;

        // 0ms fast in-page streamingData path on YouTube (no bridge roundtrip delay)
        const isYtTarget = Boolean(getYouTubeVideoId(freshInfo.targetUrl));
        if (isYtTarget) {
          readYouTubePageData(freshInfo.targetUrl).then((pd) => {
            if (!activeDropdown || activeDropdown !== menu || gotRealFormats) return;
            const localData = buildInstantMenuFromPageData(pd);
            if (localData) {
              gotRealFormats = true;
              clearTimeout(instantTimer);
              formatCache.set(freshKey, { ts: Date.now(), data: localData });
              renderDropdownMenu(menu, localData, freshInfo.targetUrl, pageUrl);
            }
          });
          // Never stall on "Loading..." past 60ms on YouTube: render instant selectable qualities immediately
          instantTimer = setTimeout(() => {
            if (!activeDropdown || activeDropdown !== menu || gotRealFormats) return;
            const quickData = buildInstantYouTubeMenuData(freshInfo.targetUrl, mediaEl);
            renderDropdownMenu(menu, quickData, freshInfo.targetUrl, pageUrl);
            const note = document.createElement("div");
            note.style.cssText = "padding:4px 14px 6px;font-size:10px;color:#64748b;border-top:1px solid #f1f5f9;background:#f8fafc;";
            note.textContent = "🔄 Checking exact file sizes...";
            menu.appendChild(note);
          }, 60);
        }

        fetchFormatsCached(freshInfo, (resp) => {
          clearTimeout(instantTimer);
          if (!activeDropdown || activeDropdown !== menu) return;
          if (!resp?.ok || !Array.isArray(resp?.data?.options) || resp.data.options.length === 0) {
            if (isYtTarget && gotRealFormats) return;
            if (isYtTarget && resp?.offline !== true && !resp?.invalidated) {
              // Keep instant clickable YouTube qualities usable even while yt-dlp failed/timed out
              const quickData = buildInstantYouTubeMenuData(freshInfo.targetUrl, mediaEl);
              renderDropdownMenu(menu, quickData, freshInfo.targetUrl, pageUrl);
              return;
            }
            if (resp?.invalidated) {
              menu.innerHTML = `
                <div style="padding:12px 14px;display:flex;justify-content:space-between;align-items:center;gap:10px;">
                  <span style="color:#b45309;font-weight:500;">Extension updated — refresh this tab to reconnect.</span>
                  <button type="button" id="pollyRefreshBtn" style="background:#2563eb;color:#fff;border:none;border-radius:5px;padding:4px 10px;cursor:pointer;font-size:11px;font-weight:600;">Refresh</button>
                </div>
              `;
              const refBtn = menu.querySelector("#pollyRefreshBtn");
              if (refBtn) refBtn.addEventListener("click", () => window.location.reload());
              return;
            }
            const msg = resp?.timeout
              ? "Timed out fetching qualities."
              : (resp?.ok || resp?.offline === false
                  ? "Play video for 1 second, then click Retry."
                  : "Polly IT Download Manager is offline. Open the app first.");
            menu.innerHTML = `
              <div style="padding:12px 14px;display:flex;justify-content:space-between;align-items:center;gap:10px;">
                <span style="color:#b91c1c;font-weight:500;">${msg}</span>
                <button type="button" id="pollyRetryBtn" style="background:#16a34a;color:#fff;border:none;border-radius:5px;padding:4px 10px;cursor:pointer;font-size:11px;font-weight:600;">Retry</button>
              </div>
            `;
            const rb = menu.querySelector("#pollyRetryBtn");
            if (rb) {
              rb.addEventListener("click", (ev) => {
                ev.stopPropagation();
                formatCache.delete(cacheKey);
                formatCache.delete(freshKey);
                loadFormats();
              });
            }
            return;
          }
          gotRealFormats = true;
          renderDropdownMenu(menu, resp.data, freshInfo.targetUrl, pageUrl);
        }, mediaEl);
      };
      loadFormats();
    });
  }

  const trackedPlayers = [];
  const handleGlobalSpaNav = () => {
    if (window.location.href !== lastPageUrl) {
      lastPageUrl = window.location.href;
      closeDropdown();
      for (let i = trackedPlayers.length - 1; i >= 0; i--) {
        if (trackedPlayers[i].resetOnNav) trackedPlayers[i].resetOnNav();
      }
    }
  };
  window.addEventListener("yt-navigate-finish", handleGlobalSpaNav);
  window.addEventListener("popstate", handleGlobalSpaNav);
  setInterval(handleGlobalSpaNav, 1500);

  let lastHoverCheck = 0;
  document.addEventListener("mousemove", (e) => {
    if (document.hidden || trackedPlayers.length === 0) return;
    const now = Date.now();
    if (now - lastHoverCheck < 140) return;
    lastHoverCheck = now;
    const x = e.clientX;
    const y = e.clientY;
    for (let i = trackedPlayers.length - 1; i >= 0; i--) {
      const item = trackedPlayers[i];
      if (!item.el.isConnected) {
        try { item.wrap.remove(); } catch {}
        trackedPlayers.splice(i, 1);
        continue;
      }
      const r = item.el.getBoundingClientRect();
      const insideVideo = r.width > 0 && r.height > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
      const wr = item.wrap.getBoundingClientRect();
      const insideWrap = wr.width > 0 && x >= wr.left && x <= wr.right && y >= wr.top && y <= wr.bottom;
      if (insideVideo || insideWrap) {
        item.show();
      } else if (item.wrap.style.display !== "none") {
        item.scheduleHide();
      }
    }
  }, { passive: true });

  const observedShadows = new WeakSet();
  const pendingRoots = new Set();
  let scanFlushTimer = null;

  function checkElementMediaAndShadow(node) {
    if (!node || node.nodeType !== 1) return;
    if (node.classList && node.classList.contains("polly-dl-bar")) return;
    if (node.tagName === "VIDEO" || node.tagName === "AUDIO") {
      createVideoBar(node);
    } else if (node.querySelectorAll) {
      node.querySelectorAll("video, audio").forEach(createVideoBar);
    }
    if (node.shadowRoot && !observedShadows.has(node.shadowRoot)) {
      observedShadows.add(node.shadowRoot);
      try {
        mediaObserver.observe(node.shadowRoot, { childList: true, subtree: true });
      } catch {}
      walkInitial(node.shadowRoot);
    }
  }

  function walkInitial(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("video, audio").forEach(createVideoBar);
    try {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
      let el = walker.nextNode();
      while (el) {
        if (el.shadowRoot && !observedShadows.has(el.shadowRoot)) {
          observedShadows.add(el.shadowRoot);
          try {
            mediaObserver.observe(el.shadowRoot, { childList: true, subtree: true });
          } catch {}
          walkInitial(el.shadowRoot);
        }
        el = walker.nextNode();
      }
    } catch {}
  }

  function flushPendingMediaScans() {
    scanFlushTimer = null;
    if (pendingRoots.size === 0) return;
    const nodes = Array.from(pendingRoots);
    pendingRoots.clear();
    for (let i = 0; i < nodes.length; i++) {
      checkElementMediaAndShadow(nodes[i]);
    }
  }

  let lastHoverCardHref = "";
  let lastCardWarmTime = 0;
  if (/youtube\.com/i.test(window.location.hostname || "")) {
    document.addEventListener("pointerover", (e) => {
      const now = Date.now();
      if (now - lastCardWarmTime < 350) return;
      const t = e.target;
      const card = t && t.closest && t.closest("ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer");
      if (!card) return;
      const link = card.querySelector('a[href*="/watch?v="], a[href*="/shorts/"]');
      if (link && link.href && link.href !== lastHoverCardHref) {
        lastHoverCardHref = link.href;
        lastCardWarmTime = now;
        fetchFormatsCached({ targetUrl: link.href, mediaSrc: "", blobUrl: "" }, null, null);
      }
    }, { passive: true });
  }

  const mediaObserver = new MutationObserver((mutations) => {
    let added = false;
    for (let i = 0; i < mutations.length; i++) {
      const addedNodes = mutations[i].addedNodes;
      if (!addedNodes || !addedNodes.length) continue;
      for (let j = 0; j < addedNodes.length; j++) {
        const n = addedNodes[j];
        if (n && n.nodeType === 1 && !(n.classList && n.classList.contains("polly-dl-bar"))) {
          pendingRoots.add(n);
          added = true;
        }
      }
    }
    if (added && !scanFlushTimer) {
      scanFlushTimer = setTimeout(flushPendingMediaScans, 280);
    }
  });
  walkInitial(document);
  if (document.documentElement) {
    mediaObserver.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
