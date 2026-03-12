# LaunchLens

Token launch due diligence scorer. Evaluates crypto token launches via structured scoring.

## Scoring Framework

**Total: 100 points**

- **Supply & Float (30 pts)** — Circulating supply, float %, emission schedule
- **Zero Cost Basis (25 pts)** — Founder/team allocation, airdrop structure, vesting
- **Markup Chain (25 pts)** — Bonding curve, IDO price → launch price progression
- **Team Alignment (12 pts)** — Team hodl requirements, lockup periods, skin in game
- **Transparency (8 pts)** — Public roadmap, audit reports, governance clarity

Plus/Minus bonuses for exchange listings and red flags.

**Output:**
- 0–100 score
- A–F letter grade
- Confidence level (HIGH/MEDIUM/LOW)
- Red flags (CRITICAL/WARNING/NOTE)
- LLM analyst report

## Components

- `app.py` — Flask web server (port 8525)
- `db.py` — SQLite3 schema and queries
- `scorer.py` — Scoring engine (rule-based composite)
- `scraper.py` — LLM-powered data extraction (Anthropic API)
- `reporter.py` — Analyst report generation
- `templates/` — Jinja2 HTML forms
- `requirements.txt` — Python dependencies

## Deployment

**systemd service:** `beast-launchlens.service`  
**Port:** 8525  
**Database:** `launchlens.db` (auto-created)  
**Tunnel:** `launchlens.cminsights.ai` (Cloudflare Access — OTP, babs@babs.one)

## Environment

```bash
ANTHROPIC_API_KEY=sk-ant-api03-...  # Injected via systemd service
```

## Running

```bash
python app.py
```

Server runs on `http://localhost:8525`

## Features

- **Scraper:** Paste project URL or blurb → auto-extracts tokenomics, team, exchange listings via Anthropic Claude
- **Analyst Report:** LLM generates narrative assessment
- **Multi-Project Submissions:** Collective scoring per ticker+chain (later submissions fill gaps)
- **Pre-fill:** Reopen existing projects, update fields, re-score

## Next

- PDF export (deferred to v1.2)
- CCS signal cross-reference (high LaunchLens score + cabal activity)
- Persist LLM reasoning steps for transparency
