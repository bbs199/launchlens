"""
LaunchLens — Analyst Report Generator
Generates a plain English analyst report from scoring data and project inputs.
Cached in the scores table alongside the score result.

Report sections:
  1. Verdict         — one paragraph summary, plain English, no jargon
  2. Narrative       — what is this project, is the narrative good/bad, in season or not
  3. Supply Story    — what actually happens at TGE, 6mo, 12mo — who sells when
  4. Key Risk        — the single most likely reason this fails
  5. What Would Make This Better — specific things that would improve the score
"""

import json
import urllib.request
import os


ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-20250514"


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
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read())
        return data["content"][0]["text"]


# ─────────────────────────────────────────────────────────────
# NARRATIVE CONTEXT
# Known narratives and their current market status.
# Updated manually until v2 live data pipeline exists.
# ─────────────────────────────────────────────────────────────

NARRATIVE_CONTEXT = {
    "ai": {
        "status": "fading",
        "notes": "AI narrative peaked in early 2025. Market has seen dozens of AI agent and AI infrastructure tokens launch, many of which have significantly underperformed post-TGE. The category still attracts attention but buyers are more selective. A genuinely differentiated AI application with real usage can still perform — a generic AI label on a DeFi protocol will not."
    },
    "defi": {
        "status": "neutral",
        "notes": "DeFi as a category is mature. Novel DeFi primitives still attract capital but me-too AMMs and lending protocols face an overcrowded market. Real yield (protocol revenue distributed to holders) is increasingly the differentiator."
    },
    "l2": {
        "status": "oversaturated",
        "notes": "The L2 narrative is severely oversaturated as of early 2026. Dozens of EVM-compatible L2s have launched, most with minimal real usage and significant token unlock pressure. A new L2 needs a compelling differentiation story and committed ecosystem to stand out."
    },
    "gaming": {
        "status": "early_recovery",
        "notes": "Web3 gaming had a brutal 2023-2024. The narrative is showing early signs of recovery in 2026 with more sustainable tokenomics models (play-and-earn rather than play-to-earn) but retail trust is still damaged from prior cycles."
    },
    "depin": {
        "status": "gaining",
        "notes": "DePIN (Decentralised Physical Infrastructure Networks) is one of the stronger narratives heading into 2026. Real-world utility, verifiable demand, and token mechanics that align infrastructure providers with protocol growth. Quality projects in this space are attracting genuine institutional interest."
    },
    "privacy": {
        "status": "neutral",
        "notes": "Privacy as a narrative has historically struggled to achieve sustained retail interest despite genuine technical merit. Regulatory uncertainty around privacy coins and protocols creates headwinds. Institutional demand for compliant privacy solutions exists but is a different buyer profile from retail."
    },
    "rwa": {
        "status": "gaining",
        "notes": "Real World Assets tokenisation is gaining institutional traction in 2026. BlackRock, Franklin Templeton and others have legitimised the category. However most retail-facing RWA tokens have underperformed — the institutional money is going to permissioned products, not public tokens."
    },
    "meme": {
        "status": "cyclical",
        "notes": "Memecoins remain the highest risk/reward category. No fundamentals to score — pure narrative, community strength, and timing. Supply structure matters even more here since there are no product metrics to fall back on."
    },
    "infra": {
        "status": "neutral",
        "notes": "Infrastructure plays (oracles, bridges, indexers, data availability) have strong fundamental cases but often lack retail excitement. Tend to perform well in bull markets when everything rises, underperform in sideways markets when retail chases higher-beta narratives."
    },
}


def _detect_narrative(project_data: dict, narrative_hint: str = None) -> tuple[str, dict]:
    """
    Detect the project's narrative category from available data.
    Returns (category_key, context_dict).
    """
    if narrative_hint:
        hint_lower = narrative_hint.lower()
        for key in NARRATIVE_CONTEXT:
            if key in hint_lower:
                return key, NARRATIVE_CONTEXT[key]

    # Try to infer from project name, narrative field, token utility
    text = " ".join([
        str(project_data.get("project_name", "")),
        str(project_data.get("narrative", "")),
        str(project_data.get("ticker", "")),
    ]).lower()

    if any(w in text for w in ["privacy", "zero-knowledge", "zero knowledge", "zk proof", "anon", "shield"]):
        return "privacy", NARRATIVE_CONTEXT["privacy"]
    if any(w in text for w in ["depin", "physical infrastructure", "decentralised physical"]):
        return "depin", NARRATIVE_CONTEXT["depin"]
    if any(w in text for w in ["layer 2", " l2 ", "rollup", "optimistic", "zk rollup"]):
        return "l2", NARRATIVE_CONTEXT["l2"]
    if any(w in text for w in ["rwa", "real world asset", "tokenised asset", "treasury bond"]):
        return "rwa", NARRATIVE_CONTEXT["rwa"]
    if any(w in text for w in ["game", "gaming", "play-to-earn", "play to earn", "metaverse"]):
        return "gaming", NARRATIVE_CONTEXT["gaming"]
    if any(w in text for w in ["meme", "pepe", "doge", "shib", "bonk"]):
        return "meme", NARRATIVE_CONTEXT["meme"]
    if any(w in text for w in ["defi", "swap", "lending", "yield", "amm", " dex "]):
        return "defi", NARRATIVE_CONTEXT["defi"]
    if any(w in text for w in ["ai agent", "ai-powered", "artificial intelligence", "machine learning", "llm", "large language"]):
        return "ai", NARRATIVE_CONTEXT["ai"]

    return "infra", NARRATIVE_CONTEXT["infra"]


# ─────────────────────────────────────────────────────────────
# REPORT GENERATION
# ─────────────────────────────────────────────────────────────

def generate_report(project_data: dict, score_result: dict) -> dict:
    """
    Generate full analyst report from project data and score result.
    Returns dict with sections: verdict, narrative, supply_story, key_risk, improvements.
    Cached — call once per score, store result.
    """

    narrative_key, narrative_ctx = _detect_narrative(project_data)

    # Build a rich context block for the LLM
    context = _build_context(project_data, score_result, narrative_key, narrative_ctx)

    system = """You are a senior crypto fund analyst writing internal research notes.
Your job is to give honest, direct, useful analysis — not marketing copy.
You write like a smart, experienced investor who has seen hundreds of launches.
You are not afraid to be negative. You call things what they are.
You never use phrases like 'it's worth noting', 'importantly', 'it is crucial', 'leverage', or 'ecosystem'.
Write in plain English. Short sentences. No bullet points — only prose paragraphs.
Return ONLY a JSON object with the exact keys specified. No preamble, no markdown fences."""

    prompt = f"""Write an analyst report for this crypto project based on the scoring data provided.

PROJECT AND SCORE DATA:
{context}

Return a JSON object with exactly these keys:

{{
  "verdict": "2-3 sentence plain English verdict. What is this project, what did it score, and what does that mean for a potential investor in one honest paragraph. Lead with the score grade and what it means practically.",

  "narrative_assessment": "2-3 sentences. Is this a good narrative right now? Is it in season, oversaturated, or emerging? What does the market currently think of projects in this category? Be specific — reference what has happened to similar projects recently if relevant.",

  "supply_story": "3-4 sentences walking through what actually happens to the token supply over time. Start at TGE — who has tokens, how much, what is their incentive. Then 6 months, then 12 months. Make it concrete — if VCs have a 6 month cliff and 40x markup, say what that means in plain English.",

  "key_risk": "1-2 sentences identifying the single most likely reason this investment fails. Be specific — not generic risk warnings. What is the structural weak point in this particular project.",

  "what_would_make_this_better": "2-3 sentences on specific things that would improve confidence in this project — not generic advice. Based on what is actually missing or weak in this project's data."
}}"""

    try:
        raw = _call_claude(prompt, system, max_tokens=2000)
        # Strip any accidental markdown fences
        import re
        raw = re.sub(r"```json|```", "", raw).strip()
        report = json.loads(raw)
        report["narrative_category"] = narrative_key
        report["narrative_status"] = narrative_ctx["status"]
        report["_generated"] = True
        return report
    except Exception as e:
        return {
            "verdict": f"Report generation failed: {e}",
            "narrative_assessment": "",
            "supply_story": "",
            "key_risk": "",
            "what_would_make_this_better": "",
            "narrative_category": narrative_key,
            "narrative_status": narrative_ctx["status"],
            "_generated": False,
            "_error": str(e),
        }


def _build_context(project_data: dict, score_result: dict, narrative_key: str, narrative_ctx: dict) -> str:
    """Build a rich text context block from all available data."""

    def fmt_usd(val):
        if val is None:
            return "Unknown"
        v = float(val)
        if v >= 1e9: return f"${v/1e9:.2f}B"
        if v >= 1e6: return f"${v/1e6:.1f}M"
        if v >= 1e3: return f"${v/1e3:.0f}K"
        return f"${v:.0f}"

    def get(key, default="Unknown"):
        val = project_data.get(key)
        return val if val is not None else default

    # Score summary
    lines = [
        f"PROJECT: {get('project_name')} ({get('ticker')})",
        f"CHAIN: {get('chain')}",
        f"STATUS: {get('status')}",
        f"TGE FDV: {fmt_usd(project_data.get('tge_fdv'))}",
        f"TOTAL RAISED: {fmt_usd(project_data.get('total_raised'))}",
        "",
        f"SCORE: {score_result.get('final_score')}/100 — Grade {score_result.get('grade')}",
        f"CONFIDENCE: {score_result.get('confidence')}",
        "",
        "CATEGORY SCORES:",
        f"  Supply Structure:        {score_result.get('supply', {}).get('points', '?')}/30",
        f"  Zero Cost Basis:         {score_result.get('zcb', {}).get('points', '?')}/25",
        f"  Markup Chain:            {score_result.get('markup', {}).get('points', '?')}/25",
        f"  Team & Investors:        {score_result.get('team', {}).get('points', '?')}/12",
        f"  Transparency:            {score_result.get('transparency', {}).get('points', '?')}/8",
        f"  Exchange Adj:            {score_result.get('exchange', {}).get('adjustment', 0):+d}",
        "",
        "SUPPLY DATA:",
        f"  Genuine float at TGE:    {get('genuine_float_pct', 'Unknown')}%",
        f"  Phantom supply:          {get('phantom_supply', 'Unknown')}",
        f"  Airdrop % of supply:     {get('airdrop_pct', 'Unknown')}%",
        f"  Airdrop earn type:       {get('airdrop_earn_type', 'Unknown')}",
        f"  ZCB as % of float:       {get('zcb_as_float_pct', 'Unknown')}%",
        "",
        "MARKUP CHAIN:",
        f"  Seed to TGE markup:      {get('seed_to_tge_markup', 'Unknown')}x",
        f"  Investor cliff:          {get('investor_cliff_months', 'Unknown')} months",
        f"  Investor TGE unlock:     {get('investor_tge_unlock_pct', 0)}%",
        "",
        "TEAM:",
        f"  Team cliff:              {get('team_cliff_months', 'Unknown')} months",
        f"  Team vest:               {get('team_vest_months', 'Unknown')} months",
        f"  Team TGE unlock:         {get('team_tge_unlock_pct', 0)}%",
        f"  Dump history:            {get('team_dumped_before', 'Unknown')}",
        "",
        "EXCHANGES:",
    ]

    exchanges = project_data.get("exchanges", {})
    active_exchanges = [k for k, v in exchanges.items() if v and not k.startswith("_")]
    lines.append(f"  Listed on: {', '.join(active_exchanges) if active_exchanges else 'None confirmed'}")

    exch_notes = score_result.get("exchange", {}).get("notes", [])
    for note in exch_notes:
        lines.append(f"  {note}")

    lines += [
        "",
        "RED FLAGS:",
    ]
    for flag in score_result.get("red_flags", []):
        lines.append(f"  [{flag.get('level')}] {flag.get('text')}")

    if not score_result.get("red_flags"):
        lines.append("  None")

    lines += [
        "",
        f"NARRATIVE CATEGORY: {narrative_key}",
        f"NARRATIVE STATUS: {narrative_ctx['status']}",
        f"NARRATIVE CONTEXT: {narrative_ctx['notes']}",
        "",
        "CATEGORY NOTES:",
    ]

    for cat in ["supply", "zcb", "markup", "team", "transparency"]:
        notes = score_result.get(cat, {}).get("notes", [])
        for note in notes:
            lines.append(f"  [{cat.upper()}] {note}")

    # Project narrative if available from scraper
    if project_data.get("narrative"):
        lines += ["", f"PROJECT DESCRIPTION: {project_data['narrative']}"]

    # Token utility
    utility = project_data.get("token_utility") or project_data.get("_token_utility")
    if utility and isinstance(utility, dict):
        lines += [
            "",
            "TOKEN UTILITY:",
            f"  Staking: {utility.get('has_staking', 'Unknown')}",
            f"  Burns: {utility.get('has_burns', 'Unknown')}",
            f"  Governance: {utility.get('has_governance', 'Unknown')}",
            f"  Yield source: {utility.get('yield_source', 'Unknown')}",
        ]
        if utility.get("notes"):
            lines.append(f"  Notes: {utility['notes']}")

    return "\n".join(lines)
