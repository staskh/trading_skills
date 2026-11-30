# ABOUTME: Tests for the intraday_technicals.py skill script.
# ABOUTME: Feeds synthetic intraday bars to build_result; no network.

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SKILL_DIR = Path(__file__).parent.parent / ".claude/skills/technical-analysis"
SCRIPT = SKILL_DIR / "scripts/intraday_technicals.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("intraday_technicals", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_mod = _load_script()
build_result = _mod.build_result
build_parser = _mod.build_parser
WARMUP_PERIOD = _mod.WARMUP_PERIOD

SESSION_BARS_5M = 78  # 09:30-15:55 ET


def session_index(day: str, n: int) -> pd.DatetimeIndex:
    return pd.date_range(f"{day} 09:30", periods=n, freq="5min", tz="America/New_York")


def make_bars(closes, index: pd.DatetimeIndex) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": closes,
            "High": closes + 0.5,
            "Low": closes - 0.5,
            "Close": closes,
            "Volume": np.full(len(closes), 1000),
        },
        index=index,
    )


def two_sessions(prior_closes, today_closes) -> pd.DataFrame:
    """Prior session's bars, then today's after the overnight gap."""
    index = session_index("2026-11-04", len(prior_closes)).append(
        session_index("2026-11-05", len(today_closes))
    )
    return make_bars(list(prior_closes) + list(today_closes), index)


class TestPrice:
    def test_change_vs_prior_session_close(self):
        df = two_sessions(np.full(SESSION_BARS_5M, 100.0), [101.0, 103.0, 105.0])
        price = build_result("TEST", "5m", "5d", df)["price"]
        assert price["current"] == 105.0
        assert price["prev_close"] == 100.0
        assert price["change"] == 5.0
        assert price["change_pct"] == 5.0
        assert price["session_date"] == "2026-11-05"
        assert price["session_bars"] == 3

    def test_daily_close_overrides_last_intraday_bar(self):
        """Half day: the last partial intraday bar can be missing, so prefer the daily close."""
        df = two_sessions([100.0, 99.0], [104.0])
        daily = pd.DataFrame(
            {"Close": [95.0, 100.5, 104.0]},
            index=pd.DatetimeIndex(
                ["2026-11-03", "2026-11-04", "2026-11-05"], tz="America/New_York"
            ),
        )
        price = build_result("TEST", "5m", "5d", df, daily)["price"]
        assert price["prev_close"] == 100.5
        assert price["change"] == 3.5

    def test_single_session_has_no_prior_close(self):
        df = make_bars([100.0, 102.0], session_index("2026-11-05", 2))
        price = build_result("TEST", "5m", "5d", df)["price"]
        assert price["prev_close"] is None
        assert price["change"] is None


class TestWarmup:
    def test_early_session_uses_prior_bars(self):
        """Ten minutes after the open, indicators are already warmed up by yesterday's bars."""
        prior = 100 + np.sin(np.linspace(0, 6, SESSION_BARS_5M))
        df = two_sessions(prior, [100.5, 100.7])
        result = build_result("TEST", "5m", "5d", df)
        assert result["price"]["session_bars"] == 2
        assert result["warnings"] == []
        indicators = result["indicators"]
        assert indicators["rsi"] is not None
        assert indicators["adx"]["adx"] is not None
        assert indicators["macd"]["signal"] is not None

    def test_thin_history_warns_and_nulls(self):
        df = make_bars(np.linspace(100, 101, 10), session_index("2026-11-05", 10))
        result = build_result("TEST", "5m", "5d", df)
        assert result["warnings"]
        assert result["indicators"]["rsi"] is None

    def test_every_interval_has_a_warmup_period(self):
        assert set(WARMUP_PERIOD) == {"1m", "2m", "5m", "15m", "30m", "60m"}


class TestCrossover:
    def test_age_in_bars_and_bar_timestamp(self):
        # Falling then rising closes: EMA9 crosses above EMA21 near the end.
        closes = list(np.linspace(110, 100, 40)) + list(np.linspace(100, 112, 20))
        df = make_bars(closes, session_index("2026-11-05", len(closes)))
        cross = build_result("TEST", "5m", "5d", df)["indicators"]["ema"]["crossover"]
        assert cross["direction"] == "up"
        assert "days_ago" not in cross
        expected = df.index[-1 - cross["bars_ago"]].strftime("%Y-%m-%d %H:%M ET")
        assert cross["crossed_at"] == expected

    def test_crossover_before_overnight_gap_keeps_prior_date(self):
        """A crossover late yesterday is dated yesterday, not bars x 5 minutes ago."""
        prior = list(np.linspace(110, 100, 60)) + list(np.linspace(100, 104, 18))
        today = list(np.linspace(104.2, 106, 3))
        cross = build_result("TEST", "5m", "5d", two_sessions(prior, today))["indicators"]["ema"][
            "crossover"
        ]
        assert cross["direction"] == "up"
        assert cross["crossed_at"].startswith("2026-11-04")


class TestEdgeCases:
    def test_empty_frame_returns_error(self):
        df = make_bars([], session_index("2026-11-05", 0))
        result = build_result("TEST", "5m", "5d", df)
        assert result["bars"] == 0
        assert "error" in result

    def test_nan_closes_dropped(self):
        df = make_bars([100, np.nan, 102], session_index("2026-11-05", 3))
        assert build_result("TEST", "5m", "5d", df)["bars"] == 2


class TestParser:
    def test_defaults(self):
        args = build_parser().parse_args(["NBIS"])
        assert args.interval == "5m"
        assert args.period is None

    @pytest.mark.parametrize("bad", [["--interval", "1d"], ["--period", "1d"], ["--period", "1y"]])
    def test_rejects_unsupported_values(self, bad):
        with pytest.raises(SystemExit):
            build_parser().parse_args(["NBIS", *bad])
