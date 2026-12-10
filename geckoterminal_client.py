"""GeckoTerminal API client (a CoinGecko product) — keyless onchain fallback.

Used when the CoinGecko onchain endpoints are unavailable because no
API key is set: token data, top pools (with liquidity / volume / price
change) and pool OHLCV all work without a key (verified 11 Dec 2026).
Every value taken from here is labelled "GeckoTerminal" in the memo.
"""

import time

import requests

BASE = "https://api.geckoterminal.com/api/v2"

# In-memory cache lifetime, as in coingecko_client: at most this long
# before a second analysis of the same token refetches.
CACHE_TTL_S = 300


class GeckoTerminalClient:
    def __init__(self, session=None):
        self._session = session or requests.Session()
        self._cache = {}
        self._last_call = 0.0

    def get(self, path, params=None, retries=3):
        cache_key = (path, tuple(sorted((params or {}).items())))
        hit = self._cache.get(cache_key)
        if hit is not None and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]
        wait = 0.4 - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        url = BASE + path
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = self._session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(2 ** attempt)
                continue
            self._last_call = time.time()
            if resp.status_code == 429:
                time.sleep(min(5 * (2 ** attempt), 60))
                last_exc = RuntimeError(f"429 on {path}")
                continue
            if resp.status_code >= 500:
                last_exc = RuntimeError(f"HTTP {resp.status_code} on {path}")
                time.sleep(min(5 * (2 ** attempt), 60))
                continue
            resp.raise_for_status()
            data = resp.json()
            self._cache[cache_key] = (time.time(), data)
            return data
        raise RuntimeError(f"GeckoTerminal request failed: {path}: {last_exc}")

    def token(self, address):
        """Token attributes: price, fdv, market cap, supply, coin id."""
        return self.get(f"/networks/solana/tokens/{address}")

    def token_info(self, address):
        """Token info: name, symbol, websites, socials, description."""
        return self.get(f"/networks/solana/tokens/{address}/info")

    def token_pools(self, address):
        """Pools for a token, with reserve (liquidity), volume, price change."""
        return self.get(f"/networks/solana/tokens/{address}/pools")

    def pool_ohlcv(self, pool_address, timeframe="day", limit=7):
        """OHLCV candles: [timestamp, open, high, low, close, volume]."""
        return self.get(
            f"/networks/solana/pools/{pool_address}/ohlcv/{timeframe}",
            {"limit": limit})

    def trending_pools(self):
        return self.get("/networks/solana/trending_pools")
