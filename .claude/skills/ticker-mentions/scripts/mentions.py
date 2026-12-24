#!/usr/bin/env python3
# ABOUTME: CLI wrapper for ticker mention counts and sentiment from the AssetFeed API.
# ABOUTME: Outputs JSON; exits 1 when the data could not be fetched.

import argparse
import json
import sys

from trading_skills.mentions import DAYS_CHOICES, get_ticker_mentions
from trading_skills.utils import generated_at_str


def main():
    parser = argparse.ArgumentParser(description="How much a ticker is being talked about")
    parser.add_argument("symbol", help="Stock or ETF ticker (e.g. NVDA)")
    parser.add_argument(
        "--class",
        choices=["stock", "etf"],
        default="stock",
        dest="asset_class",
        help="Asset class (default: stock)",
    )
    parser.add_argument(
        "--days",
        type=int,
        choices=DAYS_CHOICES,
        default=7,
        help="Days of data (default: 7, more needs a key that includes them)",
    )

    args = parser.parse_args()
    result = get_ticker_mentions(args.symbol, args.asset_class, args.days)
    result["generated_at"] = generated_at_str()
    print(json.dumps(result, indent=2))
    if "error" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
