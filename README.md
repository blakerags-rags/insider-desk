# Insider & Congress Desk

A free, always-on version of the "5 bots" setup from the Reddit post. It covers the
Form 4 and Congress parts. It runs on GitHub's servers, so your laptop can stay shut.

| Post's bot | Here | What it does |
|---|---|---|
| FORM 4 WATCH | `desk/form4_watch.py` | Every 5 min, pulls the newest 100 SEC Form 4s. Keeps only **Code P open-market cash buys ≥ $250K**. Drops grants, option exercises, tax withholding, sales, 10b5-1 plan trades and penny stocks. |
| CONGRESS RADAR | `desk/congress_radar.py` | Every 30 min, reads new House Clerk PTRs (PDF) and Senate eFD PTRs. Keeps stock purchases of $15K or more. |
| CONVERGENCE | `desk/convergence.py` | Scores each buy 0–100 for insider clusters, CEO/CFO buys, $1M+ size, committee-oversees-industry, Congress + insider overlap and filing freshness. **80+ = trade**, 60–79 = watch, under 60 dies. |
| BRIEF | `desk/brief.py` | 5-line Discord ping with exact size, price and the official filing link. |
| (execution) | `EXECUTOR_PROMPT.md` | A scheduled Claude task trades the 80+ signals in your **Robinhood Agentic account** with fixed risk rules. |

The post's "whale wallets" bot (crypto and prediction-market wallets) isn't included.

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
5. **Executor:** ask Claude to create a scheduled task from `EXECUTOR_PROMPT.md` (fill in
   your GitHub name and starting deposit). Run it hourly during market hours.

**Kill switch:** add an empty file named `PAUSE` to the repo. The executor then only
manages exits and makes no new buys. To stop completely, pause the scheduled task, or
disable the workflow on the Actions tab.

## Tuning

Edit `config.yaml` to change the thresholds, minimum sizes and windows.
To run locally: `pip install -r requirements.txt`, then `SEC_USER_AGENT="Name email" python run.py --no-alert`.
To run the tests: `python -m pytest -q tests` (offline, using sample filings).

## Honest limits

- Insider buys must be filed within 2 business days, but Congress trades can be disclosed
  up to 45 days later. The desk scores staleness, but it can't remove the lag.
- Research says lone buys are weak and clusters are stronger. Even so, past edge isn't
  promised edge. This is an experiment: keep it small.
- The House and Senate sites change their formats from time to time. If the Congress
  side goes quiet, check the Actions log. Paper filings (scanned PDFs) are skipped.
- GitHub can delay 5-minute schedules at busy times, and it disables schedules in repos
  with no activity for 60 days.
