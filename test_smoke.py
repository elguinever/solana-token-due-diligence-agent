#!/usr/bin/env python3
"""Smoke test for the due-diligence agent (no API key needed).

Runs the pipeline on wrapped SOL and BONK and asserts the memo is
complete and every number traces to a live API response:
  - price, market cap and FDV are present and positive
  - top pools are listed with reserves
  - authorities are verified (not "unknown")
  - a verdict was produced with reasons
  - no section silently invents data: memo["unavailable"] is a list,
    every source entry names its section, endpoint and status, and in
    public mode the key-only sections are recorded as unavailable
    (never silently filled in)
  - two runs on one Pipeline produce identical source lists (no
    cross-request state contamination)

Each query runs in its own try/except so one failure does not abort
the rest. Usage: python3 test_smoke.py
"""

import sys

from pipeline import Pipeline


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name} {detail}")
    return bool(condition)


def run_query(query):
    pipe = Pipeline()
    memo = pipe.run(query)
    s = memo["sections"]
    ok = True
    ok &= check("verdict present", memo["verdict"] in ("WATCH", "RESEARCH MORE", "AVOID"),
                 memo["verdict"])
    ok &= check("verdict has reasons", len(memo["verdict_reasons"]) > 0)
    ok &= check("price positive", (s["price"]["price_usd"] or 0) > 0,
                 str(s["price"]["price_usd"]))
    ok &= check("market cap present", s["price"]["market_cap_usd"] is not None)
    ok &= check("pools listed", len(s["liquidity"]["pools"]) >= 1,
                 f"{len(s['liquidity']['pools'])} pools")
    ok &= check("total reserve positive", (s["liquidity"]["total_reserve_usd"] or 0) > 0)
    ok &= check("authorities verified", s["authorities"]["verified"] is True)
    ok &= check("mint authority renounced",
                 s["authorities"]["mint_authority"] is None)
    ok &= check("chart has points", len(s["history"]["chart_7d"]) > 10,
                 f"{len(s['history']['chart_7d'])} points")
    ok &= check("comparables listed", len(s["comparables"]["coins"]) >= 1)
    ok &= check("scores are 0-100 or None",
                 all(v is None or 0 <= v <= 100 for v in memo["scores"].values()),
                 str(memo["scores"]))
    # No silent invention: unavailable sections are listed, every
    # source entry names its section/endpoint/status, and in public
    # mode the key-only sections are recorded as unavailable.
    ok &= check("unavailable is a list", isinstance(memo["unavailable"], list),
                 f"{len(memo['unavailable'])} notes")
    ok &= check("sources listed",
                 len(memo["sources"]) > 0
                 and all(set(e) >= {"section", "endpoint", "status"}
                         for e in memo["sources"]),
                 f"{len(memo['sources'])} sources")
    ok &= check("public mode marks key-only sections unavailable",
                 any(e["status"] == "unavailable"
                     and "COINGECKO_API_KEY" in e.get("note", "")
                     for e in memo["sources"]),
                 "onchain notes present")
    return ok, memo


def main():
    ok = True
    for query in ["So11111111111111111111111111111111111111112", "BONK"]:
        print(f"\n== {query} ==")
        try:
            passed, _ = run_query(query)
            ok &= passed
        except Exception as exc:  # noqa: BLE001 - one failure must not abort the rest
            print(f"[FAIL] {query} raised {type(exc).__name__}: {exc}")
            ok = False

    # State isolation: two runs on ONE Pipeline must produce identical
    # source/unavailable lists (no accumulation across requests).
    print("\n== state isolation (BONK twice, one Pipeline) ==")
    try:
        pipe = Pipeline()
        first = pipe.run("BONK")
        second = pipe.run("BONK")
        ok &= check("sources identical across runs",
                     first["sources"] == second["sources"])
        ok &= check("unavailable identical across runs",
                     first["unavailable"] == second["unavailable"])
        ok &= check("source lists are separate objects",
                     first["sources"] is not second["sources"])
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] isolation check raised {type(exc).__name__}: {exc}")
        ok = False

    print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
