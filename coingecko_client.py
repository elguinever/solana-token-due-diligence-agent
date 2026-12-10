"""CoinGecko API client for the Long Tail due-diligence agent.

Two modes:
  * No API key: public base https://api.coingecko.com/api/v3. Only the
    endpoints that work without a key are used (simple price, search,
    coins/{id}, market_chart, categories, markets). The /onchain/*
    endpoints return 401 without a key (verified 11 Dec 2026) and are
    skipped in that mode.
  * COINGECKO_API_KEY set: pro base https://pro-api.coingecko.com/api/v3
    with header x-cg-pro-api-key. The full onchain set (token info,
    token + top pools, top holders, token price, pool OHLCV) is used.

429 responses are retried with exponential backoff (honouring Retry-After
when present). Responses are cached in-memory for the life of one run.
The API key is never printed or logged.
"""

import os
import time

import requests

PUBLIC_BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"

# Polite pause between public (keyless) calls; the free tier is strict.
PUBLIC_DELAY_S = 0.6

# In-memory cache lifetime: a second analysis of the same token in
# one server session reuses responses for at most this long, then
# refetches. Without a TTL the server could serve stale prices forever.
CACHE_TTL_S = 300


class CoinGeckoAuthError(Exception):
    """Raised when an endpoint needs an API key (HTTP 401)."""


class CoinGeckoClient:
    def __init__(self, api_key=None, session=None):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY") or None
        self.base = PRO_BASE if self.api_key else PUBLIC_BASE
        self.has_key = bool(self.api_key)
        self._session = session or requests.Session()
        self._cache = {}
        self._last_call = 0.0

    def _headers(self):
        if self.api_key:
            return {"x-cg-pro-api-key": self.api_key}
        return {}

    def get(self, path, params=None, retries=3):
        """GET a path, returning parsed JSON. Raises CoinGeckoAuthError on 401."""
        cache_key = (path, tuple(sorted((params or {}).items())))
        hit = self._cache.get(cache_key)
        if hit is not None and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]
        # Throttle keyless calls.
        if not self.has_key:
            wait = PUBLIC_DELAY_S - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
        url = self.base + path
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = self._session.get(
                    url, params=params, headers=self._headers(), timeout=30
                )
            except requests.RequestException as exc:  # network blip: retry
                last_exc = exc
                time.sleep(2 ** attempt)
                continue
            self._last_call = time.time()
            if resp.status_code == 401:
                raise CoinGeckoAuthError(
                    f"{path} requires an API key (set COINGECKO_API_KEY)"
                )
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                wait = float(retry_after) if retry_after else 5 * (2 ** attempt)
                time.sleep(min(wait, 60))
                last_exc = RuntimeError(f"429 on {path}")
                continue
            if resp.status_code >= 500:
                # Server-side blip: retry instead of failing the memo.
                last_exc = RuntimeError(f"HTTP {resp.status_code} on {path}")
                time.sleep(min(5 * (2 ** attempt), 60))
                continue
            resp.raise_for_status()
            data = resp.json()
            self._cache[cache_key] = (time.time(), data)
            return data
        raise RuntimeError(f"CoinGecko request failed after retries: {path}: {last_exc}")

    # ---- endpoints that work without a key -------------------------------
    def search(self, query):
        return self.get("/search", {"query": query})

    def coin(self, coin_id):
        return self.get(f"/coins/{coin_id}", {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "false",
            "developer_data": "false",
            "sparkline": "false",
        })

    def market_chart(self, coin_id, days=7):
        return self.get(f"/coins/{coin_id}/market_chart",
                        {"vs_currency": "usd", "days": days})

    def categories(self):
        return self.get("/coins/categories")

    def markets_by_category(self, category_id, per_page=5):
        return self.get("/coins/markets", {
            "vs_currency": "usd",
            "category": category_id,
            "order": "market_cap_desc",
            "per_page": per_page,
            "page": 1,
            "sparkline": "false",
            "price_change_percentage": "24h",
        })

    def simple_price(self, coin_ids):
        return self.get("/simple/price", {
            "ids": ",".join(coin_ids),
            "vs_currencies": "usd",
            "include_24hr_change": "true",
            "include_24hr_vol": "true",
            "include_market_cap": "true",
        })

    # ---- onchain endpoints (need an API key) ------------------------------
    def onchain_token_info(self, address):
        return self.get(f"/onchain/networks/solana/tokens/{address}/info")

    def onchain_token(self, address):
        return self.get(f"/onchain/networks/solana/tokens/{address}",
                        {"include": "top_pools"})

    def onchain_top_holders(self, address):
        return self.get(
            f"/onchain/networks/solana/tokens/{address}/top_holders")

    def onchain_token_price(self, addresses):
        return self.get(
            f"/onchain/simple/networks/solana/token_price/{','.join(addresses)}",
            {"include_24hr_vol": "true",
             "include_24hr_price_change": "true",
             "include_market_cap": "true"})

    def onchain_pool_ohlcv(self, pool_address, timeframe="day", limit=7):
        return self.get(
            f"/onchain/networks/solana/pools/{pool_address}/ohlcv/{timeframe}",
            {"limit": limit})
