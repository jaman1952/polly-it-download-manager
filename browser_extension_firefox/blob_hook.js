// Polly IT Download Manager - Fast Main-world Blob/Data Hook (Zero eager I/O overhead)
(function () {
  if (window.__pollyBlobHookInstalled) return;
  window.__pollyBlobHookInstalled = true;

  const MAX_CACHE_ITEMS = 16;
  const MAX_STORE_BYTES = 120 * 1024 * 1024;

  const blobStore = (window.__pollyBlobStore = window.__pollyBlobStore || new Map());
  const blobNames = (window.__pollyBlobNames = window.__pollyBlobNames || new Map());
  const delayedRevokes = new Set();

  let directCfg = {
    enabled: true,
    preventKey: "Ctrl",
    firstPriority: true
  };
  let preventKeyDown = false;

  function matchesPreventKey(ev) {
    const k = directCfg.preventKey || "Ctrl";
    if (k === "None") return false;
    if (k === "Ctrl") return !!(ev.ctrlKey || ev.key === "Control");
    if (k === "Alt") return !!(ev.altKey || ev.key === "Alt");
    if (k === "Shift") return !!(ev.shiftKey || ev.key === "Shift");
    return false;
  }

  window.addEventListener("keydown", (e) => {
    if (matchesPreventKey(e)) preventKeyDown = true;
  }, true);
  window.addEventListener("keyup", (e) => {
    if (!e.ctrlKey && !e.altKey && !e.shiftKey) preventKeyDown = false;
  }, true);
  window.addEventListener("blur", () => { preventKeyDown = false; });

  function trimMap(m, maxItems) {
    while (m.size > maxItems) {
      const oldestKey = m.keys().next().value;
      m.delete(oldestKey);
    }
  }

  function isLikelyDownloadBlob(blob, detectedMime) {
    if (!blob || !blob.size) return false;
    const t = String(detectedMime || blob.type || "").toLowerCase();
    if (!t) return blob.size >= 512;
    if (
      t.includes("javascript") ||
      t.includes("ecmascript") ||
      t.includes("text/css") ||
      t.includes("text/html") ||
      t.includes("font/")
    ) {
      return false;
    }
    if (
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
      t.includes("tar") ||
      t.includes("audio/") ||
      t.includes("video/")
    ) {
      return true;
    }
    return !t.startsWith("image/") && blob.size >= 4096;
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
      t.includes("tar") ||
      t.startsWith("video/") ||
      t.startsWith("audio/")
    );
  }

  function readBlobAndPost(eventType, url, blob, explicitName, detectedMime) {
    try {
      const reader = new FileReader();
      reader.onload = () => {
        if (typeof reader.result !== "string") return;
        try {
          window.postMessage(
            {
              __pollyBlobEvent: eventType,
              url: url,
              dataUrl: reader.result,
              mime: detectedMime || blob.type || "",
              size: blob.size || 0,
              nameHint: explicitName || blobNames.get(url) || "",
              pageTitle: document.title || "",
              pageUrl: window.location.href || ""
            },
            "*"
          );
        } catch {}
      };
      reader.readAsDataURL(blob);
    } catch {}
  }

  window.addEventListener("message", async (ev) => {
    const d = ev && ev.data;
    if (!d || typeof d !== "object") return;
    if (d.__pollyDirectCfg) {
      directCfg = Object.assign(directCfg, d.__pollyDirectCfg);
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
          let blob = blobStore.get(bUrl)?.blob || null;
          let mime = blobStore.get(bUrl)?.type || "";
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
            mime: mime || blob.type || "video/mp4",
            size: blob.size || 0,
            nameHint: blobNames.get(bUrl) || ""
          }, "*");
        } catch {
          window.postMessage({ __pollyProbeBlobRes: reqId, ok: false }, "*");
        }
      })();
      return;
    }
    if (d.__pollyReadBlobReq && d.url) {
      const reqId = d.__pollyReadBlobReq;
      const bUrl = d.url;
      try {
        let blob = blobStore.get(bUrl)?.blob || null;
        let mime = blobStore.get(bUrl)?.type || "";
        if (!blob) {
          const r = await fetch(bUrl);
          if (r.ok) blob = await r.blob();
        }
        if (!blob || !blob.size) {
          window.postMessage({ __pollyReadBlobRes: reqId, ok: false }, "*");
          return;
        }
        const fr = new FileReader();
        fr.onload = () => {
          window.postMessage({
            __pollyReadBlobRes: reqId,
            ok: true,
            dataUrl: typeof fr.result === "string" ? fr.result : "",
            mime: mime || blob.type || "",
            size: blob.size || 0,
            nameHint: blobNames.get(bUrl) || "",
            pageTitle: document.title || "",
            pageUrl: window.location.href || ""
          }, "*");
        };
        fr.onerror = () => window.postMessage({ __pollyReadBlobRes: reqId, ok: false }, "*");
        fr.readAsDataURL(blob);
      } catch {
        window.postMessage({ __pollyReadBlobRes: reqId, ok: false }, "*");
      }
    }
  });

  function shouldDirectCaptureBlob(url, hasDownloadAttr) {
    if (!directCfg.enabled || !directCfg.firstPriority || preventKeyDown) return false;
    if (typeof url !== "string" || (!url.startsWith("blob:") && !url.startsWith("data:"))) return false;
    if (url.startsWith("data:")) {
      return hasDownloadAttr || isStrongDirectMime(url.slice(5, 80));
    }
    const stored = blobStore.get(url);
    if (!stored || !stored.blob) return false;
    const effMime = stored.type || "";
    return hasDownloadAttr ? isLikelyDownloadBlob(stored.blob, effMime) : isStrongDirectMime(effMime);
  }

  function dispatchDirectBlob(url, explicitName) {
    if (url.startsWith("data:")) {
      window.postMessage(
        {
          __pollyBlobEvent: "direct",
          url,
          dataUrl: url,
          mime: "",
          size: url.length,
          nameHint: explicitName || blobNames.get(url) || "",
          pageTitle: document.title || "",
          pageUrl: window.location.href || ""
        },
        "*"
      );
      return true;
    }
    const stored = blobStore.get(url);
    if (stored && stored.blob) {
      readBlobAndPost("direct", url, stored.blob, explicitName, stored.type);
      return true;
    }
    return false;
  }

  const origCreateObjectURL = URL.createObjectURL;
  const origRevokeObjectURL = URL.revokeObjectURL;

  if (typeof origCreateObjectURL === "function") {
    URL.createObjectURL = function (obj) {
      const res = origCreateObjectURL.apply(this, arguments);
      try {
        if (typeof res === "string" && res.startsWith("blob:") && obj instanceof Blob && obj.size > 0 && obj.size <= MAX_STORE_BYTES) {
          const entry = {
            blob: obj,
            type: obj.type || "",
            size: obj.size || 0,
            ts: Date.now()
          };
          blobStore.set(res, entry);
          trimMap(blobStore, MAX_CACHE_ITEMS);
          // Lightweight 12-byte header peek ONLY when MIME is blank (no FileReader Base64 overhead!)
          if (!entry.type && obj.size >= 512 && typeof obj.slice === "function") {
            obj.slice(0, 12).arrayBuffer().then((ab) => {
              const u = new Uint8Array(ab);
              if (u[0] === 0x25 && u[1] === 0x50 && u[2] === 0x44 && u[3] === 0x46) {
                entry.type = "application/pdf";
              } else if (u[0] === 0x50 && u[1] === 0x4B && u[2] === 0x03 && u[3] === 0x04) {
                entry.type = "application/zip";
              } else if (u.length >= 8 && u[4] === 0x66 && u[5] === 0x74 && u[6] === 0x79 && u[7] === 0x70) {
                entry.type = "video/mp4";
              } else if (u[0] === 0x1A && u[1] === 0x45 && u[2] === 0xDF && u[3] === 0xA3) {
                entry.type = "video/webm";
              }
            }).catch(() => {});
          }
        }
      } catch {}
      return res;
    };
  }

  if (typeof origRevokeObjectURL === "function") {
    URL.revokeObjectURL = function (url) {
      if (typeof url === "string" && blobStore.has(url) && !delayedRevokes.has(url)) {
        delayedRevokes.add(url);
        setTimeout(() => {
          delayedRevokes.delete(url);
          try {
            origRevokeObjectURL.call(URL, url);
          } catch {}
        }, 120000);
        return;
      }
      return origRevokeObjectURL.apply(this, arguments);
    };
  }

  const origWindowOpen = window.open;
  if (typeof origWindowOpen === "function") {
    window.open = function (url) {
      try {
        if (typeof url === "string" && shouldDirectCaptureBlob(url, false)) {
          if (dispatchDirectBlob(url, "")) {
            return {
              closed: false,
              close: function () { this.closed = true; },
              focus: function () {},
              blur: function () {},
              print: function () {},
              location: { href: url }
            };
          }
        }
      } catch {}
      return origWindowOpen.apply(this, arguments);
    };
  }

  function handleAnchorAction(anchor, ev) {
    try {
      if (!anchor || typeof anchor.href !== "string") return false;
      const href = anchor.href;
      if (!href.startsWith("blob:") && !href.startsWith("data:")) return false;
      const hasDl = anchor.hasAttribute("download");
      const dl = (anchor.getAttribute("download") || anchor.download || "").trim();
      if (dl) {
        blobNames.set(href, dl);
        trimMap(blobNames, MAX_CACHE_ITEMS * 2);
      }
      if (shouldDirectCaptureBlob(href, hasDl) && dispatchDirectBlob(href, dl)) {
        if (ev) {
          try { ev.preventDefault(); ev.stopPropagation(); } catch {}
        }
        return true;
      }
      window.postMessage(
        {
          __pollyBlobEvent: "name",
          url: href,
          nameHint: dl,
          pageTitle: document.title || "",
          pageUrl: window.location.href || ""
        },
        "*"
      );
    } catch {}
    return false;
  }

  const origAnchorClick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (handleAnchorAction(this, null)) {
      return;
    }
    return origAnchorClick.apply(this, arguments);
  };

  document.addEventListener(
    "click",
    (e) => {
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (a) handleAnchorAction(a, e);
    },
    true
  );
})();
