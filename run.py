#!/usr/bin/env python3
"""One pass of the desk: scan -> score -> brief -> write data/signals.json.

Run it on a schedule (the included GitHub Actions workflow runs it every 5 minutes).
    python run.py            # live
    python run.py --no-alert # scan and score without posting to Discord
"""
import json
import sys
from datetime import datetime

from desk import brief, committees, congress_radar, convergence, form4_watch
from desk.common import (HISTORY_PATH, SIGNALS_PATH, days_ago, load_config,
                         load_state, now_utc, save_state)


def log(msg):
    print(f"[{now_utc():%H:%M:%S}] {msg}", flush=True)


def main():
    cfg = load_config()
    state = load_state()
    new_events, scanned = [], 0

    try:
        ev, n = form4_watch.scan(cfg, state, log)
        new_events += ev
        scanned += n
    except Exception as e:
        log(f"form4 scan failed: {e}")

    last = state.get("last_congress_check")
    due = (not last or (now_utc() - datetime.fromisoformat(last)).total_seconds()
           >= cfg["congress"]["check_every_minutes"] * 60)
    if due:
        ev, n = congress_radar.scan(cfg, state, log)
        new_events += ev
        scanned += n
        state["last_congress_check"] = now_utc().isoformat()

    state["events"].extend(new_events)
    rosters = None
    if any(e["source"] != "form4" and e["side"] == "buy" for e in new_events):
        try:
            rosters = committees.load_rosters()
        except Exception as e:
            log(f"committee rosters unavailable: {e}")

    scored = convergence.score_all(new_events, state["events"], cfg, state, rosters)
    alerts = [e for e in scored if e["tier"] in ("trade", "watch")]
    log(f"run: {scanned} filings scanned, {len(new_events)} transactions kept, "
        f"{len(alerts)} alerts ({sum(e['tier'] == 'trade' for e in alerts)} trade-grade)")

    # rolling signal board for the executor (last 7 days)
    state.setdefault("scored", []).extend(alerts)
    state["scored"] = [e for e in state["scored"] if e["event_date"] >= days_ago(30)]
    best = {}  # one row per ticker: the highest-scoring, then newest, signal
    for e in state["scored"]:
        if e["event_date"] < days_ago(7):
            continue
        cur = best.get(e["ticker"])
        if cur is None or (e["score"], e["event_date"]) > (cur["score"], cur["event_date"]):
            best[e["ticker"]] = e
    recent = sorted(best.values(), key=lambda e: (e["event_date"], e["score"]), reverse=True)
    SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SIGNALS_PATH.write_text(json.dumps({
        "generated_at": now_utc().isoformat(),
        "trade_threshold": cfg["scoring"]["trade_threshold"],
        "trade": [e for e in recent if e["tier"] == "trade"],
        "watch": [e for e in recent if e["tier"] == "watch"],
    }, indent=1))
    with open(HISTORY_PATH, "a") as f:
        for e in scored:
            f.write(json.dumps(e) + "\n")

    if "--no-alert" not in sys.argv:
        brief.send(cfg.get("discord_webhook_url"), alerts, log)

    state.pop("_tickers", None)
    save_state(state)


if __name__ == "__main__":
    main()
