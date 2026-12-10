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
  setInterval(refreshConfig, 8000);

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
        "ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer, ytd-reel-video-renderer, #inline-preview-player"
      );
      if (card) {
        const link = card.querySelector('a[href*="/watch?v="], a[href*="/shorts/"]');
        if (link && link.href) {
          return { targetUrl: link.href, mediaSrc: rawSrc, blobUrl: "" };
        }
      }
      const previewLink = document.querySelector('#video-preview-container a[href*="/watch?v="], ytd-video-preview a[href*="/watch?v="]');
      if (previewLink && previewLink.href) {
        return { targetUrl: previewLink.href, mediaSrc: rawSrc, blobUrl: "" };
      }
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
        window.removeEventListener("polly-res-yt-data", onRes);
        resolve(data || null);
      };
      const onRes = (ev) => {
        if (ev?.detail?.reqId !== reqId) return;
        finish(ev.detail.data);
      };
      window.addEventListener("polly-res-yt-data", onRes);
      setTimeout(() => finish(null), 150);
      window.dispatchEvent(new CustomEvent("polly-req-yt-data", { detail: { reqId, targetUrl } }));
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

  function fetchFormatsCached(mediaInfo, callback, mediaEl = null) {
    const info = typeof mediaInfo === "string"
      ? { targetUrl: mediaInfo, mediaSrc: "", blobUrl: "" }
      : (mediaInfo || { targetUrl: window.location.href, mediaSrc: "", blobUrl: "" });
    const targetUrl = info.targetUrl || window.location.href;
    const richTitle = detectRichPageTitle(mediaEl);
    const cacheKey = `${info.blobUrl || targetUrl}|${info.mediaSrc || ""}|${richTitle}`;
    const isDynamicStreamPage = Boolean(info.blobUrl) || (
      targetUrl === window.location.href && !/youtube\.com|youtu\.be/i.test(window.location.hostname || "")
    );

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
    if (inflightFetches.has(cacheKey)) {
      if (callback) inflightFetches.get(cacheKey).push(callback);
      return;
    }
    inflightFetches.set(cacheKey, callback ? [callback] : []);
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
    const timer = setTimeout(() => finish({ ok: false, timeout: true, data: null }), 21000);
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
          pageData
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
    document.body.appendChild(wrap);

    let dismissed = false;
    let hideTimer = null;
    const isAudioOnly = mediaEl.tagName === "AUDIO";

    function isMediaVisibleEnough(rect) {
      if (isAudioOnly) {
        return rect.width >= 150 && rect.height >= 24 && rect.bottom > 20 && rect.top < window.innerHeight - 20;
      }
      return rect.width >= 150 && rect.height >= 100 && rect.bottom > 40 && rect.top < window.innerHeight - 30;
    }

    function warmup() {
      const rect = mediaEl.getBoundingClientRect();
      if (isMediaVisibleEnough(rect)) {
        fetchFormatsCached(getMediaInfo(mediaEl), null, mediaEl);
      }
    }

    function positionBar() {
      if (dismissed || isPanelExcluded()) return;
      const rect = mediaEl.getBoundingClientRect();
      if (!isMediaVisibleEnough(rect)) {
        wrap.style.display = "none";
        return;
      }
      const topPos = rect.top < 58 ? Math.min(rect.bottom - 38, 64) : rect.top + 8;
      wrap.style.top = `${Math.max(8, topPos)}px`;
      wrap.style.left = `${Math.max(8, Math.min(window.innerWidth - 210, rect.right - 205))}px`;
      wrap.style.display = "flex";
    }

    function scheduleHide(delayMs) {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => {
        if (!activeDropdown) wrap.style.display = "none";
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
      scheduleHide: () => scheduleHide(900)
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
    mediaEl.addEventListener("loadedmetadata", () => { setTimeout(warmup, 250); });
    wrap.addEventListener("mouseenter", () => {
      clearTimeout(hideTimer);
      warmup();
    });
    wrap.addEventListener("mouseleave", () => scheduleHide(900));

    // Immediate background pre-fetch for the main player
    setTimeout(warmup, 600);

    mainBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (activeDropdown) {
        const sameBtn = activeTrigger === mainBtn;
        closeDropdown();
        if (sameBtn) return;
      }

      const rect = wrap.getBoundingClientRect();
      const menuW = Math.min(440, Math.max(320, window.innerWidth - 20));
      const menu = document.createElement("div");
      menu.style.cssText = [
        "position: fixed",
        `top: ${Math.min(window.innerHeight - 120, rect.bottom + 4)}px`,
        `left: ${Math.max(8, Math.min(window.innerWidth - menuW - 10, rect.right - menuW))}px`,
        `width: ${menuW}px`,
        "box-sizing: border-box",
        "overflow: hidden",
        "background: #ffffff",
        "border: 1px solid #cbd5e1",
        "border-radius: 8px",
        "box-shadow: 0 12px 32px rgba(15, 23, 42, 0.28)",
        "z-index: 2147483647",
        "font-family: 'Segoe UI', Tahoma, sans-serif",
        "font-size: 12px",
        "color: #0f172a"
      ].join(";");

      menu.innerHTML = `<div style="padding:12px 14px;color:#475569;font-weight:500;">⏳ Loading available video qualities...</div>`;
      document.body.appendChild(menu);
      activeDropdown = menu;
      activeTrigger = mainBtn;

      const pageUrl = window.location.href;
      const mediaInfo = getMediaInfo(mediaEl);
      const targetUrl = mediaInfo.targetUrl;
      const cacheKey = mediaInfo.blobUrl || targetUrl;

      const loadFormats = () => {
        const freshInfo = getMediaInfo(mediaEl);
        menu.innerHTML = `<div style="padding:12px 14px;color:#475569;font-weight:500;">⏳ Loading available video qualities...</div>`;
        fetchFormatsCached(freshInfo, (resp) => {
          if (!activeDropdown || activeDropdown !== menu) return;
          if (!resp?.ok || !Array.isArray(resp?.data?.options) || resp.data.options.length === 0) {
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
                formatCache.delete(freshInfo.blobUrl || freshInfo.targetUrl);
                loadFormats();
              });
            }
            return;
          }
          renderDropdownMenu(menu, resp.data, freshInfo.targetUrl, pageUrl);
        }, mediaEl);
      };
      loadFormats();
    });

    // Reset & pre-warm on SPA navigation
    setInterval(() => {
      if (window.location.href !== lastPageUrl) {
        lastPageUrl = window.location.href;
        dismissed = false;
        closeDropdown();
        setTimeout(warmup, 700);
      }
    }, 1000);
  }

  const trackedPlayers = [];
  let lastHoverCheck = 0;
  document.addEventListener("mousemove", (e) => {
    const now = Date.now();
    if (now - lastHoverCheck < 120) return;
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
  function walkAndScanMedia(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("video, audio").forEach(createVideoBar);
    root.querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot && !observedShadows.has(el.shadowRoot)) {
        observedShadows.add(el.shadowRoot);
        try {
          mediaObserver.observe(el.shadowRoot, { childList: true, subtree: true });
        } catch {}
        walkAndScanMedia(el.shadowRoot);
      }
    });
  }

  function scanMedia() {
    walkAndScanMedia(document);
  }

  const mediaObserver = new MutationObserver(scanMedia);
  scanMedia();
  if (document.documentElement) {
    mediaObserver.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
