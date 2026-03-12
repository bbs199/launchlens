"""
Beast LaunchLens — Flask Application
Runs on port 8525. Consistent with Beast systemd service pattern.
"""

from flask import Flask, render_template, request, jsonify, redirect, url_for
from scorer import run_scorer
from db import save_submission_and_score, get_latest_score, list_recent_projects, search_projects, get_project_by_id, get_submission_count, _serialise_result
from scraper import scrape, map_to_form_fields
import json
import urllib.parse

app = Flask(__name__)


# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────

def _parse_form(form) -> dict:
    """Parse Flask form data into scorer-compatible dict."""

    def flt(key):
        val = form.get(key, "").strip()
        try:
            return float(val) if val else None
        except ValueError:
            return None

    def nt(key):
        val = form.get(key, "").strip()
        try:
            return int(float(val)) if val else None
        except ValueError:
            return None

    def txt(key):
        return form.get(key, "").strip() or None

    def sel(key):
        return form.get(key, "").strip() or None

    def chk(key):
        return form.get(key) == "on"

    exchanges = {
        "binance":              chk("exch_binance"),
        "bybit":                chk("exch_bybit"),
        "okx":                  chk("exch_okx"),
        "kucoin":               chk("exch_kucoin"),
        "gate":                 chk("exch_gate"),
        "bitget":               chk("exch_bitget"),
        "mexc":                 chk("exch_mexc"),
        "coinbase":             chk("exch_coinbase"),
        "htx":                  chk("exch_htx"),
        "bithumb":              chk("exch_bithumb"),
        "upbit":                chk("exch_upbit"),
        "korean_spike_occurred": chk("korean_spike_occurred"),
        "futures_before_spot":  chk("futures_before_spot"),
    }

    return {
        "project_name":                 txt("project_name") or "Unknown",
        "ticker":                       txt("ticker") or "???",
        "chain":                        sel("chain"),
        "tge_date":                     txt("tge_date"),
        "status":                       sel("status"),
        "tge_fdv":                      flt("tge_fdv"),

        # Supply structure
        "genuine_float_pct":            flt("genuine_float_pct"),
        "unlock_schedule_tier":         nt("unlock_schedule_tier"),
        "phantom_supply":               sel("phantom_supply") or "none",

        # Zero cost basis
        "zcb_as_float_pct":             flt("zcb_as_float_pct"),
        "airdrop_earn_type":            sel("airdrop_earn_type") or "real_usage",
        "airdrop_pct":                  flt("airdrop_pct"),

        # Markup chain
        "seed_to_tge_markup":           flt("seed_to_tge_markup"),
        "investor_cliff_months":        nt("investor_cliff_months"),

        # Team
        "team_cliff_months":            nt("team_cliff_months"),
        "team_vest_months":             nt("team_vest_months"),
        "team_tge_unlock_pct":          flt("team_tge_unlock_pct"),
        "investor_tge_unlock_pct":      flt("investor_tge_unlock_pct"),
        "team_dumped_before":           sel("team_dumped_before") or "unknown",

        # Transparency
        "raise_valuations_published":   sel("raise_valuations_published") or "unknown",
        "vesting_schedules_published":  sel("vesting_schedules_published") or "unknown",
        "team_identities_published":    sel("team_identities_published") or "unknown",
        "investor_names_published":     sel("investor_names_published") or "unknown",
        "docs_stale":                   chk("docs_stale"),

        # Absorption
        "total_raised":                 flt("total_raised"),

        # Exchanges
        "exchanges": exchanges,
    }


# ─────────────────────────────────────────────────────────────
# ROUTES
# ─────────────────────────────────────────────────────────────

@app.route("/")
def index():
    recent = list_recent_projects(20)
    return render_template("index.html", recent=recent)


@app.route("/scrape", methods=["GET"])
def scrape_form():
    return render_template("scrape.html")


@app.route("/scrape", methods=["POST"])
def scrape_submit():
    blurb = request.form.get("blurb", "").strip()
    if not blurb:
        return render_template("scrape.html", error="Please paste a project blurb.")
    try:
        scraped = scrape(blurb)
        form_fields = map_to_form_fields(scraped)
        prefill_json = json.dumps(form_fields)
        return redirect(url_for("analyse_form") + "?prefill=" + urllib.parse.quote(prefill_json))
    except Exception as e:
        return render_template("scrape.html", error=f"Scrape failed: {e}")


@app.route("/analyse", methods=["GET"])
def analyse_form():
    prefill_data = {}
    scrape_meta = {}
    project_id = request.args.get("project_id")

    # Coming from "Add Data" on a result page — load existing merged data
    if project_id:
        try:
            existing = get_latest_score(int(project_id))
            if existing and existing.get("merged_data"):
                prefill_data = existing["merged_data"]
                # Clean internal keys
                prefill_data = {k: v for k, v in prefill_data.items() if not k.startswith("_")}
                scrape_meta = {"prefill_source": "existing", "project_id": project_id}
        except Exception:
            pass

    # Coming from scraper — prefill from URL param
    elif request.args.get("prefill"):
        try:
            import urllib.parse as _up
            prefill_data = json.loads(_up.unquote(request.args.get("prefill")))
            scrape_meta = prefill_data.pop("_scrape_meta", {})
            prefill_data.pop("_token_utility", None)
        except Exception:
            pass

    return render_template("form.html", prefill=prefill_data, scrape_meta=scrape_meta)


@app.route("/analyse", methods=["POST"])
def analyse_submit():
    data = _parse_form(request.form)
    result = save_submission_and_score(data, None)
    return redirect(url_for("project_result", project_id=result["project_id"]))


@app.route("/project/<int:project_id>")
def project_result(project_id):
    project = get_project_by_id(project_id)
    if not project:
        return "Project not found", 404
    score = get_latest_score(project_id)
    sub_count = get_submission_count(project_id)
    return render_template("result.html", project=project, score=score, sub_count=sub_count)


@app.route("/search")
def search():
    q = request.args.get("q", "").strip()
    results = search_projects(q) if q else []
    return render_template("search.html", results=results, query=q)


# ─────────────────────────────────────────────────────────────
# API endpoints (for future use / paid tier)
# ─────────────────────────────────────────────────────────────

@app.route("/api/score", methods=["POST"])
def api_score():
    """Score without saving — for testing."""
    try:
        data = request.get_json(force=True)
        result = run_scorer(data)
        return jsonify(_serialise_result(result))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/project/<int:project_id>")
def api_project(project_id):
    score = get_latest_score(project_id)
    if not score:
        return jsonify({"error": "Not found"}), 404
    return jsonify(score["result"])


# ─────────────────────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8525, debug=False)
