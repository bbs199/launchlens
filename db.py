"""
Beast LaunchLens — Database Layer
SQLite3 direct, no ORM. Consistent with Beast infrastructure pattern.

Schema:
  projects      — one row per unique project (keyed by ticker + chain)
  submissions   — every data submission for a project (collective enrichment)
  scores        — scored result per submission, linked to project

Collective scoring logic:
  When multiple users submit data for the same project, the most complete
  (non-null) value for each field is used. Later submissions can fill gaps
  left by earlier ones. The score is recalculated on every submission.
"""

import sqlite3
import json
import time
from pathlib import Path
from reporter import generate_report


DB_PATH = Path(__file__).parent / "launchlens.db"


# ─────────────────────────────────────────────────────────────
# SCHEMA
# ─────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    chain           TEXT,
    tge_date        TEXT,
    status          TEXT DEFAULT 'pre_tge',
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    submission_count INTEGER DEFAULT 0,
    UNIQUE(ticker, chain)
);

CREATE TABLE IF NOT EXISTS submissions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER NOT NULL REFERENCES projects(id),
    submitted_at    INTEGER NOT NULL,
    data_json       TEXT NOT NULL,       -- full submitted field dict as JSON
    submitter_note  TEXT
);

CREATE TABLE IF NOT EXISTS scores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER NOT NULL REFERENCES projects(id),
    scored_at       INTEGER NOT NULL,
    final_score     INTEGER NOT NULL,
    grade           TEXT NOT NULL,
    confidence      TEXT NOT NULL,
    raw_score       INTEGER NOT NULL,
    exchange_adj    INTEGER NOT NULL,
    supply_pts      REAL,
    zcb_pts         REAL,
    markup_pts      REAL,
    team_pts        REAL,
    transparency_pts REAL,
    result_json     TEXT NOT NULL,       -- full ScoreResult as JSON for display
    merged_data_json TEXT NOT NULL,      -- the merged field dict used to generate this score
    report_json     TEXT                 -- analyst report sections as JSON, generated post-score
);

CREATE INDEX IF NOT EXISTS idx_projects_ticker ON projects(ticker);
CREATE INDEX IF NOT EXISTS idx_submissions_project ON submissions(project_id);
CREATE INDEX IF NOT EXISTS idx_scores_project ON scores(project_id);
"""


# ─────────────────────────────────────────────────────────────
# CONNECTION
# ─────────────────────────────────────────────────────────────

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # Migration: add report_json column if missing (safe on existing deployments)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(scores)").fetchall()]
        if "report_json" not in cols:
            conn.execute("ALTER TABLE scores ADD COLUMN report_json TEXT")
            print("[launchlens.db] Migration: added report_json column")
    print(f"[launchlens.db] Initialised at {DB_PATH}")


# ─────────────────────────────────────────────────────────────
# FIELD MERGE LOGIC
# Collective scoring: merge all submissions for a project,
# preferring the most recently provided non-null value per field.
# Numeric fields: use the value from the submission with most fields filled.
# ─────────────────────────────────────────────────────────────

def _is_empty(val):
    """Consider a value empty if None, empty string, or 0 for optional fields."""
    if val is None:
        return True
    if isinstance(val, str) and val.strip() == "":
        return True
    return False


def merge_submissions(submissions: list[dict]) -> dict:
    """
    Given a list of submission data dicts (oldest first),
    return a single merged dict using the best available value per field.
    Later submissions override earlier ones for the same field.
    """
    if not submissions:
        return {}

    merged = {}

    # Simple last-write-wins for most fields
    # Exception: never overwrite a known value with an unknown/empty one
    for sub in submissions:
        for key, val in sub.items():
            if key == "exchanges":
                # Exchanges: union of all True flags across submissions
                if "exchanges" not in merged:
                    merged["exchanges"] = {}
                if isinstance(val, dict):
                    for exkey, exval in val.items():
                        if exval:  # only propagate True flags
                            merged["exchanges"][exkey] = True
                        elif exkey not in merged["exchanges"]:
                            merged["exchanges"][exkey] = False
            else:
                # For regular fields: only overwrite if new value is non-empty
                if not _is_empty(val):
                    merged[key] = val
                elif key not in merged:
                    merged[key] = val

    return merged


# ─────────────────────────────────────────────────────────────
# PROJECT OPERATIONS
# ─────────────────────────────────────────────────────────────

def get_or_create_project(conn, name: str, ticker: str, chain: str = None) -> int:
    """Return project_id, creating if not exists."""
    ticker_upper = ticker.upper().strip()
    chain_val = (chain or "").lower().strip() or None

    row = conn.execute(
        "SELECT id FROM projects WHERE ticker = ? AND (chain = ? OR (chain IS NULL AND ? IS NULL))",
        (ticker_upper, chain_val, chain_val)
    ).fetchone()

    if row:
        return row["id"]

    now = int(time.time())
    cur = conn.execute(
        """INSERT INTO projects (name, ticker, chain, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?)""",
        (name, ticker_upper, chain_val, now, now)
    )
    return cur.lastrowid


def get_project_by_id(project_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return dict(row) if row else None


def get_project_by_ticker(ticker: str, chain: str = None) -> dict | None:
    ticker_upper = ticker.upper().strip()
    with get_conn() as conn:
        if chain:
            row = conn.execute(
                "SELECT * FROM projects WHERE ticker = ? AND chain = ?",
                (ticker_upper, chain.lower())
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM projects WHERE ticker = ?",
                (ticker_upper,)
            ).fetchone()
        return dict(row) if row else None


def search_projects(query: str) -> list[dict]:
    """Search projects by name or ticker."""
    q = f"%{query.strip()}%"
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.*, s.final_score, s.grade, s.confidence
               FROM projects p
               LEFT JOIN scores s ON s.project_id = p.id
               AND s.id = (SELECT MAX(id) FROM scores WHERE project_id = p.id)
               WHERE p.name LIKE ? OR p.ticker LIKE ?
               ORDER BY p.updated_at DESC
               LIMIT 20""",
            (q, q)
        ).fetchall()
        return [dict(r) for r in rows]


def list_recent_projects(limit: int = 20) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.*, s.final_score, s.grade, s.confidence
               FROM projects p
               LEFT JOIN scores s ON s.project_id = p.id
               AND s.id = (SELECT MAX(id) FROM scores WHERE project_id = p.id)
               ORDER BY p.updated_at DESC
               LIMIT ?""",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# ─────────────────────────────────────────────────────────────
# SUBMISSION + SCORING OPERATIONS
# ─────────────────────────────────────────────────────────────

def save_submission_and_score(data: dict, score_result) -> dict:
    """
    Save a new submission for a project.
    Merge with all prior submissions.
    Recalculate and save score from merged data.
    Returns dict with project_id, submission_id, score_id.
    """
    from scorer import run_scorer  # import here to avoid circular

    name   = data.get("project_name", "Unknown")
    ticker = data.get("ticker", "???")
    chain  = data.get("chain", None)

    now = int(time.time())

    with get_conn() as conn:
        project_id = get_or_create_project(conn, name, ticker, chain)

        # Save this submission
        sub_id = conn.execute(
            "INSERT INTO submissions (project_id, submitted_at, data_json) VALUES (?, ?, ?)",
            (project_id, now, json.dumps(data))
        ).lastrowid

        # Load all submissions for this project
        all_subs = conn.execute(
            "SELECT data_json FROM submissions WHERE project_id = ? ORDER BY submitted_at ASC",
            (project_id,)
        ).fetchall()

        sub_dicts = [json.loads(r["data_json"]) for r in all_subs]
        merged = merge_submissions(sub_dicts)

        # Rescore from merged data
        merged_result = run_scorer(merged)

        # Serialise result for storage
        result_json = _serialise_result(merged_result)

        # Generate analyst report (outside DB transaction — API call)
        try:
            report = generate_report(merged, result_json)
            report_json_str = json.dumps(report)
        except Exception as e:
            report_json_str = json.dumps({"_error": str(e), "_generated": False})

        score_id = conn.execute(
            """INSERT INTO scores
               (project_id, scored_at, final_score, grade, confidence, raw_score,
                exchange_adj, supply_pts, zcb_pts, markup_pts, team_pts,
                transparency_pts, result_json, merged_data_json, report_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                project_id, now,
                merged_result.final_score, merged_result.grade, merged_result.confidence,
                merged_result.raw_score, merged_result.exchange.adjustment,
                merged_result.supply.points, merged_result.zcb.points,
                merged_result.markup.points, merged_result.team.points,
                merged_result.transparency.points,
                json.dumps(result_json),
                json.dumps(merged),
                report_json_str
            )
        ).lastrowid

        # Update project metadata
        conn.execute(
            """UPDATE projects SET name=?, updated_at=?,
               submission_count = (SELECT COUNT(*) FROM submissions WHERE project_id=?)
               WHERE id=?""",
            (name, now, project_id, project_id)
        )

        return {
            "project_id": project_id,
            "submission_id": sub_id,
            "score_id": score_id,
            "merged_result": merged_result,
            "merged_data": merged,
        }


def get_latest_score(project_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM scores WHERE project_id = ? ORDER BY id DESC LIMIT 1",
            (project_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["result"] = json.loads(d["result_json"])
        d["merged_data"] = json.loads(d["merged_data_json"])
        d["report"] = json.loads(d["report_json"]) if d.get("report_json") else {}
        return d


def get_submission_count(project_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) as c FROM submissions WHERE project_id = ?",
            (project_id,)
        ).fetchone()
        return row["c"] if row else 0


# ─────────────────────────────────────────────────────────────
# SERIALISATION — ScoreResult → JSON-safe dict
# ─────────────────────────────────────────────────────────────

def _serialise_result(r) -> dict:
    def cat(c):
        return {"points": c.points, "max_points": c.max_points, "notes": c.notes}

    absorption = None
    if r.absorption_table:
        absorption = [
            {
                "label": row.label,
                "fdv": row.fdv,
                "airdrop_value": row.airdrop_value,
                "capital_raised": row.capital_raised,
                "surplus": row.surplus,
            }
            for row in r.absorption_table
        ]

    return {
        "final_score": r.final_score,
        "grade": r.grade,
        "confidence": r.confidence,
        "raw_score": r.raw_score,
        "supply": cat(r.supply),
        "zcb": cat(r.zcb),
        "markup": cat(r.markup),
        "team": cat(r.team),
        "transparency": cat(r.transparency),
        "exchange": {"adjustment": r.exchange.adjustment, "notes": r.exchange.notes},
        "red_flags": [{"level": f.level, "text": f.text} for f in r.red_flags],
        "absorption_table": absorption,
    }


# ─────────────────────────────────────────────────────────────
# INIT ON IMPORT
# ─────────────────────────────────────────────────────────────

init_db()
