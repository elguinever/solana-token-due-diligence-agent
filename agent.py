#!/usr/bin/env python3
"""Solana Token Due-Diligence Agent — CLI.

Usage:
    python3 agent.py <mint-address-or-ticker> [--out memo.md] [--json out.json]

The agent fetches live CoinGecko data (public API without a key; pro API
when COINGECKO_API_KEY is set), onchain pool data from GeckoTerminal,
and mint/holder facts from Solana RPC, then prints a due-diligence memo
as Markdown. Every number traces to an API response; nothing is invented.
"""

import argparse
import json
import os
import sys

from memo import render_markdown
from pipeline import Pipeline


def main():
    parser = argparse.ArgumentParser(
        description="Solana Token Due-Diligence Agent (CoinGecko Long Tail)")
    parser.add_argument("query", help="Solana mint address or ticker (e.g. BONK)")
    parser.add_argument("--out", help="also write the Markdown memo to this file")
    parser.add_argument("--json", help="also write the raw memo JSON to this file")
    parser.add_argument("--key", help="CoinGecko API key (or set COINGECKO_API_KEY)",
                        default=None)
    args = parser.parse_args()

    api_key = args.key or os.environ.get("COINGECKO_API_KEY")
    pipe = Pipeline(api_key=api_key)
    try:
        memo = pipe.run(args.query)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - surface any fetch failure plainly
        print(f"error: pipeline failed: {exc}", file=sys.stderr)
        return 1

    text = render_markdown(memo)
    print(text)
    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text)
        except OSError as exc:
            print(f"error: cannot write memo to {args.out}: {exc}",
                  file=sys.stderr)
            return 1
        print(f"[saved memo to {args.out}]", file=sys.stderr)
    if args.json:
        try:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(memo, fh, indent=2)
        except OSError as exc:
            print(f"error: cannot write memo JSON to {args.json}: {exc}",
                  file=sys.stderr)
            return 1
        print(f"[saved memo JSON to {args.json}]", file=sys.stderr)
    if memo["unavailable"]:
        print("[note] some sections were unavailable:", file=sys.stderr)
        for note in memo["unavailable"]:
            print(f"  - {note}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
