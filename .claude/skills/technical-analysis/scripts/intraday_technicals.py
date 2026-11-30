#!/usr/bin/env python3
# ABOUTME: CLI wrapper for intraday (sub-daily) technical indicator computation.
# ABOUTME: Same RSI/MACD/ADX-DMI math as technicals.py, run on 5m/15m/etc bars instead of daily.

import argparse
import json

import pandas as pd
import yfinance as yf

from trading_skills.technicals import compute_raw_indicators, intraday_bar_warnings
from trading_skills.utils import generated_at_str

INTERVALS = ["1m", "2m", "5m", "15m", "30m", "60m"]

# RSI, EMA, MACD and ADX all depend on earlier values, so computing on today's
# session alone restarts them every morning (12 null bars at 10:30 on 5m). Fetch
# enough prior sessions that every indicator is warmed up at the open:
# 5d of 5m bars is ~390, 1mo of 60m bars is ~150. yfinance caps 1m at 7 days.
WARMUP_PERIOD = {
    "1m": "5d",
    "2m": "5d",
    "5m": "5d",
    "15m": "5d",
    "30m": "1mo",
    "60m": "1mo",
}


def _round(value, digits):
    return round(value, digits) if value is not None else None


def _format_et(ts: pd.Timestamp) -> str:
    if ts.tzinfo is not None:
        ts = ts.tz_convert("America/New_York")
    return ts.strftime("%Y-%m-%d %H:%M ET")


def _crossover(raw_cross: dict | None, index: pd.DatetimeIndex) -> dict | None:
    """Re-express the shared crossover helper's age as bars plus the crossover bar's time.

    detect_crossover counts bars but names the field "days_ago", which is only true
    on daily bars. Bars x interval would also be wrong across the overnight gap, so
    the crossover is located by its bar timestamp instead.
    """
    if raw_cross is None:
        return None
    bars_ago = raw_cross["days_ago"]
    return {
        "direction": raw_cross["direction"],
        "bars_ago": bars_ago,
        "crossed_at": _format_et(index[-1 - bars_ago]),
    }


def prior_session_close(daily: pd.DataFrame, session_date) -> float | None:
    """Official close of the last daily bar before session_date, or None."""
    if daily is None or daily.empty:
        return None
    prior = daily[pd.Index(daily.index.date) < session_date]["Close"].dropna()
    return float(prior.iloc[-1]) if not prior.empty else None


def _price(df: pd.DataFrame, prev_close: float | None) -> dict:
    """Last price and its change vs. the previous session's close.

    prev_close should come from daily bars: on half days yfinance can drop the last
    partial intraday bar (no 12:30 bar on 60m), and even the last 5m bar's close
    misses the closing auction. Without it, fall back to the last prior intraday bar.
    """
    last_close = float(df["Close"].iloc[-1])
    dates = pd.Series(df.index.date, index=df.index)
    session_date = dates.iloc[-1]
    if prev_close is None:
        prior = df[dates < session_date]
        prev_close = float(prior["Close"].iloc[-1]) if not prior.empty else None
    price = {
        "current": round(last_close, 2),
        "session_date": str(session_date),
        "session_bars": int((dates == session_date).sum()),
        "prev_close": None,
        "change": None,
        "change_pct": None,
    }
    if prev_close is not None:
        price["prev_close"] = round(prev_close, 2)
        price["change"] = round(last_close - prev_close, 2)
        price["change_pct"] = round((last_close / prev_close - 1) * 100, 2)
    return price


def build_result(
    symbol: str,
    interval: str,
    period: str,
    df: pd.DataFrame,
    daily: pd.DataFrame | None = None,
) -> dict:
    """Compute the intraday indicator payload from an OHLCV frame.

    daily (optional) supplies the official prior-session close for price.change.
    """
    df = df.dropna(subset=["Close"])
    result = {
        "symbol": symbol,
        "interval": interval,
        "period": period,
        "bars": len(df),
    }

    if df.empty:
        result["error"] = "No intraday data returned"
        return result

    session_date = df.index[-1].date()
    result["price"] = _price(df, prior_session_close(daily, session_date))
    result["warnings"] = intraday_bar_warnings(len(df))

    raw = compute_raw_indicators(df)
    result["indicators"] = {
        "rsi": _round(raw["rsi"], 2),
        "macd": {
            "macd": _round(raw["macd_line"], 4),
            "signal": _round(raw["macd_signal"], 4),
            "histogram": _round(raw["macd_hist"], 4),
            "prev_histogram": _round(raw["prev_macd_hist"], 4),
        },
        "ema": {
            "ema9": _round(raw["ema9"], 2),
            "ema21": _round(raw["ema21"], 2),
            "crossover": _crossover(raw["ema_crossover"], df.index),
        },
        "adx": {
            "adx": _round(raw["adx"], 2),
            "dmp": _round(raw["dmp"], 2),
            "dmn": _round(raw["dmn"], 2),
        },
    }
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute RSI/MACD/ADX-DMI on intraday bars (for same-day/next-day monitoring)"
    )
    parser.add_argument("symbol", help="Ticker symbol")
    parser.add_argument(
        "--interval", default="5m", choices=INTERVALS, help="Bar size (default: 5m)"
    )
    parser.add_argument(
        "--period",
        choices=["5d", "1mo"],
        help="History to compute on (default: 5d for 1m-15m, 1mo for 30m-60m)",
    )
    return parser


def main():
    args = build_parser().parse_args()
    symbol = args.symbol.upper()
    period = args.period or WARMUP_PERIOD[args.interval]
    ticker = yf.Ticker(symbol)
    df = ticker.history(period=period, interval=args.interval)
    daily = ticker.history(period="10d", interval="1d")
    result = build_result(symbol, args.interval, period, df, daily)
    result["generated_at"] = generated_at_str()
    result["data_delay"] = "15min"
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
