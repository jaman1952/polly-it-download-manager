// Runs in YouTube MAIN world (read-only) to expose live player streamingData & captions to content.js
(function () {
  if (window.__pollyPageBridgeInstalled) return;
  window.__pollyPageBridgeInstalled = true;

  function extractVideoId(urlStr) {
    try {
      const u = new URL(urlStr || window.location.href);
      if (u.searchParams.get("v")) return u.searchParams.get("v");
      const m = u.pathname.match(/\/shorts\/([A-Za-z0-9_-]{6,})/);
      if (m) return m[1];
    } catch {}
    return "";
  }

  function mapFormats(sd) {
    if (!sd) return [];
    const combined = []
      .concat(Array.isArray(sd.formats) ? sd.formats : [])
      .concat(Array.isArray(sd.adaptiveFormats) ? sd.adaptiveFormats : []);
    return combined.map((f) => ({
      itag: f.itag || 0,
      height: f.height || 0,
      fps: f.fps || 0,
      bitrate: f.bitrate || f.averageBitrate || 0,
      contentLength: Number(f.contentLength || 0) || 0,
      mimeType: f.mimeType || "",
      qualityLabel: f.qualityLabel || "",
      audioQuality: f.audioQuality || "",
      url: typeof f.url === "string" && f.url.startsWith("http") ? f.url : ""
    }));
  }

  function mapCaptions(pr) {
    try {
      const tracks = pr?.captions?.playerCaptionsTracklistRenderer?.captionTracks;
      if (!Array.isArray(tracks)) return [];
      return tracks
        .filter((t) => typeof t.baseUrl === "string" && t.baseUrl.startsWith("http"))
        .slice(0, 4)
        .map((t) => {
          const baseName = t.name?.simpleText || t.name?.runs?.[0]?.text || t.languageCode || "Subtitles";
          const vttUrl = t.baseUrl.includes("fmt=") ? t.baseUrl : `${t.baseUrl}&fmt=vtt`;
          return {
            label: `${baseName} (${t.languageCode || "sub"})`,
            languageCode: t.languageCode || "",
            url: vttUrl,
            ext: "vtt"
          };
        });
    } catch {
      return [];
    }
  }

  window.addEventListener("message", (ev) => {
    const d = ev && ev.data;
    if (!d || typeof d !== "object" || !d.__pollyReqYtData) return;
    const reqId = d.__pollyReqYtData;
    const targetUrl = d.targetUrl || window.location.href;
    const expectedId = extractVideoId(targetUrl);
    let data = null;

    try {
      const candidates = [
        document.getElementById("inline-preview-player"),
        document.getElementById("movie_player"),
        document.getElementById("shorts-player"),
        ...Array.from(document.querySelectorAll("ytd-video-preview #inline-preview-player, ytd-video-preview #movie_player, ytd-player"))
      ].filter(Boolean);
      let pr = null;
      for (const el of candidates) {
        try {
          const pObj = typeof el.getPlayerResponse === "function"
            ? el
            : (typeof el.getPlayer === "function" ? el.getPlayer() : null);
          const cand = pObj && typeof pObj.getPlayerResponse === "function" ? pObj.getPlayerResponse() : null;
          if (!cand || !cand.streamingData) continue;
          if (expectedId && cand.videoDetails?.videoId && cand.videoDetails.videoId !== expectedId) continue;
          pr = cand;
          break;
        } catch {}
      }
      if (!pr && window.ytInitialPlayerResponse) {
        const initPr = window.ytInitialPlayerResponse;
        if (!expectedId || initPr?.videoDetails?.videoId === expectedId) {
          pr = initPr;
        }
      }
      if (pr && pr.streamingData) {
        const title =
          pr.videoDetails?.title ||
          document.querySelector("h1.ytd-watch-metadata yt-formatted-string, h1.title yt-formatted-string")?.textContent?.trim() ||
          document.title.replace(/\s*-\s*YouTube\s*$/i, "");
        const formats = mapFormats(pr.streamingData);
        if (formats.length > 0) {
          data = {
            videoId: pr.videoDetails?.videoId || expectedId || "",
            title: title || "video",
            duration: Number(pr.videoDetails?.lengthSeconds || 0) || 0,
            formats,
            subtitles: mapCaptions(pr)
          };
        }
      }
    } catch {}

    try {
      window.postMessage({ __pollyResYtData: reqId, data }, "*");
    } catch {}
  });
})();
