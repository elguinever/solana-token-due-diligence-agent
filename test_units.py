#!/usr/bin/env python3
"""Unit tests for the due-diligence agent's pure logic (no network).

Covers every scoring band, each verdict branch, the holder parser's
percent/fraction cases, authority normalization, zero/None arithmetic,
and the two-run state-isolation check on one Pipeline — all with stub
API clients, so these tests never touch the network.

Usage: python3 test_units.py
"""

import copy
import sys

import scoring
from pipeline import (Pipeline, _AUTH_UNKNOWN, _normalize_authority,
                      _parse_cg_holders, _pct_change)

MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
OTHER_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

PASS_COUNT = 0
FAIL_COUNT = 0


def check(name, condition, detail=""):
    global PASS_COUNT, FAIL_COUNT
    if condition:
        PASS_COUNT += 1
        print(f"[PASS] {name} {detail}")
    else:
        FAIL_COUNT += 1
        print(f"[FAIL] {name} {detail}")
    return bool(condition)


# ---- stub clients ---------------------------------------------------------

class FakeCG:
    def __init__(self, data, has_key=True):
        self._d = data
        self.has_key = has_key

    def search(self, query):
        return self._d.get("search", {"coins": []})

    def coin(self, coin_id):
        return self._d["coin"]

    def market_chart(self, coin_id, days=7):
        return self._d.get("market_chart", {"prices": []})

    def categories(self):
        return self._d.get("categories", [])

    def markets_by_category(self, category_id, per_page=5):
        return self._d.get("markets", [])

    def onchain_token_info(self, address):
        return self._d["info"]

    def onchain_token(self, address):
        return self._d["token"]

    def onchain_top_holders(self, address):
        return self._d.get("top_holders")

    def onchain_pool_ohlcv(self, address, timeframe="day", limit=7):
        return self._d.get("pool_ohlcv",
                           {"data": {"attributes": {"ohlcv_list": []}}})


class FakeGT:
    def __init__(self, data):
        self._d = data

    def token(self, address):
        return self._d["gt_token"]

    def token_pools(self, address):
        return self._d.get("gt_pools", {"data": []})

    def pool_ohlcv(self, address, timeframe="day", limit=7):
        return self._d.get("pool_ohlcv",
                           {"data": {"attributes": {"ohlcv_list": []}}})


class FakeRPC:
    def __init__(self, data):
        self._d = data

    def mint_info(self, address):
        value = self._d.get("mint_info")
        if isinstance(value, Exception):
            raise value
        return value

    def largest_accounts(self, address):
        value = self._d.get("largest")
        if isinstance(value, Exception):
            raise value
        return value if value is not None else []


def base_data():
    """Canned responses for a healthy token TEST (Pro mode)."""
    return {
        "coin": {
            "id": "test-coin", "symbol": "test", "name": "Test Token",
            "market_cap_rank": 42, "categories": ["Solana Ecosystem"],
            "market_data": {
                "current_price": {"usd": 1.5},
                "price_change_percentage_24h_in_currency": {"usd": 2.0},
                "price_change_percentage_7d_in_currency": {"usd": 10.0},
                "total_volume": {"usd": 500000},
                "market_cap": {"usd": 1500000},
                "fully_diluted_valuation": {"usd": 1500000},
                "ath": {"usd": 2.0}, "atl": {"usd": 0.5},
            },
        },
        "market_chart": {"prices": [[1000, 1.0], [2000, 1.2], [3000, 1.5]]},
        "categories": [{"id": "solana-ecosystem", "name": "Solana Ecosystem"}],
        "markets": [{"id": "other-coin", "symbol": "oth", "name": "Other Coin",
                     "current_price": 2.0, "market_cap": 2000000,
                     "price_change_percentage_24h": 1.0}],
        "info": {"data": {"attributes": {
            "mint_authority": "no", "freeze_authority": "no",
            "gt_score": 80.0, "is_honeypot": "no", "gt_verified": True,
            "developer_holding_percentage": "0.0",
            "holders": {"count": 5000,
                        "distribution_percentage": {"top_10": "25.0"}},
        }}},
        "token": {"data": {"attributes": {
            "price_usd": "1.5", "fdv_usd": "1500000",
            "market_cap_usd": "1500000",
            "volume_usd": {"h24": "500000"},
            "normalized_total_supply": "1000000",
        }}, "included": [{
            "id": "solana_pool1",
            "attributes": {
                "name": "TEST / USDC", "reserve_in_usd": "300000",
                "volume_usd": {"h24": "20000"},
                "price_change_percentage": {"h24": "2.5"},
                "fdv_usd": "1500000",
            },
            "relationships": {"base_token": {"data": {"id": f"solana_{MINT}"}}},
        }]},
        "top_holders": {"data": {"attributes": {"holders": [
            {"address": f"holder{i}", "amount": "1000", "percentage": pct}
            for i, pct in enumerate(
                ["10.0", "5.0", "4.0", "3.0", "2.0",
                 "1.0", "0.5", "0.25", "0.1", "0.05"])
        ]}}},
        "pool_ohlcv": {"data": {"attributes": {"ohlcv_list": [
            # Newest-first, as both live APIs return it.
            [3000, 1.05, 1.10, 1.00, 1.10, 100],
            [2000, 1.00, 1.05, 0.95, 1.05, 90],
            [1000, 0.90, 1.00, 0.90, 1.00, 80],
        ]}}},
        "gt_token": {"data": {"attributes": {
            "name": "Test Token", "symbol": "TEST", "image_url": None,
            "coingecko_coin_id": "test-coin", "price_usd": "1.5",
            "fdv_usd": "1500000", "market_cap_usd": "1500000",
            "volume_usd": {"h24": "500000"},
            "normalized_total_supply": "1000000", "gt_score": 80.0,
        }}},
        "gt_pools": {"data": [{
            "id": "solana_pool1",
            "attributes": {
                "name": "TEST / USDC", "reserve_in_usd": "300000",
                "volume_usd": {"h24": "20000"},
                "price_change_percentage": {"h24": "2.5"},
                "fdv_usd": "1500000",
            },
        }]},
        "mint_info": {"decimals": 6, "supply": "1000000000000",
                      "mintAuthority": None, "freezeAuthority": None},
        "largest": [],
    }


def make_pipeline(data, has_key=True):
    pipe = Pipeline()
    pipe.cg = FakeCG(data, has_key=has_key)
    pipe.gt = FakeGT(data)
    pipe.rpc = FakeRPC(data)
    return pipe


# ---- scoring bands ----------------------------------------------------------

def test_scoring():
    check("liquidity None", scoring.liquidity_score(None) is None)
    check("liquidity 0", scoring.liquidity_score(0) == 5)
    check("liquidity 1", scoring.liquidity_score(1) == 5)
    check("liquidity 9999", scoring.liquidity_score(9999) == 5)
    check("liquidity 10000", scoring.liquidity_score(10000) == 20)
    check("liquidity 50000", scoring.liquidity_score(50000) == 40)
    check("liquidity 250000", scoring.liquidity_score(250000) == 60)
    check("liquidity 1M", scoring.liquidity_score(1000000) == 80)
    check("liquidity 5M", scoring.liquidity_score(5000000) == 100)
    check("liquidity volume bonus",
          scoring.liquidity_score(250000, 250000) == 70)
    check("liquidity no bonus below volume",
          scoring.liquidity_score(250000, 249999) == 60)
    check("liquidity no bonus at zero reserve",
          scoring.liquidity_score(0, 1000000) == 5)
    check("holder None", scoring.holder_score(None) is None)
    check("holder 0.05", scoring.holder_score(0.05) == 100)
    check("holder 0.10", scoring.holder_score(0.10) == 100)
    check("holder 0.11", scoring.holder_score(0.11) == 80)
    check("holder 0.20", scoring.holder_score(0.20) == 80)
    check("holder 0.21", scoring.holder_score(0.21) == 60)
    check("holder 0.35", scoring.holder_score(0.35) == 60)
    check("holder 0.36", scoring.holder_score(0.36) == 40)
    check("holder 0.50", scoring.holder_score(0.50) == 40)
    check("holder 0.51", scoring.holder_score(0.51) == 15)
    check("authority both renounced",
          scoring.authority_score(None, None) == 100)
    check("authority freeze live",
          scoring.authority_score(None, "x") == 70)
    check("authority mint live",
          scoring.authority_score("x", None) == 40)
    check("authority both live",
          scoring.authority_score("x", "y") == 10)
    check("momentum None", scoring.momentum_score(None, None) is None)
    check("momentum 7d +25", scoring.momentum_score(None, 25) == 90)
    check("momentum 7d +10", scoring.momentum_score(None, 10) == 75)
    check("momentum 7d 0", scoring.momentum_score(None, 0) == 55)
    check("momentum 7d -10", scoring.momentum_score(None, -10) == 35)
    check("momentum 7d -30", scoring.momentum_score(None, -30) == 15)
    check("momentum 24h crash penalty",
          scoring.momentum_score(-15, -30) == 5)


def test_verdict():
    good = {"liquidity": 70, "holder": 60, "authority": 100, "momentum": 75}
    check("verdict WATCH healthy", scoring.verdict(good)[0] == "WATCH")
    check("verdict AVOID mint live",
          scoring.verdict(good, mint_authority_live=True)[0] == "AVOID")
    check("verdict AVOID mint live even with authority None",
          scoring.verdict({**good, "authority": None},
                          mint_authority_live=True)[0] == "AVOID")
    check("verdict AVOID thin liquidity",
          scoring.verdict({**good, "liquidity": 5})[0] == "AVOID")
    check("verdict AVOID thin liq + concentrated",
          scoring.verdict({**good, "liquidity": 20, "holder": 40})[0] == "AVOID")
    check("verdict RESEARCH MORE holder unknown",
          scoring.verdict({**good, "holder": None})[0] == "RESEARCH MORE")
    check("verdict RESEARCH MORE mixed",
          scoring.verdict({**good, "liquidity": 40})[0] == "RESEARCH MORE")


def test_parsers():
    bonk = ["10.6207", "9.4858", "6.0996", "3.0554", "2.9535",
            "2.2244", "2.0249", "1.7768", "1.4755", "1.2432"]
    payload = {"data": {"attributes": {"holders": [
        {"address": f"h{i}", "amount": "1", "percentage": p}
        for i, p in enumerate(bonk)]}}}
    share, rows = _parse_cg_holders(payload)
    check("parse BONK top-10 sum", share is not None
          and abs(share - 0.409598) < 1e-9, str(share))
    check("parse BONK rows sorted desc",
          [r["share"] for r in rows] == sorted([r["share"] for r in rows],
                                               reverse=True))
    sub = {"data": {"attributes": {"holders": [
        {"address": "a", "amount": "1", "percentage": "0.5"},
        {"address": "b", "amount": "1", "percentage": "0.25"},
    ]}}}
    share, _ = _parse_cg_holders(sub)
    check("parse sub-1% holders as percents",
          share is not None and abs(share - 0.0075) < 1e-9, str(share))
    frac = {"data": {"attributes": {"holders": [
        {"address": "a", "amount": "1", "share": 0.1}]}}}
    share, _ = _parse_cg_holders(frac)
    check("parse fraction share field", share == 0.1, str(share))
    over = {"data": {"attributes": {"holders": [
        {"address": "a", "amount": "1", "percentage": "150.0"}]}}}
    share, _ = _parse_cg_holders(over)
    check("parse clamps share to 1.0", share == 1.0, str(share))
    check("parse empty payload", _parse_cg_holders({}) == (None, []))

    check("authority 'no' renounced", _normalize_authority("no") is None)
    check("authority absent is unknown",
          _normalize_authority(None) == _AUTH_UNKNOWN)
    check("authority 'yes' live", _normalize_authority("yes") is True)
    check("authority address live",
          _normalize_authority(MINT) == MINT)
    check("authority 'unknown' unknown",
          _normalize_authority("unknown") == _AUTH_UNKNOWN)
    check("authority 'n/a' unknown",
          _normalize_authority("n/a") == _AUTH_UNKNOWN)
    check("authority False renounced", _normalize_authority(False) is None)
    check("authority '' renounced", _normalize_authority("") is None)

    check("pct change 100->110",
          _pct_change(100, 110) is not None
          and abs(_pct_change(100, 110) - 10.0) < 1e-9)
    check("pct change 100->90",
          _pct_change(100, 90) is not None
          and abs(_pct_change(100, 90) - -10.0) < 1e-9)
    check("pct change zero first is None", _pct_change(0, 5) is None)
    check("pct change None first is None", _pct_change(None, 5) is None)
    check("pct change None last is None", _pct_change(5, None) is None)


# ---- pipeline behaviour with stub clients ------------------------------------

def test_pipeline_healthy():
    data = base_data()
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    s = memo["sections"]
    check("healthy verdict WATCH", memo["verdict"] == "WATCH", memo["verdict"])
    check("healthy liquidity reserve",
          s["liquidity"]["total_reserve_usd"] == 300000)
    check("healthy liquidity score", memo["scores"]["liquidity"] == 70)
    check("healthy top-10 share",
          s["holders"]["top10_share"] is not None
          and abs(s["holders"]["top10_share"] - 0.259) < 1e-9,
          str(s["holders"]["top10_share"]))
    check("healthy holder score", memo["scores"]["holder"] == 60)
    check("healthy authorities verified",
          s["authorities"]["verified"] is True)
    check("healthy holder count int", s["holders"]["holder_count"] == 5000)
    check("healthy gt score float",
          s["authorities"]["gt_score"] == 80.0)
    check("healthy price source names CoinGecko coin",
          "CoinGecko /coins/{id}" in s["price"]["source"],
          s["price"]["source"])
    check("healthy history source names both series",
          s["history"]["source"]
          == "CoinGecko market_chart + CoinGecko onchain pool OHLCV",
          s["history"]["source"])
    check("healthy ohlcv sorted oldest-first",
          [c["ts"] for c in s["history"]["ohlcv_7d"]]
          == sorted(c["ts"] for c in s["history"]["ohlcv_7d"]))
    check("healthy ohlcv pool is base pool",
          s["history"]["pool"] == "TEST / USDC")


def test_pipeline_isolation():
    data = base_data()
    pipe = make_pipeline(data)
    first = pipe.run(MINT)
    second = pipe.run(MINT)
    check("isolation sources identical",
          first["sources"] == second["sources"])
    check("isolation unavailable identical",
          first["unavailable"] == second["unavailable"])
    check("isolation lists are separate objects",
          first["sources"] is not second["sources"]
          and first["unavailable"] is not second["unavailable"])
    check("isolation second memo has no first-run leftovers",
          len(second["sources"]) == len(first["sources"])
          and len(second["sources"]) > 0)


def test_pipeline_zero_reserve():
    data = base_data()
    data["gt_pools"]["data"][0]["attributes"]["reserve_in_usd"] = "0"
    data["token"]["included"][0]["attributes"]["reserve_in_usd"] = "0"
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    s = memo["sections"]
    check("zero reserve stays 0.0, not None",
          s["liquidity"]["total_reserve_usd"] == 0.0,
          str(s["liquidity"]["total_reserve_usd"]))
    check("zero reserve liquidity score 5",
          memo["scores"]["liquidity"] == 5)
    check("zero reserve verdict AVOID", memo["verdict"] == "AVOID")


def test_pipeline_quote_only_pools():
    data = base_data()
    pool = data["gt_pools"]["data"][0]
    pool["attributes"]["name"] = "USDC / TEST"
    pool["relationships"] = {"base_token": {"data": {"id": f"solana_{OTHER_MINT}"}}}
    data["token"]["included"][0]["attributes"]["name"] = "USDC / TEST"
    data["token"]["included"][0]["relationships"] = {
        "base_token": {"data": {"id": f"solana_{OTHER_MINT}"}}}
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    s = memo["sections"]
    check("quote-only pools not counted",
          s["liquidity"]["total_reserve_usd"] == 0.0,
          str(s["liquidity"]["total_reserve_usd"]))
    check("quote-only pool table empty",
          s["liquidity"]["pools"] == [])
    check("quote-only note recorded",
          any("quote asset" in n for n in memo["unavailable"]))
    check("quote-only verdict AVOID", memo["verdict"] == "AVOID")


def test_pipeline_absent_authorities():
    data = base_data()
    attrs = data["info"]["data"]["attributes"]
    del attrs["mint_authority"]
    del attrs["freeze_authority"]
    data["mint_info"] = RuntimeError("RPC mint lookup failed")
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    auth = memo["sections"]["authorities"]
    check("absent authorities not verified",
          auth["verified"] is False)
    check("absent authorities score None",
          memo["scores"]["authority"] is None)
    check("absent mint not known", auth["mint_known"] is False)
    check("absent freeze not known", auth["freeze_known"] is False)
    check("absent authorities noted",
          any("authority" in n for n in memo["unavailable"]))


def test_pipeline_mint_live_avoid():
    data = base_data()
    data["mint_info"]["mintAuthority"] = "SomeAuthorityAddress11111111111111111111"
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    check("mint live verdict AVOID", memo["verdict"] == "AVOID")
    check("mint live authority score 40",
          memo["scores"]["authority"] == 40)
    check("mint live reason mentions mint authority",
          any("Mint authority is still live" in r
              for r in memo["verdict_reasons"]))


def test_pipeline_mint_live_partial_authority():
    # CoinGecko reports the mint authority live but omits the freeze
    # authority, and the RPC mint lookup fails: the mint authority is
    # known live, so the README rule "AVOID if the mint authority is
    # live" must still fire even though the authorities are not both
    # verified.
    data = base_data()
    attrs = data["info"]["data"]["attributes"]
    attrs["mint_authority"] = "yes"
    del attrs["freeze_authority"]
    data["mint_info"] = RuntimeError("RPC mint lookup failed")
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    auth = memo["sections"]["authorities"]
    check("partial authority mint known", auth["mint_known"] is True)
    check("partial authority freeze unknown", auth["freeze_known"] is False)
    check("partial authority not verified", auth["verified"] is False)
    check("partial authority mint live AVOID", memo["verdict"] == "AVOID")
    check("partial authority reason mentions mint authority",
          any("Mint authority is still live" in r
              for r in memo["verdict_reasons"]))


def test_pipeline_zero_first_price():
    data = base_data()
    md = data["coin"]["market_data"]
    del md["price_change_percentage_7d_in_currency"]
    data["market_chart"] = {"prices": [[1000, 0.0], [2000, 1.5]]}
    data["pool_ohlcv"] = {"data": {"attributes": {"ohlcv_list": []}}}
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)  # must not raise
    check("zero first price leaves change_7d None",
          memo["sections"]["price"]["change_7d_pct"] is None)


def test_pipeline_ohlcv_change_sign():
    data = base_data()
    md = data["coin"]["market_data"]
    del md["price_change_percentage_7d_in_currency"]
    data["market_chart"] = {"prices": [[1000, 1.0]]}
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    change = memo["sections"]["price"]["change_7d_pct"]
    check("ohlcv 7d change sign correct (+10%)",
          change is not None and abs(change - 10.0) < 1e-9, str(change))


def test_pipeline_short_candle_skipped():
    # A 5-element candle has no volume field, but the memo builder
    # reads c[5]: such a candle must be filtered out, not indexed.
    data = base_data()
    md = data["coin"]["market_data"]
    del md["price_change_percentage_7d_in_currency"]
    data["market_chart"] = {"prices": [[1000, 1.0]]}
    data["pool_ohlcv"] = {"data": {"attributes": {"ohlcv_list": [
        [3000, 1.05, 1.10, 1.00, 1.10],
        [2000, 1.00, 1.05, 0.95, 1.05, 90],
        [1000, 0.90, 1.00, 0.90, 1.00, 80],
    ]}}}
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)  # must not raise IndexError
    rows = memo["sections"]["history"]["ohlcv_7d"]
    check("5-element candle skipped", len(rows) == 2, str(len(rows)))
    check("remaining candles chronological",
          [r["ts"] for r in rows] == [1000, 2000])
    change = memo["sections"]["price"]["change_7d_pct"]
    check("7d change from 6-element candles only (+5%)",
          change is not None and abs(change - 5.0) < 1e-9, str(change))


def test_pipeline_rpc_fallback_after_empty_payload():
    data = base_data()
    data["top_holders"] = {}
    attrs = data["info"]["data"]["attributes"]
    attrs["holders"] = {"count": 5000}
    data["largest"] = [
        {"address": f"acct{i}", "uiAmount": 30000} for i in range(10)]
    pipe = make_pipeline(data)
    memo = pipe.run(MINT)
    holders = memo["sections"]["holders"]
    check("rpc fallback after {} payload",
          holders["top10_share"] is not None
          and abs(holders["top10_share"] - 0.3) < 1e-9,
          str(holders["top10_share"]))
    check("rpc fallback source named",
          "Solana RPC getTokenLargestAccounts" in holders["source"],
          holders["source"])


def test_pipeline_blank_query():
    pipe = make_pipeline(base_data())
    for query in ("", "   "):
        try:
            pipe.run(query)
            check(f"blank query {query!r} raises", False)
        except ValueError:
            check(f"blank query {query!r} raises", True)


def main():
    test_scoring()
    test_verdict()
    test_parsers()
    test_pipeline_healthy()
    test_pipeline_isolation()
    test_pipeline_zero_reserve()
    test_pipeline_quote_only_pools()
    test_pipeline_absent_authorities()
    test_pipeline_mint_live_avoid()
    test_pipeline_mint_live_partial_authority()
    test_pipeline_zero_first_price()
    test_pipeline_ohlcv_change_sign()
    test_pipeline_short_candle_skipped()
    test_pipeline_rpc_fallback_after_empty_payload()
    test_pipeline_blank_query()
    print(f"\n{PASS_COUNT} passed, {FAIL_COUNT} failed")
    return 0 if FAIL_COUNT == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
