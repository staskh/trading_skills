---
name: scanner-pmcc
description: Scan stocks for Poor Man's Covered Call (PMCC) suitability. Scores 0-100 on LEAPS and short call delta, liquidity, spread and price, IV, yield, premium efficiency, trend, growth and earnings proximity. Use when user asks about PMCC candidates, diagonal spreads, or LEAPS strategies.
dependencies: ["trading-skills"]
---

# PMCC Scanner

Finds optimal Poor Man's Covered Call setups by scoring symbols on option chain quality.

## What is PMCC?

Buy deep ITM LEAPS call (delta ~0.80) + Sell short-term OTM call (delta ~0.20) against it. Cheaper alternative to covered calls.

## Instructions

> **Note:** If `uv` is not installed or `pyproject.toml` is not found, replace `uv run python` with `python` in all commands below.

```bash
uv run python scripts/scan.py SYMBOLS [options]
```

## Arguments

- `SYMBOLS` - Comma-separated tickers or path to JSON file from bullish scanner
- `--min-leaps-days` - Minimum LEAPS expiration in days (default: 270 = 9 months)
- `--leaps-delta` - Target LEAPS delta (default: 0.80)
- `--short-delta` - Limit of the short call delta (default: 0.20): the scanner takes the highest delta at or below it
- `--output` - Save results to JSON file (use this; Claude generates the report from the JSON)
- `--report` - Save auto-generated markdown to file (programmatic fallback only — prefer Claude-generated reports)

## Scoring System

`pmcc_score` runs from **0 to 100**: the points earned as a share of the maximum, now **17**
(`max_points`). A new condition changes the maximum, not the scale. Negative points score 0.
In each row the first condition that holds counts; a missing value earns 0.

| Category | Condition | Points |
|----------|-----------|--------|
| **Option pair** | LEAPS delta within 0.05 / 0.10 of the target / further | +2 / +1 / 0 |
| | Short delta up to 0.05 / up to 0.10 below its limit / further below, or above it | +1 / +0.5 / 0 |
| | LEAPS vol+OI > 100 / > 20 / less | +1 / +0.5 / 0 |
| | Short vol+OI > 500 / > 100 / less | +1 / +0.5 / 0 |
| | LEAPS spread < 5% / < 10% / wider | +1 / +0.5 / 0 |
| | Short spread < 10% / < 20% / wider | +1 / +0.5 / 0 |
| | Short mid < $0.10 / < $0.50 / more | -1 / -0.5 / 0 |
| | LEAPS ask > 50% / > 35% / > 30% of the stock price / less | -3 / -2 / -1 / 0 |
| **Volatility and premium** | IV 25-50% / 20-60% / outside | +2 / +1 / 0 |
| | Annual yield > 50% / > 30% / > 15% / less | +2 / +1 / +0.5 / 0 |
| | Premium efficiency >= 3.0 / >= 2.5 / less | +2 / +1 / 0 |
| **Trend** | Price above SMA50 / not | +1 / -1 |
| | RSI 50-70 / > 70 / < 50 | +0.5 / 0 / -0.5 |
| | MACD above its signal / not | +0.5 / -0.5 |
| **Company** | Revenue vs the same quarter last year: growing / unchanged / shrinking | +0.5 / 0 / -0.5 |
| | EPS, same comparison | +0.5 / 0 / -0.5 |
| | Next earnings within the short's life / within 45 days / > 45 days away | -2 / -1 / +1 |
| **Tradability** | No weekly options | -1 |
| | < 3 / 3-4 / >= 5 strikes from spot to the short | -2 / -1 / 0 |

- **Annual yield:** a year of short premiums over the LEAPS price: the return on the money put in.
- **Premium efficiency:** a year of short premiums over the LEAPS's *time value*: how many times the
  shorts pay for what the LEAPS will lose. Both assume a similar short sold all year; neither is a
  forecast.
- **EPS growth** is unknown (0 points) when Yahoo has none, e.g. after a loss-making quarter.

## Output

Returns JSON with:
- `criteria` - Scan parameters used
- `results` - Array sorted by score:
  - `symbol`, `price`, `iv_pct`, `pmcc_score` (0-100), `pmcc_points`, `max_points`
  - `industry` - GICS industry (falls back to sector), or null
  - `description` - one-sentence company description, or null
  - `has_weeklies` - whether the symbol lists weekly options (bool)
  - `trade_date` - first NYSE session the trade can be placed in: today, or the next session on weekends and holidays (YYYY-MM-DD). Days to expiry, yields and deltas count from it
  - `short_window` - short-expiry window actually used: `"7-21"` or `"5-30 (fallback)"`
  - `dividend_yield` - continuous dividend yield (fraction) used in the BS/IV math
  - `leaps` - expiry, strike, delta, **iv** (calculated from bid/ask), **last_price**, bid/ask, spread%, volume, OI
  - `short` - expiry, strike, delta, **iv** (calculated from bid/ask), **last_price**, bid/ask, spread%, volume, OI
  - `earnings_date` - next earnings date (YYYY-MM-DD) or null
  - `metrics` - net_debit, short_yield% (period yield over the short window), annual_yield%, capital_required, `leaps_price_pct` (% of the stock price), `premium_efficiency` (null when the LEAPS has no time value)
  - `growth` - `revenue_pct`, `eps_pct` against the same quarter last year, or null
  - `score_breakdown` - every scoring component as a `<name>_delta` (float) + `<name>` (explanation string) pair:
    - Base: `leaps_delta`, `short_delta`, `leaps_liquidity`, `short_liquidity`, `leaps_spread`, `short_spread`, `leaps_price`, `iv`, `yield`, `premium_efficiency`
    - Trend: `trend_delta`, `trend` (per-indicator dict)
    - Growth: `revenue_growth`, `eps_growth`
    - Earnings: `earnings_delta`, `earnings`
    - Weekly options: `weekly_options_delta`, `weekly_options`
    - Strike density: `strike_density_delta`, `strike_density`
    - Short premium: `short_premium_delta`, `short_premium`
    - All `_delta` values sum to `pmcc_points`
- `errors` - Symbols that failed (no options, insufficient data)

## Report Generation

When the user asks for a report, a written analysis, or a saved document:

1. Run the scanner with `--output` to capture JSON data:
   ```bash
   uv run python scripts/scan.py SYMBOLS --output sandbox/YYYY-MM-DD_HHmm_PMCC_Scan.json
   ```

2. Read the JSON output.

3. Generate the markdown report yourself using the template defined in `templates/markdown-template.md`. Do **not** use the `--report` flag — that produces mechanical string output. Claude-generated reports include real analysis, contextual warnings, and trader-relevant narrative.

4. Save the generated markdown to `sandbox/YYYY-MM-DD_HHmm_PMCC_Scan.md` (match the JSON timestamp).

5. Display the full report to the user.

## Examples

```bash
# Scan specific symbols
uv run python scripts/scan.py AAPL,MSFT,GOOGL,NVDA

# Scan and save JSON for report generation
uv run python scripts/scan.py AAPL,MSFT,GOOGL --output sandbox/2026-01-15_1430_PMCC_Scan.json

# Use output from bullish scanner
uv run python scripts/scan.py bullish_results.json

# Custom delta targets
uv run python scripts/scan.py AAPL,MSFT --leaps-delta 0.70 --short-delta 0.15

# Longer LEAPS (1 year minimum)
uv run python scripts/scan.py AAPL,MSFT --min-leaps-days 365
```

## IV Calculation

IV is always computed from market price data via Black-Scholes, never taken from Yahoo Finance's `impliedVolatility` column:

- **During trading hours**: IV derived from bid/ask mid price
- **Off-hours (bid=ask=0)**: IV derived from last price, using the option's last trade timestamp as the pricing moment (not current wall-clock time)

This applies to both `compute_atm_iv` (used for scanner baseline IV) and per-option delta calculations.

**Dividends**: the Black-Scholes inversion uses the underlying's continuous dividend
yield (Merton model). Ignoring it biases recovered IV downward for calls on dividend
payers — badly for high yielders (e.g. a 7%-yield name would read ~12% IV instead of
~24%). The yield is normalized from yfinance's inconsistent fields (`dividendRate/price`,
then `trailingAnnualDividendYield`, then `dividendYield`) and reported as `dividend_yield`
(a fraction) in each result. The same yield feeds the strike-selection deltas and the
max-profit repricing.

## Key Constraints

- Short strike **must be above** LEAPS strike
- Options with bid = 0 and no last price are skipped
- Moderate IV (25-50%) scores highest

## Interpretation

- Score >= 70: Excellent candidate (few symbols get there)
- Score 60-70: Good candidate
- Score 35-60: Acceptable with caveats
- Score < 35: Poor structure, bearish trend, or earnings risk
- Scores with a different `max_points` were computed from other conditions: don't compare them.
- **Off-hours scores are not comparable to market-hours scores.** When bid/ask aren't both > 0 (outside trading hours), `spread_pct` is forced to 100%, which zeroes out both spread scores (−2 points, about 12 of 100, vs a live scan). A candidate can look that much worse simply because it was scanned off-hours. Compare candidates only within the same scan.

## Dependencies

- `numpy`
- `pandas`
- `scipy`
- `yfinance`


## Timezone

All timestamps and time-based calculations must use the `America/New_York` timezone. All JSON output must include `generated_at` (NY time string) and `data_delay` fields.