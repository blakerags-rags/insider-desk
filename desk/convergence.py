"""CONVERGENCE: score each new buy 0-100. Below the watch threshold it dies.

Points are additive and capped at 100. Defaults are set so that a single
signal rarely clears the 80 trade bar on its own; it needs a second source
of agreement (another insider, a committee match, or Congress + insider
overlap). That mirrors the research: clusters beat lone buys.
"""
from .common import day_diff
from . import committees


def _within(ev_date, other_date, days):
    d = day_diff(other_date, ev_date)
    return d is not None and 0 <= d <= days


def score_form4(ev, history, cfg):
    s, why = 40, ["Code P open-market buy"]
    if ev.get("top_exec"):
        s += 15; why.append(f"{ev['role']} buying")
    elif ev.get("officer") or ev.get("director"):
        s += 5; why.append(ev["role"])
    if ev.get("ten_pct_only"):
        s -= 30; why.append("10% holder only (fund-type buyer)")
    if ev["value_usd"] >= cfg["form4"]["big_buy_usd"]:
        s += 10; why.append("$1M+ cash")

    w = cfg["form4"]["cluster_window_days"]
    insiders = {h.get("who_id") or h.get("who") for h in history
                if h["source"] == "form4" and h["ticker"] == ev["ticker"]
                and h["side"] == "buy" and _within(ev["event_date"], h["event_date"], w)}
    insiders.add(ev.get("who_id") or ev.get("who"))
    if len(insiders) >= 3:
        s += 30; why.append(f"cluster: {len(insiders)} insiders in {w}d")
    elif len(insiders) == 2:
        s += 20; why.append(f"cluster: 2 insiders in {w}d")

    ow = cfg["scoring"]["overlap_window_days"]
    pols = sorted({h["who"] for h in history
                   if h["source"] in ("house", "senate") and h["ticker"] == ev["ticker"]
                   and h["side"] == "buy" and _within(ev["event_date"], h["event_date"], ow)})
    if pols:
        s += 15; why.append("Congress also bought: " + ", ".join(pols[:2]))

    lag = day_diff(ev.get("trade_date"), ev["event_date"])
    if lag is not None and lag <= 2:
        s += 5; why.append("fresh filing")
    return max(0, min(100, s)), why


def score_congress(ev, history, cfg, rosters, state):
    s, why = 35, ["Congress purchase"]
    low = ev.get("amount_low") or 0
    if low >= 1_000_001:
        s += 20; why.append(ev["amount"])
    elif low >= 250_001:
        s += 15; why.append(ev["amount"])
    elif low >= 50_001:
        s += 10; why.append(ev["amount"])

    if rosters is not None:
        try:
            codes = committees.member_committees(rosters, ev.get("first"), ev.get("last"))
            hits = committees.oversight_match(codes, committees.ticker_sic(ev["ticker"], cfg, state))
            if hits:
                s += 15; why.append("committee oversees this industry (" + ",".join(hits) + ")")
        except Exception:
            pass

    cw = cfg["congress"]["cluster_window_days"]
    members = {h["who"] for h in history
               if h["source"] in ("house", "senate") and h["ticker"] == ev["ticker"]
               and h["side"] == "buy" and _within(ev["event_date"], h["event_date"], cw)}
    members.add(ev["who"])
    if len(members) >= 2:
        s += 15; why.append(f"{len(members)} members bought in {cw}d")

    ow = cfg["scoring"]["overlap_window_days"]
    ins = [h for h in history if h["source"] == "form4" and h["ticker"] == ev["ticker"]
           and h["side"] == "buy" and _within(ev["event_date"], h["event_date"], ow)]
    if ins:
        s += 15; why.append(f"insider also bought ({ins[-1].get('role')})")

    lag = day_diff(ev.get("trade_date"), ev["event_date"])
    if lag is not None:
        if lag <= cfg["congress"]["fresh_lag_days"]:
            s += 10; why.append(f"disclosed {lag}d after trade")
        elif lag > cfg["congress"]["stale_lag_days"]:
            s -= 10; why.append(f"stale: {lag}d lag")
    return max(0, min(100, s)), why


def score_all(new_events, history, cfg, state, rosters=None):
    """Score new buy events against history (which already includes them)."""
    scored = []
    for ev in new_events:
        if ev["side"] != "buy":
            continue
        if ev["source"] == "form4":
            sc, why = score_form4(ev, history, cfg)
        else:
            if (ev.get("amount_low") or 0) < cfg["congress"]["min_amount_usd"]:
                continue
            sc, why = score_congress(ev, history, cfg, rosters, state)
        ev = dict(ev, score=sc, why=why)
        if sc >= cfg["scoring"]["trade_threshold"]:
            ev["tier"] = "trade"
        elif sc >= cfg["scoring"]["watch_threshold"]:
            ev["tier"] = "watch"
        else:
            ev["tier"] = "noise"
        scored.append(ev)
    return scored
