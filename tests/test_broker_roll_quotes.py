# ABOUTME: Tests for streaming option quotes in the roll module: wait/stop logic, stream cleanup,
# ABOUTME: market-closed fallbacks and line limits, using real ib_async Ticker/Option objects.

import asyncio
import logging
import time

import pytest
from ib_async import ContractDetails, Option, OptionComputation, Ticker

from trading_skills.broker import roll
from trading_skills.broker.roll import _quote_expiries, _stream_tickers, get_option_quotes

EXPIRY = "20261218"
GREEKS = OptionComputation(0, impliedVol=0.3, delta=0.4)


class StreamingIB:
    """Stands in for IB's streaming market data.

    `fills` maps a strike to the ticker fields IB will deliver for it after `delay` seconds
    (or `delays[expiry]`); strikes missing from `fills` never receive any data. Records open
    and cancelled streams.
    """

    def __init__(
        self,
        fills: dict,
        delay: float = 0.05,
        listed: list | None = None,
        delays: dict | None = None,
    ):
        self.fills = fills
        self.delay = delay
        self.delays = delays or {}
        self.listed = listed
        self.open = set()
        self.max_open = 0
        self.cancelled = []

    def reqMktData(self, contract, *args):
        ticker = Ticker(contract=contract)
        self.open.add(self._key(contract))
        self.max_open = max(self.max_open, len(self.open))
        fields = self.fills.get(contract.strike)
        if fields is not None:
            delay = self.delays.get(contract.lastTradeDateOrContractMonth, self.delay)
            asyncio.get_running_loop().call_later(delay, self._fill, ticker, fields)
        return ticker

    @staticmethod
    def _fill(ticker, fields):
        for name, value in fields.items():
            setattr(ticker, name, value)

    @staticmethod
    def _key(contract):
        return contract.lastTradeDateOrContractMonth, contract.strike

    def cancelMktData(self, contract):
        self.open.discard(self._key(contract))
        self.cancelled.append(contract.strike)

    async def qualifyContractsAsync(self, *contracts):
        return list(contracts)

    async def reqContractDetailsAsync(self, contract):
        strikes = self.listed if self.listed is not None else list(self.fills)
        return [
            ContractDetails(
                contract=Option(
                    contract.symbol,
                    contract.lastTradeDateOrContractMonth,
                    s,
                    contract.right,
                    "SMART",
                    tradingClass=contract.symbol,
                )
            )
            for s in strikes
        ]


def live(bid=1.0, ask=1.2):
    return {"bid": bid, "ask": ask, "modelGreeks": GREEKS}


def contracts(*strikes):
    return [Option("TEST", EXPIRY, s, "C", "SMART") for s in strikes]


class TestStreamTickers:
    async def test_returns_early_when_every_ticker_is_ready(self):
        ib = StreamingIB({100.0: live(), 105.0: live()})
        start = time.perf_counter()
        tickers = await _stream_tickers(ib, contracts(100.0, 105.0), market_open=True, cap=2.0)
        assert time.perf_counter() - start < 0.5
        assert [t.bid for t in tickers] == [1.0, 1.0]

    async def test_returns_at_cap_with_partial_data_when_one_never_fills(self):
        ib = StreamingIB({100.0: live()})  # 105 never receives data
        start = time.perf_counter()
        tickers = await _stream_tickers(ib, contracts(100.0, 105.0), market_open=True, cap=0.3)
        elapsed = time.perf_counter() - start
        assert 0.3 <= elapsed < 1.0
        assert tickers[0].bid == 1.0
        assert tickers[1].contract.strike == 105.0

    async def test_waits_for_model_greeks_after_bid_ask(self):
        ib = StreamingIB({100.0: {"bid": 1.0, "ask": 1.2}})  # Greeks never arrive
        start = time.perf_counter()
        await _stream_tickers(ib, contracts(100.0), market_open=True, cap=0.3)
        assert time.perf_counter() - start >= 0.3

    async def test_market_closed_ready_on_close_and_greeks(self):
        ib = StreamingIB({100.0: {"close": 2.5, "modelGreeks": GREEKS}})
        start = time.perf_counter()
        tickers = await _stream_tickers(ib, contracts(100.0), market_open=False, cap=2.0)
        assert time.perf_counter() - start < 0.5
        assert tickers[0].close == 2.5

    async def test_market_open_close_alone_is_not_ready(self):
        ib = StreamingIB({100.0: {"close": 2.5, "modelGreeks": GREEKS}})
        start = time.perf_counter()
        await _stream_tickers(ib, contracts(100.0), market_open=True, cap=0.3)
        assert time.perf_counter() - start >= 0.3

    async def test_cancels_every_stream(self):
        ib = StreamingIB({100.0: live()})
        await _stream_tickers(ib, contracts(100.0, 105.0, 110.0), market_open=True, cap=0.2)
        assert sorted(ib.cancelled) == [100.0, 105.0, 110.0]
        assert ib.open == set()

    async def test_cancels_streams_when_caller_times_out(self):
        ib = StreamingIB({})
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(
                _stream_tickers(ib, contracts(100.0, 105.0), market_open=True, cap=5.0),
                timeout=0.1,
            )
        assert sorted(ib.cancelled) == [100.0, 105.0]
        assert ib.open == set()

    async def test_cancels_opened_streams_when_a_request_fails(self):
        ib = StreamingIB({100.0: live()})
        original = ib.reqMktData

        def fail_on_third(contract, *args):
            if contract.strike == 110.0:
                raise RuntimeError("market data line limit")
            return original(contract, *args)

        ib.reqMktData = fail_on_third
        with pytest.raises(RuntimeError):
            await _stream_tickers(ib, contracts(100.0, 105.0, 110.0), market_open=True, cap=0.2)
        assert sorted(ib.cancelled) == [100.0, 105.0]
        assert ib.open == set()

    async def test_streams_in_chunks_under_the_line_limit(self):
        strikes = [float(s) for s in range(100, 220)]
        ib = StreamingIB({s: live() for s in strikes})
        tickers = await _stream_tickers(
            ib, contracts(*strikes), market_open=True, cap=1.0, chunk_size=50
        )
        assert ib.max_open == 50
        assert [t.contract.strike for t in tickers] == strikes
        assert ib.open == set()


class TestGetOptionQuotesStreaming:
    async def test_live_quotes_keep_quote_fields(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = StreamingIB({105.0: live(2.0, 2.4), 100.0: live(4.0, 4.4)})
        quotes = await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C")
        assert [q["strike"] for q in quotes] == [100.0, 105.0]
        assert quotes[0] == {
            "strike": 100.0,
            "expiry": EXPIRY,
            "bid": 4.0,
            "ask": 4.4,
            "mid": pytest.approx(4.2),
            "last": 0,
            "iv": 0.3,
            "delta": 0.4,
            "stale": False,
        }

    async def test_market_closed_falls_back_to_last_then_close(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: False)
        ib = StreamingIB(
            {
                100.0: {"bid": -1.0, "ask": -1.0, "last": 3.1, "modelGreeks": GREEKS},
                105.0: {"bid": -1.0, "ask": -1.0, "close": 1.9, "modelGreeks": GREEKS},
            }
        )
        quotes = await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C")
        assert [(q["mid"], q["stale"]) for q in quotes] == [(3.1, True), (1.9, True)]

    async def test_returns_at_cap_when_a_strike_never_fills(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = StreamingIB({100.0: live()}, listed=[100.0, 105.0])
        start = time.perf_counter()
        quotes = await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C", cap=0.3)
        assert time.perf_counter() - start < 1.0
        assert [q["strike"] for q in quotes] == [100.0, 105.0]
        assert quotes[0]["bid"] == 1.0
        assert quotes[1]["mid"] == 0


class TestQuoteExpiries:
    async def test_expiries_are_quoted_concurrently(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        expiries = ["20261204", "20261211", "20261218"]
        ib = StreamingIB({100.0: live(), 105.0: live()}, delay=0.3)
        start = time.perf_counter()
        await _quote_expiries(ib, "TEST", expiries, [100.0, 105.0], "C")
        assert time.perf_counter() - start < 0.6

    async def test_keeps_expiry_order_when_later_expiry_finishes_first(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        expiries = ["20261204", "20261211", "20261218"]
        delays = {"20261204": 0.3, "20261211": 0.2, "20261218": 0.05}
        ib = StreamingIB({100.0: live()}, delays=delays)
        quotes = await _quote_expiries(ib, "TEST", expiries, [100.0], "C")
        assert list(quotes) == expiries
        assert [q[0]["expiry"] for q in quotes.values()] == expiries

    async def test_streams_pack_expiries_up_to_the_line_limit(self, monkeypatch):
        """30 strikes x 4 expiries = 120 contracts stream as 50 + 50 + 20, never more than 50."""
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        monkeypatch.setattr(roll, "_MAX_STREAM_LINES", 50)
        strikes = [float(s) for s in range(100, 130)]
        expiries = ["20261204", "20261211", "20261218", "20261224"]
        ib = StreamingIB({s: live() for s in strikes})
        quotes = await _quote_expiries(ib, "TEST", expiries, strikes, "C")
        assert ib.max_open == 50
        assert all(len(q) == 30 for q in quotes.values())
        assert all(q["expiry"] == exp for exp, qs in quotes.items() for q in qs)
        assert ib.open == set()


class ListingIB(StreamingIB):
    """Lists only `listed` strikes; qualifying an unlisted one fails and logs the way
    ib_async does (an "Error 200" line, then "Unknown contract")."""

    def __init__(self, fills: dict, listed: list):
        super().__init__(fills)
        self.listed_strikes = set(listed)

    async def qualifyContractsAsync(self, *contracts):
        result = []
        for c in contracts:
            if c.strike in self.listed_strikes:
                result.append(c)
            else:
                logging.getLogger("ib_async.wrapper").error(
                    "Error 200, reqId 7: No security definition has been found for the request"
                )
                logging.getLogger("ib_async.ib").warning(f"Unknown contract: {c}")
                result.append(None)
        return result


class TestUnlistedStrikes:
    """The chain's strikes span all expiries, so some are not listed on a given expiry."""

    async def test_quotes_only_listed_strikes(self, monkeypatch):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = ListingIB({100.0: live(), 110.0: live()}, listed=[100.0, 110.0])
        quotes = await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0, 110.0], "C")
        assert [q["strike"] for q in quotes] == [100.0, 110.0]

    async def test_unlisted_strike_errors_are_not_logged(self, monkeypatch, caplog):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = ListingIB({100.0: live()}, listed=[100.0])
        with caplog.at_level(logging.INFO):
            await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C")
        assert "Error 200" not in caplog.text
        assert "Unknown contract" not in caplog.text

    async def test_other_ib_errors_still_logged_during_lookup(self, monkeypatch, caplog):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = ListingIB({100.0: live()}, listed=[100.0])
        original = ib.qualifyContractsAsync

        async def also_fail_otherwise(*contracts):
            logging.getLogger("ib_async.wrapper").error("Error 354, reqId 8: Not subscribed")
            return await original(*contracts)

        ib.qualifyContractsAsync = also_fail_otherwise
        with caplog.at_level(logging.INFO):
            await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C")
        assert "Error 354" in caplog.text

    async def test_error_200_logged_again_after_lookup(self, monkeypatch, caplog):
        monkeypatch.setattr(roll, "is_trading_now", lambda: True)
        ib = ListingIB({100.0: live()}, listed=[100.0])
        await get_option_quotes(ib, "TEST", EXPIRY, [100.0, 105.0], "C")
        with caplog.at_level(logging.INFO):
            logging.getLogger("ib_async.wrapper").error("Error 200, reqId 9: elsewhere")
        assert "Error 200, reqId 9" in caplog.text
