// ---- config ----------------------------------------------------------
const API_BASE = "http://localhost:8000";

// ---- tiny state helpers (tokens persisted so a page refresh doesn't
// force a re-login every time) -----------------------------------------
const storage = {
  get access() { return localStorage.getItem("bi_access_token"); },
  set access(v) { v ? localStorage.setItem("bi_access_token", v) : localStorage.removeItem("bi_access_token"); },
  get refresh() { return localStorage.getItem("bi_refresh_token"); },
  set refresh(v) { v ? localStorage.setItem("bi_refresh_token", v) : localStorage.removeItem("bi_refresh_token"); },
};

function clearSession() {
  storage.access = null;
  storage.refresh = null;
}

// ---- fetch wrapper: attaches the bearer token, and transparently
// refreshes + retries once on a 401 before giving up -------------------
async function apiFetch(path, options = {}, _isRetry = false) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (storage.access) headers.Authorization = `Bearer ${storage.access}`;

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 401 && !_isRetry && storage.refresh) {
    const refreshed = await tryRefreshToken();
    if (refreshed) return apiFetch(path, options, true);
    showAuthScreen();
    throw new Error("Session expired. Please sign in again.");
  }

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch (_) { /* body wasn't JSON */ }
    throw new Error(detail || `Request failed (${res.status})`);
  }

  if (res.status === 204) return null;
  return res.json();
}

async function tryRefreshToken() {
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: storage.refresh }),
    });
    if (!res.ok) { clearSession(); return false; }
    const data = await res.json();
    storage.access = data.access_token;
    return true;
  } catch (_) {
    clearSession();
    return false;
  }
}

// ---- growth timeline (year -> month -> day, grouped by first_visit_time) --
let timelineEntries = [];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December"];

function topCategories(entries, n = 2) {
  const counts = {};
  entries.forEach((e) => {
    const c = e.category || "Other";
    counts[c] = (counts[c] || 0) + 1;
  });
  return Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, n).map(([c]) => c);
}

function formatTreeDate(isoDateStr) {
  const [y, m, d] = isoDateStr.split("-");
  return `${d}-${m}-${y}`;
}

function escapeAttr(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;");
}

function groupByDomain(entries) {
  // Sites like Indeed/Naukri generate a slightly different page title on
  // almost every visit ("25 jobs...", "50 jobs...", "1,000 jobs..."), so
  // deduping by exact title barely collapses anything. Grouping by domain
  // instead turns dozens of near-duplicate rows into one readable line.
  const groups = {};
  entries.forEach((e) => {
    const domain = domainOf(e.url);
    if (!groups[domain]) {
      groups[domain] = { domain, category: e.category || "Other", count: 0, titles: new Set() };
    }
    groups[domain].count += 1;
    if (e.title) groups[domain].titles.add(e.title);
  });
  return Object.values(groups).sort((a, b) => b.count - a.count);
}

function buildTimeline(entries) {
  const years = {};
  entries.forEach((e) => {
    if (!e.first_visit_time) return;
    const d = new Date(e.first_visit_time);
    const y = d.getFullYear();
    const m = d.getMonth();
    const dayKey = d.toISOString().slice(0, 10); // YYYY-MM-DD, sorts correctly as a string
    years[y] ??= { months: {} };
    years[y].months[m] ??= { days: {} };
    years[y].months[m].days[dayKey] ??= [];
    years[y].months[m].days[dayKey].push(e);
  });
  return years;
}

function renderTimeline(entries) {
  const container = document.getElementById("timelineTree");
  timelineEntries = entries;

  if (!entries.length) {
    container.innerHTML = '<p class="empty-state">No history yet.</p>';
    return;
  }

  const years = buildTimeline(entries);
  const yearKeys = Object.keys(years).sort((a, b) => a - b); // oldest first: trace growth from the start

  container.innerHTML = yearKeys
    .map((y, yIdx) => {
      const monthsObj = years[y].months;
      const monthKeys = Object.keys(monthsObj).sort((a, b) => a - b);
      const yearAllEntries = monthKeys.flatMap((mk) => Object.values(monthsObj[mk].days).flat());
      const yearTags = topCategories(yearAllEntries, 3).join(", ");

      const monthsHtml = monthKeys
        .map((mk) => {
          const daysObj = monthsObj[mk].days;
          const dayKeys = Object.keys(daysObj).sort();
          const monthAllEntries = dayKeys.flatMap((dk) => daysObj[dk]);
          const monthTags = topCategories(monthAllEntries, 2).join(", ");

          const daysHtml = dayKeys
            .map((dk) => {
              const domainGroups = groupByDomain(daysObj[dk]);
              const shown = domainGroups.slice(0, 8);
              const overflowCount = domainGroups.length - shown.length;

              const itemsText = shown
                .map((g) => {
                  const countLabel = g.count > 1 ? ` ×${g.count}` : "";
                  const tooltip = [...g.titles].slice(0, 5).join(" • ");
                  return `<span class="tree-domain" title="${escapeAttr(tooltip)}">${g.domain}${countLabel} <span class="tree-domain-cat">(${g.category})</span></span>`;
                })
                .join(", ");

              const overflowText = overflowCount > 0 ? `, +${overflowCount} more` : "";

              return `
                <li data-day="${dk}">
                  <div class="tree-day-row">
                    <span class="tree-date">${formatTreeDate(dk)}</span>
                    <span class="tree-day-items">${itemsText}${overflowText}</span>
                    <button type="button" class="ai-summary-btn" data-day="${dk}">✨ AI overview</button>
                  </div>
                  <div class="ai-summary-text hidden" id="ai-summary-${dk}"></div>
                </li>`;
            })
            .join("");

          return `
            <details class="tree-month">
              <summary>${MONTH_NAMES[mk]}${monthTags ? ` <span class="tree-tags">— ${monthTags}</span>` : ""}</summary>
              <ul class="tree-days">${daysHtml}</ul>
            </details>`;
        })
        .join("");

      return `
        <details class="tree-year" ${yIdx === yearKeys.length - 1 ? "open" : ""}>
          <summary>${y}${yearTags ? ` <span class="tree-tags">— ${yearTags}</span>` : ""}</summary>
          <div class="tree-children">${monthsHtml}</div>
        </details>`;
    })
    .join("");
}

let toastTimer;
function showToast(message, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.toggle("toast-error", isError);
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3500);
}

// ---- auth screen wiring -------------------------------------------------
function showAuthScreen() {
  clearSession();
  document.getElementById("authScreen").classList.remove("hidden");
  document.getElementById("dashboard").classList.add("hidden");
}

function showDashboard() {
  document.getElementById("authScreen").classList.add("hidden");
  document.getElementById("dashboard").classList.remove("hidden");
}

document.getElementById("apiBaseLabel").textContent = API_BASE;

document.querySelectorAll(".auth-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".auth-tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const isLogin = tab.dataset.tab === "login";
    document.getElementById("loginForm").classList.toggle("hidden", !isLogin);
    document.getElementById("registerForm").classList.toggle("hidden", isLogin);
  });
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const email = document.getElementById("loginEmail").value.trim();
  const password = document.getElementById("loginPassword").value;
  const errorEl = document.getElementById("loginError");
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
    storage.access = data.access_token;
    storage.refresh = data.refresh_token;
    await initDashboard();
  } catch (err) {
    errorEl.textContent = err.message;
  }
});

document.getElementById("registerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const email = document.getElementById("registerEmail").value.trim();
  const password = document.getElementById("registerPassword").value;
  const errorEl = document.getElementById("registerError");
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
    // auto-login right after registering
    const loginRes = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await loginRes.json();
    storage.access = data.access_token;
    storage.refresh = data.refresh_token;
    await initDashboard();
  } catch (err) {
    errorEl.textContent = err.message;
  }
});

document.getElementById("logoutBtn").addEventListener("click", showAuthScreen);

document.getElementById("refreshBtn").addEventListener("click", () => loadAll(true));

document.getElementById("analyzeBtn").addEventListener("click", async () => {
  const btn = document.getElementById("analyzeBtn");
  btn.disabled = true;
  btn.textContent = "Queuing…";
  try {
    await apiFetch("/analysis/run", { method: "POST" });
    showToast("Analysis queued — refreshing in a few seconds…");
    setTimeout(() => loadAll(true), 3000);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Run analysis";
  }
});

// ---- overview panel ("a profile built from your whole history") --------
document.getElementById("overviewBtn").addEventListener("click", async () => {
  const btn = document.getElementById("overviewBtn");
  const textEl = document.getElementById("overviewText");
  const alreadyGenerated = btn.dataset.generated === "true";

  btn.disabled = true;
  btn.textContent = alreadyGenerated ? "Regenerating…" : "Generating…";

  try {
    const query = alreadyGenerated ? "?force=true" : "";
    const result = await apiFetch(`/analytics/overview${query}`);
    textEl.innerHTML = `${result.overview}` +
      (result.generated_at ? `<span class="overview-meta">Generated ${formatDateTime(result.generated_at)}</span>` : "");
    textEl.classList.remove("hidden", "overview-error");
    btn.textContent = "↻ Regenerate overview";
    btn.dataset.generated = "true";
  } catch (err) {
    textEl.textContent = `Couldn't generate overview: ${err.message}`;
    textEl.classList.remove("hidden");
    textEl.classList.add("overview-error");
    btn.textContent = alreadyGenerated ? "↻ Regenerate overview" : "✨ Generate overview";
  } finally {
    btn.disabled = false;
  }
});

// ---- rendering -----------------------------------------------------------
function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) +
    ", " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function domainOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); }
  catch (_) { return url; }
}

function renderStats(stats) {
  document.getElementById("statSites").textContent = stats.total_sites ?? 0;
  document.getElementById("statVisits").textContent = stats.total_visits ?? 0;
  document.getElementById("statTopCategory").textContent = stats.top_category || "—";
  document.getElementById("statLastAnalyzed").textContent = formatDateTime(stats.last_analyzed_at);
  renderCategoryBars(stats.category_breakdown || {});
  renderTrending(stats.trending_categories || []);
}

function renderCategoryBars(breakdown) {
  const container = document.getElementById("categoryBars");
  const entries = Object.entries(breakdown);
  if (entries.length === 0) {
    container.innerHTML = '<p class="empty-state">No categorized activity yet. Post some history, then run analysis.</p>';
    return;
  }
  const max = Math.max(...entries.map(([, count]) => count));
  container.innerHTML = entries
    .map(([category, count]) => `
      <div class="category-bar-row">
        <span class="category-bar-label" title="${category}">${category}</span>
        <div class="category-bar-track">
          <div class="category-bar-fill" style="width:${max ? (count / max) * 100 : 0}%"></div>
        </div>
        <span class="category-bar-count">${count}</span>
      </div>`)
    .join("");
}

function renderTrending(categories) {
  const container = document.getElementById("trendingChips");
  if (!categories.length) {
    container.innerHTML = '<p class="empty-state">Nothing trending yet.</p>';
    return;
  }
  container.innerHTML = categories.map((c) => `<span class="chip">${c}</span>`).join("");
}

// ---- interest waves chart (category volume by week, Chart.js) ----------
let wavesChartInstance = null;
const WAVE_PALETTE = ["#B8752B", "#1F7A6C", "#D9A868", "#C13F3F", "#756E5C", "#8C6DAB"];

function renderWavesChart(waves) {
  const canvas = document.getElementById("wavesChart");
  const emptyEl = document.getElementById("wavesEmpty");
  const weeks = (waves && waves.weeks) || [];
  const categories = (waves && waves.categories) || {};
  const hasData = weeks.length > 0 && Object.keys(categories).length > 0;

  if (wavesChartInstance) {
    wavesChartInstance.destroy();
    wavesChartInstance = null;
  }

  if (!hasData) {
    canvas.classList.add("hidden");
    emptyEl.classList.remove("hidden");
    return;
  }

  canvas.classList.remove("hidden");
  emptyEl.classList.add("hidden");

  const datasets = Object.entries(categories).map(([name, values], i) => {
    const color = WAVE_PALETTE[i % WAVE_PALETTE.length];
    return {
      label: name,
      data: values,
      borderColor: color,
      backgroundColor: `${color}33`,
      fill: true,
      tension: 0.35,
      pointRadius: 0,
    };
  });

  wavesChartInstance = new Chart(canvas, {
    type: "line",
    data: { labels: weeks, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } } },
      scales: {
        x: { grid: { display: false } },
        y: { beginAtZero: true, stacked: true },
      },
    },
  });
}

async function loadWavesChart() {
  try {
    // NOTE: assumed contract — { weeks: ["2026-01-05", ...], categories: { "News": [1,2,3], ... } }
    // Adjust the path/shape here if the backend's actual endpoint differs.
    const waves = await apiFetch("/analytics/interest-waves");
    renderWavesChart(waves);
  } catch (err) {
    renderWavesChart(null);
    showToast(`Couldn't load interest waves: ${err.message}`, true);
  }
}

document.getElementById("timelineTree").addEventListener("click", async (e) => {
  const btn = e.target.closest(".ai-summary-btn");
  if (!btn) return;

  const day = btn.dataset.day;
  const textEl = document.getElementById(`ai-summary-${day}`);
  const alreadyGenerated = btn.dataset.generated === "true";

  btn.disabled = true;
  btn.textContent = "Thinking…";

  try {
    const query = alreadyGenerated ? `day=${day}&force=true` : `day=${day}`;
    const result = await apiFetch(`/analytics/day-summary?${query}`);
    textEl.textContent = result.summary;
    textEl.classList.remove("hidden", "ai-summary-error");
    btn.textContent = "↻ Regenerate";
    btn.dataset.generated = "true";
  } catch (err) {
    textEl.textContent = `Couldn't generate a summary: ${err.message}`;
    textEl.classList.remove("hidden");
    textEl.classList.add("ai-summary-error");
    btn.textContent = "✨ AI overview";
  } finally {
    btn.disabled = false;
  }
});

// ---- orchestration ---------------------------------------------------
async function loadAll(showRefreshToast = false) {
  try {
    const [me, stats, timelineData] = await Promise.all([
      apiFetch("/auth/me"),
      apiFetch("/analytics/stats"),
      apiFetch("/history?limit=3000"), // powers the growth timeline
    ]);
    document.getElementById("userEmail").textContent = me.email;
    renderStats(stats);
    renderTimeline(timelineData);
    loadWavesChart(); // fetched separately so a missing/broken endpoint doesn't block the rest of the dashboard
    if (showRefreshToast) showToast("Dashboard refreshed.");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function initDashboard() {
  showDashboard();
  await loadAll();
}

// ---- boot --------------------------------------------------------------
if (storage.access) {
  initDashboard().catch(() => showAuthScreen());
} else {
  showAuthScreen();
}