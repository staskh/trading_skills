# ABOUTME: Scans symbols for PMCC suitability based on option chain quality.
# ABOUTME: Scores the option pair, IV, premium, trend, growth and earnings; reported as 0-100.

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from trading_skills.black_scholes import (
    black_scholes_delta,
    black_scholes_price,
    implied_volatility,
)
from trading_skills.earnings import get_next_earnings_date
from trading_skills.technicals import compute_raw_indicators
from trading_skills.utils import get_current_price, trading_date_on_or_after

_NY = ZoneInfo("America/New_York")

# The most points each component can earn; the score is the share of their sum. Components
# that only take points away are not listed.
MAX_POINTS = {
    "leaps_delta": 2.0,
    "short_delta": 1.0,
    "leaps_liquidity": 1.0,
    "short_liquidity": 1.0,
    "leaps_spread": 1.0,
    "short_spread": 1.0,
    "iv": 2.0,
    "yield": 2.0,
    "premium_efficiency": 2.0,
    "trend": 2.0,
    "revenue_growth": 0.5,
    "eps_growth": 0.5,
    "earnings": 1.0,
}
MAX_TOTAL = sum(MAX_POINTS.values())

# Lowest score of each rating
EXCELLENT, GOOD, ACCEPTABLE = 70, 60, 35


def score_percent(points: float, maximum: float = MAX_TOTAL) -> float:
    """Points as a share of the maximum, 0-100. Negative points score 0."""
    return round(max(0.0, points) / maximum * 100, 1)


def _to_int(val, default=0) -> int:
    """Convert option field to int, treating None and NaN as default."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    return int(val)


def _dividend_yield(info: dict, price: float) -> float:
    """Return the continuous dividend yield as a fraction from yfinance info.

    yfinance is inconsistent: dividendRate is annual $/share, trailingAnnualDividendYield
    is a fraction, and dividendYield is a percent. Derive from rate/price when possible,
    then fall back through the other fields.
    """
    rate = info.get("dividendRate")
    if rate and price and price > 0:
        return rate / price
    trailing = info.get("trailingAnnualDividendYield")
    if trailing:
        return trailing
    pct = info.get("dividendYield")
    if pct:
        return pct / 100 if pct > 1 else pct
    return 0.0


def _first_sentence(text: str | None) -> str | None:
    """Return the first sentence of a company description, or None."""
    if not text:
        return None
    text = text.strip()
    idx = text.find(". ")
    return text[: idx + 1] if idx != -1 else text


def format_scan_results(results: list[dict]) -> dict:
    """Sort and wrap PMCC scan results into output dict.

    Filters valid results (with pmcc_score), sorts by score then yield,
    and separates errors.
    """
    valid_results = [r for r in results if "pmcc_score" in r]
    valid_results.sort(
        key=lambda x: (
            x["pmcc_score"],
            x.get("metrics", {}).get("annual_yield_est_pct", 0),
        ),
        reverse=True,
    )

    return {
        "scan_date": datetime.now(_NY).strftime("%Y-%m-%d %H:%M ET"),
        "count": len(valid_results),
        "results": valid_results,
        "errors": [r for r in results if "error" in r],
    }


def _trend_label(score_breakdown: dict) -> str:
    """Derive a short trend label from score breakdown."""
    delta = score_breakdown.get("trend_delta", 0)
    if delta >= 1.5:
        return "Bullish"
    elif delta <= -1.5:
        return "Bearish"
    elif delta > 0:
        return "Leaning Bull"
    elif delta < 0:
        return "Leaning Bear"
    return "Neutral"


def _earnings_label(earnings_date_str: str | None) -> str:
    """Return 'Nd' earnings label, flagging if within 30 days."""
    if not earnings_date_str:
        return "N/A"
    try:
        today = datetime.now(_NY).date()
        earnings_date = datetime.strptime(earnings_date_str, "%Y-%m-%d").date()
        days = (earnings_date - today).days
        if days < 0:
            return "passed"
        flag = " ⚠" if days < 30 else ""
        return f"{days}d{flag}"
    except (ValueError, TypeError):
        return "N/A"


def format_scan_markdown(output: dict) -> str:
    """Render PMCC scan output as a structured markdown report.

    Section 1: Summary table sorted by PMCC score descending.
    Section 2: Per-symbol detail sections with LEAPS, short call, and setup info.
    """
    results = sorted(
        output.get("results", []),
        key=lambda x: (
            x.get("pmcc_score", 0),
            x.get("metrics", {}).get("annual_yield_est_pct", 0),
        ),
        reverse=True,
    )
    scan_date = output.get("scan_date", "")
    errors = output.get("errors", [])

    lines = ["# PMCC Scan Report", "", f"**Generated:** {scan_date}", ""]

    if not results:
        lines.append("*No results found.*")
        if errors:
            lines += ["", "## Errors", ""]
            for e in errors:
                lines.append(f"- **{e['symbol']}**: {e.get('error', 'unknown error')}")
        return "\n".join(lines)

    # Section 1: Summary Table
    lines += [
        "## Summary",
        "",
        "| Symbol | Industry | Price | IV% | Capital | Ann. Yield | Trend "
        "| Earnings | Weeklies | PMCC Score |",
        "|--------|----------|------:|----:|--------:|-----------:|-------"
        "|----------|:--------:|:----------:|",
    ]
    for r in results:
        sym = r["symbol"]
        industry = r.get("industry") or "N/A"
        price = r.get("price", 0)
        iv_pct = r.get("iv_pct", 0)
        capital = r.get("metrics", {}).get("capital_required", 0)
        ann_yield = r.get("metrics", {}).get("annual_yield_est_pct", 0)
        trend = _trend_label(r.get("score_breakdown", {}))
        earnings = _earnings_label(r.get("earnings_date"))
        hw = r.get("has_weeklies")
        weeklies = "Yes" if hw is True else ("No" if hw is False else "N/A")
        score = r.get("pmcc_score", 0)
        lines.append(
            f"| {sym} | {industry} | ${price:.2f} | {iv_pct:.1f}% | ${capital:,.0f} "
            f"| {ann_yield:.1f}% | {trend} | {earnings} | {weeklies} | {score} |"
        )

    lines += [""]

    # Section 2: Per-Symbol Details
    lines += ["## Details", ""]

    for r in results:
        sym = r["symbol"]
        price = r.get("price", 0)
        score = r.get("pmcc_score", 0)
        leaps = r.get("leaps", {})
        short = r.get("short", {})
        metrics = r.get("metrics", {})
        bd = r.get("score_breakdown", {})

        points = f"{r.get('pmcc_points')} of {r.get('max_points'):g} points"
        lines += [f"### {sym} — Score {score}/100 ({points})", ""]

        description = r.get("description")
        if description:
            lines += [f"*{description}*", ""]

        # LEAPS details
        leaps_iv_pct = leaps.get("iv", 0) * 100
        lines += [
            "**LEAPS**",
            "",
            "| Expiry | Strike | Delta | IV% | Last | Bid | Ask | Mid | Capital |",
            "|--------|-------:|------:|----:|-----:|----:|----:|----:|--------:|",
            f"| {leaps.get('expiry')} | ${leaps.get('strike'):.0f} "
            f"| {leaps.get('delta', 0):.3f} | {leaps_iv_pct:.1f}% "
            f"| ${leaps.get('last_price', 0):.2f} "
            f"| ${leaps.get('bid', 0):.2f} | ${leaps.get('ask', 0):.2f} "
            f"| ${leaps.get('mid', 0):.2f} "
            f"| ${metrics.get('capital_required', 0):,.0f} |",
            "",
        ]

        # Short call details
        short_iv_pct = short.get("iv", 0) * 100
        lines += [
            "**Short Call Candidates**",
            "",
            "| Expiry | Strike | Delta | IV% | Last | Bid | Ask | Mid | Premium | Yield% |",
            "|--------|-------:|------:|----:|-----:|----:|----:|----:|--------:|-------:|",
            f"| {short.get('expiry')} | ${short.get('strike'):.0f} "
            f"| {short.get('delta', 0):.3f} | {short_iv_pct:.1f}% "
            f"| ${short.get('last_price', 0):.2f} "
            f"| ${short.get('bid', 0):.2f} | ${short.get('ask', 0):.2f} "
            f"| ${short.get('mid', 0):.2f} "
            f"| ${short.get('mid', 0) * 100:.0f} "
            f"| {metrics.get('short_yield_pct', 0):.1f}% |",
            "",
        ]

        # Suggested setup
        net_debit = metrics.get("net_debit", 0)
        ann_yield = metrics.get("annual_yield_est_pct", 0)
        efficiency = metrics.get("premium_efficiency")
        efficiency = "n/a" if efficiency is None else f"{efficiency:.2f}x"
        max_profit = metrics.get("max_profit", 0)
        lines += [
            "**Suggested PMCC Setup**",
            "",
            f"- **Buy**: {leaps.get('expiry')} ${leaps.get('strike'):.0f}C "
            f"@ ${leaps.get('mid', 0):.2f} (delta {leaps.get('delta', 0):.3f})",
            f"- **Sell**: {short.get('expiry')} ${short.get('strike'):.0f}C "
            f"@ ${short.get('mid', 0):.2f} (delta {short.get('delta', 0):.3f})",
            f"- **Net Debit**: ${net_debit:.2f} "
            f"| **Max Risk**: ${metrics.get('capital_required', 0):,.0f}",
            f"- **Max Profit**: ${max_profit:.2f} | **Ann. Yield Est.**: {ann_yield:.1f}% "
            f"| **Premium Efficiency**: {efficiency}",
            "",
        ]

        # Indicators — every trend indicator the scorer consumed
        trend_indicators = bd.get("trend", {})
        if isinstance(trend_indicators, dict) and trend_indicators:
            indicator_labels = {"sma50": "SMA50", "rsi": "RSI", "macd": "MACD"}
            lines += ["**Indicators**", ""]
            for indicator, explanation in trend_indicators.items():
                label = indicator_labels.get(indicator, indicator)
                lines.append(f"- {label}: {explanation}")
            lines += [""]

        # Score breakdown strengths/weaknesses
        strengths = []
        weaknesses = []
        for key in [
            "leaps_delta",
            "short_delta",
            "leaps_liquidity",
            "short_liquidity",
            "leaps_spread",
            "short_spread",
            "iv",
            "yield",
            "premium_efficiency",
            "leaps_price",
            "revenue_growth",
            "eps_growth",
            "weekly_options",
            "strike_density",
            "short_premium",
        ]:
            delta_key = f"{key}_delta"
            val = bd.get(delta_key, 0)
            explanation = bd.get(key, "")
            if val > 0:
                strengths.append(f"  - {explanation}")
            elif val < 0:
                weaknesses.append(f"  - {explanation}")

        trend_info = bd.get("trend", {})
        for indicator, explanation in trend_info.items() if isinstance(trend_info, dict) else []:
            if "+" in str(explanation):
                strengths.append(f"  - Trend/{indicator}: {explanation}")
            elif "-" in str(explanation):
                weaknesses.append(f"  - Trend/{indicator}: {explanation}")

        earnings_delta = bd.get("earnings_delta", 0)
        earnings_info = bd.get("earnings", {})
        earnings_str = (
            earnings_info.get("earnings", "")
            if isinstance(earnings_info, dict)
            else str(earnings_info)
        )
        if earnings_delta > 0:
            strengths.append(f"  - Earnings: {earnings_str}")
        elif earnings_delta < 0:
            weaknesses.append(f"  - Earnings: {earnings_str}")

        if strengths:
            lines += ["**Strengths**", ""] + strengths + [""]
        if weaknesses:
            lines += ["**Weaknesses**", ""] + weaknesses + [""]

        # Verdict
        if score >= EXCELLENT:
            verdict = "**Go** — Excellent candidate. Strong structure with clear runway."
        elif score >= GOOD:
            verdict = "**Go** — Good candidate. Review any weaknesses before entry."
        elif score >= ACCEPTABLE:
            verdict = (
                f"**Proceed with caution** — Acceptable setup ({score}/100). "
                "Address concerns before entry."
            )
        else:
            verdict = f"**No-go** — Poor structure or elevated risk ({score}/100)."

        lines += ["**Verdict**", "", verdict, "", "---", ""]

    if errors:
        lines += ["## Errors", ""]
        for e in errors:
            lines.append(f"- **{e['symbol']}**: {e.get('error', 'unknown error')}")

    return "\n".join(lines)


def option_price(bid: float, ask: float, last: float) -> float:
    """An option's price from a live quote with an ask or a bid.

    Bid and ask: their mid. Ask without a bid: the lower of the last trade and half the ask,
    or half the ask without a last trade, because a one-sided wide quote's mid is far above
    where the option trades.
    """
    if bid <= 0 and ask > 0 and last > 0:
        return min(last, ask / 2)
    return (bid + ask) / 2


def find_strike_by_delta(
    chain,
    current_price,
    target_delta,
    expiry_days,
    iv,
    r=0.05,
    min_strike=None,
    max_strike=None,
    q=0.0,
    as_of: date | None = None,
    max_delta=None,
):
    """Find strike closest to target delta with optional strike constraints.

    With `max_delta`, a strike whose delta is at or below it wins over any above it; one
    above is returned only when there is no other.
    Falls back to lastPrice when bid=ask=0 (e.g. off-market hours).
    as_of is the date expiry_days is counted from (default: today in New York).
    """
    T = expiry_days / 365
    best_strike = None
    best_rank = (True, float("inf"))
    best_option = None

    for _, row in chain.iterrows():
        strike = row["strike"]

        bid = row.get("bid", 0) or 0
        ask = row.get("ask", 0) or 0
        last = row.get("lastPrice", 0) or 0

        if pd.isna(bid):
            bid = 0.0
        if pd.isna(ask):
            ask = 0.0
        if pd.isna(last):
            last = 0.0

        # Skip if no price reference at all
        if bid <= 0 and ask <= 0 and last <= 0:
            continue

        if min_strike is not None and strike < min_strike:
            continue
        if max_strike is not None and strike > max_strike:
            continue

        # Use bid/ask mid when available, else fall back to lastPrice
        if bid > 0 or ask > 0:
            effective_mid = option_price(bid, ask, last)
            # Always compute IV from market price, not Yahoo's impliedVolatility
            option_iv = iv  # default fallback
            if effective_mid > 0:
                iv_from_price = implied_volatility(
                    effective_mid, current_price, strike, T, r, "call", q
                )
                if iv_from_price is not None and iv_from_price >= 0.01:
                    option_iv = iv_from_price
        else:
            effective_mid = last
            # Off-hours: derive IV from lastPrice using T from lastTradeDate to expiry
            option_iv = iv  # default
            if last > 0:
                last_trade = row.get("lastTradeDate")
                if last_trade is not None and not pd.isna(last_trade):
                    trade_ts = pd.Timestamp(last_trade)
                    if trade_ts.tzinfo is not None:
                        trade_ts = trade_ts.tz_convert(_NY)
                    else:
                        trade_ts = trade_ts.tz_localize(_NY)
                    trade_date = trade_ts.date()
                    current_date = as_of or datetime.now(_NY).date()
                    days_since_trade = (current_date - trade_date).days
                    T_for_iv = T + days_since_trade / 365
                    if T_for_iv > 0:
                        iv_from_last = implied_volatility(
                            last, current_price, strike, T_for_iv, r, "call", q
                        )
                        if iv_from_last is not None and iv_from_last >= 0.01:
                            option_iv = iv_from_last

        delta = black_scholes_delta(current_price, strike, T, r, option_iv, "call", q)
        rank = (max_delta is not None and delta > max_delta, abs(delta - target_delta))

        if rank < best_rank:
            best_rank = rank
            best_strike = strike
            best_option = row.copy()
            best_option["calculated_delta"] = delta
            best_option["calculated_iv"] = option_iv
            best_option["effective_mid"] = effective_mid

    return best_strike, best_option


def compute_atm_iv(
    atm_calls: pd.DataFrame,
    current_price: float,
    expiry_date: str,
    r: float = 0.05,
    q: float = 0.0,
    as_of: date | None = None,
) -> float:
    """Compute average ATM implied volatility from option chain data.

    Always derives IV from market price: bid/ask mid when available, lastPrice
    when off-hours (using lastTradeDate as pricing moment). Bid/ask quotes are
    priced as of as_of (default: today in New York).

    Returns 0.30 as a default when no valid IV can be computed.
    """
    if atm_calls.empty:
        return 0.30

    expiry_dt = datetime.strptime(expiry_date, "%Y-%m-%d").date()
    today = as_of or datetime.now(_NY).date()
    ivs = []

    for _, row in atm_calls.iterrows():
        bid = row.get("bid", 0) or 0
        ask = row.get("ask", 0) or 0
        last_price = row.get("lastPrice", 0) or 0

        if pd.isna(bid):
            bid = 0.0
        if pd.isna(ask):
            ask = 0.0
        if pd.isna(last_price):
            last_price = 0.0

        strike = row["strike"]

        if bid > 0 or ask > 0:
            mid = option_price(bid, ask, last_price)
            days_to_expiry = (expiry_dt - today).days
            if days_to_expiry <= 0:
                continue
            T = days_to_expiry / 365
            iv = implied_volatility(mid, current_price, strike, T, r, "call", q)
        elif last_price > 0:
            last_trade = row.get("lastTradeDate")
            if last_trade is None or (hasattr(last_trade, "__bool__") and pd.isna(last_trade)):
                continue
            trade_date = last_trade.date() if hasattr(last_trade, "date") else last_trade
            T = (expiry_dt - trade_date).days / 365
            if T <= 0:
                continue
            iv = implied_volatility(last_price, current_price, strike, T, r, "call", q)
        else:
            continue

        if iv is not None and iv >= 0.01:
            ivs.append(iv)

    return sum(ivs) / len(ivs) if ivs else 0.30


def compute_trend_score(price: float, raw: dict) -> tuple[float, dict]:
    """Score bullish/bearish trend based on SMA50, RSI, and MACD.

    Returns (score_delta, breakdown). Range: -2.0 to +2.0.
    """
    delta = 0.0
    breakdown = {}

    sma50 = raw.get("sma50")
    if sma50 is not None:
        if price > sma50:
            delta += 1.0
            breakdown["sma50"] = f"+1.0 (price {price:.2f} > SMA50 {sma50:.2f})"
        else:
            delta -= 1.0
            breakdown["sma50"] = f"-1.0 (price {price:.2f} < SMA50 {sma50:.2f})"

    rsi = raw.get("rsi")
    if rsi is not None:
        if rsi > 70:
            breakdown["rsi"] = f"0.0 (RSI {rsi:.1f} > 70, overextended)"
        elif rsi >= 50:
            delta += 0.5
            breakdown["rsi"] = f"+0.5 (RSI {rsi:.1f} in 50-70)"
        else:
            delta -= 0.5
            breakdown["rsi"] = f"-0.5 (RSI {rsi:.1f} < 50)"

    macd_line = raw.get("macd_line")
    macd_signal = raw.get("macd_signal")
    if macd_line is not None and macd_signal is not None:
        if macd_line > macd_signal:
            delta += 0.5
            breakdown["macd"] = f"+0.5 (MACD {macd_line:.3f} > signal {macd_signal:.3f})"
        else:
            delta -= 0.5
            breakdown["macd"] = f"-0.5 (MACD {macd_line:.3f} < signal {macd_signal:.3f})"

    return round(delta, 1), breakdown


def compute_growth_score(
    revenue_growth: float | None, eps_growth: float | None
) -> tuple[float, dict]:
    """Score revenue and EPS against the same quarter last year (fractions, None if unknown).

    Each: growing +0.5, shrinking -0.5, unchanged or unknown 0.
    """
    total = 0.0
    bd = {}
    for key, name, growth in (
        ("revenue_growth", "revenue", revenue_growth),
        ("eps_growth", "EPS", eps_growth),
    ):
        if growth is None:
            d, note = 0.0, f"0.0 ({name} growth unknown)"
        else:
            d = 0.5 if growth > 0 else -0.5 if growth < 0 else 0.0
            sign = "+" if d > 0 else ""
            note = f"{sign}{d} ({name} {growth * 100:+.1f}% vs the same quarter last year)"
        bd[key] = note
        bd[f"{key}_delta"] = d
        total += d
    return total, bd


def compute_earnings_score(
    earnings_date_str: str | None, short_days: int, as_of: date | None = None
) -> tuple[float, dict]:
    """Score earnings proximity relative to short call expiry.

    as_of is the date short_days is counted from (default: today in New York).

    Returns (score_delta, breakdown).
    - Earnings > 45d away: +1.0 (clear decay runway)
    - Earnings within short expiry: -2.0 (IV crush / gap risk)
    - Earnings between short expiry and 45d: -1.0
    - No date or past: 0.0
    """
    if not earnings_date_str:
        return 0.0, {"earnings": "0.0 (no earnings date)"}

    try:
        today = as_of or datetime.now(_NY).date()
        earnings_date = datetime.strptime(earnings_date_str, "%Y-%m-%d").date()
        days_to_earnings = (earnings_date - today).days

        if days_to_earnings < 0:
            return 0.0, {"earnings": "0.0 (earnings already passed)"}

        if days_to_earnings > 45:
            return 1.0, {
                "earnings": f"+1.0 (earnings {days_to_earnings}d away, clear decay runway)"
            }
        elif days_to_earnings <= short_days:
            return -2.0, {
                "earnings": f"-2.0 (earnings in {days_to_earnings}d, within short call expiry)"
            }
        else:
            return -1.0, {"earnings": f"-1.0 (earnings in {days_to_earnings}d, within 45 days)"}

    except (ValueError, TypeError):
        return 0.0, {"earnings": "0.0 (invalid earnings date)"}


def has_weekly_options(expirations: list[str], today) -> bool:
    """Detect weekly options by spacing of near-term expirations.

    Returns True when any two consecutive expirations within the next 60 days
    are 10 or fewer calendar days apart (monthly-only chains sit ~30d apart).
    """
    near = []
    for exp in expirations:
        try:
            days = (datetime.strptime(exp, "%Y-%m-%d").date() - today).days
        except (ValueError, TypeError):
            continue
        if 0 <= days <= 60:
            near.append(days)
    near.sort()
    return any(b - a <= 10 for a, b in zip(near, near[1:]))


def compute_weekly_options_score(has_weeklies: bool) -> tuple[float, dict]:
    """Score weekly-options availability. Penalty-only: 0.0 or -1.0."""
    if has_weeklies:
        d = 0.0
        return d, {"weekly_options": "0.0 (weekly options available)", "weekly_options_delta": d}
    d = -1.0
    return d, {"weekly_options": "-1.0 (no weekly options available)", "weekly_options_delta": d}


def compute_strike_density_score(num_strikes: int) -> tuple[float, dict]:
    """Score strike density between spot and short strike. Penalty-only.

    Counts strikes from spot up to and including the short strike.
    Fewer than 3 -> -2.0; fewer than 5 -> -1.0; otherwise 0.0.
    """
    if num_strikes < 3:
        d = -2.0
    elif num_strikes < 5:
        d = -1.0
    else:
        d = 0.0
    note = f"{d:+.1f} ({num_strikes} strikes between spot and short)"
    return d, {"strike_density": note, "strike_density_delta": d}


def compute_short_premium_score(short_mid: float) -> tuple[float, dict]:
    """Score the short-call credit. Penalty-only.

    Too little premium isn't worth the assignment/transaction risk of selling.
    Under $0.10 -> -1.0; under $0.50 -> -0.5; otherwise 0.0.
    """
    if short_mid < 0.10:
        d = -1.0
    elif short_mid < 0.50:
        d = -0.5
    else:
        d = 0.0
    note = f"{d:+.1f} (short premium ${short_mid:.2f})"
    return d, {"short_premium": note, "short_premium_delta": d}


def compute_base_score(
    actual_leaps_delta: float,
    actual_short_delta: float,
    leaps_liquidity: int,
    short_liquidity: int,
    leaps_spread_pct: float,
    short_spread_pct: float,
    avg_iv: float,
    annual_yield_est: float,
    leaps_price_pct: float,
    premium_efficiency: float | None,
    leaps_delta_target: float = 0.80,
    short_delta_limit: float = 0.20,
) -> tuple[float, dict]:
    """Score options structure: delta accuracy, liquidity, spread, LEAPS price, IV, premium.

    `leaps_price_pct` is the LEAPS price in % of spot, `premium_efficiency` a year of short
    premiums over the LEAPS time value (None when it has none).
    Returns (points, breakdown), at most 13 points.
    """
    score = 0.0
    bd = {}

    # LEAPS delta accuracy
    if leaps_delta_target - 0.05 <= actual_leaps_delta <= leaps_delta_target + 0.05:
        d = 2.0
        bd["leaps_delta"] = (
            f"+2.0 (LEAPS delta {actual_leaps_delta:.3f} within ±0.05 of {leaps_delta_target})"
        )
    elif leaps_delta_target - 0.10 <= actual_leaps_delta <= leaps_delta_target + 0.10:
        d = 1.0
        bd["leaps_delta"] = (
            f"+1.0 (LEAPS delta {actual_leaps_delta:.3f} within ±0.10 of {leaps_delta_target})"
        )
    else:
        d = 0.0
        bd["leaps_delta"] = (
            f"0.0 (LEAPS delta {actual_leaps_delta:.3f} outside ±0.10 of {leaps_delta_target})"
        )
    bd["leaps_delta_delta"] = d
    score += d

    # Short delta against its limit
    below_limit = round(short_delta_limit - actual_short_delta, 6)
    if below_limit < 0:
        d = 0.0
        bd["short_delta"] = (
            f"0.0 (short delta {actual_short_delta:.3f} above its limit {short_delta_limit})"
        )
    elif below_limit <= 0.05:
        d = 1.0
        bd["short_delta"] = (
            f"+1.0 (short delta {actual_short_delta:.3f} up to 0.05 below its limit "
            f"{short_delta_limit})"
        )
    elif below_limit <= 0.10:
        d = 0.5
        bd["short_delta"] = (
            f"+0.5 (short delta {actual_short_delta:.3f} up to 0.10 below its limit "
            f"{short_delta_limit})"
        )
    else:
        d = 0.0
        bd["short_delta"] = (
            f"0.0 (short delta {actual_short_delta:.3f} more than 0.10 below its limit "
            f"{short_delta_limit})"
        )
    bd["short_delta_delta"] = d
    score += d

    # LEAPS liquidity
    if leaps_liquidity > 100:
        d = 1.0
        bd["leaps_liquidity"] = f"+1.0 (LEAPS vol+OI {leaps_liquidity} > 100)"
    elif leaps_liquidity > 20:
        d = 0.5
        bd["leaps_liquidity"] = f"+0.5 (LEAPS vol+OI {leaps_liquidity} > 20)"
    else:
        d = 0.0
        bd["leaps_liquidity"] = f"0.0 (LEAPS vol+OI {leaps_liquidity} <= 20)"
    bd["leaps_liquidity_delta"] = d
    score += d

    # Short liquidity
    if short_liquidity > 500:
        d = 1.0
        bd["short_liquidity"] = f"+1.0 (short vol+OI {short_liquidity} > 500)"
    elif short_liquidity > 100:
        d = 0.5
        bd["short_liquidity"] = f"+0.5 (short vol+OI {short_liquidity} > 100)"
    else:
        d = 0.0
        bd["short_liquidity"] = f"0.0 (short vol+OI {short_liquidity} <= 100)"
    bd["short_liquidity_delta"] = d
    score += d

    # LEAPS spread
    if leaps_spread_pct < 5:
        d = 1.0
        bd["leaps_spread"] = f"+1.0 (LEAPS spread {leaps_spread_pct:.1f}% < 5%)"
    elif leaps_spread_pct < 10:
        d = 0.5
        bd["leaps_spread"] = f"+0.5 (LEAPS spread {leaps_spread_pct:.1f}% < 10%)"
    else:
        d = 0.0
        bd["leaps_spread"] = f"0.0 (LEAPS spread {leaps_spread_pct:.1f}% >= 10%)"
    bd["leaps_spread_delta"] = d
    score += d

    # Short spread
    if short_spread_pct < 10:
        d = 1.0
        bd["short_spread"] = f"+1.0 (short spread {short_spread_pct:.1f}% < 10%)"
    elif short_spread_pct < 20:
        d = 0.5
        bd["short_spread"] = f"+0.5 (short spread {short_spread_pct:.1f}% < 20%)"
    else:
        d = 0.0
        bd["short_spread"] = f"0.0 (short spread {short_spread_pct:.1f}% >= 20%)"
    bd["short_spread_delta"] = d
    score += d

    # LEAPS price
    if leaps_price_pct > 50:
        d = -3.0
        bd["leaps_price"] = f"-3.0 (LEAPS costs {leaps_price_pct:.1f}% of spot > 50%)"
    elif leaps_price_pct > 35:
        d = -2.0
        bd["leaps_price"] = f"-2.0 (LEAPS costs {leaps_price_pct:.1f}% of spot > 35%)"
    elif leaps_price_pct > 30:
        d = -1.0
        bd["leaps_price"] = f"-1.0 (LEAPS costs {leaps_price_pct:.1f}% of spot > 30%)"
    else:
        d = 0.0
        bd["leaps_price"] = f"0.0 (LEAPS costs {leaps_price_pct:.1f}% of spot <= 30%)"
    bd["leaps_price_delta"] = d
    score += d

    # IV level
    iv_pct = avg_iv * 100
    if 0.25 <= avg_iv <= 0.50:
        d = 2.0
        bd["iv"] = f"+2.0 (IV {iv_pct:.1f}% in ideal range 25-50%)"
    elif 0.20 <= avg_iv <= 0.60:
        d = 1.0
        bd["iv"] = f"+1.0 (IV {iv_pct:.1f}% in acceptable range 20-60%)"
    else:
        d = 0.0
        bd["iv"] = f"0.0 (IV {iv_pct:.1f}% outside range 20-60%)"
    bd["iv_delta"] = d
    score += d

    # Annual yield
    if annual_yield_est > 50:
        d = 2.0
        bd["yield"] = f"+2.0 (annual yield {annual_yield_est:.1f}% > 50%)"
    elif annual_yield_est > 30:
        d = 1.0
        bd["yield"] = f"+1.0 (annual yield {annual_yield_est:.1f}% > 30%)"
    elif annual_yield_est > 15:
        d = 0.5
        bd["yield"] = f"+0.5 (annual yield {annual_yield_est:.1f}% > 15%)"
    else:
        d = 0.0
        bd["yield"] = f"0.0 (annual yield {annual_yield_est:.1f}% <= 15%)"
    bd["yield_delta"] = d
    score += d

    # Premium efficiency
    if premium_efficiency is None:
        d = 0.0
        bd["premium_efficiency"] = "0.0 (premium efficiency unknown: LEAPS has no time value)"
    elif premium_efficiency >= 3.0:
        d = 2.0
        bd["premium_efficiency"] = f"+2.0 (premium efficiency {premium_efficiency:.2f} >= 3.0)"
    elif premium_efficiency >= 2.5:
        d = 1.0
        bd["premium_efficiency"] = f"+1.0 (premium efficiency {premium_efficiency:.2f} >= 2.5)"
    else:
        d = 0.0
        bd["premium_efficiency"] = f"0.0 (premium efficiency {premium_efficiency:.2f} < 2.5)"
    bd["premium_efficiency_delta"] = d
    score += d

    return round(score, 1), bd


def analyze_pmcc(
    symbol: str,
    min_leaps_days: int = 270,
    short_days_range: tuple = (7, 21),
    leaps_delta: float = 0.80,
    short_delta: float = 0.20,
    ticker=None,
) -> dict | None:
    """Analyze a symbol for PMCC suitability.

    `leaps_delta` is the target of the LEAPS; `short_delta` the limit of the short, which is
    the highest delta at or below it.
    """
    try:
        ticker = ticker or yf.Ticker(symbol)
        info = ticker.info
        current_price = get_current_price(info)

        if not current_price:
            hist = ticker.history(period="5d")
            if hist.empty:
                return None
            current_price = hist["Close"].iloc[-1]

        expirations = ticker.options
        if not expirations:
            return {"symbol": symbol, "error": "No options available"}

        # Count days from the first session a trade can be placed in: today, or the
        # next session when run on a weekend or market holiday
        trade_date = trading_date_on_or_after(datetime.now(_NY).date())

        # LEAPS expiries, nearest first
        leaps_expiries = []
        for exp in expirations:
            exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
            days_to_exp = (exp_date - trade_date).days
            if days_to_exp >= min_leaps_days:
                leaps_expiries.append((exp, days_to_exp))

        if not leaps_expiries:
            return {"symbol": symbol, "error": f"No LEAPS expiry >= {min_leaps_days} days found"}

        # Find short-term expiry
        short_expiry = None
        short_days = 0
        short_window = f"{short_days_range[0]}-{short_days_range[1]}"
        for exp in expirations:
            exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
            days_to_exp = (exp_date - trade_date).days
            if short_days_range[0] <= days_to_exp <= short_days_range[1]:
                short_expiry = exp
                short_days = days_to_exp
                break

        if not short_expiry:
            for exp in expirations:
                exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
                days_to_exp = (exp_date - trade_date).days
                if 5 <= days_to_exp <= 30:
                    short_expiry = exp
                    short_days = days_to_exp
                    short_window = "5-30 (fallback)"
                    break

        if not short_expiry:
            return {"symbol": symbol, "error": "No suitable short-term expiry found"}

        short_chain = ticker.option_chain(short_expiry)

        # Dividend yield — ignoring it biases recovered IV/delta on dividend payers
        div_yield = _dividend_yield(info, current_price)

        # LEAPS call from the nearest expiry that has one; Yahoo sometimes lists an
        # expiry with no strikes, so a later expiry can still qualify
        leaps_option = None
        for leaps_expiry, leaps_days in leaps_expiries:
            leaps_chain = ticker.option_chain(leaps_expiry)

            # Estimate IV from ATM options, with fallback to lastPrice-based IV
            atm_calls = leaps_chain.calls[
                (leaps_chain.calls["strike"] >= current_price * 0.95)
                & (leaps_chain.calls["strike"] <= current_price * 1.05)
            ]
            avg_iv = compute_atm_iv(
                atm_calls, current_price, leaps_expiry, q=div_yield, as_of=trade_date
            )

            leaps_strike, leaps_option = find_strike_by_delta(
                leaps_chain.calls,
                current_price,
                leaps_delta,
                leaps_days,
                avg_iv,
                max_strike=current_price * 1.02,
                q=div_yield,
                as_of=trade_date,
            )
            if leaps_option is not None:
                break

        if leaps_option is None:
            return {
                "symbol": symbol,
                "error": f"Could not find suitable LEAPS strike with delta ~{leaps_delta}",
            }

        # Find short call (must be above LEAPS strike)
        short_strike, short_option = find_strike_by_delta(
            short_chain.calls,
            current_price,
            short_delta,
            short_days,
            avg_iv,
            min_strike=leaps_strike + 0.01,
            q=div_yield,
            as_of=trade_date,
            max_delta=short_delta,
        )

        if short_option is None:
            return {
                "symbol": symbol,
                "error": f"Could not find short strike > LEAPS strike ${leaps_strike}",
            }

        # Calculate metrics — use effective_mid (falls back to lastPrice off-hours)
        leaps_mid = leaps_option["effective_mid"]
        leaps_bid = leaps_option.get("bid", 0) or 0
        leaps_ask = leaps_option.get("ask", 0) or 0
        if leaps_bid > 0 and leaps_ask > 0 and leaps_mid > 0:
            leaps_spread_pct = (leaps_ask - leaps_bid) / leaps_mid * 100
        else:
            leaps_spread_pct = 100  # unknown spread when using lastPrice

        short_mid = short_option["effective_mid"]
        short_bid = short_option.get("bid", 0) or 0
        short_ask = short_option.get("ask", 0) or 0
        if short_bid > 0 and short_ask > 0 and short_mid > 0:
            short_spread_pct = (short_ask - short_bid) / short_mid * 100
        else:
            short_spread_pct = 100  # unknown spread when using lastPrice

        leaps_intrinsic = max(0, current_price - leaps_strike)
        leaps_extrinsic = leaps_mid - leaps_intrinsic

        period_yield = (short_mid / leaps_mid * 100) if leaps_mid > 0 else 0
        annual_yield_est = period_yield * (365 / short_days) if short_days > 0 else 0

        # The LEAPS is bought at the ask; without one, the price it was valued at stands in
        leaps_price_pct = (leaps_ask if leaps_ask > 0 else leaps_mid) / current_price * 100
        premium_efficiency = (
            short_mid * 365 / short_days / leaps_extrinsic if leaps_extrinsic > 0 else None
        )

        remaining_T = (leaps_days - short_days) / 365
        leaps_value_at_short_expiry = black_scholes_price(
            S=short_strike,
            K=leaps_strike,
            T=remaining_T,
            r=0.05,
            sigma=avg_iv,
            option_type="call",
            q=div_yield,
        )
        max_profit = leaps_value_at_short_expiry + short_mid - leaps_mid
        roi_pct = (max_profit / leaps_mid * 100) if leaps_mid > 0 else 0

        leaps_liquidity = _to_int(leaps_option.get("volume")) + _to_int(
            leaps_option.get("openInterest")
        )
        short_liquidity = _to_int(short_option.get("volume")) + _to_int(
            short_option.get("openInterest")
        )

        actual_leaps_delta = leaps_option.get("calculated_delta", 0)
        actual_short_delta = short_option.get("calculated_delta", 0)

        # Base score (options structure)
        base_score, base_breakdown = compute_base_score(
            actual_leaps_delta=actual_leaps_delta,
            actual_short_delta=actual_short_delta,
            leaps_liquidity=leaps_liquidity,
            short_liquidity=short_liquidity,
            leaps_spread_pct=leaps_spread_pct,
            short_spread_pct=short_spread_pct,
            avg_iv=avg_iv,
            annual_yield_est=annual_yield_est,
            leaps_price_pct=leaps_price_pct,
            premium_efficiency=premium_efficiency,
            leaps_delta_target=leaps_delta,
            short_delta_limit=short_delta,
        )

        # Trend scoring
        hist = ticker.history(period="3mo")
        raw_indicators = compute_raw_indicators(hist)
        trend_delta, trend_breakdown = compute_trend_score(current_price, raw_indicators)

        # Growth against the same quarter last year
        revenue_growth = info.get("revenueGrowth")
        eps_growth = info.get("earningsGrowth")
        growth_delta, growth_breakdown = compute_growth_score(revenue_growth, eps_growth)

        # Earnings proximity scoring
        earnings_date_str = get_next_earnings_date(symbol)
        earnings_delta, earnings_breakdown = compute_earnings_score(
            earnings_date_str, short_days, as_of=trade_date
        )

        # Weekly-options availability (penalty-only)
        has_weeklies = has_weekly_options(expirations, trade_date)
        weekly_delta, weekly_breakdown = compute_weekly_options_score(has_weeklies)

        # Strike density from spot up to and including the short strike (penalty-only)
        short_strikes = short_chain.calls["strike"]
        num_strikes_to_short = int(
            ((short_strikes >= current_price) & (short_strikes <= short_strike)).sum()
        )
        strike_delta, strike_breakdown = compute_strike_density_score(num_strikes_to_short)

        # Short-premium adequacy (penalty-only)
        premium_delta, premium_breakdown = compute_short_premium_score(short_mid)

        points = (
            base_score
            + trend_delta
            + growth_delta
            + earnings_delta
            + weekly_delta
            + strike_delta
            + premium_delta
        )

        score_breakdown = {
            **base_breakdown,
            "trend_delta": trend_delta,
            "trend": trend_breakdown,
            **growth_breakdown,
            "earnings_delta": earnings_delta,
            "earnings": earnings_breakdown,
            **weekly_breakdown,
            **strike_breakdown,
            **premium_breakdown,
        }

        leaps_iv = leaps_option.get("calculated_iv", avg_iv)
        short_iv = short_option.get("calculated_iv", avg_iv)
        leaps_last_price = leaps_option.get("lastPrice", 0) or 0
        short_last_price = short_option.get("lastPrice", 0) or 0
        if pd.isna(leaps_last_price):
            leaps_last_price = 0.0
        if pd.isna(short_last_price):
            short_last_price = 0.0

        return {
            "symbol": symbol,
            "price": round(current_price, 2),
            "iv_pct": round(avg_iv * 100, 1),
            "pmcc_score": score_percent(points),
            "pmcc_points": round(points, 1),
            "max_points": MAX_TOTAL,
            "earnings_date": earnings_date_str,
            "industry": info.get("industry") or info.get("sector"),
            "description": _first_sentence(info.get("longBusinessSummary")),
            "has_weeklies": has_weeklies,
            "trade_date": trade_date.isoformat(),
            "short_window": short_window,
            "dividend_yield": round(div_yield, 4),
            "leaps": {
                "expiry": leaps_expiry,
                "days": leaps_days,
                "strike": leaps_strike,
                "delta": round(actual_leaps_delta, 3),
                "iv": round(leaps_iv, 4),
                "last_price": round(leaps_last_price, 2),
                "bid": round(leaps_bid, 2),
                "ask": round(leaps_ask, 2),
                "mid": round(leaps_mid, 2),
                "intrinsic": round(leaps_intrinsic, 2),
                "extrinsic": round(leaps_extrinsic, 2),
                "spread_pct": round(leaps_spread_pct, 1),
                "volume": _to_int(leaps_option.get("volume")),
                "oi": _to_int(leaps_option.get("openInterest")),
            },
            "short": {
                "expiry": short_expiry,
                "days": short_days,
                "strike": short_strike,
                "delta": round(actual_short_delta, 3),
                "iv": round(short_iv, 4),
                "last_price": round(short_last_price, 2),
                "bid": round(short_bid, 2),
                "ask": round(short_ask, 2),
                "mid": round(short_mid, 2),
                "spread_pct": round(short_spread_pct, 1),
                "volume": _to_int(short_option.get("volume")),
                "oi": _to_int(short_option.get("openInterest")),
            },
            "metrics": {
                "net_debit": round(leaps_mid - short_mid, 2),
                "short_yield_pct": round(period_yield, 2),
                "annual_yield_est_pct": round(annual_yield_est, 1),
                "max_profit": round(max_profit, 2),
                "roi_pct": round(roi_pct, 1),
                "leaps_price_pct": round(leaps_price_pct, 1),
                "premium_efficiency": None
                if premium_efficiency is None
                else round(premium_efficiency, 2),
                "capital_required": round(leaps_mid * 100, 2),
            },
            "growth": {
                "revenue_pct": None if revenue_growth is None else round(revenue_growth * 100, 1),
                "eps_pct": None if eps_growth is None else round(eps_growth * 100, 1),
            },
            "score_breakdown": score_breakdown,
        }

    except Exception as e:
        return {"symbol": symbol, "error": str(e)}
