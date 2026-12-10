# Savant independent review of the Long Tail v1 entry

- **Entry:** Solana Token Due-Diligence Agent, CoinGecko Long Tail hackathon, AI Agents track
- **Commit reviewed:** `81aa534` (v1)
- **Reviewer:** Savant (`subq-savant-1.4`, medium effort, streaming), via `custom.subq`
- **Date:** 11 Dec 2026, ~02:20–02:31 WIB
- **Prompt file:** `/tmp/savant-longtail-review-prompt.txt` (85,729 chars; all 13 source files)
- **Verdict: IMPROVE** (see the full reply below)

## Usage and cost

- Prompt tokens: 23,765 (0 cached)
- Completion tokens: 43,912 (of which 39,437 reasoning)
- Total tokens: 67,677
- Estimated cost at SubQ pricing ($0.10 / 1M input, $0.50 / 1M output): ~$0.024
  (input $0.0024 + output $0.0220)

## Independent spot-checks by Muse (live CoinGecko Pro API, BONK)

These were run separately from Savant, after its reply, to confirm or refute
its suspicions. No API key was printed, written, or pasted anywhere; all
calls went through the `custom.coingecko` helper.

- **CONFIRMED — `distribution_percentage.top_10` is a string percent.**
  `GET /onchain/networks/solana/tokens/<BONK>/info` returns
  `holders.distribution_percentage.top_10 = "40.9598"`. The code's
  `_to_float(...) / 100` is correct. Savant's suspicion #4 (fraction vs
  percent) is refuted for this response shape.
- **CONFIRMED — `top_holders` shape matches the parser's guess.**
  `data.attributes.holders` is a list of 10 rows with `address`,
  `amount` (string) and `percentage` (string percent). Savant's suspicion
  #10 (parser may always fail) is refuted for BONK. The 10 percentages
  are 10.6207, 9.4858, 6.0996, 3.0554, 2.9535, 2.2244, 2.0249, 1.7768,
  1.4755, 1.2432 — they sum to 40.9598%, exactly matching the distribution
  figure, and the code's parse gives top10_share 0.4096.
- **BOUNDARY BUG CONFIRMED AS LATENT, not triggered by BONK.** All 10 BONK
  percentages are above 1, so the `share > 1 → /100` heuristic happens to
  work here. But a holder at e.g. 0.5% would be read as 0.5 (50%), so any
  token whose 10th holder sits below 1% gets a wrong top-10 sum, a wrong
  holder score, and a memo printing over 100%. Savant's certain bug #5
  stands as a code-logic defect; BONK just dodges it.
- **CONFIRMED — `gt_score` is a number.** `58.879701298701306` (float), so
  `round(gt_score, 1)` works. Savant's suspicion #2 (string type) is
  refuted for this response.
- **CONFIRMED — `holder_count` is a number.** `1015419` (int), so `fmt_num`
  works. Savant's suspicion #3 is refuted for this response.
- **CONFIRMED — authority fields are `"no"` strings for BONK.**
  `mint_authority: "no"`, `freeze_authority: "no"` — `_normalize_authority`
  handles these correctly. The `"yes"` / `"unknown"` values Savant worried
  about were not observed on this token.
- **CONFIRMED — `is_honeypot` is a string here.** `"unknown"` maps to
  `None` → rendered as "unknown". Numeric `1`/`0` was not observed.
- **CONFIRMED — `developer_holding_percentage` is a string.**
  `"0.0"`; `_to_float` handles it.
- **NOTED — `normalized_total_supply` is `null` in the CoinGecko token
  info for BONK**, so the supply used by the RPC holder fallback must
  come from the GeckoTerminal token attributes (not checked live here).

## What Muse independently agreed with before seeing Savant's reply

While reading the source to build the prompt, Muse had already noticed:
the server reuses one `Pipeline` per process while `sources` /
`unavailable` accumulate across runs; the README claims a CoinGecko
onchain OHLCV endpoint the code never calls (`onchain_pool_ohlcv` is
dead code; OHLCV always comes from GeckoTerminal); `cg_token`'s
`include=top_pools` data is fetched but never used; and
`onchain_token_price` is never called. Savant confirmed all of these.

---

## Full Savant reply (verbatim)

1. **VERDICT: IMPROVE.** The core idea is sound and the provided tree is clean on secrets: CoinGecko/GeckoTerminal and Solana data are genuinely used, attribution appears in the README, memo footer and UI footer, and the scores are clearly labelled as the entrant's own. The band arithmetic in `scoring.py` is internally consistent. But the shipped web server reuses one `Pipeline` whose `sources`/`unavailable` lists accumulate across requests and are serialized outside the lock; the liquidity reserve can include quote-side pools; the AVOID rule for a live mint authority is not what the README says; `.env` is never loaded despite the README's `cp` step; and the README claims a CoinGecko onchain OHLCV call the code never makes. These are fixable in v1, but they should be fixed before submission.

2. **FINDINGS**

**CERTAIN BUGS**

- **CERTAIN BUG:** Cross-request state contamination and a serialization race. `pipeline.py :: Pipeline.__init__` creates `self.sources`/`self.unavailable` once; `Pipeline.run` appends to them and aliases them into the memo (`"sources": self.sources, "unavailable": self.unavailable`). `server.py` keeps `_pipeline` for the process, and `return self._send(200, json.dumps(memo), "application/json")` is outside `with _lock`. Request #2's memo therefore contains request #1's notes, and a concurrent run can mutate the list while `json.dumps` iterates it. Rebind fresh lists at the start of each `run()` (or create a Pipeline per request).
- **CERTAIN BUG:** Quote-side pools are counted as the token's liquidity. `pipeline.py :: Pipeline.run`: `base_pools = [p for p in gt_pools if p.get("is_base")] or gt_pools` contradicts the comment above it ("Total reserve counts only pools where the token is the base asset"). When `memo["symbol"]` is missing or no pool has the token as base, `total_reserve_usd` sums every pool, including the other token's side, inflating the liquidity score and the displayed pool table.
- **CERTAIN BUG:** A measured zero reserve is treated as missing data. `pipeline.py :: Pipeline.run`: `total_reserve = sum(p["reserve_usd"] or 0 for p in base_pools) or None` turns `0.0` into `None`; `scoring.liquidity_score(None)` returns `None`, so the AVOID reason for `liq <= 10` never fires for a token whose pools hold $0, while a token with $1 gets score 5 and AVOID.
- **CERTAIN BUG:** AVOID does not match the README. `scoring.py :: verdict`: `if aut is not None and aut <= 20:`. `authority_score` returns 10 only when both mint and freeze authorities are live, so a token with mint live and freeze renounced (score 40) is not AVOID, contrary to README "AVOID if the mint authority is live". The implemented conditions are: AVOID if `aut == 10` or `liq <= 10` or (`liq <= 20` and `hol <= 40`); then RESEARCH MORE if `hol is None`; WATCH if `min(present) >= 60`; otherwise RESEARCH MORE. Fix the code to test `mint_authority is not None` or fix the README.
- **CERTAIN BUG:** The percent/fraction heuristic in `pipeline.py :: _parse_cg_holders` is wrong at the boundaries: `if share is not None and share > 1: share = share / 100`. For percentage strings (the function's own comment says "Percentage arrives as a string"), a holder at 0.5% stays 0.5 (=50%); a fractional 1.0 (100%) becomes 1%. This changes the top-10 sum, the holder score and possibly the AVOID rule. Confirm the live field semantics and convert explicitly.
- **CERTAIN BUG:** Unguarded division when computing 7d change. `pipeline.py :: Pipeline.run`: `change_7d = (prices[-1][1] / prices[0][1] - 1) * 100` and `change_7d = (ohlcv[-1][4] / ohlcv[0][4] - 1) * 100`. A zero (or `None`) first price/close aborts the entire memo (CLI `error: pipeline failed`, server 502) instead of leaving `change_7d` as `None`.
- **CERTAIN BUG:** History source label is false when both series exist. `pipeline.py :: Pipeline.run`: `"source": "CoinGecko market_chart" if chart else "GeckoTerminal OHLCV"`. With both `chart_7d` and `ohlcv_7d`, the OHLCV table is shown under a CoinGecko label; with neither, it claims GeckoTerminal OHLCV.
- **CERTAIN BUG:** Section-level source labels do not match per-field origins. `pipeline.py :: Pipeline.run` sets `price["source"]` from whether `cg_coin`/`cg_token` exists, but `change_24h` can come from `gt_pools[0].get("change_24h_pct")` (a single pool's change, not the token's), and volume/mcap/FDV can come from `cg_tok_attrs` or `gt_token`. `holders["source"]` labels only the top-10 origin while `holder_count`, `total_supply` and `decimals` come from CoinGecko info, GT/CG token and Solana RPC. `authorities["source"]` labels only the authority origin while GT Score, honeypot and developer holding come from CoinGecko info.
- **CERTAIN BUG:** Authorities are marked "verified" merely because a CoinGecko info response exists. `pipeline.py :: Pipeline.run`: `elif cg_info:` then `mint_auth = _normalize_authority(info_attrs.get("mint_authority"))` and `auth_verified = True`. If the fields are absent, both normalize to `None`, `memo.py` prints "renounced (None)" and `authority_score` returns 100. Absence is not renouncement. `_normalize_authority` also returns any unrecognized string (e.g. "unknown") as a live authority.
- **CERTAIN BUG:** `SOLANA_RPC_URL` is documented as a comma-separated list but used as one URL. `solana_rpc.py :: SolanaRpc.__init__`: `[os.environ["SOLANA_RPC_URL"]]`, versus `.env.example` "override the Solana RPC endpoint list (comma-separated)". A comma-containing value becomes a single invalid endpoint.
- **CERTAIN BUG:** The README's `.env` step does nothing. README: `cp .env.example .env        # then edit .env`. The code reads only `os.environ` (`agent.py`, `coingecko_client.py`, `server.py`, `solana_rpc.py`); nothing imports or parses `.env`. Either load it or change the README to the `export` form only.
- **CERTAIN BUG (README):** The CoinGecko table claims an endpoint the code never calls. README: "Pool OHLCV candles | `GET /onchain/networks/solana/pools/{pool}/ohlcv/{timeframe}` | yes (Analyst)", but `pipeline.py` always calls `self.gt.pool_ohlcv(...)`; `CoinGeckoClient.onchain_pool_ohlcv` is dead code. The "top pools" from `GET /onchain/.../tokens/{address}?include=top_pools` are fetched (`cg_token`) but never used; reserve comes from GeckoTerminal.
- **CERTAIN BUG (test):** `test_smoke.py` does not assert what its docstring claims. Docstring: "no section silently invents data (unavailable sections are listed)", but there is no assertion on `memo["unavailable"]` or `memo["sources"]`. It also reuses one `Pipeline` for both queries, so the second memo's source list is already polluted and the test cannot detect it.
- **CERTAIN BUG:** The RPC holder fallback is decided before the CoinGecko payload is parsed. `pipeline.py :: Pipeline.run`: `if cg_top_holders is None: ... largest = self.rpc.largest_accounts(mint)`, later `if top10_share is None and largest and supply_ui:`. If `onchain_top_holders` returns `{}` or an unexpected shape, `_parse_cg_holders` yields `None` but `largest` is `None`, so the keyless RPC fallback never runs.

**SUSPICIONS**

- **SUSPICION:** OHLCV ordering. `pipeline.py :: Pipeline.run` computes `ohlcv[-1][4] / ohlcv[0][4]`, assuming oldest-first. If GeckoTerminal's `ohlcv_list` is newest-first, the 7d change sign is inverted and the momentum score is wrong. Confirm with a live response: check `ohlcv_list[0][0] < ohlcv_list[-1][0]`.
- **SUSPICION:** `gt_score` type. `memo.py` does `round(auth['gt_score'], 1)` and `ui/index.html` does `a.gt_score.toFixed(1)`. If `/info` returns a string, the CLI raises `TypeError` and the UI render throws. Confirm the field type in a live response.
- **SUSPICION:** `holder_count` type. `pipeline.py` assigns `holder_count = info_holders["count"]`; `memo.py :: fmt_num` then does `if value >= 1_000_000_000:`. A string count raises `TypeError`. Confirm and coerce with `_to_float`.
- **SUSPICION:** `distribution_percentage.top_10` units. `top10_share = _to_float(dist["top_10"]) / 100` assumes percent. If the API returns a fraction (e.g. 0.35), the share becomes 0.0035 and the holder score is 100. Confirm against a token known to be concentrated.
- **SUSPICION:** The RPC top-10 includes liquidity pools. `getTokenLargestAccounts` returns token accounts, not owners, and pools are usually among the largest. A healthy token can score 15 on holder spread and trigger the "concentrated holders" AVOID. Confirm by checking whether the largest addresses are pool addresses or by grouping by owner.
- **SUSPICION:** `supply_ui` may be missing even though supply was fetched. It comes only from `gt_token["normalized_total_supply"]` or `cg_tok_attrs["normalized_total_supply"]`; `mint_info` already has `supply`/`decimals` but they are not used. If both normalized fields are absent, the RPC share fallback is skipped. Also confirm `normalized_total_supply` is UI units matching `uiAmount`.
- **SUSPICION:** Authority string values. `_normalize_authority` treats only `None`, `"no"`, `False`, `"false"`, `""` as renounced. If CoinGecko returns `"unknown"` or `"n/a"`, it is displayed as LIVE; `"yes"` is displayed as `LIVE (`yes`)`, which looks like an address. Confirm the actual values.
- **SUSPICION:** Honeypot numeric values. `pipeline.py` only maps strings: `if isinstance(honeypot, str): ...`. A numeric `1`/`0` stays `1`/`0`, and `memo.py`/UI check `is True`/`is False`, so it renders as "unknown". Confirm the field type.
- **SUSPICION:** Pool-name separator. `pipeline.py` uses `name.split("/")[0]` for `is_base` but `(p.get("name") or "").split(" / ")[0]` for OHLCV pool selection. For a name like `BONK/SOL` the first succeeds and the second fails, emitting the misleading "token is quote asset" note. Confirm GeckoTerminal's naming format.
- **SUSPICION:** `_parse_cg_holders` may always fail. The function itself says "the exact nesting has varied across API versions"; if the live `/top_holders` shape is not one of the guessed ones, it returns `(None, [])` and the README's "Top 10 holders with shares" claim silently degrades. Confirm with a keyed call.
- **SUSPICION:** The liquidity volume bonus compares different scopes. `scoring.py :: liquidity_score`: `if vol_24h_usd >= total_reserve_usd: score += 10`. `vol_24h` may be CoinGecko's token-wide volume across all markets while `total_reserve` is GeckoTerminal top-pool reserve. Confirm the volume source for a multi-pool token.
- **SUSPICION:** Top-holder ordering. `_parse_cg_holders` takes `candidates[:10]` without sorting by share; if the API is not already descending, the "top 10" sum is wrong. Confirm the response order.

**SUGGESTIONS**

- **SUGGESTION:** Tighten the WATCH gate. `scoring.py :: verdict`: `present = [s for s in (liq, hol, aut, mom) if s is not None]; if present and min(present) >= 60:`. This yields WATCH when `authority` is `None` (unverified) or 70 (freeze authority live), and even when only the holder score is present. Require liquidity and verified authorities, or word it as "WATCH (unverified authorities)".
- **SUGGESTION:** Token-2022 extensions are ignored. `solana_rpc.py :: mint_info` accepts `spl-token-2022` but only returns `parsed["info"]`; permanent delegate, transfer hook, transfer fee and non-transferable extensions are not reflected in `authority_score` or the memo.
- **SUGGESTION:** A nonexistent mint produces a full memo. `pipeline.py :: resolve` returns any 32–44 char base58 string unchanged (`if looks_like_mint(query): return query, None, None`); downstream sections all become unavailable and the verdict is RESEARCH MORE. Fail fast with "mint not found", or mark the verdict as unknown.
- **SUGGESTION:** `server.py :: Handler.do_GET` returns 502 for any pipeline exception. 502 means an upstream proxy failed; 500 is the right status for an internal error. The handler also suppresses all logs (`log_message` pass), hiding tracebacks.
- **SUGGESTION:** `agent.py` accepts `--key`, which puts the API key in shell history and `ps` output. Prefer the environment variable only. The provided tree is otherwise clean: `.env.example` has an empty value, `.gitignore` covers `.env`, and the key is never printed.
- **SUGGESTION:** The in-memory caches live for the process lifetime in server mode (`CoinGeckoClient._cache`, `GeckoTerminalClient._cache`), so a second analysis of the same token can return indefinitely stale prices. Add a TTL or use per-request clients.
- **SUGGESTION:** README says "The comparables default to Solana categories", but `pipeline.py :: _comparables` scores `meme` +2 and `solana` +1, so a generic meme category can beat a Solana one. Adjust the weights or the wording.
- **SUGGESTION:** The hackathon requires a demo video (≤3 min); the README has no link. Add it if it exists.
- **SUGGESTION:** `ui/index.html :: analyze` does `const data = await res.json();` before checking `res.ok`; a non-JSON error body surfaces as a JSON parse error instead of the HTTP status. Check `res.ok` or read text first.
- **SUGGESTION:** The UI escapes strings well, but numeric-looking fields are interpolated raw (`p.market_cap_rank`, `a.developer_holding_pct`, score values). If an API ever returns a string there, it is both an XSS vector and a rendering bug. Coerce/escape them.
- **SUGGESTION:** Clamp `top10_share` to `[0, 1]` after parsing. `_parse_cg_holders` can return >1 at the boundary (see the percent bug), and the memo would print more than 100% while `holder_score` returns 15.
- **SUGGESTION:** Add unit tests for the pure logic: every `liquidity_score`/`holder_score`/`authority_score`/`momentum_score` band, each `verdict` branch, `_parse_cg_holders` percent/fraction cases, `_normalize_authority`, zero/None arithmetic, and a two-run state-isolation check on one `Pipeline`. In `test_smoke.py`, wrap each query in `try/except` so one failure does not abort the rest.
- **SUGGESTION:** `pipeline.py :: resolve` does not validate a blank query and discards the search exception when raising `ValueError` (the note goes into `unavailable`, which is never returned because no memo is produced). Validate non-empty and include the underlying error.
- **SUGGESTION:** `agent.py` opens `--out`/`--json` targets without handling `OSError`; a bad path produces a traceback after the memo was printed.
- **SUGGESTION:** Add the GeckoTerminal version header (`Accept: application/json;version=...`) and retry CoinGecko 5xx responses, not just 429/network errors.
- **SUGGESTION:** Escape `|` in pool names and token names in `memo.py` tables; a pool name containing a pipe breaks the Markdown table.

3. **SINGLE HIGHEST-VALUE IMPROVEMENT**

In `pipeline.py :: Pipeline.run`, rebind fresh `self.sources = []` and `self.unavailable = []` at the start of every run (rather than mutating the lists created in `__init__`). This is the smallest change that removes the cross-request contamination and the `json.dumps` race in `server.py`, where one process-wide `Pipeline` is reused for every analysis; without it, the second query in the web UI displays the first query's data-source list and can corrupt the first response while it is being serialized.

4. **WHAT YOU COULD NOT VERIFY STATICALLY**

- Live API response shapes/types: `gt_score`, `holders.count`, `distribution_percentage.top_10`, `top_holders` nesting and percentage semantics, `is_honeypot`, authority field values, `normalized_total_supply`, GeckoTerminal pool-name format, and `ohlcv_list` ordering.
- Whether CoinGecko returns authority fields as `null`, omits them, or uses `"yes"/"no"/"unknown"` (affects the severity of the authority finding).
- Whether wrapped SOL and BONK pass the smoke assertions, especially "mint authority renounced".
- The screenshots' content (images not provided) and whether the demo video exists or is within 3 minutes.
- The contents of `requirements.txt` and whether `python-dotenv` is installed (the code never loads `.env` regardless).
- Whether the repo is public and whether the submission artifacts are present.
- Whether a real key appears in git history (the provided tree is clean).
- Live values that would trigger the division-by-zero paths, and whether RPC largest accounts are pool accounts.
