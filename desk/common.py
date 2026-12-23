"""Shared helpers: polite HTTP, state file, dates."""
import json
import os
import time
import urllib.request
import urllib.error
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "data" / "state.json"
SIGNALS_PATH = ROOT / "data" / "signals.json"
HISTORY_PATH = ROOT / "data" / "history.jsonl"

_last_request = 0.0


def load_config():
    with open(ROOT / "config.yaml") as f:
        cfg = yaml.safe_load(f)
    env_hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if env_hook:
        cfg["discord_webhook_url"] = env_hook
    env_ua = clean_header_value(os.environ.get("SEC_USER_AGENT"))
    if env_ua:
        cfg["sec_user_agent"] = env_ua
    return cfg


def clean_header_value(value):
    """Make a pasted secret safe to send as an HTTP header.

    Pasting often adds a trailing newline, line breaks, or curly quotes/em dashes,
    any of which makes urllib refuse the header ("Invalid header value").
    Collapse all whitespace to single spaces and drop non-ASCII characters.
    """
    if not value:
        return None
    value = value.encode("ascii", "ignore").decode("ascii")
    value = " ".join(value.split())  # also removes newlines/tabs/control whitespace
    value = "".join(ch for ch in value if ch.isprintable())
    return value or None


def http_get(url, user_agent, headers=None, data=None, opener=None, retries=3):
    """GET (or POST if data) with SEC-friendly rate limiting (<10 req/s) and retries."""
    global _last_request
    h = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
    if headers:
        h.update(headers)
    for attempt in range(retries):
        wait = 0.15 - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
        req = urllib.request.Request(url, headers=h, data=data)
        try:
            op = opener.open if opener else urllib.request.urlopen
            with op(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {"seen_form4": [], "seen_house": [], "seen_senate": [],
            "events": [], "last_congress_check": None, "sic_cache": {}}


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # keep files small: cap seen lists and drop events older than 120 days
    for k in ("seen_form4", "seen_house", "seen_senate"):
        state[k] = state[k][-5000:]
    cutoff = days_ago(120)
    state["events"] = [e for e in state["events"] if (e.get("event_date") or "9999") >= cutoff]
    STATE_PATH.write_text(json.dumps(state, indent=1, sort_keys=True))


def now_utc():
    return datetime.now(timezone.utc)


def today():
    return now_utc().date()


def days_ago(n):
    return date.fromordinal(today().toordinal() - n).isoformat()


def parse_date(s):
    """Accept YYYY-MM-DD or MM/DD/YYYY; return ISO string or None."""
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def day_diff(a, b):
    """b - a in days for ISO strings; None if either missing."""
    if not a or not b:
        return None
    return date.fromisoformat(b).toordinal() - date.fromisoformat(a).toordinal()
