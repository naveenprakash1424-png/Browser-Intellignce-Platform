"""
Keyword/domain-based website categorization.

Deliberately simple (substring match on domain) for now -- good enough to
group history into buckets. A smarter classifier (title/content based) can
replace `categorize_url` later without touching anything that calls it.
"""

from urllib.parse import urlparse

CATEGORY_RULES: dict[str, str] = {
    # Technology / dev
    "github.com": "Technology",
    "stackoverflow.com": "Technology",
    "stackexchange.com": "Technology",
    "developer.mozilla.org": "Technology",
    "docs.python.org": "Technology",
    "npmjs.com": "Technology",
    "streamlit.io": "Technology",
    "render.com": "Technology",
    "webflow.com": "Technology",
    "vercel.com": "Technology",
    "netlify.com": "Technology",
    "codespaces": "Technology",
    # AI tools
    "anthropic.com": "AI Tools",
    "claude.ai": "AI Tools",
    "openai.com": "AI Tools",
    "chatgpt.com": "AI Tools",
    "gemini.google.com": "AI Tools",
    "bard.google.com": "AI Tools",
    "perplexity.ai": "AI Tools",
    "aistudio.google.com": "AI Tools",
    # Coding practice / competitive programming
    "hackerrank.com": "Coding Practice",
    "leetcode.com": "Coding Practice",
    "codechef.com": "Coding Practice",
    "codeforces.com": "Coding Practice",
    "geeksforgeeks.org": "Coding Practice",
    # Job search
    "indeed.com": "Job Search",
    "indeed.co": "Job Search",
    "naukri.com": "Job Search",
    "wellfound.com": "Job Search",
    "angel.co": "Job Search",
    "glassdoor.com": "Job Search",
    "monster.com": "Job Search",
    "monsterindia.com": "Job Search",
    "placementindia.com": "Job Search",
    "internshala.com": "Job Search",
    "simplyhired.com": "Job Search",
    "amazon.jobs": "Job Search",
    # Finance / trading
    "qxbroker.com": "Finance & Trading",
    "quotex": "Finance & Trading",
    "tradingview.com": "Finance & Trading",
    "binance.com": "Finance & Trading",
    "goodreturns.in": "Finance & Trading",
    # Email / productivity
    "gmail.com": "Email & Productivity",
    "mail.google.com": "Email & Productivity",
    "outlook.office.com": "Email & Productivity",
    "outlook.com": "Email & Productivity",
    "drive.google.com": "Email & Productivity",
    "docs.google.com": "Email & Productivity",
    # Education
    "wikipedia.org": "Education",
    "coursera.org": "Education",
    "udemy.com": "Education",
    "khanacademy.org": "Education",
    "edx.org": "Education",
    "nios.ac.in": "Education",
    # Shopping
    "amazon.": "Shopping",
    "flipkart.com": "Shopping",
    "ebay.com": "Shopping",
    "etsy.com": "Shopping",
    "myntra.com": "Shopping",
    # Social media
    "facebook.com": "Social Media",
    "twitter.com": "Social Media",
    "x.com": "Social Media",
    "instagram.com": "Social Media",
    "linkedin.com": "Social Media",
    "reddit.com": "Social Media",
    "threads.net": "Social Media",
    # Entertainment
    "youtube.com": "Entertainment",
    "netflix.com": "Entertainment",
    "spotify.com": "Entertainment",
    "twitch.tv": "Entertainment",
    "primevideo.com": "Entertainment",
    # News
    "news.google.com": "News",
    "bbc.": "News",
    "cnn.com": "News",
    "nytimes.com": "News",
    "reuters.com": "News",
    "theguardian.com": "News",
}

DEFAULT_CATEGORY = "Other"


def categorize_url(url: str) -> str:
    """Return a category label for a URL based on its domain."""
    try:
        domain = urlparse(url).netloc.lower()
    except ValueError:
        return DEFAULT_CATEGORY

    domain = domain.removeprefix("www.")

    for pattern, category in CATEGORY_RULES.items():
        if pattern in domain:
            return category

    return DEFAULT_CATEGORY