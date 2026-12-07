# ABOUTME: Tests for the detailed portfolio snapshot: every TWS field per position (contract,
# ABOUTME: position and P&L, quote, last trade, greeks), built from real ib_async objects.

import asyncio
import math
from datetime import datetime, timezone

import pytest
from ib_async import Option, OptionComputation, PortfolioItem, Stock, Ticker

from trading_skills.broker.portfolio_detail import (
    get_portfolio_detail,
    load_account_updates,
    position_detail,
)

NAN = math.nan
QUOTE_TIME = datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc)
LAST_TRADE = datetime(2026, 12, 7, 15, 29, 58, tzinfo=timezone.utc)

OPTION = Option(
    "AAPL",
    "20261211",
    357.5,
    "C",
    "SMART",
    multiplier="100",
    currency="USD",
    conId=111,
    localSymbol="AAPL  261211C00357500",
    tradingClass="AAPL",
)
STOCK = Stock("UPS", "SMART", "USD", conId=222, primaryExchange="NYSE", localSymbol="UPS")


def _ticker(contract, **fields):
    """A Ticker with `fields` set; ib_async's constructor resets prices, so set them after."""
    ticker = Ticker(contract=contract)
    for name, value in fields.items():
        setattr(ticker, name, value)
    return ticker


def _option_item():
    return PortfolioItem(
        contract=OPTION,
        position=-1.0,
        marketPrice=1.25,
        marketValue=-125.0,
        averageCost=128.0,
        unrealizedPNL=3.0,
        realizedPNL=0.0,
        account="U1",
    )


def _option_ticker():
    return _ticker(
        OPTION,
        time=QUOTE_TIME,
        marketDataType=1,
        bid=1.2,
        bidSize=10.0,
        ask=1.3,
        askSize=12.0,
        last=1.27,
        lastSize=2.0,
        lastTimestamp=LAST_TRADE,
        close=1.1,
        open=1.15,
        high=1.4,
        low=1.05,
        volume=530.0,
        markPrice=1.25,
        halted=0.0,
        openInterest=NAN,
        bidGreeks=OptionComputation(0, 0.24, 0.19, 1.2, 0.0, 0.01, 0.12, -0.2, 348.0),
        askGreeks=OptionComputation(0, 0.26, 0.21, 1.3, 0.0, 0.01, 0.12, -0.21, 348.0),
        lastGreeks=OptionComputation(0, 0.25, 0.2, 1.27, 0.0, 0.01, 0.12, -0.2, 348.0),
        modelGreeks=OptionComputation(0, 0.25, 0.2, 1.24, 0.5, 0.011, 0.123, -0.205, 348.07),
    )


def test_option_position_has_every_field():
    detail = position_detail(_option_item(), _option_ticker())
    assert detail == {
        "account": "U1",
        "con_id": 111,
        "symbol": "AAPL",
        "local_symbol": "AAPL  261211C00357500",
        "sec_type": "OPT",
        "right": "C",
        "strike": 357.5,
        "expiry": "2026-12-11",
        "multiplier": 100.0,
        "currency": "USD",
        "exchange": "SMART",
        "trading_class": "AAPL",
        "quantity": -1.0,
        "avg_cost": 1.28,
        "market_price": 1.25,
        "market_value": -125.0,
        "unrealized_pnl": 3.0,
        "realized_pnl": 0.0,
        "market_data_type": 1,
        "quote_time": QUOTE_TIME,
        "bid": 1.2,
        "bid_size": 10.0,
        "ask": 1.3,
        "ask_size": 12.0,
        "mid": 1.25,
        "last": 1.27,
        "last_size": 2.0,
        "last_trade_at": LAST_TRADE,
        "close": 1.1,
        "open": 1.15,
        "high": 1.4,
        "low": 1.05,
        "volume": 530.0,
        "mark_price": 1.25,
        "halted": False,
        "open_interest": None,
        "iv": 0.25,
        "delta": 0.2,
        "gamma": 0.011,
        "vega": 0.123,
        "theta": -0.205,
        "model_price": 1.24,
        "pv_dividend": 0.5,
        "und_price": 348.07,
        "bid_iv": 0.24,
        "bid_delta": 0.19,
        "ask_iv": 0.26,
        "ask_delta": 0.21,
        "last_iv": 0.25,
        "last_delta": 0.2,
        "underlying_price": None,
        "underlying_quote_time": None,
    }


def test_stock_position_leaves_missing_values_empty():
    item = PortfolioItem(
        contract=STOCK,
        position=400.0,
        marketPrice=117.97,
        marketValue=47188.0,
        averageCost=101.5,
        unrealizedPNL=6588.0,
        realizedPNL=12.5,
        account="U2",
    )
    ticker = _ticker(STOCK, marketDataType=2, bid=NAN, ask=117.99, last=117.97)
    detail = position_detail(item, ticker)
    assert detail["right"] is None
    assert detail["strike"] is None
    assert detail["expiry"] is None
    assert detail["multiplier"] == 1.0
    assert detail["exchange"] == "NYSE"
    assert detail["avg_cost"] == 101.5
    assert detail["market_data_type"] == 2
    assert detail["bid"] is None
    assert detail["mid"] is None  # no mid without both sides
    assert detail["ask"] == 117.99
    assert detail["iv"] is None and detail["delta"] is None and detail["bid_iv"] is None
    assert detail["halted"] is None


def test_position_without_a_quote_keeps_tws_values():
    detail = position_detail(_option_item(), None)
    assert detail["market_price"] == 1.25 and detail["unrealized_pnl"] == 3.0
    assert detail["bid"] is None and detail["delta"] is None and detail["market_data_type"] is None


def test_mid_needs_a_positive_bid():
    ticker = _option_ticker()
    ticker.bid = 0.0
    assert position_detail(_option_item(), ticker)["mid"] is None


@pytest.mark.manual
def test_live_snapshot_of_every_account():
    """Needs TWS on the live port 7496 (read-only)."""
    result = asyncio.run(get_portfolio_detail(port=7496))
    assert result["connected"] is True
    assert result["accounts"]
    assert result["positions"]
    accounts = {p["account"] for p in result["positions"]}
    assert accounts <= set(result["accounts"])
    assert all(p["con_id"] for p in result["positions"])


def test_no_quote_marker_is_missing_not_a_price():
    """IB sends -1 for a side with no quote (e.g. options before the open)."""
    ticker = _option_ticker()
    ticker.bid, ticker.ask, ticker.last = -1.0, -1.0, -1.0
    ticker.bidSize, ticker.askSize = 0.0, 0.0
    detail = position_detail(_option_item(), ticker)
    assert detail["bid"] is None and detail["ask"] is None and detail["last"] is None
    assert detail["mid"] is None
    assert detail["bid_size"] == 0.0


def test_underlying_price_and_time_from_the_underlying_quote():
    underlying = _ticker(Stock("AAPL", "SMART", "USD"), time=QUOTE_TIME, bid=348.0, ask=348.2)
    underlying.last = 348.1
    detail = position_detail(_option_item(), _option_ticker(), underlying)
    assert detail["underlying_price"] == 348.1
    assert detail["underlying_quote_time"] == QUOTE_TIME


def test_underlying_price_falls_back_to_the_close():
    underlying = _ticker(Stock("AAPL", "SMART", "USD"), time=QUOTE_TIME, close=346.31)
    assert position_detail(_option_item(), None, underlying)["underlying_price"] == 346.31


def test_no_underlying_quote_leaves_it_empty():
    detail = position_detail(_option_item(), _option_ticker())
    assert detail["underlying_price"] is None and detail["underlying_quote_time"] is None


def test_timestamps_are_new_york_time():
    underlying = _ticker(Stock("AAPL", "SMART", "USD"), time=QUOTE_TIME, close=346.31)
    detail = position_detail(_option_item(), _option_ticker(), underlying)
    assert detail["quote_time"].isoformat() == "2026-12-07T10:30:00-05:00"
    assert detail["last_trade_at"].isoformat() == "2026-12-07T10:29:58-05:00"
    assert detail["underlying_quote_time"].isoformat() == "2026-12-07T10:30:00-05:00"


class _AccountsIB:
    """IB stand-in whose account updates already arrived for `loaded` accounts."""

    def __init__(self, loaded):
        self.loaded = set(loaded)
        self.requested = []

    def accountValues(self, account):
        return ["value"] if account in self.loaded else []

    async def reqAccountUpdatesAsync(self, account):
        self.requested.append(account)
        self.loaded.add(account)


def test_account_updates_requested_only_for_accounts_not_yet_loaded():
    """Re-requesting a loaded account hangs: TWS sends no second download end."""
    ib = _AccountsIB(loaded=["U1"])
    asyncio.run(load_account_updates(ib, ["U1", "U2"], timeout=1.0))
    assert ib.requested == ["U2"]
