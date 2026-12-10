# Solana Token Due-Diligence Agent

**CoinGecko Long Tail hackathon — AI Agents track** · Built 11–15 Dec 2026 ·
Submitted by [@elguinever](https://superteam.fun/earn/t/elguinever) (Superteam Earn)

Give it a Solana token mint address (or a ticker) and it writes a short
due-diligence memo: live price and momentum, liquidity and top pools,
holder concentration, mint/freeze authority flags, GT Score, 7-day price
history with pool OHLCV, and same-category comparables — then scores the
token itself (liquidity, holder spread, authority safety, momentum) and
gives a verdict: **WATCH / RESEARCH MORE / AVOID**, with reasons.

Every number in the memo traces to a live API response. Nothing is
invented: a section whose source is unavailable says so instead of
guessing. Scores and the verdict are computed by this agent and are
labelled as ours — they are not CoinGecko fields.

## Demo video

[Watch the demo (1:44)](https://youtu.be/QIkWAhsDr8c) — CLI memo for
BONK, the web UI, a second token (TWO, verdict WATCH), and how the
CoinGecko API and Solana are used.

## Quick start

```bash
python3 -m pip install -r requirements.txt
python3 agent.py BONK
python3 agent.py So11111111111111111111111111111111111111112
python3 agent.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --out memo.md
```

The CLI prints the memo as Markdown. `--out memo.md` also writes it to a
file, `--json memo.json` writes the raw memo data.

```bash
# Local web UI (same pipeline, plus a price chart)
python3 server.py --port 8000
# open http://127.0.0.1:8000/?mint=BONK
```

## Setup

- Python 3.10+ and `pip install -r requirements.txt` (only dependency:
  `requests`).
- No API key is required to run it. Without a key the agent uses the
  public CoinGecko API, GeckoTerminal and Solana public RPC (see below).
- With a key it unlocks the full CoinGecko onchain set (token info,
  top pools, top holders, OHLCV). Copy `.env.example` to `.env` and set
  `COINGECKO_API_KEY`, or export it. The agent loads `.env` on start
  (values already in the environment win):

```bash
cp .env.example .env        # then edit .env
export COINGECKO_API_KEY=... # never commit .env; it is gitignored
```

## How CoinGecko API is used

Data by CoinGecko — the CoinGecko API is the core data source of this
agent, and every memo section names the exact endpoint it came from:

| What | Endpoint | Key needed |
|---|---|---|
| Ticker → coin id | `GET /search` | no |
| Price, 24h/7d change, volume, market cap, FDV, ATH/ATL, rank, categories | `GET /coins/{id}` | no |
| 7-day price history (chart) | `GET /coins/{id}/market_chart` | no |
| Category list + same-category comparables | `GET /coins/categories`, `GET /coins/markets` | no |
| Token name, GT Score, mint/freeze authority, holder count + distribution, honeypot flag | `GET /onchain/networks/solana/tokens/{address}/info` | yes (Analyst) |
| Token price, FDV, market cap, top pools | `GET /onchain/networks/solana/tokens/{address}?include=top_pools` | yes (Analyst) |
| Top 10 holders with shares | `GET /onchain/networks/solana/tokens/{address}/top_holders` | yes (Analyst) |
| Pool OHLCV candles | `GET /onchain/networks/solana/pools/{pool}/ohlcv/{timeframe}` in Pro mode, GeckoTerminal `/networks/solana/pools/{pool}/ohlcv/day` otherwise | yes (Analyst, Pro mode) |

Base URL without a key: `https://api.coingecko.com/api/v3`. With a key:
`https://pro-api.coingecko.com/api/v3` and header
`x-cg-pro-api-key: <key>`.

**Without a key** the onchain endpoints answer 401, so the agent falls
back to GeckoTerminal (a CoinGecko product, keyless) for token data,
top pools and pool OHLCV, and to Solana public RPC for the mint account
and largest accounts. The memo says which source each number came from,
and which sections are degraded.

Rate limits are handled with in-memory per-run caching, a polite pause
between public calls, and exponential backoff with retries on 429.

## How Solana is used

Everything in this agent is about Solana tokens:

- **Input is a Solana mint address** (or a ticker resolved to one via
  CoinGecko search + the coin's `platforms.solana` contract address).
- **All onchain data uses network `solana`**: token info, top pools,
  top holders, token price by address and pool OHLCV all run against
  `/onchain/networks/solana/...`.
- **The mint account is read directly from Solana mainnet** (public
  JSON-RPC `getAccountInfo`): decimals, supply, mint authority and
  freeze authority are verified on-chain, not taken from an aggregator.
- **Holder concentration comes from Solana** (`getTokenLargestAccounts`)
  when no CoinGecko key is set.
- The comparables default to Solana categories (e.g. *Solana Meme*).

## How the scores work (ours, not CoinGecko's)

- **Liquidity 0–100** from total reserve across the top pools
  (≥$5M → 100, ≥$1M → 80, ≥$250K → 60, ≥$50K → 40, ≥$10K → 20),
  +10 when a day's volume is at least the size of the pools.
- **Holder spread 0–100** from the top-10 share of supply
  (≤10% → 100, ≤20% → 80, ≤35% → 60, ≤50% → 40, above → 15).
- **Authority safety 0–100**: both authorities renounced → 100;
  freeze live → 70; mint live → 40; both live → 10.
- **Momentum 0–100** from the 7-day change (≥+20% → 90, +5…20% → 75,
  −5…+5% → 55, −20…−5% → 35, below → 15), −10 if the 24h change is
  worse than −10%.
- **Verdict**: **AVOID** if the mint authority is live, liquidity is
  nearly zero, or thin liquidity meets concentrated holders;
  **WATCH** if every available score is ≥ 60; otherwise
  **RESEARCH MORE** (also the cap when holder data is unavailable).

## Screenshots

![BONK memo](screenshots/1-bonk.jpg)
![Wrapped SOL memo](screenshots/2-wsol.jpg)
![Home page](screenshots/3-home.jpg)

## Project layout

```
agent.py                  CLI entry point (prints the memo as Markdown)
pipeline.py               resolve input -> fetch live data -> score -> memo
coingecko_client.py       CoinGecko API (public + pro, 429 backoff, cache)
geckoterminal_client.py   GeckoTerminal keyless onchain fallback
solana_rpc.py             Solana JSON-RPC (mint account, largest accounts)
scoring.py                our own scores + verdict (documented rules)
memo.py                   Markdown rendering
server.py                 local web UI (http.server, no build step)
ui/index.html             single-page UI, inline SVG price chart
test_smoke.py             smoke test on wSOL + BONK (no key needed)
test_units.py             unit tests for scoring, parsing and pipeline
                          behaviour with stub clients (no network)
shots.mjs                 headless screenshots (playwright-core)
requirements.txt          requests only
.env.example              COINGECKO_API_KEY (optional)
```

## Verification

- `python3 test_units.py` — 104 checks on the scoring bands, verdict
  branches, holder parsing (including sub-1% holders), authority
  normalization, zero/None arithmetic, and the pipeline's fixed
  behaviours (state isolation, $0 reserve, quote-only pools, absent
  authorities, mint-live AVOID including the partial-authority case,
  OHLCV ordering and short-candle filtering, RPC fallback) with
  stub clients — no network needed.
- `python3 test_smoke.py` — runs the pipeline on wrapped SOL and BONK
  and asserts price, pools, verified authorities, chart points,
  comparables and a verdict are all present.
- CLI verified end-to-end on wrapped SOL
  (`So11111111111111111111111111111111111111112`), BONK
  (`DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`) and a trending
  memecoin, in both public (no-key) and Pro (Analyst key) modes.
- No API key is stored in this repo: `.env.example` only, `.env` is
  gitignored, and the key is never printed in logs.

## Attribution

Data by CoinGecko. Scores and verdict are computed by this agent and
are not CoinGecko fields. This memo is research, not investment advice.
