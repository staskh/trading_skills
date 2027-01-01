# ABOUTME: Tests for PMCC scanner module using real Yahoo Finance data.
# ABOUTME: Validates PMCC scoring, option chain analysis, and constraints.


from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

import pandas as pd
import pytest

import trading_skills.scanner_pmcc as spm
from trading_skills.black_scholes import black_scholes_price
from trading_skills.scanner_pmcc import (
    _dividend_yield,
    analyze_pmcc,
    compute_atm_iv,
    compute_base_score,
    compute_earnings_score,
    compute_growth_score,
    compute_short_premium_score,
    compute_strike_density_score,
    compute_trend_score,
    compute_weekly_options_score,
    find_strike_by_delta,
    format_scan_markdown,
    format_scan_results,
    has_weekly_options,
    score_percent,
)
from trading_skills.utils import trading_date_on_or_after


def _today() -> date:
    """Today in New York, the scanner's clock: CI runs on UTC, a day ahead in the evening."""
    return datetime.now(spm._NY).date()


def _trade_date() -> date:
    """The date the scanner counts expiries from: today, or the next session when closed."""
    return trading_date_on_or_after(_today())


class TestAnalyzePMCC:
    """Tests for PMCC analysis with real data."""

    def test_valid_symbol(self):
        result = analyze_pmcc("AAPL")
        assert result is not None
        assert result["symbol"] == "AAPL"
        # Should have either data or error
        assert "pmcc_score" in result or "error" in result

    def test_has_leaps_data(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert "leaps" in result
            leaps = result["leaps"]
            for field in ["expiry", "strike", "delta", "iv", "last_price", "bid", "ask", "mid"]:
                assert field in leaps, f"Missing LEAPS field: {field}"

    def test_has_short_data(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert "short" in result
            short = result["short"]
            for field in ["expiry", "strike", "delta", "iv", "last_price", "bid", "ask", "mid"]:
                assert field in short, f"Missing short field: {field}"

    def test_has_metrics(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert "metrics" in result
            metrics = result["metrics"]
            for field in [
                "net_debit",
                "short_yield_pct",
                "annual_yield_est_pct",
                "capital_required",
            ]:
                assert field in metrics, f"Missing metrics field: {field}"

    def test_short_strike_above_leaps(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert result["short"]["strike"] > result["leaps"]["strike"]

    def test_delta_ranges(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert 0 <= result["leaps"]["delta"] <= 1
            assert 0 <= result["short"]["delta"] <= 1

    def test_score_range(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert 0 <= result["pmcc_score"] <= 100
            # Base -3..+13, trend -2..+2, growth -1..+1, earnings -2..+1, weekly -1..0,
            # strike -2..0, short_premium -1..0
            assert -12 <= result["pmcc_points"] <= 17

    def test_has_score_breakdown(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert "score_breakdown" in result
            breakdown = result["score_breakdown"]
            assert "trend" in breakdown
            assert "earnings" in breakdown

    def test_score_breakdown_shows_trend_adjustment(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            breakdown = result["score_breakdown"]
            assert "trend_delta" in breakdown
            assert isinstance(breakdown["trend_delta"], float | int)

    def test_score_breakdown_shows_earnings_adjustment(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            breakdown = result["score_breakdown"]
            assert "earnings_delta" in breakdown
            assert isinstance(breakdown["earnings_delta"], float | int)

    def test_score_breakdown_has_all_base_components(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            bd = result["score_breakdown"]
            for key in [
                "leaps_delta_delta",
                "leaps_delta",
                "short_delta_delta",
                "short_delta",
                "leaps_liquidity_delta",
                "leaps_liquidity",
                "short_liquidity_delta",
                "short_liquidity",
                "leaps_spread_delta",
                "leaps_spread",
                "short_spread_delta",
                "short_spread",
                "iv_delta",
                "iv",
                "yield_delta",
                "yield",
                "leaps_price_delta",
                "leaps_price",
                "premium_efficiency_delta",
                "premium_efficiency",
                "revenue_growth_delta",
                "revenue_growth",
                "eps_growth_delta",
                "eps_growth",
            ]:
                assert key in bd, f"Missing score_breakdown key: {key}"

    def test_reports_growth_of_the_company(self):
        growth = analyze_pmcc("AAPL")["growth"]
        assert -100 < growth["revenue_pct"] < 1000
        assert set(growth) == {"revenue_pct", "eps_pct"}

    def test_score_is_the_share_of_the_maximum(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert result["max_points"] == 17
            share = max(0, result["pmcc_points"]) / 17 * 100
            assert result["pmcc_score"] == round(share, 1)

    def test_score_breakdown_deltas_sum_to_the_points(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" not in result:
            return
        bd = result["score_breakdown"]
        total = sum(bd[k] for k in bd if k.endswith("_delta") and isinstance(bd[k], (int, float)))
        assert abs(round(total, 1) - result["pmcc_points"]) < 0.01

    def test_iv_positive(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert result["iv_pct"] > 0

    def test_capital_required(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            expected = result["leaps"]["mid"] * 100
            assert abs(result["metrics"]["capital_required"] - expected) < 1.0

    def test_net_debit(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            expected = result["leaps"]["mid"] - result["short"]["mid"]
            assert abs(result["metrics"]["net_debit"] - expected) < 0.02

    def test_max_profit_uses_bs_leaps_value(self):
        """Max profit should use BS-priced LEAPS at short expiry, not just intrinsic."""
        result = analyze_pmcc("AAPL")
        if "pmcc_score" not in result:
            return
        leaps = result["leaps"]
        short = result["short"]
        metrics = result["metrics"]

        # LEAPS still has significant time remaining at short expiry
        remaining_days = leaps["days"] - short["days"]
        assert remaining_days > 200  # LEAPS should have 200+ days left

        # BS-priced LEAPS at short expiry (stock at short strike) includes time value,
        # so max_profit must exceed the intrinsic-only estimate
        intrinsic_only = (short["strike"] - leaps["strike"]) + short["mid"] - leaps["mid"]
        assert metrics["max_profit"] > intrinsic_only

        # Verify max_profit matches BS calculation (dividend-adjusted)
        remaining_T = remaining_days / 365
        iv = result["iv_pct"] / 100
        leaps_value_at_short_expiry = black_scholes_price(
            S=short["strike"],
            K=leaps["strike"],
            T=remaining_T,
            r=0.05,
            sigma=iv,
            option_type="call",
            q=result["dividend_yield"],
        )
        expected_max_profit = leaps_value_at_short_expiry + short["mid"] - leaps["mid"]
        # iv_pct is rounded to 1 decimal, so allow tolerance for BS repricing error
        assert abs(metrics["max_profit"] - expected_max_profit) < 0.10

    def test_leaps_iv_is_positive(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert result["leaps"]["iv"] > 0

    def test_short_iv_is_positive(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert result["short"]["iv"] > 0

    def test_has_earnings_date(self):
        result = analyze_pmcc("AAPL")
        if "pmcc_score" in result:
            assert "earnings_date" in result

    def test_symbol_without_options(self):
        result = analyze_pmcc("BRK.A")
        # May return None or dict with error
        assert result is None or "error" in result


class TestComputeTrendScore:
    """Tests for trend scoring pure function."""

    def _bullish_raw(self, price=100.0):
        return {
            "rsi": 60.0,
            "sma50": 90.0,  # price above
            "macd_line": 1.0,
            "macd_signal": 0.5,  # macd above signal
        }

    def _bearish_raw(self, price=100.0):
        return {
            "rsi": 40.0,
            "sma50": 110.0,  # price below
            "macd_line": -0.5,
            "macd_signal": 0.0,  # macd below signal
        }

    def test_bullish_gives_positive_delta(self):
        delta, breakdown = compute_trend_score(100.0, self._bullish_raw())
        assert delta > 0

    def test_bearish_gives_negative_delta(self):
        delta, breakdown = compute_trend_score(100.0, self._bearish_raw())
        assert delta < 0

    def test_breakdown_has_sma50_key(self):
        _, breakdown = compute_trend_score(100.0, self._bullish_raw())
        assert "sma50" in breakdown

    def test_breakdown_has_rsi_key(self):
        _, breakdown = compute_trend_score(100.0, self._bullish_raw())
        assert "rsi" in breakdown

    def test_breakdown_has_macd_key(self):
        _, breakdown = compute_trend_score(100.0, self._bullish_raw())
        assert "macd" in breakdown

    def test_missing_indicators_handled(self):
        raw = {"rsi": None, "sma50": None, "macd_line": None, "macd_signal": None}
        delta, breakdown = compute_trend_score(100.0, raw)
        assert delta == 0.0

    def test_max_bullish_score(self):
        delta, _ = compute_trend_score(100.0, self._bullish_raw())
        assert delta == 2.0

    def test_rsi_above_70_earns_nothing(self):
        points = {
            rsi: compute_trend_score(100.0, {"rsi": rsi})[0] for rsi in (49.9, 50.0, 70.0, 70.1)
        }
        assert points == {49.9: -0.5, 50.0: 0.5, 70.0: 0.5, 70.1: 0.0}

    def test_max_bearish_score(self):
        delta, _ = compute_trend_score(100.0, self._bearish_raw())
        assert delta == -2.0


class TestComputeBaseScore:
    """Tests for base scoring pure function."""

    def _perfect(self):
        return dict(
            actual_leaps_delta=0.80,
            actual_short_delta=0.20,
            leaps_liquidity=200,
            short_liquidity=1000,
            leaps_spread_pct=3.0,
            short_spread_pct=5.0,
            avg_iv=0.35,
            annual_yield_est=60.0,
            leaps_price_pct=25.0,
            premium_efficiency=3.5,
            leaps_delta_target=0.80,
            short_delta_limit=0.20,
        )

    def _points(self, component, **changes):
        _, bd = compute_base_score(**{**self._perfect(), **changes})
        return bd[f"{component}_delta"]

    def test_perfect_inputs_score_13(self):
        score, _ = compute_base_score(**self._perfect())
        assert score == 13.0

    def test_short_delta_scores_only_up_to_its_limit(self):
        points = {
            d: self._points("short_delta", actual_short_delta=d)
            for d in (0.09, 0.10, 0.14, 0.15, 0.20, 0.201, 0.25)
        }
        assert points == {0.09: 0, 0.10: 0.5, 0.14: 0.5, 0.15: 1, 0.20: 1, 0.201: 0, 0.25: 0}

    def test_short_delta_limit_is_a_parameter(self):
        assert self._points("short_delta", actual_short_delta=0.25, short_delta_limit=0.25) == 1

    def test_leaps_price_costs_points_above_30_percent_of_spot(self):
        points = {
            pct: self._points("leaps_price", leaps_price_pct=pct)
            for pct in (30.0, 30.1, 35.0, 35.1, 50.0, 50.1)
        }
        assert points == {30.0: 0, 30.1: -1, 35.0: -1, 35.1: -2, 50.0: -2, 50.1: -3}

    def test_premium_efficiency_points(self):
        points = {
            e: self._points("premium_efficiency", premium_efficiency=e)
            for e in (2.49, 2.5, 2.99, 3.0, None)
        }
        assert points == {2.49: 0, 2.5: 1, 2.99: 1, 3.0: 2, None: 0}

    def test_breakdown_has_all_keys(self):
        _, bd = compute_base_score(**self._perfect())
        for key in [
            "leaps_delta_delta",
            "leaps_delta",
            "short_delta_delta",
            "short_delta",
            "leaps_liquidity_delta",
            "leaps_liquidity",
            "short_liquidity_delta",
            "short_liquidity",
            "leaps_spread_delta",
            "leaps_spread",
            "short_spread_delta",
            "short_spread",
            "iv_delta",
            "iv",
            "yield_delta",
            "yield",
        ]:
            assert key in bd, f"Missing key: {key}"

    def test_deltas_sum_to_score(self):
        score, bd = compute_base_score(**self._perfect())
        total = sum(bd[k] for k in bd if k.endswith("_delta") and isinstance(bd[k], (int, float)))
        assert abs(total - score) < 0.01

    def test_poor_leaps_delta_scores_lower(self):
        kwargs = self._perfect()
        kwargs["actual_leaps_delta"] = 0.50  # far from target
        score, _ = compute_base_score(**kwargs)
        assert score < 13.0

    def test_low_liquidity_scores_lower(self):
        kwargs = self._perfect()
        kwargs["leaps_liquidity"] = 5
        kwargs["short_liquidity"] = 10
        score, _ = compute_base_score(**kwargs)
        assert score < 13.0

    def test_high_iv_scores_lower(self):
        kwargs = self._perfect()
        kwargs["avg_iv"] = 0.80  # too high
        score, _ = compute_base_score(**kwargs)
        assert score < 13.0

    def test_breakdown_explanation_strings(self):
        _, bd = compute_base_score(**self._perfect())
        # Explanation strings should start with + or -
        for key in [
            "leaps_delta",
            "short_delta",
            "leaps_liquidity",
            "short_liquidity",
            "leaps_spread",
            "short_spread",
            "iv",
            "yield",
        ]:
            assert isinstance(bd[key], str), f"{key} should be a string"
            assert bd[key].startswith("+") or bd[key].startswith("0"), (
                f"{key} explanation should start with '+' or '0', got: {bd[key]}"
            )


class TestScorePercent:
    """The score is the share of the maximum points, so new conditions keep the scale."""

    def test_maximum_is_100(self):
        assert spm.MAX_TOTAL == 17
        assert score_percent(17.0) == 100.0

    def test_share_of_the_maximum(self):
        assert score_percent(8.5) == 50.0
        assert score_percent(7.0, maximum=14) == 50.0

    def test_negative_points_score_zero(self):
        assert score_percent(-3.0) == 0.0


class TestGrowthScore:
    """Revenue and EPS against the same quarter last year."""

    def test_growing(self):
        points, bd = compute_growth_score(0.12, 0.05)
        assert points == 1.0
        assert bd["revenue_growth_delta"] == 0.5
        assert bd["eps_growth_delta"] == 0.5

    def test_shrinking(self):
        assert compute_growth_score(-0.01, -0.40)[0] == -1.0

    def test_unchanged_and_unknown_earn_nothing(self):
        points, bd = compute_growth_score(0.0, None)
        assert points == 0.0
        assert "unknown" in bd["eps_growth"]


class TestComputeEarningsScore:
    """Tests for earnings proximity scoring pure function."""

    def _future_date(self, days):
        return (_today() + timedelta(days=days)).strftime("%Y-%m-%d")

    def test_far_earnings_gives_bonus(self):
        delta, _ = compute_earnings_score(self._future_date(60), short_days=14)
        assert delta == 1.0

    def test_earnings_within_short_expiry_gives_penalty(self):
        delta, _ = compute_earnings_score(self._future_date(7), short_days=14)
        assert delta < 0

    def test_earnings_between_short_and_45d_gives_penalty(self):
        delta, _ = compute_earnings_score(self._future_date(35), short_days=14)
        assert delta < 0

    def test_no_earnings_date_gives_neutral(self):
        delta, breakdown = compute_earnings_score(None, short_days=14)
        assert delta == 0.0

    def test_past_earnings_gives_neutral(self):
        delta, _ = compute_earnings_score(self._future_date(-10), short_days=14)
        assert delta == 0.0

    def test_breakdown_has_earnings_key(self):
        _, breakdown = compute_earnings_score(self._future_date(60), short_days=14)
        assert "earnings" in breakdown

    def test_earnings_exactly_at_short_expiry_gives_penalty(self):
        delta, _ = compute_earnings_score(self._future_date(14), short_days=14)
        assert delta < 0


class TestFormatScanResults:
    """Tests for format_scan_results."""

    def test_sorts_by_score_descending(self):
        results = [
            {"symbol": "A", "pmcc_score": 3, "metrics": {"annual_yield_est_pct": 10}},
            {"symbol": "B", "pmcc_score": 7, "metrics": {"annual_yield_est_pct": 20}},
            {"symbol": "C", "pmcc_score": 5, "metrics": {"annual_yield_est_pct": 15}},
        ]
        output = format_scan_results(results)
        scores = [r["pmcc_score"] for r in output["results"]]
        assert scores == [7, 5, 3]

    def test_filters_errors(self):
        results = [
            {"symbol": "A", "pmcc_score": 5, "metrics": {"annual_yield_est_pct": 10}},
            {"symbol": "B", "error": "No options"},
        ]
        output = format_scan_results(results)
        assert output["count"] == 1
        assert len(output["errors"]) == 1
        assert output["errors"][0]["symbol"] == "B"

    def test_secondary_sort_by_yield(self):
        results = [
            {"symbol": "A", "pmcc_score": 5, "metrics": {"annual_yield_est_pct": 10}},
            {"symbol": "B", "pmcc_score": 5, "metrics": {"annual_yield_est_pct": 30}},
        ]
        output = format_scan_results(results)
        symbols = [r["symbol"] for r in output["results"]]
        assert symbols == ["B", "A"]

    def test_handles_missing_metrics(self):
        results = [
            {"symbol": "A", "pmcc_score": 5},
        ]
        output = format_scan_results(results)
        assert output["count"] == 1

    def test_includes_scan_date(self):
        output = format_scan_results([])
        assert "scan_date" in output

    def test_empty_results(self):
        output = format_scan_results([])
        assert output["count"] == 0
        assert output["results"] == []
        assert output["errors"] == []


def _one_year_out() -> str:
    """Expiry one year from today, keeping time-to-expiry fixed as the calendar advances."""
    return (_today() + timedelta(days=365)).isoformat()


def _make_chain(strikes, bids, asks, last_prices, ivs, last_trade="2026-05-16"):
    return pd.DataFrame(
        {
            "strike": strikes,
            "bid": bids,
            "ask": asks,
            "lastPrice": last_prices,
            "impliedVolatility": ivs,
            "volume": [0] * len(strikes),
            "openInterest": [100] * len(strikes),
            "lastTradeDate": [pd.Timestamp(last_trade)] * len(strikes),
        }
    )


class TestFindStrikeByDeltaOffHours:
    """find_strike_by_delta must use lastPrice when bid=ask=0 (off-hours)."""

    def test_finds_strike_when_only_last_price_available(self):
        chain = _make_chain(
            strikes=[80.0, 90.0, 100.0, 110.0, 120.0],
            bids=[0.0] * 5,
            asks=[0.0] * 5,
            last_prices=[22.0, 14.0, 7.0, 2.5, 0.5],
            ivs=[0.30] * 5,
        )
        strike, option = find_strike_by_delta(chain, 100.0, 0.80, 365, 0.30)
        assert option is not None, "Should find a strike using lastPrice as fallback"

    def test_returns_none_when_all_prices_zero(self):
        chain = _make_chain(
            strikes=[80.0, 90.0, 100.0, 110.0, 120.0],
            bids=[0.0] * 5,
            asks=[0.0] * 5,
            last_prices=[0.0] * 5,
            ivs=[0.30] * 5,
        )
        strike, option = find_strike_by_delta(chain, 100.0, 0.80, 365, 0.30)
        assert option is None

    def test_prefers_bid_ask_over_last_price(self):
        """When both are available, bid/ask mid should take precedence."""
        chain = _make_chain(
            strikes=[85.0, 90.0],
            bids=[14.0, 10.0],
            asks=[15.0, 11.0],
            last_prices=[5.0, 5.0],  # stale last price
            ivs=[0.30, 0.30],
        )
        strike, option = find_strike_by_delta(chain, 100.0, 0.80, 365, 0.30)
        assert option is not None
        # mid should be from bid/ask, not lastPrice
        assert option["effective_mid"] == (option["bid"] + option["ask"]) / 2

    def test_delta_computed_from_last_price_iv_not_avg_iv(self):
        """When bid=ask=0, delta must use IV derived from lastPrice, not the passed-in avg_iv.

        Setup: short-dated OTM call (10 days, strike 105 on stock at 100).
        lastPrice=1.50 implies ~30% IV, giving delta ~0.27.
        avg_iv=0.80 (wrong LEAPS-derived value) would give a very different delta.
        The test verifies the delta is close to the lastPrice-implied value.
        """
        from trading_skills.black_scholes import black_scholes_delta, implied_volatility

        spot, strike, last_price, expiry_days = 100.0, 105.0, 1.50, 10
        last_trade = (_today() - timedelta(days=1)).strftime("%Y-%m-%d")
        chain = _make_chain(
            strikes=[strike],
            bids=[0.0],
            asks=[0.0],
            last_prices=[last_price],
            ivs=[0.001],  # bad yfinance data
            last_trade=last_trade,
        )

        wrong_avg_iv = 0.80
        _, option = find_strike_by_delta(chain, spot, 0.20, expiry_days, wrong_avg_iv)
        assert option is not None

        # Compute expected delta from lastPrice IV
        T_last = (expiry_days + 1) / 365  # +1 day because lastTradeDate is yesterday
        iv_from_last = implied_volatility(last_price, spot, strike, T_last, 0.05, "call")
        expected_delta = black_scholes_delta(
            spot, strike, expiry_days / 365, 0.05, iv_from_last, "call"
        )

        wrong_iv_delta = black_scholes_delta(
            spot, strike, expiry_days / 365, 0.05, wrong_avg_iv, "call"
        )
        assert abs(option["calculated_delta"] - expected_delta) < 0.02, (
            f"Delta {option['calculated_delta']:.3f} should be close to lastPrice-derived "
            f"{expected_delta:.3f}, not avg_iv-derived {wrong_iv_delta:.3f}"
        )


class TestNaNOptionData:
    """analyze_pmcc must handle NaN volume/OI without crashing."""

    def _make_mock_ticker(self):
        from datetime import timedelta
        from unittest.mock import MagicMock

        today = _today()
        leaps_exp = (today + timedelta(days=300)).strftime("%Y-%m-%d")
        short_exp = (today + timedelta(days=10)).strftime("%Y-%m-%d")

        nan = float("nan")
        leaps_calls = pd.DataFrame(
            {
                "strike": [100.0, 110.0, 120.0, 130.0, 140.0],
                "bid": [50.0, 42.0, 35.0, 28.0, 20.0],
                "ask": [52.0, 44.0, 37.0, 30.0, 22.0],
                "lastPrice": [51.0, 43.0, 36.0, 29.0, 21.0],
                "impliedVolatility": [0.30] * 5,
                "volume": [nan] * 5,
                "openInterest": [nan] * 5,
                "lastTradeDate": [pd.Timestamp("2026-05-16")] * 5,
            }
        )
        short_calls = pd.DataFrame(
            {
                "strike": [120.0, 125.0, 130.0, 135.0, 140.0],
                "bid": [3.0, 1.5, 0.8, 0.4, 0.2],
                "ask": [3.5, 2.0, 1.2, 0.8, 0.5],
                "lastPrice": [3.2, 1.7, 1.0, 0.6, 0.3],
                "impliedVolatility": [0.30] * 5,
                "volume": [nan] * 5,
                "openInterest": [nan] * 5,
                "lastTradeDate": [pd.Timestamp("2026-05-16")] * 5,
            }
        )

        mock = MagicMock()
        mock.info = {"currentPrice": 150.0}
        mock.options = [leaps_exp, short_exp]

        chain_leaps = MagicMock()
        chain_leaps.calls = leaps_calls
        chain_short = MagicMock()
        chain_short.calls = short_calls

        def option_chain(exp):
            return chain_leaps if exp == leaps_exp else chain_short

        mock.option_chain = option_chain
        mock.history = MagicMock(
            return_value=pd.DataFrame(
                {"Close": [145.0] * 90, "Volume": [1_000_000] * 90},
                index=pd.date_range("2025-02-17", periods=90),
            )
        )
        return mock

    def test_nan_volume_oi_does_not_crash(self):
        result = analyze_pmcc("TEST", ticker=self._make_mock_ticker())
        assert result is not None
        assert "pmcc_score" in result, f"Expected valid result, got error: {result.get('error')}"
        assert result["leaps"]["volume"] == 0
        assert result["leaps"]["oi"] == 0
        assert result["short"]["volume"] == 0
        assert result["short"]["oi"] == 0

    def test_iv_and_last_price_present(self):
        result = analyze_pmcc("TEST", ticker=self._make_mock_ticker())
        assert result is not None
        assert "pmcc_score" in result
        assert "iv" in result["leaps"]
        assert "last_price" in result["leaps"]
        assert "iv" in result["short"]
        assert "last_price" in result["short"]
        assert result["leaps"]["iv"] > 0
        assert result["short"]["iv"] > 0


class TestLeapsExpiryWithoutStrikes:
    """A LEAPS expiry Yahoo lists with no strikes must not end the analysis."""

    def _ticker(self, chains_by_days):
        """Ticker whose LEAPS expiries (days out -> calls) precede a 10-day short expiry."""
        from unittest.mock import MagicMock

        today = _trade_date()
        expiries = {
            (today + timedelta(days=days)).strftime("%Y-%m-%d"): calls
            for days, calls in chains_by_days.items()
        }
        short_exp = (today + timedelta(days=10)).strftime("%Y-%m-%d")
        expiries[short_exp] = _make_chain(
            [160.0, 165.0, 170.0, 175.0, 180.0],
            [3.0, 1.5, 0.8, 0.4, 0.2],
            [3.5, 2.0, 1.2, 0.8, 0.5],
            [3.2, 1.7, 1.0, 0.6, 0.3],
            [0.30] * 5,
        )
        mock = MagicMock()
        mock.info = {"currentPrice": 150.0}
        mock.options = sorted(expiries)
        mock.option_chain = lambda exp: MagicMock(calls=expiries[exp])
        mock.history = MagicMock(
            return_value=pd.DataFrame(
                {"Close": [145.0] * 90, "Volume": [1_000_000] * 90},
                index=pd.date_range("2025-02-17", periods=90),
            )
        )
        return mock

    @staticmethod
    def _leaps_calls():
        return _make_chain(
            [100.0, 110.0, 120.0, 130.0, 140.0],
            [52.0, 44.0, 36.0, 29.0, 22.0],
            [54.0, 46.0, 38.0, 31.0, 24.0],
            [53.0, 45.0, 37.0, 30.0, 23.0],
            [0.30] * 5,
        )

    def test_skips_expiry_without_strikes(self):
        empty = self._leaps_calls().iloc[0:0]
        ticker = self._ticker({400: empty, 435: self._leaps_calls()})
        result = analyze_pmcc("TEST", min_leaps_days=365, ticker=ticker)
        assert "pmcc_score" in result, f"Expected valid result, got error: {result.get('error')}"
        assert result["leaps"]["days"] == 435

    def test_error_when_no_expiry_has_a_suitable_strike(self):
        empty = self._leaps_calls().iloc[0:0]
        ticker = self._ticker({400: empty, 435: empty})
        result = analyze_pmcc("TEST", min_leaps_days=365, ticker=ticker)
        assert result["error"] == "Could not find suitable LEAPS strike with delta ~0.8"


class TestDividendYieldHelper:
    """_dividend_yield normalizes the messy yfinance dividend fields to a fraction."""

    def test_prefers_rate_over_price(self):
        # dividendRate is annual $ per share; yield = rate / price
        assert abs(_dividend_yield({"dividendRate": 1.72}, 25.0) - 1.72 / 25.0) < 1e-9

    def test_falls_back_to_trailing_yield_fraction(self):
        # trailingAnnualDividendYield is already a fraction
        assert abs(_dividend_yield({"trailingAnnualDividendYield": 0.0693}, 25.0) - 0.0693) < 1e-9

    def test_normalizes_percent_dividend_yield(self):
        # info["dividendYield"] is a percent (e.g. 6.93 meaning 6.93%)
        assert abs(_dividend_yield({"dividendYield": 6.93}, 25.0) - 0.0693) < 1e-9

    def test_zero_when_no_dividend(self):
        assert _dividend_yield({}, 25.0) == 0.0

    def test_zero_when_price_missing(self):
        # Can't derive from rate without a price; no other field -> 0
        assert _dividend_yield({"dividendRate": 1.72}, 0) == 0.0


class TestAtmIvDividend:
    """compute_atm_iv with a dividend yield recovers a higher IV from the same prices."""

    def _atm_calls(self):
        # ATM-ish calls near spot 100 with live bid/ask
        return _make_chain(
            strikes=[95.0, 100.0, 105.0],
            bids=[9.0, 6.5, 4.5],
            asks=[9.4, 6.9, 4.9],
            last_prices=[9.2, 6.7, 4.7],
            ivs=[0.001, 0.001, 0.001],
        )

    def test_dividend_raises_recovered_iv(self):
        no_div = compute_atm_iv(self._atm_calls(), 100.0, _one_year_out(), q=0.0)
        with_div = compute_atm_iv(self._atm_calls(), 100.0, _one_year_out(), q=0.07)
        assert with_div > no_div


class TestFindStrikeDividend:
    """find_strike_by_delta with a dividend yield recovers a higher per-option IV."""

    def test_dividend_raises_calculated_iv(self):
        chain = _make_chain(
            strikes=[100.0],
            bids=[6.5],
            asks=[6.9],
            last_prices=[6.7],
            ivs=[0.001],
        )
        _, opt_no_div = find_strike_by_delta(chain, 100.0, 0.50, 365, 0.30, q=0.0)
        _, opt_div = find_strike_by_delta(chain, 100.0, 0.50, 365, 0.30, q=0.07)
        assert opt_div["calculated_iv"] > opt_no_div["calculated_iv"]


class TestComputeAtmIv:
    """compute_atm_iv always computes IV from market price data, never from Yahoo's column."""

    def test_returns_valid_iv_from_market_data(self):
        # Realistic bid/ask prices for ~30% IV on 1-year ATM options
        # (S=100, K=100, T≈1yr, r=5%, σ=30% → C≈14.2)
        calls = _make_chain(
            strikes=[95.0, 100.0, 105.0],
            bids=[16.3, 13.7, 11.5],
            asks=[17.3, 14.7, 12.5],
            last_prices=[16.8, 14.2, 12.0],
            ivs=[0.30, 0.28, 0.32],  # unused — computed from price
        )
        iv = compute_atm_iv(calls, 100.0, _one_year_out())
        assert iv is not None
        assert 0.25 <= iv <= 0.40

    def test_always_computes_from_price_not_yahoo(self):
        """IV must be computed from bid/ask mid, never from Yahoo's impliedVolatility."""
        # Prices are sized for a 1-year expiry; keep T fixed as the calendar moves.
        calls = _make_chain(
            strikes=[95.0, 100.0, 105.0],
            bids=[16.3, 13.7, 11.5],
            asks=[17.3, 14.7, 12.5],
            last_prices=[16.8, 14.2, 12.0],
            ivs=[0.001, 0.001, 0.001],  # bad Yahoo data — must be ignored
        )
        iv = compute_atm_iv(calls, 100.0, _one_year_out())
        assert iv is not None
        # Should compute ~30% IV from bid/ask, not use the bad Yahoo 0.001
        assert 0.25 <= iv <= 0.40, f"Expected IV ~30% from price, got {iv:.3f}"

    def test_falls_back_to_last_price_when_no_bid_ask(self):
        """When bid=ask=0, compute IV from lastPrice using lastTradeDate."""
        calls = _make_chain(
            strikes=[95.0, 100.0, 105.0],
            bids=[0.0, 0.0, 0.0],
            asks=[0.0, 0.0, 0.0],
            last_prices=[8.0, 5.0, 2.5],
            ivs=[0.001, 0.001, 0.001],
            last_trade="2026-05-16",
        )
        iv = compute_atm_iv(calls, 100.0, "2027-05-18")
        assert iv is not None
        assert iv >= 0.01, f"Fallback IV should be meaningful, got {iv}"

    def test_returns_default_when_no_last_price_either(self):
        calls = _make_chain(
            strikes=[95.0, 100.0, 105.0],
            bids=[0.0, 0.0, 0.0],
            asks=[0.0, 0.0, 0.0],
            last_prices=[0.0, 0.0, 0.0],
            ivs=[0.001, 0.001, 0.001],
        )
        iv = compute_atm_iv(calls, 100.0, "2027-05-18")
        assert iv == 0.30  # default fallback


class TestFindStrikeByDeltaIV:
    """find_strike_by_delta must always compute IV from price, not Yahoo's column."""

    def test_calculated_iv_present_in_result(self):
        """Returned option dict must include calculated_iv."""
        chain = _make_chain(
            strikes=[85.0, 90.0, 95.0, 100.0],
            bids=[16.0, 13.0, 10.0, 7.0],
            asks=[17.0, 14.0, 11.0, 8.0],
            last_prices=[16.5, 13.5, 10.5, 7.5],
            ivs=[0.001] * 4,
        )
        _, option = find_strike_by_delta(chain, 100.0, 0.80, 365, 0.30)
        assert option is not None
        assert "calculated_iv" in option, "Option must include calculated_iv"
        assert option["calculated_iv"] > 0

    def test_iv_from_bid_ask_not_yahoo(self):
        """IV computed from bid/ask mid, ignoring Yahoo's impliedVolatility (0.001)."""
        # ATM call: S=K=100, T=1yr, bid/ask mid=14.2 → IV ≈ 30%
        chain = _make_chain(
            strikes=[100.0],
            bids=[13.7],
            asks=[14.7],
            last_prices=[14.2],
            ivs=[0.001],  # bad Yahoo data — must be ignored
        )
        _, option = find_strike_by_delta(chain, 100.0, 0.50, 365, 0.80)
        assert option is not None
        # With avg_iv=0.80 the delta would be ~0.85+; with true IV~30% it's ~0.54
        # So calculated_iv must be far from 0.80
        assert option["calculated_iv"] < 0.60, (
            f"IV {option['calculated_iv']:.3f} should be ~30%, not avg_iv 0.80"
        )

    def test_off_hours_calculated_iv_from_last_price(self):
        """When bid=ask=0, calculated_iv derived from lastPrice."""
        last_trade = (_today() - timedelta(days=1)).strftime("%Y-%m-%d")
        chain = _make_chain(
            strikes=[100.0],
            bids=[0.0],
            asks=[0.0],
            last_prices=[14.2],
            ivs=[0.001],
            last_trade=last_trade,
        )
        _, option = find_strike_by_delta(chain, 100.0, 0.50, 365, 0.80)
        assert option is not None
        assert "calculated_iv" in option
        assert option["calculated_iv"] > 0.01


class TestFormatScanMarkdown:
    """format_scan_markdown renders scan output as structured markdown report."""

    def _make_scan_output(self):
        result = {
            "symbol": "AAPL",
            "price": 150.0,
            "iv_pct": 30.0,
            "pmcc_score": 71.4,
            "pmcc_points": 12.1,
            "max_points": 17,
            "earnings_date": "2026-08-01",
            "industry": "Consumer Electronics",
            "description": "Apple designs and sells consumer electronics.",
            "has_weeklies": True,
            "short_window": "7-21",
            "leaps": {
                "expiry": "2027-01-15",
                "days": 300,
                "strike": 120.0,
                "delta": 0.80,
                "iv": 0.30,
                "bid": 35.0,
                "ask": 36.0,
                "mid": 35.5,
                "last_price": 35.2,
                "spread_pct": 2.8,
                "volume": 100,
                "oi": 500,
            },
            "short": {
                "expiry": "2026-06-06",
                "days": 14,
                "strike": 155.0,
                "delta": 0.20,
                "iv": 0.28,
                "bid": 1.5,
                "ask": 1.8,
                "mid": 1.65,
                "last_price": 1.6,
                "spread_pct": 18.0,
                "volume": 200,
                "oi": 1000,
            },
            "metrics": {
                "net_debit": 33.85,
                "short_yield_pct": 4.6,
                "annual_yield_est_pct": 120.0,
                "capital_required": 3550.0,
                "max_profit": 5.0,
                "roi_pct": 14.1,
            },
            "score_breakdown": {
                "trend_delta": 1.5,
                "trend": {"sma50": "+1.0", "rsi": "+0.5"},
                "earnings_delta": 1.0,
                "earnings": {"earnings": "+1.0 (earnings 72d away)"},
                "leaps_delta_delta": 2.0,
                "leaps_delta": "+2.0",
                "short_delta_delta": 1.0,
                "short_delta": "+1.0",
                "leaps_liquidity_delta": 1.0,
                "leaps_liquidity": "+1.0",
                "short_liquidity_delta": 1.0,
                "short_liquidity": "+1.0",
                "leaps_spread_delta": 1.0,
                "leaps_spread": "+1.0",
                "short_spread_delta": 0.5,
                "short_spread": "+0.5",
                "iv_delta": 1.0,
                "iv": "+1.0",
                "yield_delta": 2.0,
                "yield": "+2.0",
                "weekly_options_delta": 0.0,
                "weekly_options": "0.0 (weekly options available)",
                "strike_density_delta": -1.0,
                "strike_density": "-1.0 (only 4 strikes between spot and short)",
            },
        }
        return {
            "results": [result],
            "scan_date": "2026-05-21 10:00 ET",
            "count": 1,
            "errors": [],
            "criteria": {},
        }

    def test_returns_string(self):
        md = format_scan_markdown(self._make_scan_output())
        assert isinstance(md, str)
        assert len(md) > 0

    def test_has_summary_table(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "| Symbol" in md
        assert "AAPL" in md

    def test_summary_table_has_required_columns(self):
        md = format_scan_markdown(self._make_scan_output())
        for col in ["Symbol", "Price", "IV%", "Capital", "Ann. Yield", "Trend", "PMCC Score"]:
            assert col in md, f"Summary table missing column: {col}"

    def test_score_is_shown_out_of_100(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "| 71.4 |" in md
        assert "### AAPL — Score 71.4/100 (12.1 of 17 points)" in md

    def test_shows_efficiency_and_growth(self):
        output = self._make_scan_output()
        output["results"][0]["metrics"]["premium_efficiency"] = 3.21
        output["results"][0]["score_breakdown"] |= {
            "revenue_growth_delta": -0.5,
            "revenue_growth": "-0.5 (revenue -3.0% vs the same quarter last year)",
        }
        md = format_scan_markdown(output)
        assert "**Premium Efficiency**: 3.21x" in md
        weaknesses = md[md.index("**Weaknesses**") :]
        assert "revenue -3.0% vs the same quarter last year" in weaknesses

    def test_has_per_symbol_leaps_section(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "LEAPS" in md

    def test_has_per_symbol_short_section(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "Short" in md or "short call" in md.lower()

    def test_summary_sorted_by_score(self):
        output = self._make_scan_output()
        output["results"].append(
            {
                **output["results"][0],
                "symbol": "MSFT",
                "pmcc_score": 85.0,
                "metrics": {**output["results"][0]["metrics"]},
            }
        )
        md = format_scan_markdown(output)
        aapl_pos = md.find("AAPL")
        msft_pos = md.find("MSFT")
        # MSFT (score 85) should appear before AAPL (score 71.4) in summary
        assert msft_pos < aapl_pos

    def test_empty_results(self):
        output = {
            "results": [],
            "scan_date": "2026-05-21 10:00 ET",
            "count": 0,
            "errors": [],
            "criteria": {},
        }
        md = format_scan_markdown(output)
        assert isinstance(md, str)

    def test_summary_has_industry_column(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "Industry" in md
        assert "Consumer Electronics" in md

    def test_detail_has_company_description(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "Apple designs and sells consumer electronics." in md

    def test_has_indicators_section(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "Indicators" in md
        assert "SMA50" in md

    def test_summary_has_weeklies_column(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "Weeklies" in md

    def test_strike_density_shown_as_weakness(self):
        md = format_scan_markdown(self._make_scan_output())
        assert "strikes between spot and short" in md


def _clean_calls(strikes, base_bid, step, volume=500, oi=1000, last_trade="2026-05-16"):
    """Build a valid calls DataFrame with descending bid/ask as strike rises."""
    n = len(strikes)
    bids = [max(0.1, base_bid - i * step) for i in range(n)]
    asks = [b + 0.5 for b in bids]
    last = [(b + a) / 2 for b, a in zip(bids, asks)]
    return pd.DataFrame(
        {
            "strike": strikes,
            "bid": bids,
            "ask": asks,
            "lastPrice": last,
            "impliedVolatility": [0.30] * n,
            "volume": [volume] * n,
            "openInterest": [oi] * n,
            "lastTradeDate": [pd.Timestamp(last_trade)] * n,
        }
    )


def _mock_ticker(day_offsets, price=150.0, info=None):
    """Build a mock yfinance Ticker with expirations at the given day offsets.

    The largest offset is treated as the LEAPS expiry; all others share a short chain.
    """
    from unittest.mock import MagicMock

    today = _trade_date()
    expirations = [(today + timedelta(days=d)).strftime("%Y-%m-%d") for d in day_offsets]
    leaps_expiry = expirations[day_offsets.index(max(day_offsets))]

    leaps_calls = _clean_calls([100.0, 110.0, 120.0, 130.0, 140.0], base_bid=52.0, step=8.0)
    short_calls = _clean_calls([150.0, 155.0, 160.0, 165.0, 170.0, 175.0], base_bid=4.0, step=0.7)

    mock = MagicMock()
    mock.info = info or {"currentPrice": price}
    mock.options = expirations

    def option_chain(exp):
        chain = MagicMock()
        chain.calls = leaps_calls if exp == leaps_expiry else short_calls
        return chain

    mock.option_chain = option_chain
    mock.history = MagicMock(
        return_value=pd.DataFrame(
            {"Close": [145.0] * 90, "Volume": [1_000_000] * 90},
            index=pd.date_range("2025-02-17", periods=90),
        )
    )
    return mock


class TestEarningsScoreTimezone:
    """A1: date math must use America/New_York, not naive datetime.now()."""

    def test_uses_ny_date_not_naive(self, monkeypatch):
        real_datetime = datetime

        class FakeDatetime:
            @classmethod
            def now(cls, tz=None):
                # Simulate a UTC host already past midnight: naive now() is a day ahead
                if tz is None:
                    return real_datetime(2026, 1, 2, 4, 0, 0)
                return real_datetime(2026, 1, 1, 23, 0, 0, tzinfo=tz)

            @staticmethod
            def strptime(*args, **kwargs):
                return real_datetime.strptime(*args, **kwargs)

        monkeypatch.setattr(spm, "datetime", FakeDatetime)
        # Earnings on Feb 16: 46 days from NY date (Jan 1) -> +1.0 (>45),
        # but 45 days from naive Jan 2 -> -1.0. NY answer is correct.
        delta, _ = compute_earnings_score("2026-02-16", short_days=14)
        assert delta == 1.0


class TestShortYieldSemantics:
    """A3: short_yield_pct is the period yield; annual is that annualized by short_days."""

    def test_annual_is_period_yield_annualized(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        m = result["metrics"]
        sd = result["short"]["days"]
        expected_annual = m["short_yield_pct"] * 365 / sd
        assert abs(m["annual_yield_est_pct"] - expected_annual) < 0.3


class TestShortWindowReported:
    """A4: analyze_pmcc reports the short-expiry window actually used."""

    def test_reports_primary_window(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        assert result["short_window"] == "7-21"

    def test_reports_fallback_window(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        # 25 days is outside 7-21 but inside the 5-30 fallback window
        result = analyze_pmcc("TEST", ticker=_mock_ticker([25, 300]))
        assert "pmcc_score" in result, result.get("error")
        assert result["short_window"] == "5-30 (fallback)"


class TestTradeDate:
    """Days are counted from the first session a trade can be placed in, not the calendar date."""

    SUNDAY = date(2026, 11, 29)
    MONDAY = date(2026, 11, 30)

    @staticmethod
    def _freeze(monkeypatch, day):
        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(day.year, day.month, day.day, 12, 0, tzinfo=tz)

        monkeypatch.setattr(spm, "datetime", FakeDatetime)

    def _analyze(self, monkeypatch, day, expirations, earnings=None, **kwargs):
        self._freeze(monkeypatch, day)
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: earnings)
        ticker = _mock_ticker([14, 300])
        leaps_calls = ticker.option_chain(ticker.options[1]).calls
        short_calls = ticker.option_chain(ticker.options[0]).calls
        ticker.options = expirations
        ticker.option_chain = lambda exp: MagicMock(
            calls=leaps_calls if exp == expirations[-1] else short_calls
        )
        result = analyze_pmcc("TEST", ticker=ticker, **kwargs)
        assert "pmcc_score" in result, result.get("error")
        return result

    @pytest.mark.parametrize(
        "day, trade_date",
        [
            (date(2026, 11, 28), "2026-11-30"),  # Saturday
            (date(2026, 11, 29), "2026-11-30"),  # Sunday
            (date(2026, 11, 26), "2026-11-27"),  # Thanksgiving
            (date(2026, 11, 30), "2026-11-30"),  # Monday
        ],
    )
    def test_reports_trade_date(self, monkeypatch, day, trade_date):
        result = self._analyze(monkeypatch, day, ["2026-12-11", "2027-12-17"])
        assert result["trade_date"] == trade_date

    def test_sunday_scan_matches_monday_scan(self, monkeypatch):
        args = (["2026-12-04", "2027-12-17"], "2026-12-20")
        window = {"short_days_range": (4, 16)}
        sunday = self._analyze(monkeypatch, self.SUNDAY, *args, **window)
        monday = self._analyze(monkeypatch, self.MONDAY, *args, **window)
        assert sunday["short"]["days"] == 4
        assert sunday == monday

    def test_short_window_excludes_expiry_too_close_to_trade_date(self, monkeypatch):
        # Dec 3 is 4 days from Sunday but only 3 from Monday's session
        expirations = ["2026-12-03", "2026-12-04", "2027-12-17"]
        result = self._analyze(monkeypatch, self.SUNDAY, expirations, short_days_range=(4, 16))
        assert result["short"]["expiry"] == "2026-12-04"

    def test_fallback_window_counts_from_trade_date(self, monkeypatch):
        # Dec 30 is 31 days from Sunday, 30 from Monday
        result = self._analyze(monkeypatch, self.SUNDAY, ["2026-12-30", "2027-12-17"])
        assert result["short_window"] == "5-30 (fallback)"
        assert result["short"]["days"] == 30

    def test_min_leaps_days_counts_from_trade_date(self, monkeypatch):
        # 270 days from Sunday, 269 from Monday: one day short of the minimum
        near = (self.SUNDAY + timedelta(days=270)).isoformat()
        result = self._analyze(monkeypatch, self.SUNDAY, ["2026-12-11", near, "2027-12-17"])
        assert result["leaps"]["expiry"] == "2027-12-17"

    def test_earnings_on_short_expiry_still_penalized(self, monkeypatch):
        # Earnings and expiry must be counted from the same date
        result = self._analyze(
            monkeypatch, self.SUNDAY, ["2026-12-11", "2027-12-17"], earnings="2026-12-11"
        )
        assert result["score_breakdown"]["earnings_delta"] == -2.0

    def test_last_price_iv_uses_days_from_last_trade_to_expiry(self, monkeypatch):
        # Off-hours the IV comes from Friday's last price, 14 days before the Dec 11 expiry
        self._freeze(monkeypatch, self.SUNDAY)
        price = black_scholes_price(100.0, 105.0, 14 / 365, 0.05, 0.30, "call")
        chain = _make_chain([105.0], [0.0], [0.0], [price], [0.0], last_trade="2026-11-27")
        _, option = find_strike_by_delta(chain, 100.0, 0.20, 11, 0.50, as_of=self.MONDAY)
        assert option["calculated_iv"] == pytest.approx(0.30, abs=0.001)


class TestHasWeeklyOptions:
    """C1: weekly-options detection helper."""

    def test_detects_weeklies_from_close_expirations(self):
        today = _today()
        exps = [(today + timedelta(days=d)).strftime("%Y-%m-%d") for d in (7, 14, 21, 300)]
        assert has_weekly_options(exps, today) is True

    def test_no_weeklies_when_only_monthly(self):
        today = _today()
        exps = [(today + timedelta(days=d)).strftime("%Y-%m-%d") for d in (18, 46, 300)]
        assert has_weekly_options(exps, today) is False

    def test_weekly_score_penalizes_absence(self):
        delta, bd = compute_weekly_options_score(False)
        assert delta == -1.0
        assert "weekly_options" in bd
        assert bd["weekly_options_delta"] == -1.0

    def test_weekly_score_neutral_when_present(self):
        delta, bd = compute_weekly_options_score(True)
        assert delta == 0.0
        assert bd["weekly_options_delta"] == 0.0

    def test_integration_no_weeklies_applies_penalty(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        assert result["has_weeklies"] is False
        assert result["score_breakdown"]["weekly_options_delta"] == -1.0

    def test_integration_weeklies_no_penalty(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([7, 14, 21, 300]))
        assert "pmcc_score" in result, result.get("error")
        assert result["has_weeklies"] is True
        assert result["score_breakdown"]["weekly_options_delta"] == 0.0


class TestShortPremiumScore:
    """Short-premium penalty: too little credit isn't worth selling."""

    def test_under_ten_cents_penalized_one(self):
        delta, bd = compute_short_premium_score(0.05)
        assert delta == -1.0
        assert bd["short_premium_delta"] == -1.0
        assert "short_premium" in bd

    def test_under_fifty_cents_penalized_half(self):
        delta, bd = compute_short_premium_score(0.30)
        assert delta == -0.5
        assert bd["short_premium_delta"] == -0.5

    def test_at_fifty_cents_no_penalty(self):
        delta, _ = compute_short_premium_score(0.50)
        assert delta == 0.0

    def test_ten_cents_boundary_is_half_penalty(self):
        # 0.10 is not < 0.10 but is < 0.50
        delta, _ = compute_short_premium_score(0.10)
        assert delta == -0.5

    def test_integration_breakdown_present(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        assert "short_premium_delta" in result["score_breakdown"]


class TestStrikeDensityScore:
    """C2: strike-density penalty between spot and short strike."""

    def test_fewer_than_three_strikes_penalized_two(self):
        delta, bd = compute_strike_density_score(2)
        assert delta == -2.0
        assert bd["strike_density_delta"] == -2.0

    def test_fewer_than_five_strikes_penalized_one(self):
        delta, bd = compute_strike_density_score(4)
        assert delta == -1.0

    def test_five_or_more_strikes_no_penalty(self):
        delta, bd = compute_strike_density_score(5)
        assert delta == 0.0

    def test_integration_breakdown_present(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        bd = result["score_breakdown"]
        assert "strike_density_delta" in bd
        assert bd["strike_density_delta"] in (-2.0, -1.0, 0.0)

    def test_integration_deltas_still_sum(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([14, 300]))
        assert "pmcc_score" in result, result.get("error")
        bd = result["score_breakdown"]
        total = sum(bd[k] for k in bd if k.endswith("_delta") and isinstance(bd[k], (int, float)))
        assert abs(round(total, 1) - result["pmcc_points"]) < 0.01


class TestNoBidPrice:
    """An option with an ask but no bid is priced at min(last, ask / 2), or ask / 2 without a
    last trade, so a wide one-sided quote doesn't inflate the premium and IV."""

    def test_no_bid_uses_last_when_below_half_ask(self):
        assert spm.option_price(0.0, 1.00, 0.04) == 0.04

    def test_no_bid_uses_half_ask_when_last_is_higher(self):
        assert spm.option_price(0.0, 1.00, 0.80) == 0.50

    def test_no_bid_and_no_last_uses_half_ask(self):
        assert spm.option_price(0.0, 1.00, 0.0) == 0.50

    def test_bid_and_ask_use_mid(self):
        assert spm.option_price(0.90, 1.10, 0.04) == 1.00

    def test_find_strike_prices_no_bid_short_at_last(self):
        spot, strike, days = 29.90, 34.5, 11
        chain = _make_chain(
            strikes=[strike], bids=[0.0], asks=[1.00], last_prices=[0.04], ivs=[0.90]
        )
        _, option = find_strike_by_delta(chain, spot, 0.20, days, 0.40)
        assert option["effective_mid"] == 0.04
        expected_iv = spm.implied_volatility(0.04, spot, strike, days / 365, 0.05, "call")
        assert abs(option["calculated_iv"] - expected_iv) < 1e-6

    def test_atm_iv_prices_no_bid_option_at_last(self):
        one_sided = _make_chain(
            strikes=[100.0], bids=[0.0], asks=[30.0], last_prices=[14.2], ivs=[0.001]
        )
        two_sided = _make_chain(
            strikes=[100.0], bids=[14.2], asks=[14.2], last_prices=[14.2], ivs=[0.001]
        )
        expiry = _one_year_out()
        assert compute_atm_iv(one_sided, 100.0, expiry) == compute_atm_iv(two_sided, 100.0, expiry)


class TestShortStrikeAtOrBelowLimit:
    """The short is the highest delta that doesn't exceed the limit, as it would be sold."""

    def _chain(self, strikes):
        spot, days, iv = 100.0, 14, 0.30
        prices = [black_scholes_price(spot, k, days / 365, 0.05, iv, "call") for k in strikes]
        return _make_chain(
            strikes, [p * 0.99 for p in prices], [p * 1.01 for p in prices], prices, [iv] * 4
        )

    def test_takes_the_strike_below_the_limit_even_when_one_above_is_closer(self):
        chain = self._chain([104.0, 105.0, 106.0, 108.0])
        closest, option = find_strike_by_delta(chain, 100.0, 0.22, 14, 0.30)
        assert option["calculated_delta"] > 0.22
        strike, option = find_strike_by_delta(chain, 100.0, 0.22, 14, 0.30, max_delta=0.22)
        assert strike > closest
        assert option["calculated_delta"] <= 0.22

    def test_takes_the_closest_when_every_delta_is_above_the_limit(self):
        chain = self._chain([101.0, 102.0, 103.0, 104.0])
        strike, _ = find_strike_by_delta(chain, 100.0, 0.10, 14, 0.30, max_delta=0.10)
        assert strike == 104.0

    def test_analysis_uses_it(self, monkeypatch):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        result = analyze_pmcc("TEST", ticker=_mock_ticker([7, 14, 21, 300]), short_delta=0.30)
        assert result["short"]["delta"] <= 0.30


class TestNewMetrics:
    """LEAPS price against spot, premium efficiency and growth in the result."""

    def _result(self, monkeypatch, info=None):
        monkeypatch.setattr(spm, "get_next_earnings_date", lambda s: None)
        return analyze_pmcc("TEST", ticker=_mock_ticker([7, 14, 21, 300], info=info))

    def test_leaps_price_is_the_ask_against_spot(self, monkeypatch):
        r = self._result(monkeypatch)
        assert r["metrics"]["leaps_price_pct"] == round(r["leaps"]["ask"] / 150.0 * 100, 1)

    def test_efficiency_is_the_annual_premium_over_the_time_value(self, monkeypatch):
        r = self._result(monkeypatch)
        annual = r["short"]["mid"] * 365 / r["short"]["days"]
        assert abs(r["metrics"]["premium_efficiency"] - annual / r["leaps"]["extrinsic"]) < 0.01

    def test_growth_from_company_info(self, monkeypatch):
        info = {"currentPrice": 150.0, "revenueGrowth": 0.117, "earningsGrowth": -0.2}
        r = self._result(monkeypatch, info)
        assert r["growth"] == {"revenue_pct": 11.7, "eps_pct": -20.0}
        assert r["score_breakdown"]["revenue_growth_delta"] == 0.5
        assert r["score_breakdown"]["eps_growth_delta"] == -0.5

    def test_growth_unknown(self, monkeypatch):
        assert self._result(monkeypatch)["growth"] == {"revenue_pct": None, "eps_pct": None}
