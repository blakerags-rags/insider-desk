"""Committee match: does a member sit on a committee that oversees the
industry of the stock they bought?

Committee rosters come from the free @unitedstates/congress-legislators data.
A stock's industry comes from its SEC SIC code (company_tickers.json + submissions API).
"""
import json

import yaml

from .common import http_get

MEMBERSHIP = "https://unitedstates.github.io/congress-legislators/committee-membership-current.yaml"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

# committee code -> SIC ranges (inclusive) it oversees
OVERSIGHT = {
    # Armed Services: aerospace, ordnance, defense electronics, shipbuilding
    "HSAS": [(3480, 3489), (3720, 3729), (3760, 3769), (3812, 3812), (3730, 3732)],
    "SSAS": [(3480, 3489), (3720, 3729), (3760, 3769), (3812, 3812), (3730, 3732)],
    # Energy & Commerce (House): energy, utilities, pharma, med devices, telecom, health services
    "HSIF": [(1300, 1399), (2900, 2999), (4900, 4991), (2833, 2836), (3841, 3851), (4800, 4899), (8000, 8099)],
    # Senate Energy & Natural Resources
    "SSEG": [(1000, 1499), (2900, 2999), (4900, 4991)],
    # Financial Services / Banking: banks, brokers, insurers, REITs
    "HSBA": [(6000, 6799)],
    "SSBK": [(6000, 6799)],
    "SSFI": [(6000, 6799), (8000, 8099)],
    "HSWM": [(6300, 6411), (8000, 8099)],
    # Senate HELP: pharma, med devices, health services
    "SSHR": [(2833, 2836), (3841, 3851), (8000, 8099)],
    # Senate Commerce / House Science: tech, semis, telecom, airlines, autos
    "SSCM": [(3570, 3579), (3660, 3679), (4800, 4899), (7370, 7379), (4510, 4599), (3711, 3716)],
    "HSSY": [(3570, 3579), (3660, 3679), (7370, 7379), (3720, 3729)],
    # Agriculture: farming, food, fertilizer, tobacco
    "HSAG": [(100, 999), (2000, 2099), (2870, 2879), (2100, 2199)],
    "SSAF": [(100, 999), (2000, 2099), (2870, 2879), (2100, 2199)],
    # Transportation & Infrastructure
    "HSPW": [(4000, 4799), (3711, 3716), (1600, 1699)],
    # Homeland Security / Intelligence: defense electronics, software
    "HSHM": [(3812, 3812), (7370, 7379)],
    "SSGA": [(3812, 3812), (7370, 7379)],
    "HLIG": [(3812, 3812), (7370, 7379), (3720, 3729)],
    "SLIN": [(3812, 3812), (7370, 7379), (3720, 3729)],
}


def load_rosters():
    """{committee_code: [{"name":..., "bioguide":...}]} for full committees only."""
    raw = yaml.safe_load(http_get(MEMBERSHIP, "InsiderDesk"))
    return {code: members for code, members in raw.items() if code in OVERSIGHT}


def member_committees(rosters, first, last):
    """Committee codes for a member, matched on last name + first initial."""
    last = (last or "").lower().strip()
    fi = (first or "").strip()[:1].lower()
    hits = []
    for code, members in rosters.items():
        for m in members:
            parts = (m.get("name") or "").lower().replace(",", "").split()
            if parts and parts[-1] == last and (not fi or parts[0].startswith(fi)):
                hits.append(code)
                break
    return hits


def ticker_sic(ticker, cfg, state):
    cache = state.setdefault("sic_cache", {})
    if ticker in cache:
        return cache[ticker]
    if "_tickers" not in state:
        data = json.loads(http_get(TICKERS, cfg["sec_user_agent"]))
        state["_tickers"] = {v["ticker"].upper(): v["cik_str"] for v in data.values()}
    cik = state["_tickers"].get(ticker.upper().replace(".", "-"))
    sic = None
    if cik:
        sub = json.loads(http_get(SUBMISSIONS.format(cik=cik), cfg["sec_user_agent"]))
        try:
            sic = int(sub.get("sic") or 0) or None
        except ValueError:
            sic = None
    cache[ticker] = sic
    return sic


def oversight_match(codes, sic):
    if not sic:
        return []
    return [c for c in codes if any(lo <= sic <= hi for lo, hi in OVERSIGHT[c])]
