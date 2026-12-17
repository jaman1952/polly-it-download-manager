// Firefox MV2 CSP-proof main-world Blob & Direct Download Hook via exportFunction
(function () {
  if (window.__pollyFfHookInstalled) return;
  window.__pollyFfHookInstalled = true;

  const MAX_CACHE_ITEMS = 16;
  const MAX_STORE_BYTES = 120 * 1024 * 1024;
  const blobStore = new Map();
  const blobNames = new Map();
  const delayedRevokes = new Set();

  let directEnabled = true;
  let firstPriority = true;
  let preventKey = "Ctrl";
  let preventDown = false;

  function syncCfgFromBg() {
    try {
      chrome.runtime.sendMessage({ type: "POLLY_GET_CONFIG" }, (resp) => {
        if (chrome.runtime.lastError || !resp) return;
        const d = resp.data || {};
        directEnabled = Boolean(resp.installed !== false && resp.online !== false && d.autoIntercept !== false && d.first_priority_capture !== false);
        firstPriority = d.first_priority_capture !== false;
        preventKey = d.prevent_download_key || "Ctrl";
      });
    } catch {}
  }
  syncCfgFromBg();
  setInterval(syncCfgFromBg, 30000);

  window.addEventListener("message", (ev) => {
    const d = ev && ev.data;
    if (!d || typeof d !== "object") return;
    if (d.__pollyDirectCfg) {
      directEnabled = Boolean(d.__pollyDirectCfg.enabled);
      preventKey = d.__pollyDirectCfg.preventKey || "Ctrl";
      firstPriority = d.__pollyDirectCfg.firstPriority !== false;
      return;
    }
    if (d.__pollyProbeBlobReq && d.url) {
      const reqId = d.__pollyProbeBlobReq;
      const bUrl = d.url;
      (async () => {
        try {
          if (bUrl.startsWith("data:")) {
            const comma = bUrl.indexOf(",");
            const meta = comma > 5 ? bUrl.slice(5, comma) : "";
            const mime = meta.split(";")[0] || "";
            window.postMessage({
              __pollyProbeBlobRes: reqId,
              ok: bUrl.length > 32,
              url: bUrl,
              mime,
              size: Math.max(0, Math.floor((bUrl.length - comma - 1) * 0.75)),
              nameHint: blobNames.get(bUrl) || ""
            }, "*");
            return;
          }
          let entry = blobStore.get(bUrl);
          let blob = entry ? entry.blob : null;
          let mime = entry ? entry.type : "";
          if (!blob) {
            const r = await fetch(bUrl);
            if (r.ok) blob = await r.blob();
          }
          if (!blob || !blob.size) {
            window.postMessage({ __pollyProbeBlobRes: reqId, ok: false }, "*");
            return;
          }
          window.postMessage({
            __pollyProbeBlobRes: reqId,
            ok: true,
            url: bUrl,
            mime: mime || String(blob.type || "") || "video/mp4",
            size: Number(blob.size || 0),
            nameHint: blobNames.get(bUrl) || ""
          }, "*");
        } catch {
          window.postMessage({ __pollyProbeBlobRes: reqId, ok: false }, "*");
        }
      })();
    }
  });

  function isPreventHeld(ev) {
    if (!ev || preventKey === "None") return false;
    if (preventKey === "Ctrl") return !!(ev.ctrlKey || ev.key === "Control");
    if (preventKey === "Alt") return !!(ev.altKey || ev.key === "Alt");
    if (preventKey === "Shift") return !!(ev.shiftKey || ev.key === "Shift");
    return false;
  }
  window.addEventListener("keydown", (e) => { if (isPreventHeld(e)) preventDown = true; }, true);
  window.addEventListener("keyup", (e) => { if (!e.ctrlKey && !e.altKey && !e.shiftKey) preventDown = false; }, true);
  window.addEventListener("blur", () => { preventDown = false; });

  function trimMap(m, maxItems) {
    while (m.size > maxItems) m.delete(m.keys().next().value);
  }

  function isStrongDirectMime(mime) {
    const t = String(mime || "").toLowerCase();
    return (
      t.includes("pdf") || t.includes("zip") || t.includes("octet-stream") ||
      t.includes("excel") || t.includes("spreadsheet") || t.includes("word") ||
      t.includes("officedocument") || t.includes("powerpoint") || t.includes("csv") ||
      t.includes("rar") || t.includes("7z") || t.includes("gzip") || t.includes("tar") ||
      t.startsWith("video/") || t.startsWith("audio/")
    );
  }

  function isLikelyDownloadBlob(blob, mime) {
    if (!blob || !blob.size) return false;
    const t = String(mime || blob.type || "").toLowerCase();
    if (!t) return blob.size >= 512;
    if (t.includes("javascript") || t.includes("css") || t.includes("html") || t.includes("font/")) return false;
    return isStrongDirectMime(t) || t.startsWith("audio/") || t.startsWith("video/") || (!t.startsWith("image/") && blob.size >= 4096);
  }

  function readBlobToDataUrl(blob) {
    return new Promise((resolve) => {
      try {
        const fr = new FileReader();
        fr.onload = () => resolve(typeof fr.result === "string" ? fr.result : "");
        fr.onerror = () => resolve("");
        fr.readAsDataURL(blob);
      } catch {
        resolve("");
      }
    });
  }

  function shouldDirectCapture(url, hasDl) {
    if (!directEnabled || !firstPriority || preventDown) return false;
    if (typeof url !== "string" || (!url.startsWith("blob:") && !url.startsWith("data:"))) return false;
    if (url.startsWith("data:")) return hasDl || isStrongDirectMime(url.slice(5, 80));
    const entry = blobStore.get(url);
    if (!entry || !entry.blob) return false;
    return hasDl ? isLikelyDownloadBlob(entry.blob, entry.type) : isStrongDirectMime(entry.type);
  }

  function dispatchDirect(url, nameHint) {
    if (url.startsWith("data:")) {
      chrome.runtime.sendMessage({
        type: "POLLY_DIRECT_BLOB",
        url, dataUrl: url, mime: "", size: url.length,
        nameHint: nameHint || blobNames.get(url) || "",
        pageTitle: document.title || "", pageUrl: window.location.href || ""
      });
      return true;
    }
    const entry = blobStore.get(url);
    if (!entry || !entry.blob) return false;
    readBlobToDataUrl(entry.blob).then((dataUrl) => {
      if (!dataUrl) return;
      chrome.runtime.sendMessage({
        type: "POLLY_DIRECT_BLOB",
        url, dataUrl, mime: entry.type || "", size: entry.size || 0,
        nameHint: nameHint || blobNames.get(url) || "",
        pageTitle: document.title || "", pageUrl: window.location.href || ""
      }, (resp) => {
        if (chrome.runtime.lastError || !resp || !resp.ok) {
          try { if (origOpenRef) origOpenRef.call(window.wrappedJSObject || window, url, "_blank"); } catch {}
        }
      });
    });
    return true;
  }

  let origOpenRef = null;
  try {
    const pageWin = window.wrappedJSObject;
    if (pageWin && typeof exportFunction === "function") {
      // 1. Wrap URL.createObjectURL & revokeObjectURL via exportFunction (CSP-immune)
      const pageUrlObj = pageWin.URL;
      const origCreate = pageUrlObj.createObjectURL;
      const origRevoke = pageUrlObj.revokeObjectURL;

      exportFunction(function (obj) {
        const res = origCreate.call(pageUrlObj, obj);
        try {
          if (typeof res === "string" && res.startsWith("blob:") && obj && typeof obj.size === "number" && obj.size > 0 && obj.size <= MAX_STORE_BYTES) {
            const entry = { blob: obj, type: String(obj.type || ""), size: obj.size, ts: Date.now() };
            blobStore.set(res, entry);
            trimMap(blobStore, MAX_CACHE_ITEMS);
            if (!entry.type && obj.size >= 512 && typeof obj.slice === "function") {
              obj.slice(0, 12).arrayBuffer().then((ab) => {
                const u = new Uint8Array(ab);
                if (u[0] === 0x25 && u[1] === 0x50 && u[2] === 0x44 && u[3] === 0x46) entry.type = "application/pdf";
                else if (u[0] === 0x50 && u[1] === 0x4B && u[2] === 0x03 && u[3] === 0x04) entry.type = "application/zip";
                else if (u.length >= 8 && u[4] === 0x66 && u[5] === 0x74 && u[6] === 0x79 && u[7] === 0x70) entry.type = "video/mp4";
                else if (u[0] === 0x1A && u[1] === 0x45 && u[2] === 0xDF && u[3] === 0xA3) entry.type = "video/webm";
              }).catch(() => {});
            }
          }
        } catch {}
        return res;
      }, pageUrlObj, { defineAs: "createObjectURL" });

      exportFunction(function (u) {
        if (typeof u === "string" && blobStore.has(u) && !delayedRevokes.has(u)) {
          delayedRevokes.add(u);
          setTimeout(() => {
            delayedRevokes.delete(u);
            try { origRevoke.call(pageUrlObj, u); } catch {}
          }, 120000);
          return;
        }
        return origRevoke.call(pageUrlObj, u);
      }, pageUrlObj, { defineAs: "revokeObjectURL" });

      // 2. Wrap window.open cleanly using cloneInto for stub window
      origOpenRef = pageWin.open;
      exportFunction(function (url, target, features) {
        try {
          if (typeof url === "string" && shouldDirectCapture(url, false) && dispatchDirect(url, "")) {
            return cloneInto({
              closed: false,
              close: function () {},
              focus: function () {},
              blur: function () {},
              print: function () {}
            }, pageWin, { cloneFunctions: true });
          }
        } catch {}
        return origOpenRef.call(pageWin, url, target, features);
      }, pageWin, { defineAs: "open" });

      // 3. Wrap HTMLAnchorElement.prototype.click
      const anchorProto = pageWin.HTMLAnchorElement && pageWin.HTMLAnchorElement.prototype;
      if (anchorProto && anchorProto.click) {
        const origClick = anchorProto.click;
        exportFunction(function () {
          try {
            const href = String(this.href || "");
            const hasDl = this.hasAttribute && this.hasAttribute("download");
            const dl = String((this.getAttribute && this.getAttribute("download")) || this.download || "").trim();
            if (dl && href) blobNames.set(href, dl);
            if (shouldDirectCapture(href, hasDl) && dispatchDirect(href, dl)) {
              return;
            }
          } catch {}
          return origClick.call(this);
        }, anchorProto, { defineAs: "click" });
      }
    }
  } catch {}

  // Respond to background script requests for blobs in this tab
  try {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (msg && msg.type === "POLLY_READ_BLOB_IN_TAB" && msg.url) {
        const bUrl = msg.url;
        (async () => {
          try {
            let entry = blobStore.get(bUrl);
            let blob = entry ? entry.blob : null;
            let mime = entry ? entry.type : "";
            if (!blob) {
              const r = await fetch(bUrl);
              if (r.ok) blob = await r.blob();
            }
            if (!blob || !blob.size) {
              sendResponse({ ok: false });
              return;
            }
            const dataUrl = await readBlobToDataUrl(blob);
            sendResponse({
              ok: Boolean(dataUrl),
              dataUrl,
              mime: mime || blob.type || "",
              size: blob.size || 0,
              nameHint: blobNames.get(bUrl) || "",
              pageTitle: document.title || "",
              pageUrl: window.location.href || ""
            });
          } catch {
            sendResponse({ ok: false });
          }
        })();
        return true;
      }
      return false;
    });
  } catch {}

  // Inject page_bridge.js on YouTube only
  if (/youtube\.com$/i.test(window.location.hostname)) {
    try {
      const s = document.createElement("script");
      s.src = chrome.runtime.getURL("page_bridge.js");
      s.async = false;
      (document.head || document.documentElement).appendChild(s);
      s.onload = () => s.remove();
    } catch {}
  }
})();
