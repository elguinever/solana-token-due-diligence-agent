"""Due-diligence pipeline: resolve input -> fetch live data -> score -> memo.

Every number in the memo traces to a live API response. A section whose
source is unavailable is reported as unavailable, never filled in with
invented data. Each section records its source so the memo and the UI
can show where every figure came from.
"""

import os
import re
import time
from datetime import datetime, timezone

from coingecko_client import CoinGeckoAuthError, CoinGeckoClient
from geckoterminal_client import GeckoTerminalClient
from solana_rpc import SolanaRpc
import scoring

BASE58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
WSOL = "So11111111111111111111111111111111111111112"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Sentinel for an authority field whose state was not reported at all.
# Absence is NOT renouncement: an unknown authority must never score
# as renounced (see _normalize_authority).
_AUTH_UNKNOWN = "unknown"


def _load_dotenv():
    """Load KEY=VALUE lines from a .env file (next to this module, or
    in the working directory) into os.environ, without overriding
    values already set. The README's `cp .env.example .env` step
    relies on this: nothing else in the project reads .env."""
    for path in (os.path.join(BASE_DIR, ".env"),
                 os.path.join(os.getcwd(), ".env")):
        try:
            with open(path, encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _pct_change(first, last):
    """Percent change from first to last; None when either end is
    missing, non-numeric, or the first value is zero. Never raises."""
    if first is None or last is None:
        return None
    try:
        first = float(first)
        last = float(last)
    except (TypeError, ValueError):
        return None
    if first == 0:
        return None
    return (last / first - 1) * 100


def _clamp01(value):
    """Clamp a share to [0, 1]; None stays None."""
    if value is None:
        return None
    return min(1.0, max(0.0, value))


def _add_unique(items, item):
    """Append item to a list unless it is empty or already present."""
    if item and item not in items:
        items.append(item)


def looks_like_mint(text):
    return 32 <= len(text) <= 44 and all(c in BASE58 for c in text)


def fmt_usd(value):
    if value is None:
        return "n/a"
    if value >= 1_000_000_000:
        return f"${value / 1e9:,.2f}B"
    if value >= 1_000_000:
        return f"${value / 1e6:,.2f}M"
    if value >= 1_000:
        return f"${value / 1e3:,.1f}K"
    if value >= 1:
        return f"${value:,.2f}"
    return f"${value:,.6f}"


def fmt_price(value):
    if value is None:
        return "n/a"
    if value >= 1000:
        return f"${value:,.2f}"
    if value >= 1:
        return f"${value:,.4f}"
    return f"${value:,.8f}"


def fmt_pct(value):
    if value is None:
        return "n/a"
    sign = "+" if value >= 0 else ""
    return f"{sign}{value:.2f}%"


def fmt_num(value):
    if value is None:
        return "n/a"
    if value >= 1_000_000_000:
        return f"{value / 1e9:,.2f}B"
    if value >= 1_000_000:
        return f"{value / 1e6:,.2f}M"
    if value >= 1_000:
        return f"{value / 1e3:,.1f}K"
    return f"{value:,.0f}"


class Pipeline:
    def __init__(self, api_key=None):
        # A .env file next to the project (see _load_dotenv) is the
        # documented way to supply COINGECKO_API_KEY; load it before
        # the clients read the environment.
        _load_dotenv()
        self.cg = CoinGeckoClient(api_key=api_key)
        self.gt = GeckoTerminalClient()
        self.rpc = SolanaRpc()
        self.sources = []       # {section, endpoint, status, note}
        self.unavailable = []  # human-readable notes

    def _note(self, section, endpoint, status, note=""):
        self.sources.append({"section": section, "endpoint": endpoint,
                             "status": status, "note": note})

    # ---- input resolution -------------------------------------------------
    def resolve(self, query):
        """Return (mint, coin_id, name_hint). Accepts a mint or a ticker."""
        query = (query or "").strip()
        if not query:
            raise ValueError(
                "Empty query: pass a Solana mint address or a ticker "
                "(e.g. BONK).")
        if looks_like_mint(query):
            return query, None, None
        # Ticker -> CoinGecko search -> coin with a Solana contract.
        search_error = None
        try:
            results = self.cg.search(query).get("coins", [])
        except Exception as exc:
            search_error = exc
            self.unavailable.append(f"CoinGecko search failed: {exc}")
            results = []
        ranked = sorted(results, key=lambda c: c.get("market_cap_rank") or 10 ** 9)
        for coin in ranked:
            if coin.get("symbol", "").lower() != query.lower():
                continue
            try:
                detail = self.cg.coin(coin["id"])
            except Exception:
                continue
            mint = (detail.get("platforms") or {}).get("solana")
            if mint:
                return mint, coin["id"], coin.get("name")
        # (No GeckoTerminal search fallback: the /search route returns 404
        # on the public API, verified 11 Dec 2026. Ticker resolution
        # relies on CoinGecko search, which works keyless.)
        detail = ""
        if search_error is not None:
            detail = f" (CoinGecko search failed: {search_error})"
        raise ValueError(
            f"Could not resolve '{query}' to a Solana token mint. "
            "Try a full mint address (e.g. a token's Solana address)."
            f"{detail}")

    # ---- main run ----------------------------------------------------------
    def run(self, query):
        # Fresh per-run state: the same Pipeline is reused across web
        # requests, so lists created in __init__ would accumulate notes
        # from earlier queries into later memos (and a concurrent run
        # could mutate them mid-serialization). Rebinding here makes
        # every memo self-contained.
        self.sources = []
        self.unavailable = []
        mint, coin_id, name_hint = self.resolve(query)
        memo = {
            "query": query,
            "mint": mint,
            "name": name_hint,
            "symbol": None,
            "image": None,
            "coin_id": coin_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "key_mode": "pro" if self.cg.has_key else "public",
            "sections": {},
            "scores": {},
            "verdict": None,
            "verdict_reasons": [],
            "sources": self.sources,
            "unavailable": self.unavailable,
        }

        # --- GeckoTerminal token (keyless onchain core) ----------------------
        gt_token = None
        try:
            gt_token = self.gt.token(mint)["data"]["attributes"]
            memo["name"] = gt_token.get("name") or memo["name"]
            memo["symbol"] = gt_token.get("symbol")
            memo["image"] = gt_token.get("image_url")
            memo["coin_id"] = gt_token.get("coingecko_coin_id") or coin_id
            coin_id = memo["coin_id"]
            self._note("token", "GeckoTerminal /networks/solana/tokens/{address}",
                       "ok")
        except Exception as exc:
            self.unavailable.append(f"GeckoTerminal token lookup failed: {exc}")
            self._note("token", "GeckoTerminal /networks/solana/tokens/{address}",
                       "unavailable", str(exc))

        # --- CoinGecko coin (market data, categories, chart) -----------------
        cg_coin = None
        cg_chart = None
        if coin_id:
            try:
                cg_coin = self.cg.coin(coin_id)
                self._note("market", "CoinGecko /coins/{id}", "ok")
            except Exception as exc:
                self.unavailable.append(f"CoinGecko coin lookup failed: {exc}")
                self._note("market", "CoinGecko /coins/{id}", "unavailable",
                           str(exc))
            try:
                cg_chart = self.cg.market_chart(coin_id, days=7)
                self._note("history", "CoinGecko /coins/{id}/market_chart", "ok")
            except Exception as exc:
                self.unavailable.append(f"CoinGecko price history failed: {exc}")
                self._note("history", "CoinGecko /coins/{id}/market_chart",
                           "unavailable", str(exc))

        # --- CoinGecko onchain (needs API key) -------------------------------
        cg_info = None
        cg_token = None
        cg_top_holders = None
        if self.cg.has_key:
            try:
                cg_info = self.cg.onchain_token_info(mint)
                self._note("safety", "CoinGecko /onchain/.../tokens/{address}/info",
                           "ok")
            except CoinGeckoAuthError as exc:
                self.unavailable.append(str(exc))
                self._note("safety", "CoinGecko /onchain/.../tokens/{address}/info",
                           "unavailable", str(exc))
            except Exception as exc:
                self.unavailable.append(f"CoinGecko token info failed: {exc}")
            try:
                cg_token = self.cg.onchain_token(mint)
                self._note("price", "CoinGecko /onchain/.../tokens/{address}?include=top_pools",
                           "ok")
            except Exception as exc:
                self.unavailable.append(f"CoinGecko token pools failed: {exc}")
                self._note("price", "CoinGecko /onchain/.../tokens/{address}?include=top_pools",
                           "unavailable", str(exc))
            try:
                cg_top_holders = self.cg.onchain_top_holders(mint)
                self._note("holders", "CoinGecko /onchain/.../top_holders", "ok")
            except Exception as exc:
                self.unavailable.append(f"CoinGecko top holders failed: {exc}")
                self._note("holders", "CoinGecko /onchain/.../top_holders",
                           "unavailable", str(exc))
        else:
            self._note("safety", "CoinGecko /onchain/.../tokens/{address}/info",
                       "unavailable",
                       "needs COINGECKO_API_KEY (Analyst plan)")
            self._note("holders", "CoinGecko /onchain/.../top_holders",
                       "unavailable",
                       "needs COINGECKO_API_KEY (Analyst plan)")

        # --- Top pools: GeckoTerminal in both modes. Its token-pools
        # endpoint returns a fuller list than the CoinGecko onchain
        # token's `included` top pools (3), with the same fields. If
        # GeckoTerminal fails, the CoinGecko top pools fetched above
        # fill the table instead, so that fetch is not wasted.
        gt_pools = []
        pools_source = None
        pools_ok = False
        try:
            pools = self.gt.token_pools(mint).get("data", [])
            symbol = (memo.get("symbol") or "").upper()
            gt_pools = _pool_rows(pools, symbol, mint)
            pools_ok = True
            pools_source = "GeckoTerminal token pools"
            self._note("liquidity", "GeckoTerminal /networks/solana/tokens/{address}/pools",
                       "ok")
        except Exception as exc:
            self.unavailable.append(f"GeckoTerminal pools failed: {exc}")
            self._note("liquidity", "GeckoTerminal /networks/solana/tokens/{address}/pools",
                       "unavailable", str(exc))
        if not pools_ok and cg_token:
            symbol = (memo.get("symbol") or "").upper()
            gt_pools = _pool_rows(cg_token.get("included") or [], symbol, mint)
            if gt_pools:
                pools_ok = True
                pools_source = "CoinGecko onchain token top pools"
                self._note("liquidity", "CoinGecko /onchain/.../tokens/{address}?include=top_pools",
                           "ok")

        # OHLCV must come from a pool where OUR token is the base asset
        # (name "TOKEN / QUOTE"); otherwise the candles show the other
        # token's price, which would be misleading in this memo. In Pro
        # mode the candles come from CoinGecko's onchain OHLCV endpoint
        # (the pool address is the same on both APIs); otherwise, or if
        # that call fails, they come from GeckoTerminal. Both APIs
        # return candles newest-first, so sort oldest-first: the 7d
        # change and the memo table both assume chronological order.
        ohlcv = []
        ohlcv_pool = None
        ohlcv_origin = None
        symbol = (memo.get("symbol") or "").upper()
        if gt_pools and symbol:
            ohlcv_pool = next((p for p in gt_pools if p.get("is_base")), None)
        if ohlcv_pool and self.cg.has_key:
            try:
                raw = self.cg.onchain_pool_ohlcv(ohlcv_pool["address"], "day", 7)
                ohlcv = raw["data"]["attributes"]["ohlcv_list"]
                ohlcv_origin = "CoinGecko onchain pool OHLCV"
                self._note("history", "CoinGecko /onchain/.../pools/{pool}/ohlcv/day",
                           "ok")
            except Exception as exc:
                self.unavailable.append(
                    f"CoinGecko pool OHLCV failed, fell back to GeckoTerminal: {exc}")
                ohlcv = []
        if not ohlcv and ohlcv_pool:
            try:
                raw = self.gt.pool_ohlcv(ohlcv_pool["address"], "day", 7)
                ohlcv = raw["data"]["attributes"]["ohlcv_list"]
                ohlcv_origin = "GeckoTerminal OHLCV"
                self._note("history", "GeckoTerminal /networks/solana/pools/{pool}/ohlcv/day",
                           "ok")
            except Exception as exc:
                self.unavailable.append(f"GeckoTerminal OHLCV failed: {exc}")
                self._note("history", "GeckoTerminal /networks/solana/pools/{pool}/ohlcv/day",
                           "unavailable", str(exc))
                ohlcv = []
        if not ohlcv and gt_pools and ohlcv_pool is None:
            self.unavailable.append(
                "Pool candles skipped: the top pools pair this token as the "
                "quote asset, so their candles would show the other token's price.")
            self._note("history", "GeckoTerminal /networks/solana/pools/{pool}/ohlcv/day",
                       "unavailable", "token is quote asset in top pools")
        elif not ohlcv and ohlcv_pool:
            self.unavailable.append(
                "Pool OHLCV returned no candles for the top base pool.")
            self._note("history", "GeckoTerminal /networks/solana/pools/{pool}/ohlcv/day",
                       "unavailable", "no candles returned")
        if ohlcv:
            ohlcv = sorted(
                [c for c in ohlcv if c and len(c) >= 6 and c[4] is not None],
                key=lambda c: c[0])

        # --- Solana RPC: mint authority, supply, largest accounts ------------
        mint_info = None
        largest = None
        try:
            mint_info = self.rpc.mint_info(mint)
            self._note("safety", "Solana RPC getAccountInfo (mint account)", "ok")
        except Exception as exc:
            self.unavailable.append(f"Solana RPC mint lookup failed: {exc}")
            self._note("safety", "Solana RPC getAccountInfo (mint account)",
                       "unavailable", str(exc))
        # Largest accounts is only needed as a holder fallback, and only
        # when the CoinGecko holder payload parses to nothing — decided
        # in the assembly section below, after parsing. With an Analyst
        # key the CoinGecko top_holders endpoint already covers it, and
        # public RPCs rate-limit this method hard, so it is skipped
        # unless actually needed.
        largest = None

        # --- assemble sections ------------------------------------------------
        # Liquidity first: only pools where the token is the base asset
        # count toward its reserve. Quote-side pools belong to the other
        # token's liquidity, so they are never summed in.
        symbol = (memo.get("symbol") or "").upper()
        base_pools = [p for p in gt_pools if p.get("is_base")] if symbol else []
        if symbol and gt_pools and not base_pools:
            self.unavailable.append(
                "No base-side liquidity: the top pools pair this token as "
                "the quote asset, so their reserves belong to the other token.")
        if not symbol and gt_pools:
            self.unavailable.append(
                "Could not tell base from quote pools: the token symbol "
                "is unknown, so no reserve was counted.")
        if base_pools:
            total_reserve = sum(p["reserve_usd"] or 0 for p in base_pools)
        elif symbol and pools_ok:
            # Pools were fetched and the token has no base-side pools:
            # a measured $0 of base liquidity, not missing data. The
            # AVOID rule for thin liquidity must fire on this.
            total_reserve = 0.0
        else:
            total_reserve = None

        # Price fields, each with its real origin: the section label is
        # built from the origins of the fields actually present, so it
        # never claims one source for another's numbers.
        md = (cg_coin or {}).get("market_data", {}) if cg_coin else {}
        cg_tok_attrs = ((cg_token or {}).get("data") or {}).get("attributes", {})
        price_origins = []
        price = _nested(md, "current_price", "usd")
        if price is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if price is None:
            price = _to_float(cg_tok_attrs.get("price_usd"))
            if price is not None:
                _add_unique(price_origins, "CoinGecko onchain token")
        if price is None and gt_token:
            price = _to_float(gt_token.get("price_usd"))
            if price is not None:
                _add_unique(price_origins, "GeckoTerminal token")
        change_24h = _nested(md, "price_change_percentage_24h_in_currency", "usd")
        if change_24h is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if change_24h is None and base_pools:
            # A base pool's own 24h change — not the token-wide figure,
            # so the label says so.
            change_24h = base_pools[0].get("change_24h_pct")
            if change_24h is not None:
                _add_unique(price_origins, "GeckoTerminal pool (top base pool)")
        change_7d = _nested(md, "price_change_percentage_7d_in_currency", "usd")
        if change_7d is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if change_7d is None and cg_chart:
            prices = [p for p in cg_chart.get("prices", [])
                      if p and len(p) >= 2 and p[1] is not None]
            if len(prices) >= 2:
                change_7d = _pct_change(prices[0][1], prices[-1][1])
                if change_7d is not None:
                    _add_unique(price_origins, "CoinGecko market_chart")
        if change_7d is None and len(ohlcv) >= 2:
            change_7d = _pct_change(ohlcv[0][4], ohlcv[-1][4])
            if change_7d is not None:
                _add_unique(price_origins, ohlcv_origin or "GeckoTerminal OHLCV")
        vol_24h = _nested(md, "total_volume", "usd")
        if vol_24h is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if vol_24h is None:
            vol_24h = _to_float((cg_tok_attrs.get("volume_usd") or {}).get("h24"))
            if vol_24h is not None:
                _add_unique(price_origins, "CoinGecko onchain token")
        if vol_24h is None and gt_token:
            vol_24h = _to_float((gt_token.get("volume_usd") or {}).get("h24"))
            if vol_24h is not None:
                _add_unique(price_origins, "GeckoTerminal token")
        mcap = _nested(md, "market_cap", "usd")
        if mcap is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if mcap is None:
            mcap = _to_float(cg_tok_attrs.get("market_cap_usd"))
            if mcap is not None:
                _add_unique(price_origins, "CoinGecko onchain token")
        if mcap is None and gt_token:
            mcap = _to_float(gt_token.get("market_cap_usd"))
            if mcap is not None:
                _add_unique(price_origins, "GeckoTerminal token")
        fdv = _nested(md, "fully_diluted_valuation", "usd")
        if fdv is not None:
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        if fdv is None:
            fdv = _to_float(cg_tok_attrs.get("fdv_usd"))
            if fdv is not None:
                _add_unique(price_origins, "CoinGecko onchain token")
        if fdv is None and gt_token:
            fdv = _to_float(gt_token.get("fdv_usd"))
            if fdv is not None:
                _add_unique(price_origins, "GeckoTerminal token")
        if (_nested(md, "ath", "usd") is not None
                or _nested(md, "atl", "usd") is not None
                or (cg_coin or {}).get("market_cap_rank") is not None):
            _add_unique(price_origins, "CoinGecko /coins/{id}")
        price_source = "; ".join(price_origins) if price_origins else "unavailable"

        memo["sections"]["price"] = {
            "price_usd": price,
            "change_24h_pct": change_24h,
            "change_7d_pct": change_7d,
            "volume_24h_usd": vol_24h,
            "market_cap_usd": mcap,
            "fdv_usd": fdv,
            "ath_usd": _nested(md, "ath", "usd"),
            "atl_usd": _nested(md, "atl", "usd"),
            "market_cap_rank": (cg_coin or {}).get("market_cap_rank"),
            "source": price_source,
        }

        memo["sections"]["liquidity"] = {
            "total_reserve_usd": total_reserve,
            "pools": base_pools[:5],
            "source": pools_source or "unavailable",
        }

        # Holders, in order of preference:
        #   1. CoinGecko top_holders list (Analyst key) — addresses + shares.
        #   2. Token info holder distribution (Analyst key) — top-10 share.
        #   3. Solana RPC largest accounts (keyless, but public RPCs
        #      rate-limit this method hard) — only when the CoinGecko
        #      payload parsed to nothing.
        top10_share = None
        largest_rows = []
        holder_count = None
        top10_origin = None
        supply_ui = _to_float((gt_token or {}).get("normalized_total_supply"))
        supply_origin = "GeckoTerminal token" if supply_ui is not None else None
        if supply_ui is None:
            supply_ui = _to_float(cg_tok_attrs.get("normalized_total_supply"))
            supply_origin = ("CoinGecko onchain token"
                             if supply_ui is not None else None)
        if supply_ui is None and mint_info:
            # normalized_total_supply is null for some tokens (BONK):
            # derive UI supply from the on-chain mint account instead.
            try:
                raw_supply = _to_float(mint_info.get("supply"))
                decimals = mint_info.get("decimals")
                if raw_supply is not None and decimals is not None:
                    supply_ui = raw_supply / (10 ** int(decimals))
                    supply_origin = "Solana RPC mint account"
            except (TypeError, ValueError):
                pass
        info_attrs = ((cg_info or {}).get("data") or {}).get("attributes", {})
        info_holders = info_attrs.get("holders") or {}
        if info_holders.get("count") is not None:
            holder_count = _to_float(info_holders["count"])
            if holder_count is not None:
                holder_count = int(holder_count)
        if cg_top_holders:
            top10_share, largest_rows = _parse_cg_holders(cg_top_holders)
            if top10_share is not None:
                top10_origin = "CoinGecko top_holders (Analyst key)"
        if top10_share is None:
            dist = info_holders.get("distribution_percentage") or {}
            raw_top10 = _to_float(dist.get("top_10"))
            if raw_top10 is not None:
                # distribution_percentage.top_10 is a string percent
                # ("40.9598"), verified live 11 Dec 2026.
                top10_share = _clamp01(raw_top10 / 100)
                top10_origin = "CoinGecko token info holder distribution"
        if top10_share is None:
            # RPC fallback, decided AFTER the CoinGecko payload was
            # parsed: a {} / unexpected-shape payload still falls back
            # instead of silently leaving concentration unknown.
            try:
                largest = self.rpc.largest_accounts(mint)
                self._note("holders", "Solana RPC getTokenLargestAccounts", "ok")
            except Exception as exc:
                largest = None
                self.unavailable.append(
                    f"Solana RPC largest accounts failed (public RPC rate limits): {exc}")
                self._note("holders", "Solana RPC getTokenLargestAccounts",
                           "unavailable", str(exc))
            if largest and supply_ui:
                rows = []
                for entry in largest[:10]:
                    amt = _to_float(entry.get("uiAmount"))
                    rows.append({
                        "address": entry.get("address"),
                        "amount": amt,
                        "share": amt / supply_ui if amt is not None else None,
                    })
                if rows and all(r["share"] is not None for r in rows):
                    top10_share = _clamp01(sum(r["share"] for r in rows))
                    largest_rows = rows
                    top10_origin = "Solana RPC getTokenLargestAccounts"
        else:
            self._note("holders", "Solana RPC getTokenLargestAccounts",
                       "skipped", "covered by CoinGecko top_holders")
        holder_label = []
        if top10_origin:
            _add_unique(holder_label, top10_origin)
        if holder_count is not None:
            _add_unique(holder_label, "CoinGecko token info (holder count)")
        if supply_ui is not None and supply_origin:
            _add_unique(holder_label, f"{supply_origin} (total supply)")
        if mint_info is not None:
            _add_unique(holder_label, "Solana RPC mint account (decimals)")
        holder_source = "; ".join(holder_label) if holder_label else "unavailable"
        memo["sections"]["holders"] = {
            "top10_share": top10_share,
            "largest": largest_rows,
            "holder_count": holder_count,
            "total_supply": supply_ui,
            "decimals": mint_info.get("decimals") if mint_info else None,
            "source": holder_source,
        }

        # Authorities: prefer on-chain mint account; fall back to CG info.
        # The mint account states authorities explicitly (None means
        # renounced — verified on-chain). CoinGecko reports them as
        # "yes"/"no" strings; a field that is absent, null, or
        # "unknown" means the state was NOT reported, never that it is
        # renounced. An unverified authority scores nothing.
        mint_auth = freeze_auth = None
        mint_known = freeze_known = False
        auth_verified = False
        auth_source = None
        if mint_info is not None:
            mint_auth = mint_info.get("mintAuthority")
            freeze_auth = mint_info.get("freezeAuthority")
            mint_known = freeze_known = True
            auth_verified = True
            auth_source = "Solana RPC getAccountInfo (mint account)"
        elif cg_info:
            if "mint_authority" in info_attrs:
                mint_auth = _normalize_authority(info_attrs.get("mint_authority"))
            else:
                mint_auth = _AUTH_UNKNOWN
            if "freeze_authority" in info_attrs:
                freeze_auth = _normalize_authority(info_attrs.get("freeze_authority"))
            else:
                freeze_auth = _AUTH_UNKNOWN
            mint_known = mint_auth != _AUTH_UNKNOWN
            freeze_known = freeze_auth != _AUTH_UNKNOWN
            if not mint_known:
                mint_auth = None
            if not freeze_known:
                freeze_auth = None
            auth_verified = mint_known and freeze_known
            auth_source = "CoinGecko token info"
            if not auth_verified:
                missing = []
                if not mint_known:
                    missing.append("mint authority")
                if not freeze_known:
                    missing.append("freeze authority")
                self.unavailable.append(
                    "CoinGecko token info did not report the "
                    + " and ".join(missing) + "; authority state unknown.")
        gt_score = _to_float(info_attrs.get("gt_score"))
        gt_score_origin = "CoinGecko token info" if gt_score is not None else None
        if gt_score is None and gt_token:
            gt_score = _to_float(gt_token.get("gt_score"))
            gt_score_origin = "GeckoTerminal token" if gt_score is not None else None
        # is_honeypot arrives as "yes" / "no" / "unknown" (string), but
        # be liberal: booleans and 1/0 are accepted too.
        honeypot = info_attrs.get("is_honeypot")
        if isinstance(honeypot, bool):
            pass
        elif isinstance(honeypot, str):
            honeypot = {"yes": True, "no": False}.get(honeypot.lower())
        elif isinstance(honeypot, (int, float)):
            honeypot = True if honeypot == 1 else False if honeypot == 0 else None
        else:
            honeypot = None
        auth_label = []
        if auth_source:
            _add_unique(auth_label, auth_source)
        if gt_score is not None and gt_score_origin:
            _add_unique(auth_label, f"{gt_score_origin} (GT Score)")
        if (info_attrs.get("is_honeypot") is not None
                or info_attrs.get("developer_holding_percentage") is not None):
            _add_unique(auth_label,
                        "CoinGecko token info (honeypot, developer holding)")
        memo["sections"]["authorities"] = {
            "mint_authority": mint_auth,
            "freeze_authority": freeze_auth,
            "mint_known": mint_known,
            "freeze_known": freeze_known,
            "verified": auth_verified,
            "gt_score": gt_score,
            "is_honeypot": honeypot,
            "gt_verified": info_attrs.get("gt_verified"),
            "developer_holding_pct": _to_float(
                info_attrs.get("developer_holding_percentage")),
            "source": "; ".join(auth_label) if auth_label else "unavailable",
        }

        # History: chart series for the UI + OHLCV table. The source
        # label names what is actually shown: the CoinGecko chart, the
        # OHLCV candles, or both.
        chart = []
        if cg_chart:
            chart = [[int(ts), price] for ts, price in cg_chart.get("prices", [])
                     if price is not None]
        if chart and ohlcv:
            history_source = f"CoinGecko market_chart + {ohlcv_origin}"
        elif chart:
            history_source = "CoinGecko market_chart"
        elif ohlcv:
            history_source = ohlcv_origin or "GeckoTerminal OHLCV"
        else:
            history_source = "unavailable"
        memo["sections"]["history"] = {
            "chart_7d": chart,
            "ohlcv_7d": [
                {"ts": int(c[0]), "open": c[1], "high": c[2],
                 "low": c[3], "close": c[4], "volume_usd": c[5]}
                for c in ohlcv
            ],
            "pool": ohlcv_pool["name"] if ohlcv_pool else None,
            "source": history_source,
        }

        # Comparables: same-category coins by market cap.
        memo["sections"]["comparables"] = self._comparables(cg_coin)

        # --- our scores + verdict --------------------------------------------
        scores = {
            "liquidity": scoring.liquidity_score(total_reserve, vol_24h),
            "holder": scoring.holder_score(top10_share),
            "authority": (scoring.authority_score(mint_auth, freeze_auth)
                          if auth_verified else None),
            "momentum": scoring.momentum_score(change_24h, change_7d),
        }
        memo["scores"] = scores
        memo["verdict"], memo["verdict_reasons"] = scoring.verdict(
            scores,
            mint_authority_live=bool(mint_known and mint_auth is not None))
        memo["generated_at"] = datetime.now(timezone.utc).isoformat()
        return memo

    def _comparables(self, cg_coin):
        if not cg_coin:
            self.unavailable.append(
                "Comparables need a CoinGecko coin id (token not listed on CoinGecko).")
            return {"category": None, "coins": [], "source": "unavailable"}
        names = cg_coin.get("categories") or []
        if not names:
            return {"category": None, "coins": [], "source": "unavailable"}
        try:
            cats = self.cg.categories()
            by_name = {c["name"].lower(): c["id"] for c in cats}
        except Exception as exc:
            self.unavailable.append(f"CoinGecko categories failed: {exc}")
            return {"category": None, "coins": [], "source": "unavailable"}
        # Prefer the most specific matching category: a Solana category
        # first, then a meme category, then the first match.
        chosen = None
        ranked = []
        for name in names:
            key = name.lower()
            if key in by_name:
                score = 0
                if "solana" in key:
                    score += 2
                if "meme" in key:
                    score += 1
                ranked.append((score, name, by_name[key]))
        if ranked:
            ranked.sort(key=lambda r: r[0], reverse=True)
            chosen = (ranked[0][1], ranked[0][2])
        if not chosen:
            return {"category": None, "coins": [], "source": "unavailable"}
        try:
            markets = self.cg.markets_by_category(chosen[1], per_page=6)
            coins = [{
                "id": m["id"], "symbol": m["symbol"], "name": m["name"],
                "price_usd": m.get("current_price"),
                "market_cap_usd": m.get("market_cap"),
                "change_24h_pct": m.get("price_change_percentage_24h"),
            } for m in markets
                if m["id"] != cg_coin.get("id")][:4]
            self._note("comparables",
                       f"CoinGecko /coins/markets (category {chosen[1]})", "ok")
            return {"category": chosen[0], "coins": coins,
                    "source": f"CoinGecko markets, category: {chosen[0]}"}
        except Exception as exc:
            self.unavailable.append(f"CoinGecko comparables failed: {exc}")
            return {"category": chosen[0], "coins": [], "source": "unavailable"}


def _pool_rows(items, symbol, mint):
    """Build pool rows from GeckoTerminal or CoinGecko pool resources.

    Both APIs return {id: "solana_<address>", attributes: {...}} with
    the same fields. A pool counts as a pool *for this token* only when
    the token is the base asset ("SOL / USDC"). Pools where the token
    is the quote asset ("MONERO / SOL") belong to the other token's
    liquidity. Base-ness comes from the base_token relationship when
    present, else from the pool name. Rows are sorted base-first,
    then by reserve.
    """
    rows = []
    for p in items or []:
        a = p.get("attributes") or {}
        name = a.get("name") or ""
        base_id = (((p.get("relationships") or {}).get("base_token") or {})
                   .get("data") or {}).get("id", "")
        if base_id:
            is_base = base_id == f"solana_{mint}"
        else:
            base = name.split("/")[0].strip().upper()
            is_base = bool(symbol) and base == symbol
        rows.append({
            "address": (p.get("id") or "").split("_", 1)[-1],
            "name": name,
            "reserve_usd": _to_float(a.get("reserve_in_usd")),
            "volume_24h_usd": _to_float((a.get("volume_usd") or {}).get("h24")),
            "change_24h_pct": _to_float(
                (a.get("price_change_percentage") or {}).get("h24")),
            "fdv_usd": _to_float(a.get("fdv_usd")),
            "is_base": is_base,
        })
    rows.sort(key=lambda p: (not p.get("is_base"), -(p["reserve_usd"] or 0)))
    return rows


def _normalize_authority(value):
    """Normalize a CoinGecko token-info authority field.

    Returns None (= renounced), True (= live, address not given), a
    base58 address string (= live), or _AUTH_UNKNOWN when the field is
    absent, null, or an unrecognised string. Absence is NOT
    renouncement: only an explicit "no" (or false/empty) renounces.
    Solana RPC values bypass this function (None or an address there
    is already authoritative).
    """
    if value is False or value in ("no", "false", ""):
        return None
    if value is True or (isinstance(value, str) and value.lower() == "yes"):
        return True
    if isinstance(value, str) and looks_like_mint(value):
        return value
    return _AUTH_UNKNOWN


def _to_float(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _nested(data, *keys):
    cur = data
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _parse_cg_holders(payload):
    """Parse a CoinGecko top_holders payload into (top10_share, rows).

    The live shape (verified 11 Dec 2026) is
    data.attributes.holders: [{address, amount, percentage}], where
    percentage is a STRING PERCENT ("10.6207" = 10.6207%). Percent
    fields are therefore always divided by 100 — never guessed from
    magnitude, so a holder below 1% is never read as a 50% share.
    A `share` field, if ever present instead, is a fraction 0..1.
    Rows are sorted by share descending and the top 10 summed; every
    share is clamped to [0, 1].
    """
    candidates = []
    if isinstance(payload, dict):
        data = payload.get("data", payload)
        if isinstance(data, dict):
            attrs = data.get("attributes", {})
            for key in ("holders", "top_holders"):
                if isinstance(attrs.get(key), list):
                    candidates = attrs[key]
        elif isinstance(data, list):
            candidates = data
    rows = []
    for h in candidates:
        if not isinstance(h, dict):
            continue
        share = None
        pct = (h.get("percentage") or h.get("percent")
               or h.get("holding_percentage"))
        if pct is not None:
            share = _to_float(pct)
            if share is not None:
                share = share / 100
        elif h.get("share") is not None:
            share = _to_float(h.get("share"))
        rows.append({"address": h.get("address") or h.get("holder"),
                     "amount": _to_float(h.get("amount") or h.get("balance")),
                     "share": _clamp01(share)})
    rows = [r for r in rows if r["share"] is not None]
    if not rows:
        return None, []
    rows.sort(key=lambda r: r["share"], reverse=True)
    top = rows[:10]
    return _clamp01(sum(r["share"] for r in top)), top
