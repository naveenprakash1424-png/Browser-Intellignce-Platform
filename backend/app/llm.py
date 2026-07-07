import os
from collections import Counter, defaultdict
from urllib.parse import urlparse

import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# OpenRouter's free-model catalog changes often (models get added/removed
# from the free tier without notice). Rather than depend on one hardcoded
# slug, we try a short list in order and fall back automatically if one is
# unavailable (404) or currently overloaded (429). If DAY_SUMMARY_MODEL is
# set, it's tried first; otherwise this list is used as-is.
FALLBACK_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "openai/gpt-oss-20b:free",
    "google/gemma-3-27b-it:free",
    "nvidia/nemotron-nano-9b-v2:free",
]

_configured_model = os.environ.get("DAY_SUMMARY_MODEL")
MODEL_CANDIDATES = (
    [_configured_model] + [m for m in FALLBACK_MODELS if m != _configured_model]
    if _configured_model
    else FALLBACK_MODELS
)

DAY_SYSTEM_PROMPT = (
    "You summarize a single day of someone's own browsing history for their "
    "personal dashboard. You are given a compact digest (domains, visit "
    "counts, categories, and a few example page titles per domain) -- not "
    "full page content. Write exactly 1-2 sentences, second person ('You "
    "spent...', 'You focused on...'), factual and neutral, no advice or "
    "judgment, no preamble. If the day is dominated by one clear activity "
    "(e.g. job searching, a specific coding topic), name it specifically "
    "rather than being vague."
)

OVERVIEW_SYSTEM_PROMPT = (
    "You write a short overall profile of someone based on their entire "
    "browsing history, for their own personal dashboard. You are given a "
    "digest: the date range covered, a breakdown of visit counts by "
    "category, and the most-visited domains with a few example page "
    "titles each -- not full page content. Write 3-5 sentences, second "
    "person ('You've been...', 'Your browsing shows...'), factual and "
    "neutral, no advice or judgment, no preamble. Identify their main "
    "focus or goal if one is evident (e.g. job hunting in a specific "
    "field, learning a specific skill, a recurring hobby), name specific "
    "topics/technologies/platforms rather than being vague, and mention "
    "how that focus has evolved over the covered period if the data "
    "suggests a shift."
)


def _domain_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except ValueError:
        return url


def _group_by_domain(entries: list, max_titles_per_domain: int) -> dict:
    groups: dict[str, dict] = defaultdict(lambda: {"count": 0, "category": "Other", "titles": []})
    for e in entries:
        domain = _domain_of(e.url)
        g = groups[domain]
        g["count"] += 1
        g["category"] = e.category or "Other"
        if e.title and len(g["titles"]) < max_titles_per_domain and e.title not in g["titles"]:
            g["titles"].append(e.title)
    return groups


def build_day_digest(entries: list, max_domains: int = 15, max_titles_per_domain: int = 3) -> str:
    """
    Compact text digest of a day's HistoryEntry rows, grouped by domain.
    Deliberately not raw titles/URLs for every row -- a day can have
    hundreds of near-duplicate rows (e.g. 50 Indeed search result pages),
    which would bloat the prompt for no summarization benefit.
    """
    groups = _group_by_domain(entries, max_titles_per_domain)
    ranked = sorted(groups.items(), key=lambda kv: kv[1]["count"], reverse=True)[:max_domains]

    lines = []
    for domain, g in ranked:
        titles_str = "; ".join(g["titles"]) if g["titles"] else ""
        lines.append(f"- {domain} ({g['category']}, {g['count']} visits): {titles_str}")

    return "\n".join(lines)


def build_overview_digest(entries: list, max_domains: int = 25, max_titles_per_domain: int = 2) -> str:
    """
    Digest covering a user's *entire* history: date range, category
    totals, and top domains -- gives the LLM enough structure to describe
    an overall focus/profile rather than a single day's activity.
    """
    if not entries:
        return ""

    first_seen = min(e.first_visit_time for e in entries)
    last_seen = max(e.last_visit_time for e in entries)

    category_totals: Counter = Counter()
    for e in entries:
        category_totals[e.category or "Other"] += e.visit_count
    category_lines = [f"- {cat}: {count} visits" for cat, count in category_totals.most_common()]

    groups = _group_by_domain(entries, max_titles_per_domain)
    ranked = sorted(groups.items(), key=lambda kv: kv[1]["count"], reverse=True)[:max_domains]
    domain_lines = []
    for domain, g in ranked:
        titles_str = "; ".join(g["titles"]) if g["titles"] else ""
        domain_lines.append(f"- {domain} ({g['category']}, {g['count']} visits): {titles_str}")

    return (
        f"Date range: {first_seen.date()} to {last_seen.date()}\n\n"
        f"Visits by category:\n" + "\n".join(category_lines) + "\n\n"
        f"Top domains:\n" + "\n".join(domain_lines)
    )


def _call_openrouter(model: str, api_key: str, system_prompt: str, user_content: str, max_tokens: int) -> str:
    """Makes one request to OpenRouter for a specific model. Returns the
    response text, or raises RuntimeError on any failure (caller decides
    whether to try the next fallback model or give up)."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Title": "Personal Browser Intelligence Platform",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.4,
    }

    try:
        response = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
    except requests.HTTPError as exc:
        try:
            detail = exc.response.json()
        except ValueError:
            detail = exc.response.text
        raise RuntimeError(f"{exc.response.status_code}: {detail}") from exc
    except requests.RequestException as exc:
        raise RuntimeError(str(exc)) from exc

    data = response.json()
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"Unexpected response shape: {data}")

    content = message.get("content")
    if not content:
        raise RuntimeError("Model returned an empty response")

    return content.strip()


def _generate_with_fallback(system_prompt: str, user_content: str, max_tokens: int) -> tuple[str, str]:
    """Shared retry loop: tries each model in MODEL_CANDIDATES in order,
    falling back to the next one if a model is unavailable, rate-limited,
    or returns something unusable."""
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set on the backend. Get a free key at "
            "https://openrouter.ai/keys and set it as an environment "
            "variable before requesting AI summaries."
        )

    errors = []
    for model in MODEL_CANDIDATES:
        try:
            text = _call_openrouter(model, api_key, system_prompt, user_content, max_tokens)
            return text, model
        except RuntimeError as exc:
            errors.append(f"{model} -> {exc}")
            continue

    raise RuntimeError("All free models failed. Tried: " + " | ".join(errors))


def generate_day_summary(entries: list) -> tuple[str, str]:
    """Returns (summary_text, model_used) for a single day's entries."""
    digest = build_day_digest(entries)
    if not digest:
        return "No browsing activity recorded for this day.", MODEL_CANDIDATES[0]
    return _generate_with_fallback(DAY_SYSTEM_PROMPT, digest, max_tokens=150)


def generate_user_overview(entries: list) -> tuple[str, str]:
    """Returns (overview_text, model_used) covering a user's entire history."""
    digest = build_overview_digest(entries)
    if not digest:
        return "No browsing history recorded yet.", MODEL_CANDIDATES[0]
    return _generate_with_fallback(OVERVIEW_SYSTEM_PROMPT, digest, max_tokens=250)