"""Offline tests: parsers, scoring, and one full run with the network mocked.
Run:  python -m pytest -q tests"""
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from desk import congress_radar, convergence, form4_watch  # noqa: E402
from desk.common import load_config, today  # noqa: E402

CFG = load_config()
TODAY = today().isoformat()


def form4_xml(code="P", shares=10000, price=50.0, title="Chief Executive Officer",
              ticker="ACME", owner="Doe Jane", owner_cik="0001", plan="0"):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
 <documentType>4</documentType>
 <issuer><issuerCik>0009999</issuerCik><issuerName>Acme Corp</issuerName>
  <issuerTradingSymbol>{ticker}</issuerTradingSymbol></issuer>
 <reportingOwner>
  <reportingOwnerId><rptOwnerCik>{owner_cik}</rptOwnerCik><rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>
  <reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>1</isOfficer>
   <officerTitle>{title}</officerTitle></reportingOwnerRelationship>
 </reportingOwner>
 <aff10b5One>{plan}</aff10b5One>
 <nonDerivativeTable><nonDerivativeTransaction>
  <transactionDate><value>{TODAY}</value></transactionDate>
  <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
  <transactionAmounts><transactionShares><value>{shares}</value></transactionShares>
   <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
   <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
  </transactionAmounts>
 </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>""".encode()


def test_form4_keeps_big_code_p_buy():
    evs = form4_watch.parse_form4(form4_xml(), "acc1", "http://x", CFG)
    assert len(evs) == 1
    e = evs[0]
    assert e["ticker"] == "ACME" and e["value_usd"] == 500000 and e["top_exec"]


def test_form4_kills_noise():
    assert form4_watch.parse_form4(form4_xml(code="A"), "a", "u", CFG) == []        # stock grant
    assert form4_watch.parse_form4(form4_xml(code="M"), "a", "u", CFG) == []        # option exercise
    assert form4_watch.parse_form4(form4_xml(shares=1000), "a", "u", CFG) == []     # $50K, too small
    assert form4_watch.parse_form4(form4_xml(plan="1"), "a", "u", CFG) == []        # 10b5-1 plan
    assert form4_watch.parse_form4(form4_xml(price=2.0, shares=200000), "a", "u", CFG) == []  # penny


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
        ("LMT", "buy", 100001), ("AAPL", "sell", 1001)]  # options row skipped


def _f4(who_id, value=500000, title="Chief Executive Officer"):
    e = form4_watch.parse_form4(form4_xml(owner_cik=who_id, shares=value // 50, title=title),
                                "acc" + who_id, "u", CFG)[0]
    e["event_date"] = TODAY
    return e


def test_lone_ceo_buy_is_watch_not_trade():
    e = _f4("1")
    s = convergence.score_all([e], [e], CFG, {})[0]
    assert s["tier"] == "watch", s


def test_cluster_buy_is_trade():
    a, b = _f4("1"), _f4("2", title="CFO")
    s = convergence.score_all([b], [a, b], CFG, {})[0]
    assert s["tier"] == "trade" and s["score"] >= 80, s


def test_congress_overlap_boost():
    ins = _f4("1")
    pol = {"source": "senate", "id": "S1", "ticker": "ACME", "side": "buy", "who": "Sen. A B",
           "first": "A", "last": "B", "chamber": "senate", "amount": "$250,001 - $500,000",
           "amount_low": 250001, "trade_date": TODAY, "event_date": TODAY, "link": "u"}
    s = convergence.score_all([pol], [ins, pol], CFG, {}, rosters=None)[0]
    # 35 base + 15 size + 15 insider overlap + 10 fresh = 75 -> watch
    assert s["score"] == 75 and s["tier"] == "watch", s


def test_full_run_mocked(tmp_path, monkeypatch):
    """Drive run.py end to end with fake SEC/House/Senate responses."""
    import run
    from desk import common

    monkeypatch.setattr(common, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(run, "SIGNALS_PATH", tmp_path / "signals.json")
    monkeypatch.setattr(run, "HISTORY_PATH", tmp_path / "history.jsonl")

    atom = """<feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>urn:tag:sec.gov,2008:accession-number=0000000001-26-000001</id>
<link href="https://www.sec.gov/Archives/edgar/data/9999/000000000126000001/0000000001-26-000001-index.htm"/></entry>
<entry><id>urn:tag:sec.gov,2008:accession-number=0000000001-26-000002</id>
<link href="https://www.sec.gov/Archives/edgar/data/9999/000000000126000002/0000000001-26-000002-index.htm"/></entry>
<entry><id>urn:tag:sec.gov,2008:accession-number=0000000001-26-000003</id>
<link href="https://www.sec.gov/Archives/edgar/data/9999/000000000126000003/0000000001-26-000003-index.htm"/></entry>
</feed>"""
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("2026FD.xml", f"""<FinancialDisclosure><Member><Last>Smith</Last><First>Ann</First>
<FilingType>P</FilingType><StateDst>TX01</StateDst><Year>{today().year}</Year>
<FilingDate>{today().strftime('%m/%d/%Y')}</FilingDate><DocID>20099999</DocID></Member></FinancialDisclosure>""")

    def fake_get(url, ua, headers=None, data=None, opener=None, retries=3):
        if "getcurrent" in url:
            return atom.encode()
        if url.endswith("index.json"):
            return json.dumps({"directory": {"item": [{"name": "form4.xml"}]}}).encode()
        if "000000000126000001" in url:
            return form4_xml(owner_cik="1")
        if "000000000126000002" in url:
            return form4_xml(owner_cik="2", title="CFO")
        if "000000000126000003" in url:
            return form4_xml(code="A")  # grant -> noise
        if url.endswith("FD.zip"):
            return zbuf.getvalue()
        raise IOError("offline: " + url)  # House PDF + Senate: simulate site errors

    for mod in ("desk.form4_watch", "desk.congress_radar"):
        monkeypatch.setattr(sys.modules[mod], "http_get", fake_get)
    monkeypatch.setattr(sys, "argv", ["run.py", "--no-alert"])
    run.main()

    sig = json.loads((tmp_path / "signals.json").read_text())
    assert [e["ticker"] for e in sig["trade"]] == ["ACME"]
    assert sig["watch"] == []
    state = json.loads((tmp_path / "state.json").read_text())
    assert len(state["seen_form4"]) == 3 and "_tickers" not in state
