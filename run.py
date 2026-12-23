#!/usr/bin/env python3
"""One pass of the desk: scan -> signals -> brief -> write data/signals.json.

Run on a schedule (the GitHub Actions workflow runs it every 5 minutes).
    python run.py            # live
    python run.py --no-alert # scan without posting to Discord
"""
import json
import sys
from datetime import datetime

from desk import brief, congress_radar, form4_watch, signals
from desk.common import (HISTORY_PATH, SIGNALS_PATH, days_ago, load_config,
                         load_state, now_utc, save_state, today)


def log(msg):
    print(f"[{now_utc():%H:%M:%S}] {msg}", flush=True)


def main():
    cfg = load_config()
    state = load_state()
    roster = signals.load_roster()
    status = signals.roster_status(roster)
    new_events, scanned = [], 0
    attempted, failures = ["form4"], []

    try:
        ev, n = form4_watch.scan(cfg, state, log)
        for e in ev:
            signals.mark_routine(e, state)
        new_events += ev
        scanned += n
    except Exception as e:
        log(f"form4 scan failed: {e}")
        failures.append("form4")

    last = state.get("last_congress_check")
    due = (not last or (now_utc() - datetime.fromisoformat(last)).total_seconds()
           >= cfg["congress"]["check_every_minutes"] * 60)
    if due:
        attempted += [name for name, on in (("house_scan", cfg["congress"]["house"]),
                                            ("senate_scan", cfg["congress"]["senate"])) if on]
        ev, n = congress_radar.scan(cfg, state, log, failures)
        new_events += ev
        scanned += n
        state["last_congress_check"] = now_utc().isoformat()

    state["events"].extend(new_events)
    new_signals = signals.build(new_events, state["events"], cfg, state, roster, log)
    log(f"run: {scanned} filings scanned, {len(new_events)} transactions kept, "
        f"{len(new_signals)} new signals")

    state.setdefault("signals", []).extend(new_signals)
    state["signals"] = [s for s in state["signals"] if s["event_date"] >= days_ago(120)]
    board = [s for s in state["signals"] if s["event_date"] >= days_ago(cfg["signals"]["board_days"])]
    board.sort(key=lambda s: s["event_date"], reverse=True)
    board.sort(key=lambda s: s["priority"])
    SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SIGNALS_PATH.write_text(json.dumps({
        "generated_at": now_utc().isoformat(),
        "roster": status,
        "signals": board,
    }, indent=1))
    with open(HISTORY_PATH, "a") as f:
        for s in new_signals:
            f.write(json.dumps(s) + "\n")

    notices = []
    if status["stale"] and state.get("last_stale_warn") != today().isoformat():
        notices.append(f"**Congress leader roster is out of date** (review was due {status['review_by']}). "
                       "Update data/congress_leaders.yaml for the new Congress.")
        state["last_stale_warn"] = today().isoformat()
    if "--no-alert" not in sys.argv:
        brief.send(cfg.get("discord_webhook_url"), new_signals, log, notices)

    state.pop("_tickers", None)
    save_state(state)

    # A run where every source errored is a broken desk, not a quiet market:
    # exit non-zero so GitHub marks the run failed (and emails the repo owner).
    if failures and set(failures) >= set(attempted):
        log(f"ALL SOURCES FAILED ({', '.join(failures)}): no filings were read this run")
        sys.exit(1)


if __name__ == "__main__":
    main()
