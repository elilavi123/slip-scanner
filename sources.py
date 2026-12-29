"""Live data: PrizePicks board, Kalshi + Polymarket prices, box-score history, Kalshi combo quotes."""
import base64, datetime as dt, json, os, re, ssl, time, urllib.error, urllib.parse, urllib.request
import gzip
import numpy as np
import engine as en

HOME = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(os.environ.get("DATA_DIR") or os.path.join(HOME, "data"), "cache")
os.makedirs(CACHE, exist_ok=True)
KEYFILE = os.path.expanduser("~/.pp-correlation/kalshi.json")
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
COMBO = "KXMVECROSSCATEGORY-R"
_ctx = ssl.create_default_context()
try:
    import certifi
    _ctx.load_verify_locations(certifi.where())
except ImportError:
    pass


def http(url, data=None, headers=None, method=None, timeout=40, tries=4):
    h = {"Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": "Mozilla/5.0"}
    h.update(headers or {})
    if data is not None:
        data = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, h, method=method), timeout=timeout, context=_ctx) as r:
                b = r.read()
                return gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < tries - 1:
                time.sleep(1.2 * (i + 1)); continue
            raise RuntimeError("%s answered HTTP %s: %s" % (urllib.parse.urlsplit(url).netloc, e.code, e.read()[:200].decode("utf8", "replace")))


# ---------- history ----------
NFLV = "https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_%d.csv"
GAMES = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
NBAB = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_player_boxscores/player_box_%d.csv"


def cached(name, url, max_age_h):
    p = os.path.join(CACHE, name)
    if os.path.exists(p) and (max_age_h is None or time.time() - os.path.getmtime(p) < max_age_h * 3600):
        return p
    try:
        b = http(url, timeout=120)
        with open(p + ".tmp", "wb") as f:
            f.write(b)
        os.replace(p + ".tmp", p)
    except Exception:
        if not os.path.exists(p):
            raise
    return p


def seasons(today=None):
    d = today or dt.date.today()
    return (d.year if d.month >= 9 else d.year - 1), (d.year + 1 if d.month >= 10 else d.year)


def history(sport, fresh_h=6):
    nfl, nba = seasons()
    if sport == "NFL":
        ps = [cached("nfl_%d.csv" % y, NFLV % y, fresh_h if y == nfl else None) for y in range(nfl - 4, nfl + 1)]
        return en.load_nfl(ps, cached("nfl_games.csv", GAMES, fresh_h))
    ps = [cached("nba_%d.csv" % y, NBAB % y, fresh_h if y == nba else None) for y in range(nba - 3, nba + 1)]
    return en.load_nba(ps)


# ---------- PrizePicks ----------
LEAGUE = {"NBA": 7, "NFL": 9}


def board(sport):
    d = json.loads(http("https://partner-api.prizepicks.com/projections?per_page=1000&single_stat=true&league_id=%d" % LEAGUE[sport]))
    inc = {(i["type"], i["id"]): i["attributes"] for i in d["included"]}
    legs, skipped, seen = [], {"goblin or demon": 0, "side not stated": 0, "whole-number line": 0, "combo or unmodelled stat": 0}, set()
    rel = lambda p, k: inc.get((k, ((p["relationships"].get(k) or {}).get("data") or {}).get("id")), {})
    now = dt.datetime.now(dt.timezone.utc)
    for p in d["data"]:
        a, pl = p["attributes"], rel(p, "new_player")
        if a.get("status") != "pre_game" or a.get("is_live") or dt.datetime.fromisoformat(a["start_time"]) <= now:
            continue
        if a.get("odds_type") != "standard":
            skipped["goblin or demon"] += 1; continue
        if pl.get("combo") or a["stat_type"] not in en.CFG[sport]["stats"]:
            skipped["combo or unmodelled stat"] += 1; continue
        if a.get("allowed_wager_types") not in ("under_or_over", "over"):
            skipped["side not stated"] += 1; continue
        if float(a["line_score"]) % 1 != .5:
            skipped["whole-number line"] += 1; continue
        t = ((rel(p, "game").get("metadata") or {}).get("game_info") or {}).get("teams") or {}
        try:
            away, home = t["away"]["abbreviation"], t["home"]["abbreviation"]
        except KeyError:
            continue
        name = pl.get("name") or pl.get("display_name")
        k = (name, a["stat_type"])
        if not name or pl.get("team") not in (home, away) or k in seen:
            continue
        seen.add(k)
        legs.append(dict(ppid=p["id"], name=name, team=pl["team"], city=pl.get("market") or "", nick=pl.get("team_name") or "", pos=pl.get("position") or "", stat=a["stat_type"],
                         line=float(a["line_score"]), under=a["allowed_wager_types"] == "under_or_over",
                         game="%s@%s" % (away, home), home=home, away=away, start=a["start_time"]))
    return legs, skipped


# ---------- markets ----------
SER = {"NBA": {"Points": "KXNBAPTS", "Rebounds": "KXNBAREB", "Assists": "KXNBAAST", "3-PT Made": "KXNBA3PT", "Pts+Rebs+Asts": "KXNBAPRA",
               "Pts+Rebs": "KXNBAPR", "Pts+Asts": "KXNBAPA", "Rebs+Asts": "KXNBARA", "Steals": "KXNBASTL", "Blocked Shots": "KXNBABLK"},
       "NFL": {"Pass Yards": "KXNFLPASSYDS", "Pass Attempts": "KXNFLPASSATT", "Pass Completions": "KXNFLPASSCOMP", "Pass TDs": "KXNFLPASSTDS",
               "INT": "KXNFLPASSINT", "Rush Yards": "KXNFLRSHYDS", "Rush Attempts": "KXNFLRSHATT", "Receiving Yards": "KXNFLRECYDS",
               "Receptions": "KXNFLREC", "Rush+Rec Yds": "KXNFLRRYDS"}}


def kalshi_markets(series):
    out, cur = [], ""
    for _ in range(5):
        d = json.loads(http("%s/markets?series_ticker=%s&status=open&limit=1000%s" % (KALSHI, series, "&cursor=" + urllib.parse.quote(cur) if cur else "")))
        out += d.get("markets", [])
        cur = d.get("cursor")
        time.sleep(.25)
        if not cur:
            break
    return out


def quote(m):
    b, a = float(m.get("yes_bid_dollars") or 0), float(m.get("yes_ask_dollars") or 0)
    return (b, a) if 0 < b < a < 1 else None


def median_of(pts):
    """pts: [(x, P(result > x))] -> x where the probability crosses 50%."""
    pts = sorted(pts)
    for (x0, p0), (x1, p1) in zip(pts, pts[1:]):
        if p0 >= .5 >= p1:
            return x0 if p0 == p1 else x0 + (x1 - x0) * (p0 - .5) / (p0 - p1)
    return None


def event_code(start, away, home):
    # Kalshi event tickers use the US Eastern date, which is what PrizePicks start times carry.
    return dt.datetime.fromisoformat(start).strftime("%y%b%d").upper() + away + home


def markets(sport, games):
    """games: {key: dict(start, away, home)}. Returns ladders, spreads, totals, notes."""
    code = {event_code(g["start"], g["away"], g["home"]): k for k, g in games.items()}
    lad, sp, tot, notes = {}, {}, {}, []
    pre = "KX" + sport
    for stat, ser in list(SER[sport].items()) + [("_spread", pre + "SPREAD"), ("_total", pre + "TOTAL")]:
        try:
            ms = kalshi_markets(ser)
        except Exception as e:
            notes.append("Kalshi %s unavailable (%s)" % (ser, str(e)[:80])); continue
        for m in ms:
            ev = m["event_ticker"].split("-", 1)[1]
            q = quote(m)
            if ev not in code or not q or m.get("floor_strike") is None:
                continue
            k, x, mid = code[ev], float(m["floor_strike"]), (q[0] + q[1]) / 2
            if stat == "_total":
                tot.setdefault(k, []).append((x, mid))
            elif stat == "_spread":
                t = re.sub(r"\d+$", "", m["ticker"].rsplit("-", 1)[1])
                if t == games[k]["home"]:
                    sp.setdefault(k, []).append((x, mid))
                elif t == games[k]["away"]:
                    sp.setdefault(k, []).append((-x, 1 - mid))
            else:
                lad.setdefault((k, en.norm_name(m["title"].split(":")[0]), stat), []).append(
                    dict(x=x, bid=q[0], ask=q[1], mid=mid, src="Kalshi", ticker=m["ticker"], event=m["event_ticker"]))
    if sport == "NFL":
        try:
            pm = {"receiving_yards": "Receiving Yards", "rushing_yards": "Rush Yards", "receptions": "Receptions", "passing_yards": "Pass Yards",
                  "passing_touchdowns": "Pass TDs"}
            ev = json.loads(http("https://gamma-api.polymarket.com/events?limit=100&closed=false&tag_slug=nfl&order=startTime&ascending=false"))
            byname = {}
            for l in games.values():
                for n in l["names"]:
                    byname[en.norm_name(n)] = l["key"]
            for m in (m for e in ev for m in e.get("markets", [])):
                n = en.norm_name((m.get("question") or "").split(":")[0])
                b, a = m.get("bestBid"), m.get("bestAsk")
                if m.get("sportsMarketType") in pm and n in byname and m.get("line") and b and a and 0 < b < a < 1:
                    lad.setdefault((byname[n], n, pm[m["sportsMarketType"]]), []).append(
                        dict(x=float(m["line"]), bid=b, ask=a, mid=(a + b) / 2, src="Polymarket"))
        except Exception as e:
            notes.append("Polymarket unavailable (%s)" % str(e)[:80])
    return lad, {k: median_of(v) for k, v in sp.items()}, {k: median_of(v) for k, v in tot.items()}, notes


def price(rungs, line):
    """Chance of going over `line` from a price ladder. Only interpolates between tight two-sided quotes."""
    est = []
    for src in ("Kalshi", "Polymarket"):
        r = sorted([q for q in rungs if q["src"] == src and q["ask"] - q["bid"] <= .12], key=lambda q: q["x"])
        for q in r:
            if q["x"] == line:
                est.append((q["mid"], q["ask"] - q["bid"], src)); break
        else:
            for a, b in zip(r, r[1:]):
                if a["x"] < line < b["x"] and a["mid"] >= b["mid"]:
                    t = (line - a["x"]) / (b["x"] - a["x"])
                    z = (1 - t) * en.ppf(a["mid"]) + t * en.ppf(b["mid"])
                    est.append((en._ND.cdf(float(z)), max(a["ask"] - a["bid"], b["ask"] - b["bid"]), src)); break
    if not est:
        return None
    w = np.array([1 / (e[1] + .01) for e in est])
    raw = float(w @ np.array([e[0] for e in est]) / w.sum())
    trust = 1.0 if min(e[1] for e in est) <= .05 else .6      # wide quotes are pulled toward 50%
    return dict(p=.5 + (raw - .5) * trust, raw=raw, width=min(e[1] for e in est), src=" + ".join(e[2] for e in est))


# ---------- Kalshi combo quotes (requests a price; there is deliberately no accept call anywhere) ----------
def kalshi_ready():
    return os.path.exists(KEYFILE)


def _signed(method, path, body=None):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    cfg = json.load(open(KEYFILE))
    key = serialization.load_pem_private_key(open(os.path.expanduser(cfg["private_key_path"]), "rb").read(), None)
    ts = str(int(time.time() * 1000))
    msg = (ts + method + urllib.parse.urlsplit(KALSHI + path).path).encode()
    sig = key.sign(msg) if isinstance(key, Ed25519PrivateKey) else key.sign(
        msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    b = http(KALSHI + path, body, {"KALSHI-ACCESS-KEY": cfg["key_id"], "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
                                   "KALSHI-ACCESS-TIMESTAMP": ts}, method)
    return json.loads(b) if b else {}


def combo_quote(legs, dollars=10, wait=6):
    """legs: [dict(ticker,event,side)]. Opens a quote request, reads maker prices, closes the request."""
    mk = _signed("POST", "/multivariate_event_collections/" + COMBO, dict(selected_markets=[
        dict(market_ticker=l["ticker"], event_ticker=l["event"], side=l["side"]) for l in legs]))["market_ticker"]
    rid = _signed("POST", "/communications/rfqs", dict(market_ticker=mk, rest_remainder=False, target_cost_dollars="%.2f" % dollars))["id"]
    best, n = None, 0
    try:
        end = time.time() + wait
        while time.time() < end:
            time.sleep(1)
            qs = _signed("GET", "/communications/quotes?rfq_user_filter=self&rfq_id=" + rid).get("quotes") or []
            asks = [1 - float(q["no_bid_dollars"]) for q in qs if q.get("status") == "open" and float(q.get("no_bid_dollars") or 0) > 0]
            if asks:
                best, n = min(asks), len(asks)
                if n >= 3:
                    break
    finally:
        _signed("DELETE", "/communications/rfqs/" + rid)
    return dict(price=best, quotes=n, market=mk)
