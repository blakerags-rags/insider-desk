"""SIGNALS: turn new filings into the four research-backed trade signals.

  1. leader   - a congressional leader (see data/congress_leaders.yaml) buys a stock
  2. cluster  - 2+ different officers/directors buy the same stock within 20 days, $250K+ combined
  3. single   - one officer or director buys $1M+ on the open market
  4. senate   - a senator discloses a purchase of $50,001+

Insider buys flagged "routine" (same insider bought in the same calendar month
last year; Cohen, Malloy & Pomorski 2012) never count. Sales are ignored.
"""
from datetime import date

import yaml

from .common import ROOT, day_diff, today

ROSTER_PATH = ROOT / "data" / "congress_leaders.yaml"
PRIORITY = {"leader": 1, "cluster": 2, "single": 3, "senate": 4}


# ------------------------------------------------------------- roster ----

def load_roster(path=ROSTER_PATH):
    with open(path) as f:
        return yaml.safe_load(f)


def roster_status(roster):
    review_by = str(roster.get("review_by"))
    return {"review_by": review_by, "last_reviewed": str(roster.get("last_reviewed")),
            "stale": today().isoformat() > review_by}


def _names(entry):
    return [n.lower()[:3] for n in [entry.get("first", "")] + list(entry.get("also") or []) if n]


def leader_role(roster, first, last, chamber, trade_date):
    """Return the leadership role held on trade_date, or None."""
    last = (last or "").strip().lower()
    first3 = (first or "").strip().lower()[:3]
    when = trade_date or today().isoformat()
    for e in roster.get("leaders", []):
        if e["chamber"] != chamber or e["last"].lower() != last:
            continue
        if first3 and first3 not in _names(e):
            continue
        if str(e["from"]) <= when <= str(e["to"]):
            return e["role"]
    return None


# ------------------------------------------------------------- helpers ----

def _month_key(d):
    return d[:7] if d else None


def _last_year_same_month(d):
    y, m = int(d[:4]), d[5:7]
    return f"{y - 1}-{m}"


def mark_routine(ev, state):
    """Tag an insider buy as routine and record the buy month for next year."""
    months = state.setdefault("owner_months", {})
    owner = ev.get("who_id") or ev.get("who") or "?"
    d = ev.get("trade_date") or ev["event_date"]
    seen = months.setdefault(owner, [])
    ev["routine"] = _last_year_same_month(d) in seen
    mk = _month_key(d)
    if mk not in seen:
        seen.append(mk)
        months[owner] = seen[-30:]  # ~2.5 years of buy months per insider


def _already(state, kind, ticker, who, days, pending=()):
    for s in list(state.get("signals", [])) + list(pending):
        if s["type"] == kind and s["ticker"] == ticker and (who is None or s.get("who") == who):
            d = day_diff(s["event_date"], today().isoformat())
            if d is not None and d <= days:
                return True
    return False


def _signal(kind, ev, cfg, who, role, detail, **extra):
    sc = cfg["signals"]
    hold = {"leader": sc["leader_hold_days"], "cluster": sc["cluster_hold_days"],
            "single": sc["single_hold_days"], "senate": sc["senate_hold_days"]}[kind]
    return dict({
        "id": f"{kind}-{ev['ticker']}-{ev['id']}",
        "type": kind, "priority": PRIORITY[kind], "ticker": ev["ticker"],
        "who": who, "role": role, "detail": detail,
        "trade_date": ev.get("trade_date"), "event_date": ev["event_date"],
        "hold_days": hold, "stop_pct": sc["stop_pct"], "link": ev["link"],
    }, **extra)


# ------------------------------------------------------------- build ----

def build(new_events, history, cfg, state, roster, log=print):
    """Return new signals. `history` already includes `new_events`."""
    sc = cfg["signals"]
    out = []
    for ev in new_events:
        if ev["side"] != "buy":
            continue

        if ev["source"] == "form4":
            if ev.get("routine"):
                continue
            if ev["value_usd"] >= sc["single_min_usd"] and not _already(state, "single", ev["ticker"], ev["who"], 30, out):
                out.append(_signal("single", ev, cfg, ev["who"], ev["role"],
                                   f"${ev['value_usd']:,} open-market buy at ${ev['price']:,.2f}",
                                   value_usd=ev["value_usd"], price=ev["price"]))
            w = sc["cluster_window_days"]
            group = [h for h in history
                     if h["source"] == "form4" and h["ticker"] == ev["ticker"] and h["side"] == "buy"
                     and not h.get("routine")
                     and (day_diff(h["event_date"], ev["event_date"]) or 0) <= w]
            buyers = {(h.get("who_id") or h.get("who")) for h in group}
            total = sum(h["value_usd"] for h in group)
            if len(buyers) >= sc["cluster_min_insiders"] and total >= sc["cluster_min_usd"] \
                    and not _already(state, "cluster", ev["ticker"], None, w, out):
                names = sorted({f"{h['who']} ({h['role']})" for h in group})
                px = sum(h["value_usd"] for h in group) / max(1, sum(h["shares"] for h in group))
                out.append(_signal("cluster", ev, cfg, ", ".join(names[:4]), f"{len(buyers)} insiders",
                                   f"{len(buyers)} insiders bought ${total:,} in {w} days",
                                   value_usd=total, price=round(px, 4)))
            continue

        # Congress (house/senate)
        low = ev.get("amount_low") or 0
        role = leader_role(roster, ev.get("first"), ev.get("last"), ev.get("chamber"), ev.get("trade_date"))
        if role and low >= sc["leader_min_usd"]:
            if not _already(state, "leader", ev["ticker"], ev["who"], 30, out):
                out.append(_signal("leader", ev, cfg, ev["who"], role,
                                   f"{role} bought {ev['amount']} (traded {ev.get('trade_date')})",
                                   amount=ev["amount"]))
        elif ev.get("chamber") == "senate" and low >= sc["senate_min_usd"]:
            if not _already(state, "senate", ev["ticker"], ev["who"], 30, out):
                out.append(_signal("senate", ev, cfg, ev["who"], "Senator",
                                   f"Senator bought {ev['amount']} (traded {ev.get('trade_date')})",
                                   amount=ev["amount"]))
    return out
