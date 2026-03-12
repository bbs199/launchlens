"""
LaunchLens Scraper — Production Module
Accepts raw blurb text with embedded URLs.
Fetches pages, runs LLM extraction, returns structured field dict
ready to pre-populate the LaunchLens scoring form.

Used by app.py via the /scrape endpoint.
API key read from ANTHROPIC_API_KEY environment variable.
"""

import json
import re
import os
import urllib.request
import urllib.error
from urllib.parse import urlparse


# ─────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-20250514"
MAX_CHARS_PER_PAGE = 10000
REQUEST_TIMEOUT = 15

# Domains not worth fetching — gated, redirect-only, or no tokenomics data
SKIP_DOMAINS = [
    "docsend.com", "t.me", "twitter.com", "x.com", "discord.com",
    "discord.gg", "youtube.com", "medium.com", "mirror.xyz",
    "linktr.ee", "linktree.com", "instagram.com", "facebook.com",
    "reddit.com", "coingecko.com", "coinmarketcap.com",
]


# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────

def _get_api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY environment variable not set")
    return key


def _call_claude(prompt: str, system: str, max_tokens: int = 2000) -> str:
    payload = json.dumps({
        "model": MODEL,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": prompt}]
    }).encode()

    req = urllib.request.Request(
        ANTHROPIC_API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-api-key": _get_api_key(),
            "anthropic-version": "2023-06-01"
        }
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())
        return data["content"][0]["text"]


def _fetch_url(url: str) -> str | None:
    """Fetch URL, strip HTML tags, return plain text. None on failure."""
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; LaunchLens/1.0)"}
        )
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            # Strip scripts and styles
            raw = re.sub(r"<script[^>]*>.*?</script>", " ", raw, flags=re.DOTALL)
            raw = re.sub(r"<style[^>]*>.*?</style>", " ", raw, flags=re.DOTALL)
            # Strip all remaining tags
            raw = re.sub(r"<[^>]+>", " ", raw)
            # Collapse whitespace
            raw = re.sub(r"\s+", " ", raw).strip()
            return raw[:MAX_CHARS_PER_PAGE]
    except Exception:
        return None


def _is_fetchable(url: str) -> bool:
    """Return True if this URL is worth fetching for tokenomics data."""
    try:
        domain = urlparse(url).netloc.lower()
        return not any(skip in domain for skip in SKIP_DOMAINS)
    except Exception:
        return False


def _extract_urls(text: str) -> list[str]:
    """Pull all URLs from raw text, deduplicated, order preserved."""
    found = re.findall(r'https?://[^\s\)\]\>\"\,]+', text)
    seen = set()
    unique = []
    for u in found:
        if u not in seen:
            seen.add(u)
            unique.append(u)
    return unique


def _clean_json(raw: str) -> str:
    """Strip markdown fences if LLM wrapped output in them."""
    raw = re.sub(r"```json|```", "", raw).strip()
    return raw


# ─────────────────────────────────────────────────────────────
# EXTRACTION PASSES
# ─────────────────────────────────────────────────────────────

def _extract_from_blurb(blurb: str) -> dict:
    """
    First LLM pass — extract everything visible in the blurb itself.
    Captures: project name, ticker, narrative, chain, token utility,
    social links, and any tokenomics data explicitly stated.
    """
    system = (
        "You are a crypto project data extractor. "
        "Extract structured data from project descriptions. "
        "Return ONLY valid JSON. No preamble, no markdown fences, no explanation. "
        "Use null for any field not present."
    )

    prompt = f"""Extract the following fields from this crypto project blurb. Return only JSON.

{{
  "project_name": string,
  "ticker": string or null,
  "chain": string or null,
  "status": "pre_tge" | "tge_imminent" | "post_tge" | "listed" | null,
  "narrative": "1-2 sentence plain English summary of what the project does",
  "website_url": string or null,
  "docs_url": string or null,
  "twitter_url": string or null,
  "tge_date": string or null,
  "total_supply": number or null,
  "tge_fdv": number or null,
  "total_raised": number or null,
  "airdrop_mentioned": boolean,
  "airdrop_pct": number or null,
  "airdrop_earn_type": "real_usage" | "retroactive" | "exchange_users" | "points_farming" | "mixed" | null,
  "token_utility": {{
    "has_staking": boolean,
    "has_burns": boolean,
    "has_governance": boolean,
    "yield_source": "protocol_revenue" | "inflationary" | "mixed" | "unknown" | null,
    "notes": string or null
  }},
  "exchanges_mentioned": list of exchange names mentioned (e.g. ["Binance", "OKX"]) or []
}}

Blurb:
{blurb}"""

    try:
        raw = _call_claude(prompt, system, max_tokens=1500)
        return json.loads(_clean_json(raw))
    except Exception as e:
        return {"_blurb_error": str(e)}


def _extract_tokenomics_from_pages(content: str) -> dict:
    """
    Second LLM pass — extract hard tokenomics numbers from fetched page content.
    Conservative: only extract values explicitly stated in the content.
    """
    system = (
        "You are a crypto tokenomics extractor. "
        "Extract precise numerical tokenomics data from web page content. "
        "Return ONLY valid JSON. No preamble, no markdown fences, no explanation. "
        "Be conservative — only extract values explicitly stated. Use null if not found."
    )

    prompt = f"""Extract tokenomics data from this web page content. Return only JSON.

{{
  "ticker": string or null,
  "total_supply": number or null,
  "tge_fdv": number or null,
  "tge_date": string or null,
  "total_raised": number or null,
  "seed_valuation": number or null,
  "genuine_float_pct": number or null,
  "airdrop_pct": number or null,
  "airdrop_earn_type": "real_usage" | "retroactive" | "exchange_users" | "points_farming" | "mixed" | null,
  "team_allocation_pct": number or null,
  "team_cliff_months": number or null,
  "team_vest_months": number or null,
  "team_tge_unlock_pct": number or null,
  "investor_allocation_pct": number or null,
  "investor_cliff_months": number or null,
  "investor_vest_months": number or null,
  "investor_tge_unlock_pct": number or null,
  "seed_to_tge_markup": number or null,
  "phantom_supply": "none" | "minor" | "significant" | "major" | null,
  "unlock_schedule_tier": 0 | 1 | 2 | 3 | 4 | null,
  "raise_valuations_published": "yes" | "partial" | "no" | null,
  "vesting_schedules_published": "yes" | "partial" | "no" | null,
  "team_identities_published": "yes" | "partial" | "no" | null,
  "investor_names_published": "yes" | "partial" | "no" | null,
  "allocation_buckets": [
    {{"name": string, "pct": number, "tge_unlock_pct": number or null, "cliff_months": number or null, "vest_months": number or null}}
  ] or []
}}

unlock_schedule_tier guide:
0 = major bucket unlocks at TGE with no lock
1 = short cliffs under 3 months on major allocations
2 = cliffs 3-6 months
3 = majority locked 6+ months
4 = 12+ month cliffs across all major buckets

Page content:
{content}"""

    try:
        raw = _call_claude(prompt, system, max_tokens=3000)
        return json.loads(_clean_json(raw))
    except Exception as e:
        return {"_pages_error": str(e)}


# ─────────────────────────────────────────────────────────────
# MERGE
# ─────────────────────────────────────────────────────────────

# Fields where page data is more reliable than blurb data
TOKENOMICS_FIELDS = {
    "ticker", "total_supply", "tge_fdv", "tge_date", "total_raised",
    "seed_valuation", "genuine_float_pct", "airdrop_pct", "airdrop_earn_type",
    "team_cliff_months", "team_vest_months", "team_tge_unlock_pct",
    "investor_cliff_months", "investor_vest_months", "investor_tge_unlock_pct",
    "seed_to_tge_markup", "phantom_supply", "unlock_schedule_tier",
    "raise_valuations_published", "vesting_schedules_published",
    "team_identities_published", "investor_names_published",
    "allocation_buckets",
}

# All scored fields — used to report what was found vs missing
SCORED_FIELDS = [
    "genuine_float_pct",
    "seed_to_tge_markup",
    "total_raised",
    "team_cliff_months",
    "investor_cliff_months",
    "airdrop_pct",
    "zcb_as_float_pct",
]


def _merge(blurb_data: dict, page_data: dict, urls_fetched: list[str]) -> dict:
    """
    Merge blurb and page extractions.
    Page data wins for tokenomics fields (more structured, more reliable).
    Blurb data fills everything else.
    """
    merged = {}

    # Start with blurb data, skip nulls and internal error keys
    for k, v in blurb_data.items():
        if not k.startswith("_") and v is not None:
            merged[k] = v

    # Page data overrides for tokenomics fields
    for k, v in page_data.items():
        if not k.startswith("_") and v is not None:
            if k in TOKENOMICS_FIELDS:
                merged[k] = v
            elif k not in merged:
                merged[k] = v

    # Build extraction summary
    found = [f for f in SCORED_FIELDS if merged.get(f) is not None]
    missing = [f for f in SCORED_FIELDS if merged.get(f) is None]

    merged["_scrape_meta"] = {
        "urls_fetched": urls_fetched,
        "fields_found": found,
        "fields_missing": missing,
        "completeness_pct": round(len(found) / len(SCORED_FIELDS) * 100),
    }

    return merged


# ─────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ─────────────────────────────────────────────────────────────

def scrape(blurb: str) -> dict:
    """
    Full scrape pipeline. Accepts raw blurb text (with embedded URLs).
    Returns merged field dict ready to pre-populate LaunchLens form.

    Always returns a dict — never raises. Errors captured in _scrape_meta.
    """
    errors = []

    # Step 1 — extract URLs
    all_urls = _extract_urls(blurb)
    fetchable = [u for u in all_urls if _is_fetchable(u)]
    skipped = [u for u in all_urls if not _is_fetchable(u)]

    # Step 2 — LLM pass on blurb
    try:
        blurb_data = _extract_from_blurb(blurb)
    except Exception as e:
        blurb_data = {}
        errors.append(f"Blurb extraction failed: {e}")

    # Step 3 — fetch pages
    fetched_content = {}
    urls_fetched = []
    for url in fetchable:
        content = _fetch_url(url)
        if content:
            fetched_content[url] = content
            urls_fetched.append(url)

    # Step 4 — LLM pass on fetched content
    page_data = {}
    if fetched_content:
        combined = "\n\n---\n\n".join(
            f"SOURCE: {url}\n{content}"
            for url, content in fetched_content.items()
        )
        try:
            page_data = _extract_tokenomics_from_pages(combined)
        except Exception as e:
            errors.append(f"Page extraction failed: {e}")

    # Step 5 — merge
    merged = _merge(blurb_data, page_data, urls_fetched)

    # Attach any errors and skipped URLs to meta
    merged["_scrape_meta"]["skipped_urls"] = skipped
    merged["_scrape_meta"]["errors"] = errors

    return merged


# ─────────────────────────────────────────────────────────────
# FIELD MAPPING
# Maps scraper output keys → LaunchLens form field names
# Used by app.py to pre-populate the form
# ─────────────────────────────────────────────────────────────

FIELD_MAP = {
    "project_name":               "project_name",
    "ticker":                     "ticker",
    "chain":                      "chain",
    "status":                     "status",
    "tge_date":                   "tge_date",
    "tge_fdv":                    "tge_fdv",
    "total_raised":               "total_raised",
    "genuine_float_pct":          "genuine_float_pct",
    "unlock_schedule_tier":       "unlock_schedule_tier",
    "phantom_supply":             "phantom_supply",
    "airdrop_pct":                "airdrop_pct",
    "airdrop_earn_type":          "airdrop_earn_type",
    "seed_to_tge_markup":         "seed_to_tge_markup",
    "investor_cliff_months":      "investor_cliff_months",
    "investor_tge_unlock_pct":    "investor_tge_unlock_pct",
    "team_cliff_months":          "team_cliff_months",
    "team_vest_months":           "team_vest_months",
    "team_tge_unlock_pct":        "team_tge_unlock_pct",
    "raise_valuations_published": "raise_valuations_published",
    "vesting_schedules_published":"vesting_schedules_published",
    "team_identities_published":  "team_identities_published",
    "investor_names_published":   "investor_names_published",
}


def map_to_form_fields(scraped: dict) -> dict:
    """
    Convert scraper output to form-ready field dict.
    Only includes fields the form knows about.
    Strips internal _scrape_meta key.
    """
    form_fields = {}
    for scrape_key, form_key in FIELD_MAP.items():
        val = scraped.get(scrape_key)
        if val is not None:
            form_fields[form_key] = val

    # Handle token utility → form fields
    utility = scraped.get("token_utility", {})
    if utility:
        form_fields["_token_utility"] = utility

    # Pass through scrape meta for UI feedback
    form_fields["_scrape_meta"] = scraped.get("_scrape_meta", {})

    return form_fields
