// ---- config -------------------------------------------------------------
const API_BASE = "http://localhost:8000";
const SYNC_BATCH_SIZE = 200; // items per POST /history request
const MAX_HISTORY_ITEMS = 20000; // safety cap on how much local history we pull

// ---- token storage (chrome.storage.local persists across popup opens) ---
function getTokens() {
  return new Promise((resolve) => {
    chrome.storage.local.get(["access_token", "refresh_token", "email"], (result) => {
      resolve(result);
    });
  });
}

function setTokens({ access_token, refresh_token, email }) {
  return new Promise((resolve) => {
    chrome.storage.local.set({ access_token, refresh_token, email }, resolve);
  });
}

function clearTokens() {
  return new Promise((resolve) => {
    chrome.storage.local.remove(["access_token", "refresh_token", "email"], resolve);
  });
}

// ---- authenticated fetch wrapper, with a single silent refresh-and-retry
async function apiFetch(path, options = {}, isRetry = false) {
  const { access_token, refresh_token } = await getTokens();
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (access_token) headers.Authorization = `Bearer ${access_token}`;

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 401 && !isRetry && refresh_token) {
    const refreshed = await tryRefresh(refresh_token);
    if (refreshed) return apiFetch(path, options, true);
    await clearTokens();
    showAuthScreen();
    throw new Error("Session expired. Please sign in again.");
  }

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch (_) { /* not JSON */ }
    throw new Error(detail || `Request failed (${res.status})`);
  }

  if (res.status === 204) return null;
  return res.json();
}

async function tryRefresh(refresh_token) {
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token }),
    });
    if (!res.ok) return false;
    const data = await res.json();
    const { email } = await getTokens();
    await setTokens({ access_token: data.access_token, refresh_token, email });
    return true;
  } catch (_) {
    return false;
  }
}

// ---- auth screen wiring ---------------------------------------------------
function showAuthScreen() {
  document.getElementById("authSection").classList.remove("hidden");
  document.getElementById("mainSection").classList.add("hidden");
}

function showMainScreen(email) {
  document.getElementById("authSection").classList.add("hidden");
  document.getElementById("mainSection").classList.remove("hidden");
  document.getElementById("accountEmail").textContent = email || "";
}

document.getElementById("showRegisterBtn").addEventListener("click", () => {
  document.getElementById("loginForm").classList.add("hidden");
  document.getElementById("showRegisterBtn").classList.add("hidden");
  document.getElementById("registerForm").classList.remove("hidden");
  document.getElementById("showLoginBtn").classList.remove("hidden");
  document.getElementById("authError").textContent = "";
});

document.getElementById("showLoginBtn").addEventListener("click", () => {
  document.getElementById("registerForm").classList.add("hidden");
  document.getElementById("showLoginBtn").classList.add("hidden");
  document.getElementById("loginForm").classList.remove("hidden");
  document.getElementById("showRegisterBtn").classList.remove("hidden");
  document.getElementById("authError").textContent = "";
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const email = document.getElementById("loginEmail").value.trim();
  const password = document.getElementById("loginPassword").value;
  const errorEl = document.getElementById("authError");
  errorEl.textContent = "";
  try {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || "Invalid email or password.");
    }
    const data = await res.json();
    await setTokens({ access_token: data.access_token, refresh_token: data.refresh_token, email });
    showMainScreen(email);
    loadHistory();
  } catch (err) {
    errorEl.textContent = err.message;
  }
});

document.getElementById("registerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const email = document.getElementById("registerEmail").value.trim();
  const password = document.getElementById("registerPassword").value;
  const errorEl = document.getElementById("authError");
  errorEl.textContent = "";
  try {
    const res = await fetch(`${API_BASE}/auth/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || "Could not create account.");
    }
    const loginRes = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await loginRes.json();
    await setTokens({ access_token: data.access_token, refresh_token: data.refresh_token, email });
    showMainScreen(email);
    loadHistory();
  } catch (err) {
    errorEl.textContent = err.message;
  }
});

document.getElementById("logoutBtn").addEventListener("click", async () => {
  await clearTokens();
  showAuthScreen();
});

// ---- sync all local history to the backend --------------------------------
function setSyncStatus(text, kind /* "" | "sync-error" | "sync-success" */) {
  const el = document.getElementById("syncStatus");
  el.textContent = text;
  el.className = "sync-status" + (kind ? ` ${kind}` : "");
}

function getAllLocalHistory() {
  return new Promise((resolve, reject) => {
    chrome.history.search(
      { text: "", startTime: 0, maxResults: MAX_HISTORY_ITEMS },
      (results) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        resolve(results);
      }
    );
  });
}

function toHistoryItem(chromeItem) {
  // Only http/https URLs validate against the backend's HttpUrl field --
  // chrome://, edge://, about:, file:// etc. all get skipped.
  if (!/^https?:\/\//i.test(chromeItem.url)) return null;
  if (!chromeItem.lastVisitTime) return null;

  return {
    url: chromeItem.url,
    title: (chromeItem.title || "").slice(0, 1000),
    visit_time: new Date(chromeItem.lastVisitTime).toISOString(),
    visit_count: Math.max(chromeItem.visitCount || 1, 1),
  };
}

function chunk(array, size) {
  const chunks = [];
  for (let i = 0; i < array.length; i += size) chunks.push(array.slice(i, i + size));
  return chunks;
}

document.getElementById("syncBtn").addEventListener("click", async () => {
  const btn = document.getElementById("syncBtn");
  btn.disabled = true;

  try {
    setSyncStatus("Reading local history…");
    const rawItems = await getAllLocalHistory();
    const items = rawItems.map(toHistoryItem).filter(Boolean);

    if (items.length === 0) {
      setSyncStatus("No syncable history found (only http/https pages are sent).", "sync-error");
      return;
    }

    const batches = chunk(items, SYNC_BATCH_SIZE);
    let sent = 0;

    for (let i = 0; i < batches.length; i++) {
      setSyncStatus(`Syncing batch ${i + 1} of ${batches.length} (${sent}/${items.length} sites)…`);
      await apiFetch("/history", {
        method: "POST",
        body: JSON.stringify({ items: batches[i] }),
      });
      sent += batches[i].length;
    }

    setSyncStatus(`Synced ${sent} sites to the backend.`, "sync-success");
  } catch (err) {
    setSyncStatus(`Sync failed: ${err.message}`, "sync-error");
  } finally {
    btn.disabled = false;
  }
});

// ---- history viewer (local, read-only display -- unchanged from Phase 1,
// just reads local chrome.history; not related to the backend sync above) --
const searchInput = document.getElementById("searchInput");
const rangeSelect = document.getElementById("rangeSelect");
const historyBody = document.getElementById("historyBody");
const statusEl = document.getElementById("status");
const countLabel = document.getElementById("countLabel");
const tableHeaders = document.querySelectorAll("th[data-sort]");

const VIEWER_MAX_RESULTS = 1000;

let allItems = [];
let sortKey = "lastVisitTime";
let sortDir = -1;

function daysToStartTime(days) {
  if (!days || Number(days) === 0) return 0;
  const ms = Number(days) * 24 * 60 * 60 * 1000;
  return Date.now() - ms;
}

function formatTime(ms) {
  if (!ms) return "—";
  const d = new Date(ms);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const datePart = sameDay
    ? "Today"
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const timePart = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return `${datePart}, ${timePart}`;
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function loadHistory() {
  statusEl.textContent = "Loading history...";
  historyBody.innerHTML = "";

  const startTime = daysToStartTime(rangeSelect.value);

  chrome.history.search(
    { text: "", startTime, maxResults: VIEWER_MAX_RESULTS },
    (results) => {
      if (chrome.runtime.lastError) {
        statusEl.textContent = `Error: ${chrome.runtime.lastError.message}`;
        return;
      }
      allItems = results.map((item) => ({
        id: item.id,
        title: item.title && item.title.trim() ? item.title : item.url,
        url: item.url,
        lastVisitTime: item.lastVisitTime || 0,
        visitCount: item.visitCount || 0,
      }));
      statusEl.textContent = "";
      render();
    }
  );
}

function getFiltered() {
  const q = searchInput.value.trim().toLowerCase();
  if (!q) return allItems;
  return allItems.filter(
    (item) => item.title.toLowerCase().includes(q) || item.url.toLowerCase().includes(q)
  );
}

function sortItems(items) {
  return [...items].sort((a, b) => {
    const av = a[sortKey];
    const bv = b[sortKey];
    if (typeof av === "string") return sortDir * av.localeCompare(bv);
    return sortDir * (av - bv);
  });
}

function render() {
  const filtered = sortItems(getFiltered());

  if (filtered.length === 0) {
    historyBody.innerHTML = `<tr class="empty-row"><td colspan="4">No history matches your filters.</td></tr>`;
    countLabel.textContent = "0 entries";
    return;
  }

  const rows = filtered
    .map((item) => {
      const safeTitle = escapeHtml(item.title);
      const safeUrl = escapeHtml(item.url);
      return `
        <tr>
          <td class="title-cell" title="${safeTitle}">${safeTitle}</td>
          <td class="url-cell" title="${safeUrl}"><a href="${safeUrl}" target="_blank" rel="noopener">${safeUrl}</a></td>
          <td class="time-cell">${formatTime(item.lastVisitTime)}</td>
          <td class="count-cell">${item.visitCount}</td>
        </tr>`;
    })
    .join("");

  historyBody.innerHTML = rows;
  countLabel.textContent = `${filtered.length} of ${allItems.length} entries`;
}

tableHeaders.forEach((th) => {
  th.addEventListener("click", () => {
    const key = th.dataset.sort;
    if (sortKey === key) {
      sortDir *= -1;
    } else {
      sortKey = key;
      sortDir = key === "title" || key === "url" ? 1 : -1;
    }
    render();
  });
});

searchInput.addEventListener("input", render);
rangeSelect.addEventListener("change", loadHistory);

// ---- boot ------------------------------------------------------------
document.addEventListener("DOMContentLoaded", async () => {
  const { access_token, email } = await getTokens();
  if (access_token) {
    showMainScreen(email);
    loadHistory();
  } else {
    showAuthScreen();
  }
});
