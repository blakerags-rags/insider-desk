"""Offline tests: parsers, signal rules, roster, and one full run with the network mocked.
Run:  python -m pytest -q tests"""
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from desk import congress_radar, form4_watch, signals  # noqa: E402
from desk.common import load_config, today  # noqa: E402

CFG = load_config()
TODAY = today().isoformat()
ROSTER = signals.load_roster()


def form4_xml(code="P", shares=10000, price=50.0, title="Chief Executive Officer", officer="1",
              director="0", ten="0", ticker="ACME", owner="Doe Jane", owner_cik="0001", plan="0",
              tdate=None):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
 <documentType>4</documentType>
 <issuer><issuerCik>0009999</issuerCik><issuerName>Acme Corp</issuerName>
  <issuerTradingSymbol>{ticker}</issuerTradingSymbol></issuer>
 <reportingOwner>
  <reportingOwnerId><rptOwnerCik>{owner_cik}</rptOwnerCik><rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>
  <reportingOwnerRelationship><isDirector>{director}</isDirector><isOfficer>{officer}</isOfficer>
   <isTenPercentOwner>{ten}</isTenPercentOwner><officerTitle>{title}</officerTitle></reportingOwnerRelationship>
 </reportingOwner>
 <aff10b5One>{plan}</aff10b5One>
 <nonDerivativeTable><nonDerivativeTransaction>
  <transactionDate><value>{tdate or TODAY}</value></transactionDate>
  <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
  <transactionAmounts><transactionShares><value>{shares}</value></transactionShares>
   <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
   <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
  </transactionAmounts>
 </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>""".encode()


def f4(**kw):
    evs = form4_watch.parse_form4(form4_xml(**kw), "acc" + kw.get("owner_cik", "0001"), "http://x", CFG)
    for e in evs:
        e["event_date"] = TODAY
    return evs


# ---------------------------------------------------------------- Form 4 ----

def test_form4_keeps_officer_open_market_buy():
    e = f4()[0]
    assert e["ticker"] == "ACME" and e["value_usd"] == 500000 and e["officer"]


def test_form4_drops_noise():
    assert f4(code="A") == []                                   # stock grant
    assert f4(code="M") == []                                   # option exercise
    assert f4(plan="1") == []                                   # 10b5-1 plan
    assert f4(shares=100) == []                                 # $5K, below min row size
    assert f4(price=2.0, shares=200000) == []                   # penny stock
    assert f4(officer="0", director="0", ten="1", title="") == []  # 10% owner / fund


# --------------------------------------------------------------- signals ----

def test_single_large_buy():
    ev = f4(shares=25000)                                       # $1.25M
    out = signals.build(ev, ev, CFG, {}, ROSTER)
    assert [s["type"] for s in out] == ["single"]
    assert out[0]["hold_days"] == 30


def test_cluster_needs_two_insiders_and_250k():
    a = f4(owner_cik="1", shares=3000)                          # $150K
    assert signals.build(a, a, CFG, {}, ROSTER) == []
    b = f4(owner_cik="2", shares=3000, title="CFO")             # another $150K
    out = signals.build(b, a + b, CFG, {}, ROSTER)
    assert [s["type"] for s in out] == ["cluster"] and out[0]["value_usd"] == 300000


def test_routine_buyer_is_ignored():
    state = {}
    last_year = f"{int(TODAY[:4]) - 1}{TODAY[4:]}"
    old = f4(owner_cik="7", tdate=last_year)[0]
    signals.mark_routine(old, state)
    new = f4(owner_cik="7", shares=25000)[0]
    signals.mark_routine(new, state)
    assert new["routine"] is True
    assert signals.build([new], [new], CFG, state, ROSTER) == []


def _pol(first, last, chamber, amount_low, tdate, ticker="NVDA"):
    return {"source": chamber, "id": f"X{last}", "ticker": ticker, "side": "buy",
            "who": f"{first} {last}", "first": first, "last": last, "chamber": chamber,
            "amount": f"${amount_low:,}+", "amount_low": amount_low,
            "trade_date": tdate, "event_date": TODAY, "link": "u"}


def test_leader_matching_by_term_and_alias():
    assert signals.leader_role(ROSTER, "Charles E.", "Schumer", "senate", "2027-02-01") == "Majority Leader"
    assert signals.leader_role(ROSTER, "Charles E.", "Schumer", "senate", "2026-06-01") == "Minority Leader"
    assert signals.leader_role(ROSTER, "Richard J.", "Durbin", "senate", "2027-02-01") is None  # left the post
    assert signals.leader_role(ROSTER, "Jim", "Jordan", "house", "2026-06-01") is None          # not yet leader
    assert signals.leader_role(ROSTER, "Julie", "Johnson", "house", "2026-06-01") is None       # different Johnson
    assert signals.leader_role(ROSTER, "Mike", "Johnson", "house", "2026-06-01") == "Speaker"


def test_congress_signal_types():
    lead = _pol("Brian", "Schatz", "senate", 15001, "2027-03-01")
    sen = _pol("Some", "Senator", "senate", 50001, "2027-03-01", ticker="LMT")
    small_sen = _pol("Some", "Senator", "senate", 15001, "2027-03-01", ticker="XOM")
    house = _pol("Rank", "File", "house", 250001, "2027-03-01", ticker="AAPL")
    out = signals.build([lead, sen, small_sen, house], [], CFG, {}, ROSTER)
    assert sorted((s["type"], s["ticker"]) for s in out) == [("leader", "NVDA"), ("senate", "LMT")]


def test_roster_review_date():
    st = signals.roster_status(ROSTER)
    assert st["review_by"] == "2029-01-15" and st["stale"] is False
    assert signals.roster_status({"review_by": "2000-01-01"})["stale"] is True


# --------------------------------------------------------------- parsers ----

SENATE_HTML = """<table><tbody>
<tr><td>1</td><td>11/20/2026</td><td>Spouse</td><td><a href="#">NVDA</a></td><td>NVIDIA Corp</td>
<td>Stock</td><td>Purchase</td><td>$50,001 - $100,000</td><td>--</td></tr>
<tr><td>2</td><td>11/21/2026</td><td>Self</td><td>--</td><td>US Treasury Bill</td>
<td>Other Securities</td><td>Purchase</td><td>$1,001 - $15,000</td><td>--</td></tr>
<tr><td>3</td><td>11/22/2026</td><td>Joint</td><td>LMT</td><td>Lockheed Martin</td>
<td>Stock</td><td>Sale (Full)</td><td>$15,001 - $50,000</td><td>--</td></tr>
</tbody></table>"""


def test_senate_parser():
    rows = congress_radar.parse_senate_ptr_html(SENATE_HTML)
    assert [(r["ticker"], r["side"], r["amount_low"]) for r in rows] == [
        ("NVDA", "buy", 50001), ("LMT", "sell", 15001)]


HOUSE_TEXT = """ID Owner Asset Transaction Type Date Notification Date Amount Cap.Gains > $200?
SP Lockheed Martin Corporation - Common
Stock (LMT) [ST]
P 11/18/2026 11/25/2026 $100,001 -
$250,000
F S : New
JT Apple Inc. (AAPL) [ST] S (partial) 11/19/2026 11/25/2026 $1,001 - $15,000
Microsoft Corp (MSFT) [OP] P 11/19/2026 11/25/2026 $15,001 - $50,000"""


def test_house_parser():
    rows = congress_radar.parse_house_pdf_text(HOUSE_TEXT)
    assert [(r["ticker"], r["side"], r["amount_low"]) for r in rows] == [
        ("LMT", "buy", 100001), ("AAPL", "sell", 1001)]


# -------------------------------------------------------------- full run ----

def test_full_run_mocked(tmp_path, monkeypatch):
    import run
    from desk import common

    monkeypatch.setattr(common, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(run, "SIGNALS_PATH", tmp_path / "signals.json")
    monkeypatch.setattr(run, "HISTORY_PATH", tmp_path / "history.jsonl")

    entries = "".join(
        f"""<entry><id>urn:tag:sec.gov,2008:accession-number=0000000001-26-00000{i}</id>
<link href="https://www.sec.gov/Archives/edgar/data/9999/00000000012600000{i}/0000000001-26-00000{i}-index.htm"/></entry>"""
        for i in (1, 2, 3))
    atom = f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("FD.xml", "<FinancialDisclosure></FinancialDisclosure>")

    def fake_get(url, ua, headers=None, data=None, opener=None, retries=3):
        if "getcurrent" in url:
            return atom.encode()
        if url.endswith("index.json"):
            return json.dumps({"directory": {"item": [{"name": "form4.xml"}]}}).encode()
        if "000000000126000001" in url:
            return form4_xml(owner_cik="1", shares=3000)
        if "000000000126000002" in url:
            return form4_xml(owner_cik="2", shares=3000, title="CFO")
        if "000000000126000003" in url:
            return form4_xml(code="A")  # grant -> noise
        if url.endswith("FD.zip"):
            return zbuf.getvalue()
        raise IOError("offline: " + url)

    for mod in ("desk.form4_watch", "desk.congress_radar"):
        monkeypatch.setattr(sys.modules[mod], "http_get", fake_get)
    monkeypatch.setattr(sys, "argv", ["run.py", "--no-alert"])
    run.main()

    board = json.loads((tmp_path / "signals.json").read_text())
    assert [(s["type"], s["ticker"]) for s in board["signals"]] == [("cluster", "ACME")]
    assert board["roster"]["stale"] is False
    state = json.loads((tmp_path / "state.json").read_text())
    assert len(state["seen_form4"]) == 3 and "owner_months" in state


def test_clean_header_value():
    from desk.common import clean_header_value
    assert clean_header_value("Blake Smith blake@example.com\n") == "Blake Smith blake@example.com"
    assert clean_header_value("  Blake\r\nSmith  b@x.com ") == "Blake Smith b@x.com"
    assert clean_header_value("Blake \u201cB\u201d Smith \u2014 b@x.com") == "Blake B Smith b@x.com"
    assert clean_header_value("\n \t") is None
    assert clean_header_value(None) is None


def test_scan_reports_failures():
    from desk import congress_radar
    cfg = {"congress": {"house": True, "senate": True}}
    failures = []
    def boom(*a):
        raise ValueError("Invalid header value")
    orig = congress_radar.house_scan, congress_radar.senate_scan
    congress_radar.house_scan = congress_radar.senate_scan = boom
    try:
        congress_radar.scan(cfg, {}, lambda m: None, failures)
    finally:
        congress_radar.house_scan, congress_radar.senate_scan = orig
    assert len(failures) == 2
