"""CONGRESS RADAR: new Periodic Transaction Reports (PTRs) from the House Clerk
and the Senate eFD site. Keeps purchases of individual stocks only."""
import http.cookiejar
import io
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from html.parser import HTMLParser

from .common import http_get, parse_date, today, days_ago

HOUSE_ZIP = "https://disclosures-clerk.house.gov/public_disc/financial-pdfs/{year}FD.zip"
HOUSE_PDF = "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/{year}/{doc}.pdf"
SENATE = "https://efdsearch.senate.gov"

AMOUNT_RE = re.compile(r"(?:Over\s+)?\$([\d,]+)(?:\s*-\s*\$([\d,]+))?", re.I)
# House PDF row: ... Asset Name (TICK) [ST] P 11/20/2026 11/21/2026 $1,001 - $15,000
HOUSE_ROW_RE = re.compile(
    r"\(([A-Z][A-Z.\-]{0,6})\)\s*\[(ST|OP)\]\s*"
    r"(P|S|S\s*\(partial\)|E)\s+"
    r"(\d{1,2}/\d{1,2}/\d{4})\s*(\d{1,2}/\d{1,2}/\d{4})?\s*"
    r"((?:Over\s+)?\$[\d,]+(?:\s*-\s*\$[\d,]+)?)",
    re.I | re.S,
)


def amount_low(text):
    m = AMOUNT_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1).replace(",", ""))


def amount_label(text):
    m = AMOUNT_RE.search(text or "")
    return m.group(0) if m else (text or "")


# ---------------------------------------------------------------- House ----

def house_index(cfg):
    """Return PTR filings in this year's (and early January, last year's) House index."""
    years = [today().year] + ([today().year - 1] if today().month == 1 else [])
    out = []
    for y in years:
        raw = http_get(HOUSE_ZIP.format(year=y), cfg["sec_user_agent"])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".xml"))
            root = ET.fromstring(z.read(name))
        for m in root.findall("Member"):
            if (m.findtext("FilingType") or "").strip() != "P":
                continue
            out.append({
                "doc": (m.findtext("DocID") or "").strip(),
                "year": (m.findtext("Year") or str(y)).strip(),
                "first": (m.findtext("First") or "").strip(),
                "last": (m.findtext("Last") or "").strip(),
                "district": (m.findtext("StateDst") or "").strip(),
                "filed": parse_date(m.findtext("FilingDate")),
            })
    return out


def parse_house_pdf_text(text):
    """Pull stock transactions out of an electronically filed House PTR."""
    flat = re.sub(r"\s+", " ", text)
    rows = []
    for m in HOUSE_ROW_RE.finditer(flat):
        ticker, kind, typ, tdate, _ndate, amt = m.groups()
        if kind.upper() != "ST":
            continue
        rows.append({
            "ticker": ticker.upper(),
            "side": "buy" if typ.upper() == "P" else "sell",
            "trade_date": parse_date(tdate),
            "amount": amount_label(amt),
            "amount_low": amount_low(amt),
        })
    return rows


def house_scan(cfg, state, log):
    from pypdf import PdfReader
    seen = set(state["seen_house"])
    events, checked = [], 0
    for f in house_index(cfg):
        if not f["doc"] or f["doc"] in seen:
            continue
        # Only look at filings from the last 60 days (first run would otherwise read the whole year)
        if f["filed"] and f["filed"] < days_ago(60):
            state["seen_house"].append(f["doc"])
            continue
        state["seen_house"].append(f["doc"])
        checked += 1
        url = HOUSE_PDF.format(year=f["year"], doc=f["doc"])
        try:
            reader = PdfReader(io.BytesIO(http_get(url, cfg["sec_user_agent"])))
            text = "\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception as e:
            log(f"house {f['doc']}: {e}")
            continue
        if not text.strip():
            log(f"house {f['doc']}: scanned paper filing, skipped")
            continue
        for i, r in enumerate(parse_house_pdf_text(text)):
            events.append({
                "source": "house", "id": f"H{f['doc']}-{i}",
                "ticker": r["ticker"], "side": r["side"],
                "who": f"Rep. {f['first']} {f['last']}".strip(), "first": f["first"], "last": f["last"],
                "chamber": "house", "district": f["district"],
                "amount": r["amount"], "amount_low": r["amount_low"],
                "trade_date": r["trade_date"], "event_date": f["filed"] or today().isoformat(),
                "link": url,
            })
    log(f"house: {checked} new PTRs read, {len(events)} stock transactions")
    return events, checked


# --------------------------------------------------------------- Senate ----

class _TableParser(HTMLParser):
    """Collect rows of <td> text (and the first href per row) from an HTML page."""
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell, self._in_td = [], None, "", False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._in_td, self._cell = True, ""

    def handle_endtag(self, tag):
        if tag == "td" and self._in_td:
            self._row.append(re.sub(r"\s+", " ", self._cell).strip())
            self._in_td = False
        elif tag == "tr" and self._row:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._in_td:
            self._cell += data


def parse_senate_ptr_html(html):
    """Rows: # | Transaction Date | Owner | Ticker | Asset Name | Asset Type | Type | Amount | Comment"""
    p = _TableParser()
    p.feed(html)
    out = []
    for r in p.rows:
        if len(r) < 8:
            continue
        _, tdate, owner, ticker, asset, atype, typ, amt = r[:8]
        ticker = ticker.strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z.\-]{0,6}", ticker):
            continue  # "--" means no ticker (bonds, funds, etc.)
        if "stock" not in atype.lower():
            continue
        out.append({
            "ticker": ticker,
            "side": "buy" if typ.lower().startswith("purchase") else "sell",
            "trade_date": parse_date(tdate),
            "owner": owner,
            "amount": amount_label(amt),
            "amount_low": amount_low(amt),
        })
    return out


def _senate_session(cfg):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    ua = cfg["sec_user_agent"]
    home = http_get(SENATE + "/search/home/", ua, opener=opener).decode("utf-8", "replace")
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', home).group(1)
    body = urllib.parse.urlencode({"prohibition_agreement": "1", "csrfmiddlewaretoken": token}).encode()
    http_get(SENATE + "/search/home/", ua, opener=opener, data=body,
             headers={"Referer": SENATE + "/search/home/"})
    csrf = next((c.value for c in jar if c.name == "csrftoken"), token)
    return opener, csrf


def senate_scan(cfg, state, log):
    ua = cfg["sec_user_agent"]
    opener, csrf = _senate_session(cfg)
    start = datetime.fromisoformat(days_ago(30)).strftime("%m/%d/%Y 00:00:00")
    body = urllib.parse.urlencode({
        "start": "0", "length": "100", "report_types": "[11]", "filer_types": "[]",
        "submitted_start_date": start, "submitted_end_date": "", "candidate_state": "",
        "senator_state": "", "office_id": "", "first_name": "", "last_name": "",
        "csrfmiddlewaretoken": csrf,
    }).encode()
    data = json.loads(http_get(SENATE + "/search/report/data/", ua, opener=opener, data=body,
                               headers={"Referer": SENATE + "/search/", "X-CSRFToken": csrf}))
    seen = set(state["seen_senate"])
    events, checked = [], 0
    for row in data.get("data", []):
        first, last, _filer, link_html, filed = row[:5]
        m = re.search(r'href="(/search/view/(ptr|paper)/([^/]+)/)"', link_html)
        if not m or m.group(3) in seen:
            continue
        state["seen_senate"].append(m.group(3))
        if m.group(2) == "paper":
            log(f"senate {last}: paper filing, skipped")
            continue
        checked += 1
        url = SENATE + m.group(1)
        try:
            html = http_get(url, ua, opener=opener, headers={"Referer": SENATE + "/search/"}).decode("utf-8", "replace")
        except Exception as e:
            log(f"senate {m.group(3)}: {e}")
            continue
        for i, r in enumerate(parse_senate_ptr_html(html)):
            events.append({
                "source": "senate", "id": f"S{m.group(3)}-{i}",
                "ticker": r["ticker"], "side": r["side"],
                "who": f"Sen. {first} {last}".strip(), "first": first, "last": last,
                "chamber": "senate", "owner": r["owner"],
                "amount": r["amount"], "amount_low": r["amount_low"],
                "trade_date": r["trade_date"], "event_date": parse_date(filed) or today().isoformat(),
                "link": url,
            })
    log(f"senate: {checked} new PTRs read, {len(events)} stock transactions")
    return events, checked


def scan(cfg, state, log, failures=None):
    """Scan enabled chambers. Names of sources that raised are appended to failures."""
    events, checked = [], 0
    for enabled, fn in ((cfg["congress"]["house"], house_scan), (cfg["congress"]["senate"], senate_scan)):
        if not enabled:
            continue
        try:
            ev, n = fn(cfg, state, log)
            events += ev
            checked += n
        except Exception as e:  # a site being down must not stop the Form 4 side
            log(f"{fn.__name__} failed: {e}")
            if failures is not None:
                failures.append(fn.__name__)
    return events, checked
