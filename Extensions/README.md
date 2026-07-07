# Browser Extension — Now Syncs to the Backend

The extension now signs in against your FastAPI backend and can push your entire local browsing history to `POST /history` in one click, plus still shows a local read-only history table.

## Files
- `manifest.json` — MV3 config: `history` (read local history) + `storage` (persist login tokens) permissions
- `popup.html` — sign-in/register gate, then the main view (sync button + history table)
- `popup.css` — popup styling
- `popup.js` — auth, full-history sync, and the local history viewer

## Before you use it
Your backend needs to be running (same as Phases 4-6):
```bash
redis-server
uvicorn app.main:app --reload --port 8000
celery -A app.celery_app worker --loglevel=info --pool=solo
```
`popup.js` points at `http://localhost:8000` by default — change the `API_BASE` constant at the top of the file if yours runs elsewhere.

## Load it
1. `chrome://extensions` (or `edge://extensions`)
2. Enable **Developer mode**
3. **Load unpacked** → select this folder
4. Click the extension icon to open the popup

## First use
1. **Register** (or sign in if you already have an account from testing via `/docs`) — same backend, same users table as the dashboard.
2. Once signed in, click **Sync all history to backend**.

## What the sync actually does
- Reads your entire local browsing history via `chrome.history.search({ startTime: 0, maxResults: 20000 })` — effectively "all time."
- Filters out anything that isn't `http://` or `https://` (so `chrome://`, `edge://`, `about:`, `file://` pages are skipped — the backend's `HttpUrl` validation would reject them anyway).
- Converts each entry to the shape `POST /history` expects:
  ```json
  { "url": "...", "title": "...", "visit_time": "2026-...Z", "visit_count": N }
  ```
- Sends it in batches of 200 (`SYNC_BATCH_SIZE` in `popup.js`) rather than one giant request, so a large history doesn't time out or hit a request-size limit.
- Shows live progress: *"Syncing batch 2 of 9 (400/1,743 sites)…"*
- On success: *"Synced 1,743 sites to the backend."*
- If your access token has expired mid-sync, it transparently refreshes once (via `/auth/refresh`) and keeps going — you shouldn't see an interruption for that specific case.

Re-running sync is safe — the backend's per-(user, url) upsert logic (from Phase 3/4) merges into existing rows instead of creating duplicates, so you can click **Sync** again anytime (e.g. after browsing more) and it'll just update counts/timestamps for anything already there and add anything new.

## What's still local-only
The **history table** at the bottom of the popup (search box, date-range filter, sortable columns) is unchanged from Phase 1 — it reads `chrome.history` directly and displays it, entirely separate from the sync feature. Syncing doesn't change what that table shows; it's just a one-way push to the backend.

## Known limitations
- **Manual sync only** — there's no automatic background sync yet (no `chrome.alarms` wiring). You have to open the popup and click the button. Adding a periodic auto-sync via `chrome.alarms` is a natural next step if you want "set and forget."
- **No incremental sync** — every click re-reads and re-sends your *entire* local history (up to `MAX_HISTORY_ITEMS`), not just what's new since the last sync. Harmless (upserts dedupe correctly) but wastes some bandwidth/requests on large histories. Could be optimized later by tracking the last-synced timestamp in `chrome.storage.local` and only sending items after it.
- **`MAX_HISTORY_ITEMS`** is capped at 20,000 as a safety limit — bump it in `popup.js` if you have more than that and want it all synced.
