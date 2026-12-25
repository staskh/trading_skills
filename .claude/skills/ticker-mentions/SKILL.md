---
name: ticker-mentions
description: How much a stock or ETF is being talked about - daily mention counts and a sentiment index for the last 7 days (longer on request). Use when the user asks about buzz, chatter, attention, mentions, or whether people are suddenly talking about a ticker. Optional, requires an AssetFeed API key.
dependencies: ["trading-skills"]
---

# Ticker Mentions

Daily mention counts and a sentiment index (0 = very bearish, 100 = very bullish) for one ticker, from the [AssetFeed market data API](https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=trading_skills). It returns numbers only, no headlines; use `news-sentiment` for headlines.

This skill is optional. It needs `ASSETFEED_API_KEY` in the environment or in `.env`; no other skill depends on it.

## Instructions

> **Note:** If `uv` is not installed or `pyproject.toml` is not found, replace `uv run python` with `python` in all commands below.

```bash
uv run python .claude/skills/ticker-mentions/scripts/mentions.py SYMBOL [--class stock|etf] [--days 7|14|30|90]
```

## Arguments

- `SYMBOL` - Stock or ETF ticker (e.g. `NVDA`, `SPY`)
- `--class` - `stock` (default) or `etf`
- `--days` - `7` (default), `14`, `30` or `90`. More than 7 needs a key that includes them

## Output

Returns JSON with:
- `latest_date` - Newest day in the data (UTC). The data is daily and can be two days old, so it is often not today or yesterday
- `mentions`
  - `series` - `{date, mentions, market_open}` for each day
  - `total` - Mentions over the days returned
  - `latest_session` - `{date, mentions}` for the newest NYSE session in the data
  - `usual_session` - Median of the other NYSE sessions
  - `latest_vs_usual` - `latest_session` divided by `usual_session` (2.0 = twice as many)
  - `comparison_note` - Present when there are fewer than 3 other sessions; the two values above are then null
- `sentiment` - `series`, `average`, `days_with_value` and `latest` (`{date, value}`)
- `sentiment_error` - Mentions arrived but the sentiment request failed
- `error` - Nothing to show; never read this as "nobody is talking about it"
- `data_delay` - `daily data, latest day YYYY-MM-DD UTC`

## Reporting

- State the latest day of the data before any number.
- A `null` sentiment value is a day with too few posts to tell. It is not zero and not neutral.
- Weekends and market holidays usually have far fewer mentions for stocks. Do not describe them as a drop in interest; `latest_vs_usual` compares market sessions only.
- The window is 7 days by default, so "usual" means usual for the days shown, not for the ticker in general.
- If the output says the key was not accepted, has no requests left or does not include that many days, tell the user exactly that.
- These are counts of mentions. They are not a trading signal.
