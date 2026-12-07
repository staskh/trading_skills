# ABOUTME: Detailed portfolio snapshot from IB: every position of every account TWS manages, with
# ABOUTME: TWS's mark and P&L, bid/ask/last and last-trade time, and option greeks where available.

import math
from datetime import datetime
from zoneinfo import ZoneInfo

from ib_async import Contract, OptionComputation, PortfolioItem, Ticker

from trading_skills.broker.connection import CLIENT_IDS, fetch_spot_tickers, ib_connection
from trading_skills.utils import fetch_with_timeout, generated_at_str

# 4 = live when the market is open, frozen (last session's close) when it isn't, and
# delayed for symbols without a live subscription. Each position reports the type it got.
MARKET_DATA_TYPE = 4
NY = ZoneInfo("America/New_York")


def _num(value) -> float | None:
    """A float, or None for IB's missing values (None, nan)."""
    if value is None:
        return None
    value = float(value)
    return None if math.isnan(value) else value


def _price(value) -> float | None:
    """A quoted price, or None when missing; IB sends -1 for a side with no quote."""
    value = _num(value)
    return None if value is None or value == -1 else value


def _expiry(raw: str) -> str | None:
    if not raw:
        return None
    if len(raw) == 8:
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return raw


def _ny(moment: datetime | None) -> datetime | None:
    """`moment` in New York time; IB stamps quotes in UTC."""
    return moment.astimezone(NY) if moment else None


def _greeks(prefix: str, greeks: OptionComputation | None) -> dict:
    return {
        f"{prefix}iv": _num(greeks.impliedVol) if greeks else None,
        f"{prefix}delta": _num(greeks.delta) if greeks else None,
    }


def _underlying_price(underlying: Ticker | None) -> float | None:
    """The underlying's last price within its bid/ask, else its mid, else its last close."""
    if underlying is None:
        return None
    price = _price(underlying.marketPrice())
    return price if price is not None and price > 0 else _price(underlying.close)


def position_detail(
    item: PortfolioItem, ticker: Ticker | None, underlying: Ticker | None = None
) -> dict:
    """One position as a flat dict: contract, position and P&L from TWS, then the quote and
    greeks from `ticker` and the underlying's price from `underlying` (None when no quote
    came back). Missing values are None."""
    c = item.contract
    multiplier = _num(c.multiplier) if c.multiplier else 1.0
    is_option = c.secType in ("OPT", "FOP")
    t = ticker
    bid = _price(t.bid) if t else None
    ask = _price(t.ask) if t else None
    model = t.modelGreeks if t else None
    halted = _num(t.halted) if t else None
    return {
        "account": item.account,
        "con_id": c.conId,
        "symbol": c.symbol,
        "local_symbol": c.localSymbol or None,
        "sec_type": c.secType,
        "right": c.right or None,
        "strike": _num(c.strike) if is_option or c.strike else None,
        "expiry": _expiry(c.lastTradeDateOrContractMonth),
        "multiplier": multiplier,
        "currency": c.currency or None,
        "exchange": c.primaryExchange or c.exchange or None,
        "trading_class": c.tradingClass or None,
        "quantity": _num(item.position),
        # TWS reports an option's average cost per contract; keep it per share like the mark.
        "avg_cost": round(item.averageCost / multiplier, 6),
        "market_price": _num(item.marketPrice),
        "market_value": _num(item.marketValue),
        "unrealized_pnl": _num(item.unrealizedPNL),
        "realized_pnl": _num(item.realizedPNL),
        "market_data_type": t.marketDataType if t else None,
        "quote_time": _ny(t.time) if t else None,
        "bid": bid,
        "bid_size": _num(t.bidSize) if t else None,
        "ask": ask,
        "ask_size": _num(t.askSize) if t else None,
        "mid": round((bid + ask) / 2, 6) if bid and ask and bid > 0 and ask > 0 else None,
        "last": _price(t.last) if t else None,
        "last_size": _num(t.lastSize) if t else None,
        "last_trade_at": _ny(t.lastTimestamp) if t else None,
        "close": _num(t.close) if t else None,
        "open": _num(t.open) if t else None,
        "high": _num(t.high) if t else None,
        "low": _num(t.low) if t else None,
        "volume": _num(t.volume) if t else None,
        "mark_price": _num(t.markPrice) if t else None,
        "halted": None if halted is None else halted > 0,
        "open_interest": _num(t.openInterest) if t else None,
        "iv": _num(model.impliedVol) if model else None,
        "delta": _num(model.delta) if model else None,
        "gamma": _num(model.gamma) if model else None,
        "vega": _num(model.vega) if model else None,
        "theta": _num(model.theta) if model else None,
        "model_price": _num(model.optPrice) if model else None,
        "pv_dividend": _num(model.pvDividend) if model else None,
        "und_price": _num(model.undPrice) if model else None,
        **_greeks("bid_", t.bidGreeks if t else None),
        **_greeks("ask_", t.askGreeks if t else None),
        **_greeks("last_", t.lastGreeks if t else None),
        "underlying_price": _underlying_price(underlying),
        "underlying_quote_time": _ny(underlying.time) if underlying else None,
    }


async def load_account_updates(ib, accounts: list[str], timeout: float) -> None:
    """Load positions for `accounts` whose updates have not arrived yet.

    Connecting to a single-account TWS already loads that account, and requesting it again
    waits for a download-end message TWS does not resend.
    """
    for account in accounts:
        if not ib.accountValues(account):
            await fetch_with_timeout(
                ib.reqAccountUpdatesAsync(account), timeout=timeout, default=None
            )


async def get_portfolio_detail(port: int = 7496, timeout: float = 30.0) -> dict:
    """Snapshot every open position of every account this TWS instance manages.

    Returns {"connected", "port", "accounts", "position_count", "positions", "taken_at",
    "generated_at", "data_delay"}; on a failed connection {"connected": False, "error"}.
    """
    try:
        async with ib_connection(port, CLIENT_IDS["portfolio_detail"]) as ib:
            ib.reqMarketDataType(MARKET_DATA_TYPE)
            accounts = ib.managedAccounts()
            await load_account_updates(ib, accounts, timeout)
            items = [i for account in accounts for i in ib.portfolio(account) if i.position]
            con_ids = list(dict.fromkeys(i.contract.conId for i in items))
            qualified = []
            if con_ids:
                qualified = await fetch_with_timeout(
                    ib.qualifyContractsAsync(*[Contract(conId=c) for c in con_ids]),
                    timeout=timeout,
                    default=[],
                )
            tickers = []
            if qualified:
                tickers = await fetch_with_timeout(
                    ib.reqTickersAsync(*[q for q in qualified if q]),
                    timeout=timeout,
                    default=[],
                )
            by_con_id = {t.contract.conId: t for t in tickers or []}
            spots = await fetch_spot_tickers(
                ib, sorted({i.contract.symbol for i in items}), timeout=timeout
            )
            positions = [
                position_detail(i, by_con_id.get(i.contract.conId), spots.get(i.contract.symbol))
                for i in items
            ]
            return {
                "connected": True,
                "port": port,
                "accounts": accounts,
                "position_count": len(positions),
                "positions": positions,
                "taken_at": datetime.now(NY),
                "generated_at": generated_at_str(),
                "data_delay": "real-time, or frozen/delayed per position (market_data_type)",
            }
    except ConnectionError as e:
        return {"connected": False, "error": f"{e}. Is TWS/Gateway running?"}
