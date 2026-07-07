# Phase 6 — Caching (Redis)

`GET /history`, `GET /analytics/stats`, and `GET /analytics/reports` are now cached in Redis. Reads hit Redis first; on a miss, they fall back to SQLite and populate the cache. Writes invalidate exactly the keys they affect.

## Folder structure
```
backend/
├── app/
│   ├── __init__.py
│   ├── main.py             # now checks/populates cache on the 3 GET endpoints
│   ├── cache.py             # NEW: Redis get/set/delete + key builders
│   ├── database.py
│   ├── models.py
│   ├── crud.py
│   ├── schemas.py
│   ├── security.py
│   ├── auth.py
│   ├── categorization.py
│   ├── celery_app.py
│   └── tasks.py             # now invalidates stats/reports cache after writing
├── requirements.txt          # unchanged -- redis was already added in Phase 5
└── README.md
```

No new dependencies and no DB schema change this phase — you don't need to delete `browser_intel.db` this time.

## What's cached, and for how long
| Endpoint | Cache key | TTL | Invalidated by |
|---|---|---|---|
| `GET /history?limit=N` | `cache:history:{user_id}:{N}` | 60s | `POST /history` (any new/updated item) |
| `GET /analytics/stats` | `cache:stats:{user_id}` | 60s | `calculate_stats_for_user` task completing |
| `GET /analytics/reports?limit=N` | `cache:reports:{user_id}:{N}` | 60s | `generate_report_for_user` task completing |

TTL is a safety net (in case something writes data through a path that forgets to invalidate); the explicit invalidation on writes is what actually keeps things fresh in practice.

## Fail-open by design
If Redis is down, `cache_get`/`cache_set`/`cache_delete*` catch `redis.exceptions.RedisError` and just no-op — every endpoint falls back to querying SQLite directly. The cache is a speed optimization, not a dependency; a Redis outage degrades performance, it doesn't break the API.

## Run it
Same four terminals as Phase 5 (Redis, API, Celery worker, optionally Celery Beat) — nothing new to start.
```bash
redis-server
uvicorn app.main:app --reload --port 8000
celery -A app.celery_app worker --loglevel=info --pool=solo
```

## How to actually verify caching is working
Log messages alone won't show it (this phase doesn't add cache-hit logging noise on purpose — add it yourself in `main.py` if you want to watch it live). Instead, verify via timing and via Redis directly.

**1. Watch keys appear in Redis**
```bash
redis-cli KEYS "cache:*"
```
Call `GET /analytics/stats` once in `/docs`, then re-run the command — you should see `cache:stats:<your_user_id>` appear.

**2. Confirm a cache hit skips the DB (timing test)**
- Call `GET /analytics/reports` twice in a row in `/docs`.
- First call: has to build the response from SQLite.
- Second call (within 60s): served from Redis. Response should visibly return faster once you have a non-trivial amount of data — with a handful of test rows the difference will be tiny, but the mechanism is the same regardless of data size.

**3. Confirm invalidation works**
```bash
# after calling GET /analytics/stats once (populates the cache)
redis-cli GET "cache:stats:<your_user_id>"   # should return JSON, not (nil)

# now trigger a fresh analysis
# POST /analysis/run in /docs, wait a couple seconds for the worker to finish

redis-cli GET "cache:stats:<your_user_id>"   # should be (nil) again -- invalidated
```
Call `GET /analytics/stats` again afterward — it repopulates with the new numbers.

**4. Confirm history invalidation**
```bash
redis-cli GET "cache:history:<your_user_id>:100"   # after a GET /history call, should have JSON
```
Then `POST /history` with any item, then re-check the same key — it should be `(nil)`, since `receive_history` calls `cache_delete_pattern` for that user's history keys on every write.

## Notes
- Cache values are stored as JSON strings (`json.dumps`/`json.loads` in `cache.py`), with a `_json_default` handler so `datetime`/`date` fields serialize cleanly.
- Keys are namespaced under `cache:` specifically so they never collide with Celery's own Redis keys (Celery uses the same Redis instance as its broker/result backend).
- `cache_delete_pattern` uses `SCAN` (not `KEYS`) internally via `redis-py`'s `scan_iter`, so it's safe to call even if a user has many cached limit-variants — it won't block Redis the way a naive `KEYS` + loop could on a large dataset.

---

# Phase 7 — LLM Day Summaries

`GET /analytics/day-summary?day=YYYY-MM-DD` returns a 1-2 sentence AI-generated overview of that day's browsing, using [OpenRouter](https://openrouter.ai) (free tier, no credit card). Generated on-demand (when the dashboard's "✨ AI overview" button is clicked for a given day) and cached in the `day_summaries` table — clicking again returns the cached version instantly; the button becomes "↻ Regenerate" to force a fresh call.

## Setup
1. Sign up at https://openrouter.ai (email or Google, no card needed)
2. Get a key from https://openrouter.ai/keys
```bash
export OPENROUTER_API_KEY=sk-or-...
```
Set it in whichever terminal runs `uvicorn` before starting the server. Without it, `GET /analytics/day-summary` returns a `502` with a clear error message rather than failing silently.

Install the new dependency:
```bash
pip install -r requirements.txt
```
(adds `requests` — OpenRouter's API is plain HTTP/OpenAI-compatible, no special SDK needed)

## How it works
1. Pulls that day's `HistoryEntry` rows (matched by `first_visit_time`, same as the Growth Timeline).
2. Builds a **compact digest** — grouped by domain, with visit counts, category, and up to 3 example titles per domain (`app/llm.py: build_day_digest`) — rather than sending every raw row. A day with 300 near-duplicate Indeed search pages collapses to one digest line, keeping the prompt small and cheap regardless of how noisy the raw history is.
3. Sends the digest to `openrouter/free` — OpenRouter's own auto-router, which picks a currently-available free model for you at zero cost. This means the integration keeps working even as individual free model IDs get added/retired over time.
4. Caches the result in `day_summaries` (unique per user+day) so the same day never triggers a repeat API call unless you explicitly click "Regenerate."

Override the model via the `DAY_SUMMARY_MODEL` env var if you'd rather pin a specific free model (e.g. `meta-llama/llama-3.3-70b-instruct:free`) instead of the auto-router — check https://openrouter.ai/models?max_price=0 for current options.

## Example
```bash
curl "http://localhost:8000/analytics/day-summary?day=2026-05-28" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```
```json
{
  "day": "2026-05-28",
  "summary": "You spent most of the day searching for Python developer roles on Indeed across Tamil Nadu and Bengaluru, with brief detours into resume-checking tools and HackerRank practice.",
  "model": "openrouter/free",
  "created_at": "2026-07-03T10:15:00Z",
  "cached": false
}
```
Calling it again with the same `day` returns instantly with `"cached": true` and no new API call. Add `&force=true` to regenerate.

## Notes
- `404` if there's no history at all for that day.
- `502` (not `500`) if the API key is missing or the OpenRouter call itself fails — distinguishes "our bug" from "can't reach the LLM."
- This endpoint is *not* wrapped in the Redis caching layer from Phase 6 — it has its own dedicated cache (the `day_summaries` table), since summaries should persist indefinitely, not expire on a TTL.
- OpenRouter's free tier is rate-limited (roughly 20 requests/minute, 200/day at time of writing) — plenty for personal dashboard use. If you hit a `502` mentioning rate limits, wait a bit and retry, or switch `DAY_SUMMARY_MODEL` to a specific free model if `openrouter/free` is temporarily routing to something overloaded.