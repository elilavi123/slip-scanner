# Slip Scanner

Finds correlated 6-pick PrizePicks Power Plays for NBA and NFL. It runs only on your computer and never places a bet.

## Start it (Mac)
1. Unzip the folder.
2. Right-click `start.command`, then choose Open. If macOS blocks it, allow it under System Settings, Privacy & Security.
3. Choose NBA or NFL, then **Scan board**. The first scan downloads about 60 MB of box scores.

## Start it (Windows)
1. Install Python from https://www.python.org/downloads/ and tick **Add python.exe to PATH** in the installer.
2. Right-click the zip, choose **Extract All**, and open the new folder.
3. Double-click `start.bat`. If Windows shows a blue warning, choose More info, then Run anyway.
4. Keep the black window open while you use the app. If the browser doesn't open, go to http://127.0.0.1:8765.

## Open a slip in PrizePicks
Log in at app.prizepicks.com in the same browser first. **Open in PrizePicks** checks that all six lines are still live, then opens PrizePicks with the picks loaded. You choose Power Play, check the payout and submit. The app never sees your login. The link format is unofficial and PrizePicks could change it.

## AI Game Script
Describe how you think a game goes, and the app finds slips that win when that happens. You can edit how it understood you.
To have Claude read your script, connect it one of two ways. Usage is billed to your Anthropic Console account, not a Claude subscription:

    ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

or paste a Claude API key into the AI Game Script tab. The model used, Claude Opus 5.6, requires 30-day data retention. If it declines a request, a fallback Claude model answers.
Without Claude, the app looks for keywords only. The simulation knows final margin and total points, not quarters.

## Before you play a slip
- Type the payout PrizePicks shows into the slip. Until you do, the slip is unconfirmed and has no suggested stake. Skip it if the app then says "No edge".
- Every leg has a live two-sided price on Kalshi or Polymarket. Props without one, including fantasy score, are left out.
- Check injury news. The app does not read it.

## Kalshi combo quotes (optional, not yet tested on a real account)
Create an API key in your Kalshi account and save the private key file on your Mac. Then create `~/.pp-correlation/kalshi.json`:

    {"key_id": "your key id", "private_key_path": "~/.pp-correlation/kalshi.pem"}

The button asks market makers for a price on the closest matching legs, then closes the request. The app has no code to accept a quote.
Novig, ProphetX and Polymarket combo payouts are typed in by hand.

## How it works
- `engine.py` learns how each role's stats move with the score, the total and other players, then simulates each game.
- `sources.py` reads PrizePicks, Kalshi, Polymarket and box scores.
- `script.py` reads game scripts and finds matching slips.
- `scanner.py` builds and ranks slips. `tracker.py` logs every suggestion in `~/.pp-correlation/log.db` and grades it later.
- `backtest.py` is the out-of-sample test behind the Evidence tab.

The PrizePicks feed is unofficial and can change or stop without notice.

## Public website
`PUBLIC=1` turns on the shared site (the Dockerfile sets it). The server scans both sports on a timer, visitors' plays stay in their own browser, and key entry, Kalshi quotes and manual scans are off.
`render.yaml` sets it up on Render: New > Blueprint, pick this repository, then deploy. Leave `ANTHROPIC_API_KEY` empty, or add one to turn on AI scripts, which are capped by `AI_DAILY_LIMIT` and `AI_VISITOR_LIMIT`.
Run one instance only. It needs at least 1 GB of memory.
