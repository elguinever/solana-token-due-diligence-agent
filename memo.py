"""Render a memo dict from the pipeline as Markdown."""

from pipeline import fmt_num, fmt_pct, fmt_price, fmt_usd


def _esc_pipe(value):
    """Escape pipe characters so a pool or token name cannot break a
    Markdown table."""
    return str(value).replace("|", "\\|")


def _auth_state(value, known):
    """Render one authority: renounced, live (with address when known),
    or unknown when the state was never reported."""
    if not known:
        return "unknown — could not verify from the available sources"
    if value:
        if isinstance(value, str):
            return f"**LIVE** (`{value}`)"
        return "**LIVE** (address not reported)"
    return "renounced (None)"


def render_markdown(memo):
    s = memo["sections"]
    price = s["price"]
    liq = s["liquidity"]
    hol = s["holders"]
    auth = s["authorities"]
    hist = s["history"]
    comp = s["comparables"]
    lines = []

    name = memo.get("name") or "Unknown token"
    symbol = memo.get("symbol") or ""
    lines.append(f"# Due-Diligence Memo: {name} ({symbol})")
    lines.append("")
    lines.append(f"Mint: `{memo['mint']}`")
    mode_text = ("public (no API key)" if memo["key_mode"] == "public"
                 else "pro (Analyst key)")
    lines.append(f"Generated: {memo['generated_at']} (UTC) — mode: {mode_text}")
    lines.append("")
    lines.append(f"## Verdict: {memo['verdict']}")
    lines.append("")
    for reason in memo["verdict_reasons"]:
        lines.append(f"- {reason}")
    lines.append("")
    lines.append("**Our scores (computed by this agent, not CoinGecko fields):**")
    for key, label in [("liquidity", "Liquidity"), ("holder", "Holder spread"),
                       ("authority", "Authority safety"), ("momentum", "Momentum")]:
        value = memo["scores"].get(key)
        lines.append(f"- {label}: {value if value is not None else 'n/a'} / 100")
    lines.append("")

    lines.append("## Price & momentum")
    lines.append(f"Source: {price['source']}")
    lines.append("")
    lines.append(f"- Price: **{fmt_price(price['price_usd'])}**")
    lines.append(f"- 24h change: {fmt_pct(price['change_24h_pct'])}")
    lines.append(f"- 7d change: {fmt_pct(price['change_7d_pct'])}")
    lines.append(f"- 24h volume: {fmt_usd(price['volume_24h_usd'])}")
    lines.append(f"- Market cap: {fmt_usd(price['market_cap_usd'])}")
    lines.append(f"- Fully diluted valuation: {fmt_usd(price['fdv_usd'])}")
    lines.append(f"- All-time high / low: {fmt_price(price['ath_usd'])} / "
                 f"{fmt_price(price['atl_usd'])}")
    if price.get("market_cap_rank"):
        lines.append(f"- CoinGecko market-cap rank: #{price['market_cap_rank']}")
    lines.append("")

    lines.append("## Liquidity & top pools")
    lines.append(f"Source: {liq['source']}")
    lines.append("")
    lines.append(f"- Total reserve across top pools: "
                 f"**{fmt_usd(liq['total_reserve_usd'])}**")
    if liq["pools"]:
        lines.append("")
        lines.append("| Pool | Reserve (liquidity) | 24h volume | 24h change |")
        lines.append("|---|---|---|---|")
        for p in liq["pools"]:
            lines.append(f"| {_esc_pipe(p['name'])} | {fmt_usd(p['reserve_usd'])} | "
                         f"{fmt_usd(p['volume_24h_usd'])} | "
                         f"{fmt_pct(p['change_24h_pct'])} |")
    else:
        lines.append("- No pool data available.")
    lines.append("")

    lines.append("## Holder concentration")
    lines.append(f"Source: {hol['source']}")
    lines.append("")
    if hol.get("holder_count"):
        lines.append(f"- Holders: {fmt_num(hol['holder_count'])}")
    if hol["top10_share"] is not None:
        lines.append(f"- Top 10 holders own **{hol['top10_share'] * 100:.1f}%** "
                     f"of supply.")
        for row in hol["largest"][:5]:
            addr = (row["address"] or "?")[:8] + "..."
            lines.append(f"  - `{addr}` — {row['share'] * 100:.2f}%")
    else:
        lines.append("- Holder concentration could not be verified from the "
                     "available sources (see Sources below).")
    lines.append(f"- Total supply: {fmt_num(hol['total_supply'])}")
    lines.append("")

    lines.append("## Authorities & safety")
    lines.append(f"Source: {auth['source']}")
    lines.append("")
    mint_auth = auth["mint_authority"]
    freeze_auth = auth["freeze_authority"]
    # Each authority renders on its own evidence: a known-renounced
    # mint stays "renounced" even when the freeze authority is unknown.
    mint_known = auth.get("mint_known", auth.get("verified", False))
    freeze_known = auth.get("freeze_known", auth.get("verified", False))
    lines.append(f"- Mint authority: {_auth_state(mint_auth, mint_known)}")
    lines.append(f"- Freeze authority: {_auth_state(freeze_auth, freeze_known)}")
    if auth.get("is_honeypot") is True:
        lines.append(f"- Honeypot flag (CoinGecko): **YES — honeypot**")
    elif auth.get("is_honeypot") is False:
        lines.append(f"- Honeypot flag (CoinGecko): no")
    else:
        lines.append(f"- Honeypot flag (CoinGecko): unknown")
    if auth.get("developer_holding_pct") is not None:
        lines.append(f"- Developer holding: {auth['developer_holding_pct']}% of supply")
    lines.append(f"- CoinGecko GT Score: "
                 f"{round(auth['gt_score'], 1) if auth['gt_score'] is not None else 'n/a (needs API key)'}")
    lines.append("")

    lines.append("## Price history (7 days)")
    lines.append(f"Source: {hist['source']}")
    lines.append("")
    if hist["chart_7d"]:
        prices = [p for _, p in hist["chart_7d"]]
        lines.append(f"- Data points: {len(prices)}")
        lines.append(f"- Start: {fmt_price(prices[0])} → end: {fmt_price(prices[-1])}")
        lines.append(f"- 7d high: {fmt_price(max(prices))} / low: {fmt_price(min(prices))}")
    if hist["ohlcv_7d"]:
        lines.append("")
        lines.append(f"Top pool ({_esc_pipe(hist['pool'])}) daily candles:")
        lines.append("")
        lines.append("| Day (UTC) | Open | High | Low | Close | Volume |")
        lines.append("|---|---|---|---|---|---|")
        from datetime import datetime, timezone
        for c in hist["ohlcv_7d"]:
            day = datetime.fromtimestamp(c["ts"], tz=timezone.utc).strftime("%Y-%m-%d")
            lines.append(f"| {day} | {fmt_price(c['open'])} | {fmt_price(c['high'])} | "
                         f"{fmt_price(c['low'])} | {fmt_price(c['close'])} | "
                         f"{fmt_usd(c['volume_usd'])} |")
    if not hist["chart_7d"] and not hist["ohlcv_7d"]:
        lines.append("- No price history available.")
    lines.append("")

    lines.append("## Same-category comparables")
    lines.append(f"Source: {comp['source']}")
    lines.append("")
    if comp["coins"]:
        lines.append(f"Category: **{comp['category']}**")
        lines.append("")
        lines.append("| Token | Price | Market cap | 24h change |")
        lines.append("|---|---|---|---|")
        for c in comp["coins"]:
            lines.append(f"| {_esc_pipe(c['name'])} ({_esc_pipe(c['symbol'])}) | {fmt_price(c['price_usd'])} | "
                         f"{fmt_usd(c['market_cap_usd'])} | {fmt_pct(c['change_24h_pct'])} |")
    else:
        lines.append("- No comparables available.")
    lines.append("")

    lines.append("## Data sources")
    lines.append("")
    for src in memo["sources"]:
        lines.append(f"- [{src['section']}] {src['endpoint']} — {src['status']}"
                     + (f" ({src['note']})" if src.get("note") else ""))
    if memo["unavailable"]:
        lines.append("")
        lines.append("Unavailable / degraded:")
        for note in memo["unavailable"]:
            lines.append(f"- {note}")
    lines.append("")
    lines.append("---")
    lines.append("*Data by CoinGecko. Scores and verdict are computed by this "
                 "agent and are not CoinGecko fields. This memo is research, "
                 "not investment advice.*")
    return "\n".join(lines) + "\n"
