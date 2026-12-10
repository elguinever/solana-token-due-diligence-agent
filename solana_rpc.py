"""Solana JSON-RPC client (public endpoints, no key).

Reads the token mint account directly from Solana mainnet to check the
mint authority / freeze authority, the total supply, and the largest
token accounts (holder concentration). Public RPC endpoints are flaky
and rate-limited, so calls retry with backoff across several endpoints
and degrade to "unavailable" instead of failing the whole memo.
"""

import os
import time

import requests

DEFAULT_ENDPOINTS = [
    "https://api.mainnet-beta.solana.com",
    "https://solana-rpc.publicnode.com",
    "https://solana.api.onfinality.io/public",
]


class SolanaRpc:
    def __init__(self, endpoints=None):
        self.endpoints = endpoints or (
            # SOLANA_RPC_URL is a comma-separated list of endpoints
            # (see .env.example); split it instead of using it whole.
            [u.strip() for u in os.environ["SOLANA_RPC_URL"].split(",")
             if u.strip()]
            if os.environ.get("SOLANA_RPC_URL")
            else DEFAULT_ENDPOINTS
        )
        self._session = requests.Session()

    def _call(self, method, params, tries_per_endpoint=3):
        last_exc = None
        for url in self.endpoints:
            for attempt in range(tries_per_endpoint):
                try:
                    resp = self._session.post(
                        url,
                        json={"jsonrpc": "2.0", "id": 1,
                              "method": method, "params": params},
                        timeout=30,
                    )
                    if resp.status_code == 429:
                        time.sleep(min(5 * (2 ** attempt), 30))
                        last_exc = RuntimeError(f"HTTP 429 from {url}")
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    if "error" in payload:
                        err = payload["error"]
                        # Public RPCs rate-limit expensive methods per IP
                        # with a JSON 429 (HTTP 200) — wait it out.
                        if err.get("code") == 429:
                            time.sleep(min(5 * (2 ** attempt), 30))
                            last_exc = RuntimeError(err)
                            continue
                        last_exc = RuntimeError(err)
                        break
                    return payload.get("result")
                except requests.RequestException as exc:
                    last_exc = exc
                    time.sleep(2 ** attempt)
        raise RuntimeError(f"Solana RPC {method} failed on all endpoints: {last_exc}")

    def mint_info(self, mint_address):
        """Parsed mint account: decimals, supply, mint/freeze authority."""
        result = self._call(
            "getAccountInfo",
            [mint_address, {"encoding": "jsonParsed"}],
        )
        if not result or not result.get("value"):
            raise RuntimeError(f"mint account not found: {mint_address}")
        data = result["value"]["data"]
        parsed = data.get("parsed", {})
        # Classic SPL Token mints parse as program "spl-token"; newer
        # Token-2022 mints (e.g. pump.fun tokens) parse as "spl-token-2022"
        # with the same mint info fields.
        if data.get("program") not in ("spl-token", "spl-token-2022") \
                or parsed.get("type") != "mint":
            raise RuntimeError(f"address is not an SPL token mint: {mint_address}")
        return parsed["info"]

    def token_supply(self, mint_address):
        result = self._call("getTokenSupply", [mint_address])
        return result["value"] if result else None

    def largest_accounts(self, mint_address, limit=20):
        """Largest token accounts with amounts (for holder concentration)."""
        result = self._call("getTokenLargestAccounts", [mint_address])
        return (result or {}).get("value", [])
