"""
Beast LaunchLens — Scoring Engine
Pure Python functions. No external dependencies.
All scoring logic lives here, isolated from Flask and DB layers.
"""

from dataclasses import dataclass, field
from typing import Optional
import math


# ─────────────────────────────────────────────────────────────
# DATA STRUCTURES
# ─────────────────────────────────────────────────────────────

@dataclass
class CategoryResult:
    points: float
    max_points: int
    notes: list[str] = field(default_factory=list)


@dataclass
class ExchangeResult:
    adjustment: int
    notes: list[str] = field(default_factory=list)


@dataclass
class RedFlag:
    level: str   # CRITICAL | WARNING | NOTE
    text: str


@dataclass
class AbsorptionRow:
    label: str
    fdv: float
    airdrop_value: float
    capital_raised: float
    surplus: float


@dataclass
class ScoreResult:
    final_score: int
    grade: str
    confidence: str                    # HIGH | MEDIUM | LOW
    supply: CategoryResult
    zcb: CategoryResult
    markup: CategoryResult
    team: CategoryResult
    transparency: CategoryResult
    exchange: ExchangeResult
    red_flags: list[RedFlag]
    absorption_table: Optional[list[AbsorptionRow]]
    raw_score: int                     # before exchange adjustments


# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────

def _safe_float(val, default=None):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=0):
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _fmt_usd(n):
    if n is None:
        return "Unknown"
    n = float(n)
    if n >= 1_000_000_000:
        return f"${n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"${n / 1_000:.0f}K"
    return f"${n:.0f}"


# ─────────────────────────────────────────────────────────────
# CATEGORY 1 — SUPPLY STRUCTURE & FLOAT (30 points)
# ─────────────────────────────────────────────────────────────

def score_supply(data: dict) -> CategoryResult:
    points = 0
    notes = []

    # --- Float % of total supply (max 12) ---
    float_pct = _safe_float(data.get("genuine_float_pct"))
    if float_pct is None:
        points += 5
        notes.append("Genuine float % unknown — scored conservatively.")
    elif float_pct < 5:
        points += 8
        notes.append("Very low float — controlled launch but watch FDV vs markup relationship.")
    elif float_pct <= 15:
        points += 12
    elif float_pct <= 30:
        points += 7
    elif float_pct <= 50:
        points += 4
        notes.append("High immediate supply — 30–50% of total supply liquid at TGE.")
    else:
        points += 1
        notes.append("Majority of supply liquid from day one — structural supply pressure.")

    # --- Unlock schedule structure (max 11) ---
    # Input: 0-4 scale mapped to points
    # 0 = major bucket unlocks at TGE no lock
    # 1 = short cliffs <3 months on major allocations
    # 2 = cliff 3-6 months
    # 3 = mix, majority locked 6+ months
    # 4 = 12+ month cliffs across all major buckets
    unlock_tier = _safe_int(data.get("unlock_schedule_tier"), 2)
    unlock_map = {0: 0, 1: 2, 2: 5, 3: 8, 4: 11}
    unlock_pts = unlock_map.get(unlock_tier, 5)
    points += unlock_pts
    if unlock_tier == 0:
        notes.append("Major allocation unlocking at TGE with no lock.")
    elif unlock_tier == 1:
        notes.append("Short cliffs (<3 months) on major allocations — limited holder protection.")

    # --- Phantom circulating supply (max 7) ---
    phantom = data.get("phantom_supply", "none")
    phantom_map = {"none": 7, "minor": 5, "significant": 3, "major": 1}
    phantom_pts = phantom_map.get(phantom, 3)
    points += phantom_pts
    if phantom == "major":
        notes.append("Major phantom circulating supply — real float significantly lower than project's stated figures.")
    elif phantom == "significant":
        notes.append("Significant phantom supply — stated circulating figures misleading.")

    return CategoryResult(points=min(points, 30), max_points=30, notes=notes)


# ─────────────────────────────────────────────────────────────
# CATEGORY 2 — ZERO COST BASIS & AIRDROP PRESSURE (25 points)
# ─────────────────────────────────────────────────────────────

def score_zcb(data: dict) -> CategoryResult:
    points = 0
    notes = []

    zcb_float_pct = _safe_float(data.get("zcb_as_float_pct"))

    if zcb_float_pct is None:
        # Unknown — scored conservatively
        base = 10
        notes.append("Zero cost basis % of float unknown — scored conservatively.")
    elif zcb_float_pct < 25:
        base = 25
    elif zcb_float_pct < 50:
        base = 18
    elif zcb_float_pct < 75:
        base = 10
    elif zcb_float_pct <= 100:
        base = 5
        notes.append("Zero cost basis supply approaching 100% of genuine float — heavy sell pressure expected.")
    else:
        base = 0
        notes.append("Zero cost basis supply EXCEEDS genuine float — sell wall larger than entire tradeable market.")

    # --- Earn mechanism modifier ---
    earn_type = data.get("airdrop_earn_type", "real_usage")
    modifiers = {
        "real_usage": 1.0,
        "retroactive": 0.90,
        "exchange_users": 0.80,
        "points_farming": 0.60,
        "mixed": 0.75,
    }
    mod = modifiers.get(earn_type, 1.0)

    if earn_type == "points_farming":
        notes.append("Points farming airdrop — recipients have zero cost basis and no product loyalty.")
    elif earn_type == "exchange_users":
        notes.append("Exchange user airdrop (e.g. Binance Alpha/OKX Boost) — high sell incentive, zero cost basis.")
    elif earn_type == "mixed":
        notes.append("Mixed airdrop earn types — blended modifier applied.")

    points = round(base * mod)
    return CategoryResult(points=min(points, 25), max_points=25, notes=notes)


# ─────────────────────────────────────────────────────────────
# CATEGORY 3 — MARKUP CHAIN (25 points)
# ─────────────────────────────────────────────────────────────

def score_markup(data: dict) -> CategoryResult:
    points = 0
    notes = []
    is_unknown = False

    markup = _safe_float(data.get("seed_to_tge_markup"))

    # --- Base markup points ---
    if markup is None:
        base = 8
        is_unknown = True
        notes.append("Seed valuation unknown — scored conservatively at 8/25. Provide seed round data for accurate score.")
    elif markup < 5:
        base = 25
    elif markup < 15:
        base = 18
    elif markup < 30:
        base = 10
        notes.append(f"{markup:.0f}x markup — strong incentive for early investors to exit at or shortly after TGE.")
    elif markup < 50:
        base = 5
        notes.append(f"{markup:.0f}x markup — very high. Early investors in extraction mode.")
    else:
        base = 1
        notes.append(f"{markup:.0f}x markup — extreme. Retail is providing exit liquidity, not investing.")

    # --- Investor cliff modifier ---
    cliff = _safe_int(data.get("investor_cliff_months"), -1)

    if cliff == -1:
        # Unknown cliff
        cliff_mod = 0
        notes.append("Investor cliff unknown — no modifier applied.")
    elif cliff > 12:
        cliff_mod = 3
    elif cliff >= 6:
        cliff_mod = 1
    elif cliff >= 3:
        cliff_mod = 0
    elif cliff > 0:
        cliff_mod = -3
        notes.append(f"Short investor cliff ({cliff} months) — early investors can exit almost immediately.")
    else:
        cliff_mod = -5
        notes.append("No investor cliff — investor tokens unlock at TGE.")

    points = max(0, min(base + cliff_mod, 25))
    return CategoryResult(points=points, max_points=25, notes=notes)


# ─────────────────────────────────────────────────────────────
# CATEGORY 4 — TEAM & INVESTOR ALIGNMENT (12 points)
# ─────────────────────────────────────────────────────────────

def score_team(data: dict) -> CategoryResult:
    points = 0
    notes = []
    cap_at_zero = False

    # --- Team vesting (max 6) ---
    team_cliff = _safe_int(data.get("team_cliff_months"), -1)
    team_vest = _safe_int(data.get("team_vest_months"), -1)

    if team_cliff == -1:
        team_vest_pts = 2
        notes.append("Team cliff unknown — scored conservatively.")
    elif team_cliff >= 12 and team_vest >= 24:
        team_vest_pts = 6
    elif team_cliff >= 6 and team_vest >= 18:
        team_vest_pts = 4
    elif team_cliff >= 3:
        team_vest_pts = 2
    else:
        team_vest_pts = 0
        notes.append("Team cliff under 3 months or no cliff — team can exit almost immediately.")

    points += team_vest_pts

    # --- Track record (max 3) ---
    dumped = data.get("team_dumped_before", "unknown")
    if dumped == "yes":
        cap_at_zero = True
        notes.append("Confirmed dump history — team score capped at 0.")
    elif dumped == "no":
        points += 3
    else:
        points += 1
        notes.append("Team track record unknown — scored neutrally.")

    if cap_at_zero:
        return CategoryResult(points=0, max_points=12, notes=notes)

    # --- Investor unlock timing (max 3) ---
    inv_cliff = _safe_int(data.get("investor_cliff_months"), -1)

    if inv_cliff == -1:
        inv_pts = 1
        notes.append("Investor cliff unknown — scored conservatively.")
    elif inv_cliff > 12:
        inv_pts = 3
    elif inv_cliff >= 6:
        inv_pts = 2
    elif inv_cliff >= 3:
        inv_pts = 1
    else:
        inv_pts = 0
        notes.append("Investor cliff under 3 months or TGE unlock — investors can sell immediately.")

    points += inv_pts
    return CategoryResult(points=min(points, 12), max_points=12, notes=notes)


# ─────────────────────────────────────────────────────────────
# CATEGORY 5 — TRANSPARENCY (8 points)
# ─────────────────────────────────────────────────────────────

def score_transparency(data: dict) -> CategoryResult:
    points = 0
    notes = []
    missing = []

    fields = [
        ("raise_valuations_published", "Raise valuations"),
        ("vesting_schedules_published", "Vesting schedules"),
        ("team_identities_published",   "Team identities"),
        ("investor_names_published",    "Investor names"),
    ]

    for key, label in fields:
        val = data.get(key, "unknown")
        if val == "yes":
            points += 2
        elif val == "partial":
            points += 1
        else:
            missing.append(label)

    if missing:
        notes.append(f"Not publicly disclosed: {', '.join(missing)}.")

    if data.get("docs_stale"):
        notes.append("Tokenomics documentation appears stale (>90 days before TGE) — figures may not reflect final terms.")

    return CategoryResult(points=min(points, 8), max_points=8, notes=notes)


# ─────────────────────────────────────────────────────────────
# EXCHANGE ADJUSTMENTS
# ─────────────────────────────────────────────────────────────

def calc_exchange_adjustments(exchanges: dict) -> ExchangeResult:
    adj = 0
    notes = []

    if not exchanges:
        return ExchangeResult(adjustment=0, notes=[])

    if exchanges.get("coinbase"):
        adj += 3
        notes.append("Coinbase +3: Regulatory credibility, no token fee, no farming mechanic.")

    if exchanges.get("okx"):
        adj += 1
        notes.append("OKX +1: No listing fee, cleanest mid-tier exchange.")

    if exchanges.get("bybit"):
        adj -= 2
        notes.append("Bybit -2: ~1% token listing fee, confirmed day-one dump at TGE.")

    if exchanges.get("kucoin"):
        adj -= 2
        notes.append("KuCoin -2: $150K-$300K token fee, confirmed day-one dump, thin liquidity.")

    if exchanges.get("bitget"):
        adj -= 1
        notes.append("Bitget -1: $200K token fee portion sold into market.")

    if exchanges.get("mexc"):
        adj -= 5
        notes.append("MEXC -5: DEX/CEX arb bots extract from liquidity pool, wash trading, futures before spot.")

    if exchanges.get("htx"):
        adj -= 3
        notes.append("HTX -3: ~$1M fee, negligible real volume — negative quality signal.")

    if exchanges.get("futures_before_spot"):
        adj -= 3
        notes.append("Futures/perps before spot -3: Synthetic short pressure with no demand base established.")

    if exchanges.get("korean_spike_occurred"):
        adj -= 2
        notes.append("Bithumb/Upbit spike already occurred -2: Price event passed, new buyers entering at elevated price.")
    elif exchanges.get("bithumb") or exchanges.get("upbit"):
        notes.append("Bithumb/Upbit listing upcoming: Short-term price spike expected (grey fund activity), not a fundamental signal. Reverts within ~1 week.")

    return ExchangeResult(adjustment=adj, notes=notes)


# ─────────────────────────────────────────────────────────────
# RED FLAG DETECTION
# ─────────────────────────────────────────────────────────────

def detect_red_flags(data: dict) -> list[RedFlag]:
    flags = []

    markup = _safe_float(data.get("seed_to_tge_markup"))
    inv_cliff = _safe_int(data.get("investor_cliff_months"), 99)
    team_cliff = _safe_int(data.get("team_cliff_months"), 99)
    zcb_pct = _safe_float(data.get("zcb_as_float_pct"), 0)
    airdrop_pct = _safe_float(data.get("airdrop_pct"), 0)
    float_pct = _safe_float(data.get("genuine_float_pct"), 100)
    exchanges = data.get("exchanges", {})

    # CRITICAL flags
    if markup and markup > 50 and inv_cliff < 6:
        flags.append(RedFlag("CRITICAL",
            f"Seed-to-TGE markup is {markup:.0f}x with investor cliff of only {inv_cliff} months — "
            "VCs hold extreme unrealised gains and can exit almost immediately."))

    if zcb_pct > 100:
        flags.append(RedFlag("CRITICAL",
            "Zero cost basis supply exceeds 100% of genuine float — "
            "the sell wall is larger than the entire tradeable market at TGE."))

    if team_cliff == 0 and _safe_float(data.get("team_tge_unlock_pct"), 0) > 0:
        flags.append(RedFlag("CRITICAL",
            "Team tokens unlock at TGE with no cliff — team can sell from day one."))

    if inv_cliff == 0 and _safe_float(data.get("investor_tge_unlock_pct"), 0) > 0:
        flags.append(RedFlag("CRITICAL",
            "Investor tokens unlock at TGE with no cliff — investors can sell from day one."))

    if data.get("team_dumped_before") == "yes":
        flags.append(RedFlag("CRITICAL",
            "Team has confirmed dump history on a previous project."))

    # WARNING flags
    if exchanges.get("mexc"):
        flags.append(RedFlag("WARNING",
            "MEXC listing: Active DEX extraction bots drain liquidity pool, wash trading inflates volume, "
            "futures often listed before spot."))

    if exchanges.get("htx") and not any(exchanges.get(e) for e in ["binance", "coinbase", "okx", "bybit"]):
        flags.append(RedFlag("WARNING",
            "HTX listing with no tier-1 or tier-2 exchange presence — "
            "HTX has negligible real volume. Negative quality signal."))

    if exchanges.get("futures_before_spot"):
        flags.append(RedFlag("WARNING",
            "Futures/perps listed before spot liquidity established — "
            "creates synthetic short pressure with no organic demand base to counterbalance."))

    if data.get("raise_valuations_published") == "no":
        flags.append(RedFlag("WARNING",
            "Raise valuations entirely undisclosed — markup chain unknown. "
            "Scored conservatively but actual VC extraction level cannot be assessed."))

    if data.get("airdrop_earn_type") == "points_farming" and float_pct > 0:
        pct_of_float = (airdrop_pct / float_pct) * 100 if float_pct > 0 else 0
        if pct_of_float > 40:
            flags.append(RedFlag("WARNING",
                f"Points farming airdrop represents ~{pct_of_float:.0f}% of genuine float — "
                "extreme concentration of zero-cost-basis holders."))

    if data.get("docs_stale"):
        flags.append(RedFlag("WARNING",
            "Tokenomics documentation is stale (>90 days before TGE) — "
            "figures may not reflect final launch terms."))

    # NOTE flags
    if not data.get("total_raised") or _safe_float(data.get("total_raised"), 0) == 0:
        flags.append(RedFlag("NOTE",
            "Total raised unknown — absorption capacity scenario table cannot be generated."))

    if not data.get("airdrop_pct") or _safe_float(data.get("airdrop_pct"), 0) == 0:
        flags.append(RedFlag("NOTE",
            "No airdrop declared — zero cost basis supply may still exist via exchange allocations or ecosystem funds."))

    return flags


# ─────────────────────────────────────────────────────────────
# ABSORPTION CAPACITY TABLE (informational only — never scored)
# ─────────────────────────────────────────────────────────────

def calc_absorption_table(data: dict) -> Optional[list[AbsorptionRow]]:
    raised = _safe_float(data.get("total_raised"))
    airdrop_pct = _safe_float(data.get("airdrop_pct"))
    tge_fdv = _safe_float(data.get("tge_fdv"))

    if not raised or not airdrop_pct or not tge_fdv:
        return None

    multipliers = [
        ("Launch FDV", 1),
        ("2x", 2),
        ("5x", 5),
        ("10x", 10),
        ("20x", 20),
    ]

    rows = []
    for label, mult in multipliers:
        fdv = tge_fdv * mult
        airdrop_value = (airdrop_pct / 100) * fdv
        surplus = raised - airdrop_value
        rows.append(AbsorptionRow(
            label=label,
            fdv=fdv,
            airdrop_value=airdrop_value,
            capital_raised=raised,
            surplus=surplus,
        ))

    return rows


# ─────────────────────────────────────────────────────────────
# CONFIDENCE LEVEL
# ─────────────────────────────────────────────────────────────

def calc_confidence(data: dict) -> str:
    unknown_count = 0

    checks = [
        data.get("seed_to_tge_markup"),
        data.get("total_raised"),
        data.get("genuine_float_pct"),
        data.get("zcb_as_float_pct"),
        data.get("team_cliff_months"),
        data.get("investor_cliff_months"),
    ]

    for val in checks:
        if val is None or str(val).strip() == "":
            unknown_count += 1

    if data.get("raise_valuations_published") == "no":
        unknown_count += 1
    if data.get("vesting_schedules_published") == "no":
        unknown_count += 1

    if unknown_count == 0:
        return "HIGH"
    elif unknown_count <= 3:
        return "MEDIUM"
    else:
        return "LOW"


# ─────────────────────────────────────────────────────────────
# GRADE
# ─────────────────────────────────────────────────────────────

def calc_grade(score: int) -> str:
    if score >= 85: return "A"
    if score >= 70: return "B"
    if score >= 55: return "C"
    if score >= 40: return "D"
    return "F"


# ─────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ─────────────────────────────────────────────────────────────

def run_scorer(data: dict) -> ScoreResult:
    """
    Main scoring function. Accepts a flat dict of project data.
    Returns a ScoreResult with all category scores, flags, and informational outputs.
    """
    supply      = score_supply(data)
    zcb         = score_zcb(data)
    markup      = score_markup(data)
    team        = score_team(data)
    transparency = score_transparency(data)
    exchange    = calc_exchange_adjustments(data.get("exchanges", {}))
    red_flags   = detect_red_flags(data)
    absorption  = calc_absorption_table(data)
    confidence  = calc_confidence(data)

    raw = supply.points + zcb.points + markup.points + team.points + transparency.points
    final = max(0, min(100, raw + exchange.adjustment))
    grade = calc_grade(final)

    return ScoreResult(
        final_score=final,
        grade=grade,
        confidence=confidence,
        supply=supply,
        zcb=zcb,
        markup=markup,
        team=team,
        transparency=transparency,
        exchange=exchange,
        red_flags=red_flags,
        absorption_table=absorption,
        raw_score=raw,
    )


# ─────────────────────────────────────────────────────────────
# QUICK TEST — run directly to verify engine works
# python scorer.py
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Sample project — realistic mid-quality launch
    test_data = {
        "project_name": "TestProject",
        "ticker": "TEST",
        "genuine_float_pct": 8,
        "unlock_schedule_tier": 3,
        "phantom_supply": "minor",
        "zcb_as_float_pct": 45,
        "airdrop_earn_type": "points_farming",
        "airdrop_pct": 10,
        "seed_to_tge_markup": 25,
        "investor_cliff_months": 6,
        "team_cliff_months": 12,
        "team_vest_months": 24,
        "team_tge_unlock_pct": 0,
        "investor_tge_unlock_pct": 0,
        "team_dumped_before": "unknown",
        "raise_valuations_published": "yes",
        "vesting_schedules_published": "yes",
        "team_identities_published": "yes",
        "investor_names_published": "partial",
        "total_raised": 5_000_000,
        "tge_fdv": 100_000_000,
        "docs_stale": False,
        "exchanges": {
            "binance": False,
            "bybit": True,
            "okx": False,
            "kucoin": False,
            "bitget": False,
            "mexc": False,
            "coinbase": False,
            "htx": False,
            "bithumb": False,
            "upbit": False,
            "korean_spike_occurred": False,
            "futures_before_spot": False,
        }
    }

    result = run_scorer(test_data)

    print(f"\n{'='*50}")
    print(f"  {test_data['project_name']} ({test_data['ticker']})")
    print(f"{'='*50}")
    print(f"  SCORE:      {result.final_score}/100  [{result.grade}]")
    print(f"  CONFIDENCE: {result.confidence}")
    print(f"  RAW SCORE:  {result.raw_score} + exchange adj {result.exchange.adjustment:+d} = {result.final_score}")
    print(f"\n  Category Breakdown:")
    print(f"  Supply Structure:   {result.supply.points:>5.1f} / {result.supply.max_points}")
    print(f"  Zero Cost Basis:    {result.zcb.points:>5.1f} / {result.zcb.max_points}")
    print(f"  Markup Chain:       {result.markup.points:>5.1f} / {result.markup.max_points}")
    print(f"  Team Alignment:     {result.team.points:>5.1f} / {result.team.max_points}")
    print(f"  Transparency:       {result.transparency.points:>5.1f} / {result.transparency.max_points}")
    print(f"  Exchange Adj:       {result.exchange.adjustment:>+5d}")

    if result.red_flags:
        print(f"\n  Red Flags ({len(result.red_flags)}):")
        for f in result.red_flags:
            print(f"  [{f.level}] {f.text}")

    if result.absorption_table:
        print(f"\n  Absorption Capacity (informational only):")
        print(f"  {'FDV':<15} {'Airdrop Value':<18} {'Raised':<15} {'Surplus/Deficit'}")
        for row in result.absorption_table:
            surplus_str = f"+{_fmt_usd(row.surplus)}" if row.surplus >= 0 else _fmt_usd(row.surplus)
            print(f"  {row.label:<15} {_fmt_usd(row.airdrop_value):<18} {_fmt_usd(row.capital_raised):<15} {surplus_str}")

    print(f"\n  Exchange Notes:")
    for n in result.exchange.notes:
        print(f"  • {n}")
    print()
