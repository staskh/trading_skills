# ABOUTME: Daily mention counts and sentiment index for a ticker from the AssetFeed API.
# ABOUTME: Optional data source; needs ASSETFEED_API_KEY in the environment or in .env.

import os
from datetime import date, datetime, timezone
from statistics import median

import requests
from dotenv import load_dotenv

from trading_skills.utils import trading_sessions

API_URL = "https://api.assetfeed.com/api/v2/get_chart_data"
# 7 days is the window every key includes; the longer ones need a key that has them.
DAYS_CHOICES = (7, 14, 30, 90)
# Fewer other sessions than this is not enough to call anything "usual".
MIN_BASELINE_SESSIONS = 3


class MentionsError(Exception):
    """The API refused or could not answer a request."""


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _refusal(status: int, code: str | None) -> str | None:
    """What the user can do when the key is refused, or None for other errors."""
    if status == 401:
        return "the API key was not accepted, check ASSETFEED_API_KEY"
    if status == 403:
        if code == "tier_restricted":
            return "this key does not include that many days, use --days 7"
        return "this key has no access to the data right now"
    if status == 429:
        if code in ("rate_limited", "too_many_invalid_keys"):
            return "too many requests for now, try again later"
        return "this key has no requests left for now"
    return None


def _fetch_series(
    symbol: str, asset_class: str, kind: str, key: str, days: int
) -> tuple[str, list[dict]]:
    """Return (asset name, completed days oldest first) for one kind of chart series."""
    try:
        response = requests.get(
            API_URL,
            params={"class": asset_class, "identifier": symbol, "kind": kind, "days": days},
            headers={"Authorization": f"Bearer {key}"},
            timeout=15,
        )
    except requests.RequestException as exc:
        raise MentionsError(f"AssetFeed API request failed: {type(exc).__name__}") from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}

    if response.status_code != 200 or not body.get("success"):
        error = body.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        message = error.get("message") if isinstance(error, dict) else body.get("message")
        message = _refusal(response.status_code, code) or message
        detail = f": {message}" if message else ""
        raise MentionsError(f"AssetFeed API {response.status_code}{detail}")

    data = body.get("data") or {}
    today = str(_utc_today())
    # The current UTC day is still being counted, so it would read as unusually low.
    series = sorted(
        (p for p in data.get("series") or [] if p["date"] < today), key=lambda p: p["date"]
    )
    return (data.get("asset") or {}).get("name", symbol), series


def _summarize_mentions(series: list[dict]) -> dict:
    """Compare the latest NYSE session with the other sessions in the window.

    Weekends and market holidays draw far fewer mentions for stocks, so they are
    listed but take no part in the comparison.
    """
    sessions = {str(d) for d in trading_sessions(series[0]["date"], series[-1]["date"])}
    points = [
        {"date": p["date"], "mentions": p["value"], "market_open": p["date"] in sessions}
        for p in series
    ]
    counted = [p for p in points if p["mentions"] is not None]
    open_days = [p for p in counted if p["market_open"]]
    latest = open_days[-1] if open_days else None
    others = [p["mentions"] for p in open_days[:-1]]
    usual = median(others) if len(others) >= MIN_BASELINE_SESSIONS else None
    ratio = round(latest["mentions"] / usual, 2) if usual else None

    result = {
        "series": points,
        "total": sum(p["mentions"] for p in counted),
        "latest_session": (
            {"date": latest["date"], "mentions": latest["mentions"]} if latest else None
        ),
        "usual_session": usual,
        "latest_vs_usual": ratio,
    }
    if ratio is None:
        result["comparison_note"] = "No comparison: not enough market sessions with mentions."
    return result


def _summarize_sentiment(series: list[dict]) -> dict:
    """Summarize the 0-100 sentiment index. A null day is unknown, not zero."""
    points = [{"date": p["date"], "value": p["value"]} for p in series]
    values = [p["value"] for p in points if p["value"] is not None]
    return {
        "series": points,
        "average": round(sum(values) / len(values), 1) if values else None,
        "days_with_value": len(values),
        "latest": points[-1] if points else None,
    }


def get_ticker_mentions(symbol: str, asset_class: str = "stock", days: int = 7) -> dict:
    """Mention counts and sentiment index for a stock or ETF over the last ``days`` days."""
    symbol = symbol.strip().upper()
    result = {
        "symbol": symbol,
        "asset_class": asset_class,
        "source": "AssetFeed",
        "data_delay": "n/a",
    }
    load_dotenv()
    key = os.getenv("ASSETFEED_API_KEY")
    if not key:
        result["error"] = "ASSETFEED_API_KEY is not set (environment or .env file)"
        return result

    try:
        name, mentions = _fetch_series(symbol, asset_class, "mentions", key, days)
    except MentionsError as exc:
        result["error"] = str(exc)
        return result
    if not mentions:
        result["error"] = f"No mention data returned for {symbol}"
        return result

    latest_date = mentions[-1]["date"]
    result.update(
        name=name,
        latest_date=latest_date,
        data_delay=f"daily data, latest day {latest_date} UTC",
        mentions=_summarize_mentions(mentions),
    )
    try:
        _, index = _fetch_series(symbol, asset_class, "index", key, days)
        result["sentiment"] = _summarize_sentiment(index)
    except MentionsError as exc:
        result["sentiment"] = None
        result["sentiment_error"] = str(exc)
    return result
