"""FORM 4 WATCH: pull the newest Form 4 filings from SEC EDGAR and keep only
Code P open-market cash purchases at or above the configured size.

Everything else is noise for this strategy: grants/awards (A), option
exercises (M), tax withholding (F), gifts (G), sales (S) and any trade flagged
as part of a 10b5-1 plan.
"""
import json
import re
import xml.etree.ElementTree as ET

from .common import http_get, parse_date, today

FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4"
        "&company=&dateb=&owner=include&start=0&count={count}&output=atom")
ATOM = "{http://www.w3.org/2005/Atom}"
ACC_RE = re.compile(r"(\d{10}-\d{2}-\d{6})")
CIK_RE = re.compile(r"/data/(\d+)/")

TOP_TITLES = re.compile(r"\b(ceo|chief executive|cfo|chief financial|president|chair(man|woman)?)\b", re.I)


def list_recent_filings(cfg):
    """Return [(accession, filing_index_url)] newest first, deduplicated."""
    raw = http_get(FEED.format(count=cfg["form4"]["feed_count"]), cfg["sec_user_agent"])
    root = ET.fromstring(raw)
    out, seen = [], set()
    for entry in root.iter(ATOM + "entry"):
        link = entry.find(ATOM + "link")
        href = link.get("href") if link is not None else ""
        m = ACC_RE.search(href) or ACC_RE.search(entry.findtext(ATOM + "id") or "")
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        out.append((m.group(1), href))
    return out


def find_xml_url(index_url, cfg):
    """Locate the ownership XML inside a filing folder via its index.json."""
    folder = index_url.rsplit("/", 1)[0]
    listing = json.loads(http_get(folder + "/index.json", cfg["sec_user_agent"]))
    for item in listing.get("directory", {}).get("item", []):
        name = item.get("name", "")
        if name.lower().endswith(".xml") and not name.lower().startswith("r"):
            return folder + "/" + name
    return None


def _txt(node, path):
    el = node.find(path)
    return el.text.strip() if el is not None and el.text else None


def _num(node, path):
    v = _txt(node, path)
    try:
        return float(v.replace(",", "")) if v else None
    except ValueError:
        return None


def parse_form4(xml_bytes, accession, url, cfg):
    """Parse one Form 4 ownership document. Returns a list of buy events
    (one per filing, aggregating all Code P rows) or [] if nothing qualifies."""
    root = ET.fromstring(xml_bytes)
    if (_txt(root, "documentType") or "") not in ("4", "4/A"):
        return []
    ticker = (_txt(root, "issuer/issuerTradingSymbol") or "").upper().strip()
    issuer = _txt(root, "issuer/issuerName")
    issuer_cik = _txt(root, "issuer/issuerCik")
    # 10b5-1 checkbox (added to Form 4 in 2023)
    plan_flag = (_txt(root, "aff10b5One") or "").lower() in ("1", "true")

    owners = []
    for ro in root.findall("reportingOwner"):
        rel = ro.find("reportingOwnerRelationship")
        flag = lambda p: (_txt(rel, p) or "").lower() in ("1", "true") if rel is not None else False
        owners.append({
            "name": _txt(ro, "reportingOwnerId/rptOwnerName"),
            "cik": _txt(ro, "reportingOwnerId/rptOwnerCik"),
            "director": flag("isDirector"),
            "officer": flag("isOfficer"),
            "ten_pct": flag("isTenPercentOwner"),
            "title": (_txt(rel, "officerTitle") if rel is not None else None) or "",
        })

    shares = value = 0.0
    dates = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _txt(tx, "transactionCoding/transactionCode")
        ad = _txt(tx, "transactionAmounts/transactionAcquiredDisposedCode/value")
        if code != "P" or ad != "A":
            continue
        sh = _num(tx, "transactionAmounts/transactionShares/value") or 0
        px = _num(tx, "transactionAmounts/transactionPricePerShare/value") or 0
        shares += sh
        value += sh * px
        d = parse_date(_txt(tx, "transactionDate/value"))
        if d:
            dates.append(d)

    if plan_flag or not ticker or ticker in ("NONE", "N/A") or shares <= 0:
        return []
    avg_px = value / shares
    if value < cfg["form4"]["min_row_usd"] or avg_px < cfg["form4"]["min_price"]:
        return []

    owner = owners[0] if owners else {}
    # Only officers and directors count; 10% owners and funds are a different kind of buyer
    if not (owner.get("officer") or owner.get("director")):
        return []
    title = owner.get("title", "")
    return [{
        "source": "form4",
        "id": accession,
        "ticker": ticker.split()[0],
        "issuer": issuer,
        "issuer_cik": issuer_cik,
        "who": owner.get("name"),
        "who_id": owner.get("cik"),
        "role": title or ("Director" if owner.get("director") else "10% owner" if owner.get("ten_pct") else "Insider"),
        "top_exec": bool(TOP_TITLES.search(title)),
        "director": owner.get("director", False),
        "officer": owner.get("officer", False),
        "ten_pct_only": owner.get("ten_pct", False) and not owner.get("officer") and not owner.get("director"),
        "side": "buy",
        "shares": round(shares),
        "value_usd": round(value),
        "price": round(avg_px, 4),
        "trade_date": min(dates) if dates else None,
        "event_date": None,  # filled in by caller (filing date)
        "link": url,
    }]


def scan(cfg, state, log):
    """Return new qualifying Form 4 buy events."""
    events = []
    seen = set(state["seen_form4"])
    filings = list_recent_filings(cfg)
    for acc, idx_url in filings:
        if acc in seen:
            continue
        state["seen_form4"].append(acc)
        try:
            xml_url = find_xml_url(idx_url, cfg)
            if not xml_url:
                continue
            for ev in parse_form4(http_get(xml_url, cfg["sec_user_agent"]), acc, idx_url, cfg):
                ev["event_date"] = today().isoformat()
                events.append(ev)
        except Exception as e:  # one bad filing must not stop the run
            log(f"form4 {acc}: {e}")
    log(f"form4: {len(filings)} filings checked, {len(events)} officer/director Code P buys kept")
    return events, len(filings)
