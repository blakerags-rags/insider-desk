"""BRIEF: a short Discord message per signal (who, size, price, hold rule, filing link)."""
import json
import urllib.request

LABEL = {"leader": "CONGRESS LEADER BUY", "cluster": "INSIDER CLUSTER BUY",
         "single": "LARGE INSIDER BUY", "senate": "SENATE BUY"}


def format_brief(sig):
    lines = [f"**{LABEL[sig['type']]} (priority {sig['priority']}): ${sig['ticker']}**",
             f"Who: {sig['who']} ({sig['role']})",
             f"What: {sig['detail']}"]
    if sig.get("price"):
        lines.append(f"Insider price: ${sig['price']:,.2f}")
    lines += [f"Plan: buy on filing day, hold {sig['hold_days']} days, stop -{sig['stop_pct']}%",
              f"Filing: <{sig['link']}>"]
    return "\n".join(lines)


def post(webhook_url, text, log):
    body = json.dumps({"content": text[:1900]}).encode()
    req = urllib.request.Request(webhook_url, data=body,
                                 headers={"Content-Type": "application/json", "User-Agent": "InsiderDesk"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        log(f"brief: Discord post failed: {e}")


def send(webhook_url, signals, log, notices=()):
    if not webhook_url:
        log("brief: no Discord webhook set; skipping alerts")
        return
    for n in notices:
        post(webhook_url, n, log)
    for s in signals:
        post(webhook_url, format_brief(s), log)
