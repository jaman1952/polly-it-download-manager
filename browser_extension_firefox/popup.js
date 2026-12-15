const BRIDGE_URL = "http://127.0.0.1:45920";

const statusEl = document.getElementById("status");
const autoEl = document.getElementById("autoIntercept");
const priorityEl = document.getElementById("firstPriority");
const urlInput = document.getElementById("urlInput");
const msgEl = document.getElementById("msg");
const activeBox = document.getElementById("activeBox");
const activeTitle = document.getElementById("activeTitle");
const activeSpeed = document.getElementById("activeSpeed");
const activeList = document.getElementById("activeList");

function refreshStatus() {
  chrome.storage.local.get("softwareInstalled", ({ softwareInstalled = true }) => {
    fetch(`${BRIDGE_URL}/api/status`)
      .then((r) => r.json())
      .then((data) => {
        statusEl.textContent = "Connected";
        statusEl.className = "badge online";
        chrome.storage.local.set({ softwareInstalled: true });
        if (data.active_count > 0) {
          activeBox.style.display = "block";
          activeTitle.textContent = `Downloading (${data.active_count})`;
          activeSpeed.textContent = data.total_speed || "";
          activeList.innerHTML = (data.active || []).map((it) => `
            <div class="dl-item">
              <div class="dl-name">${it.filename}</div>
              <div class="bar-bg"><div class="bar-fg" style="width:${it.progress}%"></div></div>
              <div class="dl-meta"><span>${it.progress}%</span><span>${it.speed} • ${it.eta}</span></div>
            </div>
          `).join("");
        } else {
          activeBox.style.display = "none";
        }
      })
      .catch(() => {
        if (!softwareInstalled) {
          statusEl.textContent = "Disabled";
          statusEl.className = "badge offline";
          msgEl.textContent = "Software uninstalled — auto-disabled. Reinstall to enable.";
        } else {
          statusEl.textContent = "App Offline";
          statusEl.className = "badge offline";
        }
        activeBox.style.display = "none";
      });
  });
}

refreshStatus();
setInterval(refreshStatus, 1200);

chrome.storage.local.get(["autoIntercept", "firstPriority"], ({ autoIntercept = true, firstPriority = true }) => {
  autoEl.checked = autoIntercept;
  if (priorityEl) priorityEl.checked = firstPriority;
});

autoEl.addEventListener("change", () => {
  chrome.storage.local.set({ autoIntercept: autoEl.checked });
});

if (priorityEl) {
  priorityEl.addEventListener("change", () => {
    chrome.storage.local.set({ firstPriority: priorityEl.checked });
  });
}

document.getElementById("sendBtn").addEventListener("click", () => {
  const url = urlInput.value.trim();
  if (!url.startsWith("http")) {
    msgEl.textContent = "Please enter a valid http/https URL.";
    return;
  }
  chrome.runtime.sendMessage(
    { type: "POLLY_SEND_URL", payload: { url, start_now: true } },
    (resp) => {
      msgEl.textContent = resp?.ok ? "Sent to Polly IT Download Manager!" : "Start Polly IT app first.";
      if (resp?.ok) urlInput.value = "";
    }
  );
});

document.getElementById("grabPageBtn").addEventListener("click", async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) return;
  const results = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: () => {
      const urls = new Set();
      document.querySelectorAll("a[href], video[src], audio[src], source[src]").forEach((el) => {
        const u = el.href || el.src;
        if (u && u.startsWith("http")) urls.add(u);
      });
      return Array.from(urls);
    }
  });
  const urls = results?.[0]?.result || [];
  if (urls.length === 0) {
    msgEl.textContent = "No downloadable links found on this page.";
    return;
  }
  chrome.runtime.sendMessage({ type: "POLLY_SEND_BATCH", urls: urls.slice(0, 200) }, (resp) => {
    msgEl.textContent = resp?.ok ? `Sent ${urls.length} links to Polly IT!` : "Start Polly IT app first.";
  });
});

document.getElementById("showAppBtn").addEventListener("click", () => {
  fetch(`${BRIDGE_URL}/api/show`)
    .then(() => { msgEl.textContent = "Brought Polly IT window to front."; })
    .catch(() => { msgEl.textContent = "App is offline. Launch it from Desktop."; });
});

const sheetPdfBtn = document.getElementById("sheetPdfBtn");
if (sheetPdfBtn && chrome.tabs && chrome.tabs.query) {
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    if (tab && /^https:\/\/docs\.google\.com\/spreadsheets\/d\//i.test(tab.url || "")) {
      sheetPdfBtn.style.display = "block";
      sheetPdfBtn.addEventListener("click", () => {
        msgEl.textContent = "Exporting current sheet as PDF...";
        chrome.runtime.sendMessage({ type: "POLLY_EXPORT_SHEET_PDF", tabUrl: tab.url }, (resp) => {
          msgEl.textContent = resp?.ok ? "Sheet PDF sent to Polly IT!" : "Failed to export sheet PDF.";
        });
      });
    }
  });
}
