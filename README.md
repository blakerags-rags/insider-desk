# Insider & Congress Desk

The signal half of Blake's MCP-account strategy: 85% in a 3x S&P 500 fund switched by a
10-month trend filter, 15% in up to 3 stocks from the four signals below. It runs on
GitHub's servers every 5 minutes; a scheduled Claude task does the trading.

| Priority | Signal | Qualifies when | Hold |
|---|---|---|---|
| 1 | Congress leader buy | A leader in `data/congress_leaders.yaml` (Speaker, floor leaders, whips, conference chairs) discloses a purchase of $15,001+ made while in that post | 30 days |
| 2 | Insider cluster | 2+ different officers/directors make open-market (code P) buys within 20 days, $250K+ combined, none routine | ~3 months |
| 3 | Large insider buy | One officer or director buys $1M+, not routine | 30 days |
| 4 | Senate buy | A senator discloses a purchase of $50,001+ | 30 days |

All signals: buy on the filing day, stop at -15%. Ignored: sales, rank-and-file House
trades, 10% owners and funds, 10b5-1 plan trades, stocks under $5. "Routine" = the same
insider bought in the same calendar month last year (Cohen, Malloy & Pomorski 2012); this
check needs a year of history, so it starts filtering in December 2027.

| Part | File | What it does |
|---|---|---|
| Form 4 watch | `desk/form4_watch.py` | Newest 100 SEC Form 4s every run; keeps officer/director open-market buys of $10K+ |
| Congress radar | `desk/congress_radar.py` | New House Clerk and Senate eFD transaction reports every 30 min |
| Signals | `desk/signals.py` | Applies the four rules above and the leader roster |
| Brief | `desk/brief.py` | Discord message per signal, plus a warning if the leader roster is out of date |
| Trading | `EXECUTOR_PROMPT.md` | Rules the scheduled Claude task follows in the Robinhood Agentic account |

**Leader roster:** `data/congress_leaders.yaml` lists each leader with the dates they held
the post. A scheduled Claude task reviews it every January of a new Congress (odd years);
the scanner also posts a Discord warning once its `review_by` date passes.

## Setup (about 15 minutes, on a computer)

1. **GitHub:** create a new **public** repo named `insider-desk` and upload everything in
   this folder, including the hidden `.github` folder. Public repos get unlimited free
   Actions minutes, and everything the desk stores is public filing data.
2. **Secrets:** in the repo, go to Settings → Secrets and variables → Actions, and add:
   - `SEC_USER_AGENT`: your name and email, e.g. `Blake R you@example.com`. The SEC
     blocks requests that don't include a contact.
   - `DISCORD_WEBHOOK_URL` (optional): in a Discord channel, go to Edit Channel →
     Integrations → Webhooks → New Webhook → Copy URL.
3. **Test:** on the Actions tab, open insider-desk, click Run workflow, and read the log.
   After that it runs every 5 minutes. `data/signals.json` is the live signal board.
4. **Robinhood:** in the Robinhood app, set up **Agentic Trading** and fund the separate
   Agentic account with only what you're willing to risk.
   In Claude, go to Settings → Connectors → Add custom connector →
   `https://agent.robinhood.com/mcp/trading`.
5. **Executor:** a scheduled Claude task runs `EXECUTOR_PROMPT.md` hourly during market hours.

**Kill switch:** add an empty file named `PAUSE` to the repo. The executor then only
manages exits and makes no new buys. To stop completely, pause the scheduled task, or
disable the workflow on the Actions tab.

## Tuning

Edit `config.yaml` to change the thresholds, minimum sizes and windows.
To run locally: `pip install -r requirements.txt`, then `SEC_USER_AGENT="Name email" python run.py --no-alert`.
To run the tests: `python -m pytest -q tests` (offline, using sample filings).

## Honest limits

- Most insider-trading edge happens before the Form 4 is public; the recent post-filing
  edge is small. The sleeve must beat SPY by ~7 points a year to beat leaving the money in
  the 3x core, and a review task checks that after 12 months.
- Congress trades can be disclosed up to 45 days late; only leader and Senate buys are used.
- The House and Senate sites change their formats from time to time. If the Congress
  side goes quiet, check the Actions log. Paper filings (scanned PDFs) are skipped.
- GitHub can delay 5-minute schedules at busy times, and it disables schedules in repos
  with no activity for 60 days.
