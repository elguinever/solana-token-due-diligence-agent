"""Our own scores and verdict — NOT CoinGecko fields.

Every score is computed by this agent from live API data and is labelled
as ours in the memo and the UI. The rules are deliberately simple and
documented here so a reader can reproduce them.

Scores are 0-100 (higher = safer / stronger). A missing input yields
None, never an invented number.
"""

# --- thresholds -----------------------------------------------------------
# Liquidity: total reserve (USD) across the token's top pools.
LIQUIDITY_BANDS = [(5_000_000, 100), (1_000_000, 80), (250_000, 60),
                   (50_000, 40), (10_000, 20)]
# Holder concentration: share of total supply held by the top 10 accounts.
HOLDER_BANDS = [(0.10, 100), (0.20, 80), (0.35, 60), (0.50, 40)]


def liquidity_score(total_reserve_usd, vol_24h_usd=None):
    if total_reserve_usd is None:
        return None
    score = 5
    for threshold, value in LIQUIDITY_BANDS:
        if total_reserve_usd >= threshold:
            score = value
            break
    # Healthy turnover (a full day of volume at least the size of the
    # pool) earns a small bonus.
    if vol_24h_usd is not None and total_reserve_usd > 0:
        if vol_24h_usd >= total_reserve_usd:
            score = min(100, score + 10)
    return score


def holder_score(top10_share):
    """top10_share is a fraction 0..1 of total supply held by top 10."""
    if top10_share is None:
        return None
    for threshold, value in HOLDER_BANDS:
        if top10_share <= threshold:
            return value
    return 15


def authority_score(mint_authority, freeze_authority):
    """mint_authority / freeze_authority: None = renounced, else live."""
    mint_live = mint_authority is not None
    freeze_live = freeze_authority is not None
    if not mint_live and not freeze_live:
        return 100
    if not mint_live and freeze_live:
        return 70
    if mint_live and not freeze_live:
        return 40
    return 10


def momentum_score(change_24h_pct, change_7d_pct):
    if change_7d_pct is None and change_24h_pct is None:
        return None
    ref = change_7d_pct if change_7d_pct is not None else change_24h_pct
    if ref >= 20:
        score = 90
    elif ref >= 5:
        score = 75
    elif ref >= -5:
        score = 55
    elif ref >= -20:
        score = 35
    else:
        score = 15
    if change_24h_pct is not None and change_24h_pct < -10:
        score = max(5, score - 10)
    return score


def verdict(scores, mint_authority_live=False):
    """scores: dict with keys liquidity, holder, authority, momentum
    (values 0-100 or None). mint_authority_live: True when the mint
    authority is verified live on-chain or in token info. Returns
    (verdict, [reasons])."""
    reasons = []
    liq = scores.get("liquidity")
    hol = scores.get("holder")
    aut = scores.get("authority")
    mom = scores.get("momentum")

    if mint_authority_live:
        reasons.append(
            "Mint authority is still live — supply can be inflated by the "
            "mint holder. This alone is a hard red flag.")
    if liq is not None and liq <= 10:
        reasons.append(
            "Liquidity is extremely thin (top pools hold almost nothing) — "
            "even small sells can move the price hard.")
    if liq is not None and hol is not None and liq <= 20 and hol <= 40:
        reasons.append(
            "Thin liquidity combined with concentrated holders — a few "
            "wallets exiting can drain the pools.")
    if reasons:
        return "AVOID", reasons

    if hol is None:
        reasons.append(
            "Holder concentration could not be verified (data source "
            "unavailable), so this stays a research call, not a watch call.")
        return "RESEARCH MORE", reasons

    present = [s for s in (liq, hol, aut, mom) if s is not None]
    if present and min(present) >= 60:
        reasons.append(
            "Liquidity, holder spread, authorities and momentum are all in "
            "the healthy band at the same time.")
        if aut == 100:
            reasons.append("Mint and freeze authorities are both renounced.")
        return "WATCH", reasons

    if liq is not None and liq < 60:
        reasons.append("Liquidity is modest — check pool depth before sizing in.")
    if hol is not None and hol < 60:
        reasons.append("Top holders own a large share of supply — watch for dumps.")
    if aut is not None and aut < 100:
        reasons.append(
            "An authority is still live — understand who controls it first.")
    if mom is not None and mom < 55:
        reasons.append("Momentum is weak or negative over the last 7 days.")
    if not reasons:
        reasons.append("Mixed signals — no single clear read.")
    return "RESEARCH MORE", reasons
