# Savant focused re-review of the Long Tail v1.1 entry

- **Entry:** Solana Token Due-Diligence Agent, CoinGecko Long Tail hackathon, AI Agents track
- **Commit reviewed:** `634b330` (v1.1)
- **Reviewer:** Savant (`subq-savant-1.4`, medium effort, streaming), via `custom.subq`
- **Date:** 11 Dec 2026, ~02:55–02:56 WIB
- **Prompt file:** `/tmp/savant-longtail-rereview-prompt.txt` (126,945 chars; all 14 current source files)
- **Verdict: SUBMIT** (see the full reply below)

## Usage and cost

- Prompt tokens: 35,138 (0 cached)
- Completion tokens: 13,147 (of which 9,980 reasoning)
- Total tokens: 48,285
- Estimated cost at SubQ pricing ($0.10 / 1M input, $0.50 / 1M output): ~$0.010
  (input $0.0035 + output $0.0066)

## Per-bug verification (v1's 14 certain bugs)

- Bug 1 — cross-request state contamination + serialization race: **PASS**
- Bug 2 — quote-side pools counted as liquidity: **PASS**
- Bug 3 — zero reserve treated as missing: **PASS** (minor side effect noted: a base pool with an absent `reserve_in_usd` field also sums to 0 and can trigger AVOID — conservative direction)
- Bug 4 — mint-live did not AVOID: **PARTIAL** — fixed for the verified-authorities case, but `mint_authority_live` is gated on `auth_verified` (which requires BOTH authorities known). If CoinGecko reports `mint_authority: "yes"` but omits `freeze_authority` and the RPC mint lookup fails, no AVOID fires even though the memo renders the mint authority as LIVE. Fix: key off `mint_known` instead of `auth_verified`. No test covers this branch.
- Bug 5 — percent/fraction heuristic: **PASS**
- Bug 6 — unguarded division for 7d change: **PASS**
- Bug 7 — history source label: **PASS**
- Bug 8 — section source labels: **PASS**
- Bug 9 — authorities "verified" merely because CG info exists: **PASS**
- Bug 10 — SOLANA_RPC_URL used as one URL: **PASS**
- Bug 11 — `.env` step did nothing: **PASS**
- Bug 12 — README claimed an endpoint the code never called: **PASS**
- Bug 13 — test_smoke.py assertions: **PASS**
- Bug 14 — RPC fallback decided before parsing: **PASS**

**Score: 13 PASS, 1 PARTIAL (bug 4), 0 FAIL.**

## Bonus OHLCV oldest-first fix

Correct on both paths (CoinGecko onchain OHLCV and GeckoTerminal fallback share the same sort). The 7d change sign is now correct and the memo table renders chronologically. One residual defect: the filter admits 5-element candles (`len(c) >= 5`) but the memo builder reads `c[5]` — a 5-element candle would raise `IndexError` and abort the memo. Both live APIs return 6 elements, so latent, not observed; the guard should be `len(c) >= 6`.

## test_units.py

Savant counted 96 checks, matching the README claim (33 scoring, 7 verdict, 19 parsers, 37 pipeline). Every checked test asserts real behaviour, not tautologies; no test was found that passes while the behaviour it names is still broken. Blind spots: bug 4's partial-authority branch, and authority normalization for capitalized `"No"`.

## Regressions / new issues from the fixes

None of the fixes broke a previously working path. Six small residual items, all non-blocking:

1. `mint_authority_live` gated on `auth_verified` (bug 4 partial above) — one-line fix.
2. OHLCV filter admits 5-element candles but memo reads `c[5]` — latent `IndexError`, change to `len(c) >= 6`.
3. `sum(p["reserve_usd"] or 0 ...)` conflates a missing reserve field with $0 — conservative, same class of conflation bug 3 fixed.
4. `_normalize_authority` is case-sensitive for renouncement: `"no"` renounces, `"No"` becomes unknown (errs safe, just asymmetric with the `"yes"` check).
5. `test_smoke.py`'s "public mode marks key-only sections unavailable" check fails if `COINGECKO_API_KEY` is set in the environment.
6. Cosmetic: holders "skipped" note says "covered by CoinGecko top_holders" even when the share came from token-info distribution; after a GeckoTerminal OHLCV exception the code also appends "Pool OHLCV returned no candles", duplicating the note.

## Highest-value remaining improvement

Change the verdict wiring from `bool(auth_verified and mint_auth is not None)` to `bool(mint_known and mint_auth is not None)`, so a live mint authority always AVOIDs exactly as the README promises, even when the freeze authority is unreported.

---

## Full Savant reply (verbatim)

# Focused re-review: v1.1 (commit 634b330)

Source-only review. I did not run the code.

---

## 1. The 14 certain bugs, one by one

### Bug 1 — Cross-request state contamination + serialization race: **PASS**
`run()` now rebinds per request, and the memo holds the new lists:

```python
def run(self, query):
    self.sources = []
    self.unavailable = []
```

`server.py` serializes inside the lock:

```python
with _lock:
    memo = get_pipeline().run(query)
    body = json.dumps(memo)
```
`get_pipeline()` is also called inside the lock, so lazy init is covered. A later run rebinds rather than mutates, so an earlier memo's lists stay intact.

### Bug 2 — Quote-side pools counted as liquidity: **PASS**
The `or gt_pools` fallback is gone:

```python
base_pools = [p for p in gt_pools if p.get("is_base")] if symbol else []
```
Reserve, the pool table (`base_pools[:5]`) and the score all use only base pools, and the quote-only case records a note.

### Bug 3 — Zero reserve treated as missing: **PASS**
```python
if base_pools:
    total_reserve = sum(p["reserve_usd"] or 0 for p in base_pools)
elif symbol and pools_ok:
    total_reserve = 0.0
else:
    total_reserve = None
```
A measured $0 now yields `liquidity_score(0) == 5`, so the `liq <= 10` AVOID rule fires. (Minor side effect, not the v1 bug: a base pool whose `reserve_in_usd` field is absent also sums to 0 and can trigger AVOID. That is the conservative direction; noted in §4.)

### Bug 4 — Mint-live did not AVOID: **PARTIAL**
The main fix is present and correct:

```python
if mint_authority_live:
    reasons.append("Mint authority is still live ...")
...
if reasons:
    return "AVOID", reasons
```
and the wiring is

```python
mint_authority_live=bool(auth_verified and mint_auth is not None))
```

The surviving gap: `auth_verified` requires **both** authorities known (`auth_verified = mint_known and freeze_known`). If CoinGecko reports `mint_authority: "yes"` but omits `freeze_authority`, and the RPC mint lookup fails, then `mint_known=True`, `freeze_known=False`, `auth_verified=False` → `mint_authority_live=False` → **no AVOID**, even though the memo itself renders the mint authority as LIVE. That contradicts the README rule "AVOID if the mint authority is live". The fix should key off the mint authority alone: `bool(mint_known and mint_auth is not None)`. This branch is not covered by any test.

### Bug 5 — Percent/fraction heuristic at the boundary: **PASS**
```python
pct = (h.get("percentage") or h.get("percent") or h.get("holding_percentage"))
if pct is not None:
    share = _to_float(pct)
    if share is not None:
        share = share / 100
elif h.get("share") is not None:
    share = _to_float(h.get("share"))
```
A percent field is always /100 (0.5% → 0.005, 1.0% → 0.01), and only an explicit `share` field is treated as a fraction. Clamped and sorted. Matches the documented live shape.

### Bug 6 — Unguarded division computing 7d change: **PASS**
Both paths go through `_pct_change`, which returns `None` for `None`, non-numeric, or a zero first value, and never raises:
```python
if first == 0:
    return None
return (last / first - 1) * 100
```
Used for `prices[0][1]/prices[-1][1]` and `ohlcv[0][4]/ohlcv[-1][4]`.

### Bug 7 — History source label false when both series exist: **PASS**
```python
if chart and ohlcv:
    history_source = f"CoinGecko market_chart + {ohlcv_origin}"
elif chart:
    history_source = "CoinGecko market_chart"
elif ohlcv:
    history_source = ohlcv_origin or "GeckoTerminal OHLCV"
else:
    history_source = "unavailable"
```
Neither series no longer claims GeckoTerminal OHLCV.

### Bug 8 — Section source labels did not match per-field origins: **PASS**
Price fields each append their real origin via `_add_unique(price_origins, ...)`, including the distinct `"GeckoTerminal pool (top base pool)"` label for the pool-derived 24h change, and `price_source = "; ".join(price_origins)`. Holders and authorities build `holder_label` / `auth_label` field by field. The comparables and history sections label themselves too.

### Bug 9 — Authorities "verified" merely because CG info exists: **PASS**
```python
if "mint_authority" in info_attrs:
    mint_auth = _normalize_authority(info_attrs.get("mint_authority"))
else:
    mint_auth = _AUTH_UNKNOWN
...
mint_known = mint_auth != _AUTH_UNKNOWN
...
auth_verified = mint_known and freeze_known
```
Absent → `_AUTH_UNKNOWN` → not known → `authority_score` is `None` (the pipeline passes `if auth_verified else None`). `_normalize_authority` returns the sentinel for any unrecognized string. `memo.py` renders `unknown — could not verify…` when `known` is false, so "renounced (None)" is only printed for an explicit renouncement.

### Bug 10 — `SOLANA_RPC_URL` used as one URL: **PASS**
```python
[u.strip() for u in os.environ["SOLANA_RPC_URL"].split(",") if u.strip()]
if os.environ.get("SOLANA_RPC_URL")
else DEFAULT_ENDPOINTS
```

### Bug 11 — `.env` step did nothing: **PASS**
`_load_dotenv()` is called from `Pipeline.__init__`, reads `.env` from the module dir or cwd, skips comments/blank lines, and does not override existing env values. Matches the README's `cp .env.example .env`.

### Bug 12 — README claimed an endpoint the code never called: **PASS**
In Pro mode the pipeline now calls `self.cg.onchain_pool_ohlcv(...)` for the base pool, and `cg_token`'s `included` top pools are used as the pool-table fallback when GeckoTerminal fails. Both are reachable code paths.

### Bug 13 — `test_smoke.py` did not assert what it claimed: **PASS**
It now asserts `isinstance(memo["unavailable"], list)`, that every source entry has `section/endpoint/status`, that public mode records the key-only sections as unavailable, and the isolation check uses one `Pipeline` with `first["sources"] is not second["sources"]`. Each query gets a fresh `Pipeline`.

### Bug 14 — RPC fallback decided before parsing: **PASS**
`largest_accounts` is now called only inside `if top10_share is None:`, after both CoinGecko paths have been parsed:
```python
if top10_share is None:
    try:
        largest = self.rpc.largest_accounts(mint)
```
A `{}` or unexpected-shape payload falls through to RPC (covered by `test_pipeline_rpc_fallback_after_empty_payload`).

**Score: 13 PASS, 1 PARTIAL (bug 4), 0 FAIL.**

---

## 2. Bonus OHLCV oldest-first fix

**Correct on both paths.** CoinGecko onchain OHLCV and GeckoTerminal OHLCV both assign into the same `ohlcv`, and the single sort applies to whichever path produced it:

```python
if ohlcv:
    ohlcv = sorted(
        [c for c in ohlcv if c and len(c) >= 5 and c[4] is not None],
        key=lambda c: c[0])
```

`change_7d = _pct_change(ohlcv[0][4], ohlcv[-1][4])` is now first-close → last-close, so the sign is correct (v1 computed it newest→oldest). The memo table iterates `ohlcv_7d`, built in the same order, so candles render chronologically. `test_pipeline_ohlcv_change_sign` (newest-first 1.00 → 1.10 expecting +10%) and `healthy ohlcv sorted oldest-first` both exercise it.

One residual defect in that filter line: `len(c) >= 5` admits a 5-element candle, but the memo builder reads `c[5]`:
```python
{"ts": int(c[0]), ..., "volume_usd": c[5]}
```
A candle `[ts, o, h, l, c]` would raise `IndexError` and abort the whole memo. Both live APIs return 6 elements, so this is latent, not observed — but the guard should be `len(c) >= 6`.

---

## 3. `test_units.py`

I counted the checks: **96, matching the README claim** (33 scoring, 7 verdict, 19 parsers, 37 pipeline).

The checks assert what they claim:

- **State isolation** — `first["sources"] is not second["sources"]` is the assertion that would fail in v1 (aliased list). Equality of contents plus length equality plus the identity check together actually detect accumulation.
- **$0 reserve** — asserts `total_reserve_usd == 0.0`, score 5, verdict AVOID. Real.
- **Quote-only pools** — asserts reserve `0.0`, empty pool table, the "quote asset" note, and AVOID. Real.
- **Absent authorities** — deletes both fields *and* makes `mint_info` raise, then asserts `verified is False`, score `None`, both `*_known` false, and a note. Real.
- **Mint-live AVOID** — sets `mintAuthority`, asserts AVOID, authority score 40 and the reason text. Real. (No test for the mint-known/freeze-unknown gap from bug 4.)
- **Zero first price** — chart `[[1000, 0.0], [2000, 1.5]]`, empty OHLCV, asserts `change_7d_pct is None` and no raise. Real.
- **OHLCV sign** — newest-first candles 1.00→1.10, asserts +10%. This test would have failed in v1. Real.
- **RPC fallback after empty payload** — `top_holders={}`, no distribution, 10 accounts × 30000 / 1,000,000 supply → asserts 0.3 and the RPC source label. Real.
- **Blank query** — `""` and `"   "` both raise `ValueError`. Real.

I found no test that passes while the behaviour it names is still broken. The suite's main blind spots are the two edges noted here: bug 4's partial-authority branch, and authority normalization for capitalized `"No"`.

---

## 4. Regressions / new issues from the fixes

None of the fixes broke a previously working path that I can see. The following are small, and all are in the "new or residual" bucket:

1. **`mint_authority_live` gated on `auth_verified`** (bug 4 above). A token with a known-live mint authority can avoid AVOID when the freeze authority is unknown. One-line fix: use `mint_known` instead of `auth_verified`.
2. **OHLCV filter admits 5-element candles but the memo reads `c[5]`** → `IndexError`. Change to `len(c) >= 6`.
3. **`sum(p["reserve_usd"] or 0 ...)`** conflates a missing reserve field with $0, which can produce a thin-liquidity AVOID on incomplete pool data. Conservative, but it is the same class of conflation bug 3 fixed.
4. **`_normalize_authority` is case-sensitive for renouncement**: `"no"` → renounced, but `"No"` → `_AUTH_UNKNOWN`. Errs safe (unknown, not renounced), just asymmetric with the `"yes"` check.
5. **`test_smoke.py`'s "public mode marks key-only sections unavailable" fails if `COINGECKO_API_KEY` is set.** The file is documented as no-key-only, but the assertion is environment-dependent.
6. **Cosmetic**: the holders "skipped" note says "covered by CoinGecko top_holders" even when the share came from token-info distribution; and after a GeckoTerminal OHLCV exception the code also appends "Pool OHLCV returned no candles", duplicating the note.

---

## 5. Verdict

**SUBMIT.** All 14 v1 bugs are addressed: 13 fully fixed, and bug 4 is fixed for the verified-authorities case (the normal path) but incomplete when the mint authority is known live and the freeze authority is not. The bonus OHLCV ordering fix is correct for both data sources and for the memo table, and `test_units.py`'s 96 checks assert real behaviour rather than tautologies.

The remaining items are non-blocking edges, none observable on the documented happy path.

**Highest-value remaining improvement:** change the verdict wiring from `bool(auth_verified and mint_auth is not None)` to `bool(mint_known and mint_auth is not None)`, so a live mint authority always AVOIDs exactly as the README promises, even when the freeze authority is unreported.
