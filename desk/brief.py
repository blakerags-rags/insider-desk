"""BRIEF: a 5-line Discord message per signal (exact size, price, filing link)."""
import json
import urllib.request


def format_brief(ev):
    head = "BUY SIGNAL" if ev["tier"] == "trade" else "WATCH"
    if ev["source"] == "form4":
        who = f"{ev['who']} ({ev['role']}), {ev.get('issuer') or ev['ticker']}, SEC Form 4 Code P"
        size = f"{ev['shares']:,} sh = ${ev['value_usd']:,} @ ${ev['price']:,.2f} avg (traded {ev.get('trade_date')})"
    else:
        who = f"{ev['who']}, {ev['chamber'].title()} PTR" + (f" ({ev['owner']})" if ev.get("owner") else "")
        size = f"{ev['amount']} (traded {ev.get('trade_date')}, disclosed {ev['event_date']}); no price in filing"
    return "\n".join([
        f"**{head} {ev['score']}/100: ${ev['ticker']}**",
        f"Who: {who}",
        f"Size: {size}",
        "Why: " + "; ".join(ev["why"]),
        f"Filing: <{ev['link']}>",
    ])


def send(webhook_url, events, log):
    if not webhook_url:
        log("brief: no Discord webhook set; skipping alerts")
        return
    for ev in events:
        body = json.dumps({"content": format_brief(ev)[:1900]}).encode()
        req = urllib.request.Request(webhook_url, data=body,
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "InsiderDesk"})
        try:
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:
            log(f"brief: Discord post failed for {ev['ticker']}: {e}")
