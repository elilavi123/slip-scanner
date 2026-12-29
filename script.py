"""AI Game Script: read a script written in plain English, then find the slips that win when it happens."""
import json, os, re
import numpy as np
import engine as en, scanner

KEY = os.path.expanduser("~/.pp-correlation/anthropic.json")
MODEL = "claude-opus-5-6"
SYSTEM = """You turn a bettor's description of how a game will play out into settings for a simulation.
The simulation only knows the final margin, the final combined score and full-game player stats. It has no quarters or halves.
Rules:
- Pick the game being described. If the user named one, use it.
- winner: the team the script has winning, or "none" if the script doesn't say. margin_min and margin_max are the winning margin in points. A blowout is about 14+ in the NFL and 15+ in the NBA. A close game is at most 7. An early lead that is protected usually means a win by 7 or more. Use null for any limit the script doesn't imply.
- total_min and total_max are final combined points. Judge them against the market total you are given: a shootout is roughly 6+ above it (NFL) or 10+ above it (NBA), a defensive grind the same distance below. Use null when not implied.
- picks: only players the user names, or an unnamed role the user describes (for example "their running back"), matched to the player list. side is "more" or "less". Set stat only if the user points to one, using a stat listed for that player; otherwise "any". Never add picks the user did not describe: the simulation finds the rest.
- summary: one plain sentence restating the script as you understood it.
- notes: one short sentence for each part of the script the simulation cannot represent, such as timing within the game or an injury. Empty list if none."""


def games(sport):
    out = []
    for k, c in scanner.CTX.get(sport, {}).items():
        g, pl = c["g"], {}
        for q in c["C"]:
            pl.setdefault(q["name"], dict(name=q["name"], team=q["team"], role=q["rolename"], stats=[]))
            if q["stat"] not in pl[q["name"]]["stats"]:
                pl[q["name"]]["stats"].append(q["stat"])
        out.append(dict(key=k, home=g["home"], away=g["away"], spread=g["spread"], total=g["total"], start=g["start"],
                        teams={t: " ".join(n).strip() for t, n in c["names"].items()}, players=sorted(pl.values(), key=lambda p: (p["team"], p["name"]))))
    return out


def client():
    """The key saved in the app wins; otherwise the SDK looks for an environment key or an `ant auth login` sign-in."""
    import anthropic
    if os.path.exists(KEY):
        return anthropic.Anthropic(api_key=json.load(open(KEY))["key"], timeout=90)
    return anthropic.Anthropic(timeout=90)


def connected():
    if os.path.exists(KEY) or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    d = os.path.expanduser("~/.config/anthropic")
    return os.path.isdir(d) and any(f for _, _, fs in os.walk(d) for f in fs)


def save_key(k):
    k = (k or "").strip()
    if not k:
        if os.path.exists(KEY):
            os.remove(KEY)
        return
    if not re.fullmatch(r"sk-ant-[A-Za-z0-9_\-]{20,300}", k):
        raise ValueError("That doesn't look like a Claude API key. It should start with sk-ant-.")
    os.makedirs(os.path.dirname(KEY), exist_ok=True)
    with os.fdopen(os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"key": k}, f)


def read_ai(text, sport, G):
    import anthropic
    num = {"type": ["integer", "null"]}
    schema = {"type": "object", "additionalProperties": False, "required": ["game", "winner", "margin_min", "margin_max", "total_min", "total_max", "picks", "summary", "notes"],
              "properties": {"game": {"type": "string", "enum": [g["key"] for g in G]},
                             "winner": {"type": "string", "enum": sorted({t for g in G for t in (g["home"], g["away"])}) + ["none"]},
                             "margin_min": num, "margin_max": num, "total_min": num, "total_max": num,
                             "picks": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["player", "stat", "side"], "properties": {
                                 "player": {"type": "string"}, "stat": {"type": "string", "enum": en.CFG[sport]["stats"] + ["any"]}, "side": {"type": "string", "enum": ["more", "less"]}}}},
                             "summary": {"type": "string"}, "notes": {"type": "array", "items": {"type": "string"}}}}
    board = [dict(game=g["key"], teams=g["teams"], home=g["home"], market_total=g["total"] and round(g["total"], 1),
                  favorite=g["home"] if g["spread"] > 0 else g["away"], favored_by=round(abs(g["spread"]), 1), players=g["players"]) for g in G]
    try:
        r = client().messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": "Sport: %s\nGames and available players:\n%s\n\nMy game script:\n%s" % (sport, json.dumps(board), text)}],
            extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"}, extra_body={"fallbacks": "default"})
    except anthropic.AuthenticationError:
        raise RuntimeError("Claude rejected the API key. Check it and save it again.")
    except anthropic.RateLimitError:
        raise RuntimeError("Claude's rate limit was reached. Try again in a minute.")
    except anthropic.APIStatusError as e:
        raise RuntimeError("Claude returned an error (%s): %s" % (e.status_code, str(e)[:200]))
    except anthropic.APIConnectionError:
        raise RuntimeError("Couldn't reach Claude. Check your internet connection.")
    if r.stop_reason != "end_turn":
        raise RuntimeError("Claude didn't finish reading the script (%s). Try rewording it." % r.stop_reason)
    return json.loads("".join(b.text for b in r.content if b.type == "text"))


WIN = r"win|wins|winning|blow(?:s|ing)? out|blowout|rout|routs|crush|crushes|dominat\w+|destroy\w*|lead|leads|early lead|jump\w*|control\w*|cruise\w*|roll|rolls|beat|beats|run away|up big|pull away"
LOSE = r"lose|loses|losing|trail\w*|behind|collapse\w*|get blown out|down big|comeback attempt|chas\w+"
UP = r"over|more|big|huge|goes off|go off|explode\w*|smash\w*|feast\w*|monster|eat|eats|great|hot|a lot|heavy|pil\w+ up|light\w* up"
DOWN = r"under|less|struggl\w+|quiet|shut down|bad|poor|cold|limited|nothing|benched|sits|stuffed|contained|invisible"
STATW = [("INT", r"interception|\bints?\b|picked off|pick(?:s)? off|turn\w* it over"), ("Receptions", r"catches|receptions"), ("Receiving Yards", r"receiving|rec yards"),
         ("Rush Attempts", r"carries"), ("Rush Yards", r"rush\w*|on the ground"), ("Pass Attempts", r"pass attempts"), ("Pass TDs", r"passing touchdowns|pass tds?"), ("Pass Yards", r"passing|pass yards|throws? for"),
         ("Pts+Rebs+Asts", r"\bpra\b"), ("Rebounds", r"rebounds?|boards"), ("Assists", r"assists?|dimes"), ("3-PT Made", r"threes|3s|from three"), ("Points", r"points|scor\w+")]


def read_basic(text, sport, G):
    """Keyword reader used when Claude isn't connected."""
    t = " " + en.norm_name(text.replace(".", " . ").replace(",", " , ").replace("'s", " ")) + " "
    clauses = [" %s " % en.norm_name(c) for c in re.split(r"[.,;\n]|\band\b|\bwhile\b|\bbut\b", text.replace("'s", " ").lower())]

    def names(g, k):
        nm = en.norm_name(g["teams"].get(k, ""))
        return [w for w in {nm, nm.split()[-1] if nm else "", " ".join(nm.split()[:-1])} if len(w) > 2]
    lasts = {}
    for g in G:
        for p in g["players"]:
            lasts.setdefault(en.norm_name(p["name"]).split()[-1], set()).add(p["name"])

    def said(p, s):
        n = en.norm_name(p["name"])
        return " %s " % n in s or (len(lasts[n.split()[-1]]) == 1 and " %s " % n.split()[-1] in s)
    has = lambda ws, s: any(" %s " % w in s for w in ws)
    score = lambda g: sum(3 * has(names(g, k), t) for k in (g["home"], g["away"])) + sum(said(p, t) for p in g["players"])
    g = max(G, key=score)
    if len(G) > 1 and score(g) == 0:
        raise ValueError("Name a team or player from the scanned games, or choose the game first.")
    z = lambda rx, s: re.search(r"\b(?:%s)\b" % rx, s)
    out = dict(game=g["key"], winner="none", margin_min=None, margin_max=None, total_min=None, total_max=None, picks=[], notes=[])
    big = 14 if sport == "NFL" else 15
    for c in clauses:
        H, A = has(names(g, g["home"]), c), has(names(g, g["away"]), c)
        if H != A and out["winner"] == "none":
            me, other = (g["home"], g["away"]) if H else (g["away"], g["home"])
            out["winner"] = other if z(LOSE, c) else me if z(WIN, c) else "none"
        elif H and A and out["winner"] == "none" and (z(WIN, c) or z(LOSE, c)):
            pos = lambda k: min(c.find(" %s " % w) for w in names(g, k) if " %s " % w in c)
            me, other = (g["home"], g["away"]) if pos(g["home"]) < pos(g["away"]) else (g["away"], g["home"])
            out["winner"] = me if z(WIN, c) else other      # "Chiefs blow out the Chargers": the first team is the subject
        for p in g["players"]:
            if said(p, c) and p["name"] not in [q["player"] for q in out["picks"]]:
                st = next((s for s, rx in STATW if z(rx, c) and s in p["stats"]), "any")
                side = "less" if z(DOWN, c) else "more" if z(UP, c) or st == "INT" else None
                if side:
                    out["picks"].append(dict(player=p["name"], stat=st, side=side))
    fav = g["home"] if g["spread"] > 0 else g["away"]
    by = re.search(r"\bby (?:at least |over |more than )?(\d{1,2})\b", text.lower())
    if by and out["winner"] != "none":
        out["margin_min"] = int(by.group(1))
    elif z(r"blow\w* out|blowout|rout|routs|crush\w*|destroy\w*|dominat\w+|up big|run away|garbage time", t):
        out["margin_min"] = big
        if out["winner"] == "none":
            out["winner"] = fav; out["notes"].append("No clear winner was named, so the favorite was assumed.")
    elif z(r"close|tight|back and forth|down to the wire|overtime|one score|one possession", t):
        out["margin_max"] = 7
    elif out["winner"] != "none" and z(r"early lead|lead\w*|jump\w*|from behind|trail\w*|control\w*|run\w* the clock", t):
        out["margin_min"] = 7
    T, d = g["total"], 6 if sport == "NFL" else 10
    if T and z(r"shootout|high scoring|back and forth|fireworks|track meet|lots of points", t):
        out["total_min"] = round(T + d)
    elif T and z(r"defensive|low scoring|grind\w*|slugfest|ugly|sloppy", t):
        out["total_max"] = round(T - d)
    return out


def clean(spec, sport, G):
    g = next((q for q in G if q["key"] == spec.get("game")), None)
    if not g:
        raise ValueError("That game isn't in the current scan. Scan the board again.")
    n = lambda k, hi: None if spec.get(k) in (None, "") else int(max(0, min(hi, float(spec[k]))))
    P, picks, notes = {p["name"]: p for p in g["players"]}, [], [str(x)[:200] for x in (spec.get("notes") or [])][:6]
    for q in (spec.get("picks") or [])[:12]:
        p = P.get(q.get("player")) or next((v for k, v in P.items() if en.norm_name(k) == en.norm_name(q.get("player"))), None)
        if not p:
            notes.append("%s has no pick with a market price in this game, so they were left out." % str(q.get("player"))[:60]); continue
        st = q.get("stat") or "any"
        if st != "any" and st not in p["stats"]:
            notes.append("%s has no priced %s line, so any of their picks may be used." % (p["name"], st)); st = "any"
        if q.get("side") in ("more", "less") and p["name"] not in [x["player"] for x in picks] and len(picks) < 5:
            picks.append(dict(player=p["name"], stat=st, side=q["side"]))
    return dict(game=g["key"], winner=spec["winner"] if spec.get("winner") in (g["home"], g["away"]) else "none", margin_min=n("margin_min", 60), margin_max=n("margin_max", 60),
                total_min=n("total_min", 400), total_max=n("total_max", 400), picks=picks, summary=str(spec.get("summary") or "")[:400], notes=notes)


def read(text, sport, game=None, allow_ai=True):
    G = [g for g in games(sport) if game in (None, "", g["key"])]
    if not G:
        raise ValueError("Scan the %s board first." % sport)
    ai = allow_ai and connected()
    s = clean((read_ai if ai else read_basic)(text[:3000], sport, G), sport, G)
    s["source"] = "ai" if ai else "basic"
    if s["winner"] == "none" and not s["picks"] and all(s[k] is None for k in ("margin_min", "margin_max", "total_min", "total_max")):
        s["notes"].append("Nothing usable was found in that script. Set the fields below yourself, or reword it.")
    return s


def mask(spec, g, m, d):
    ok = np.ones(len(m), bool)
    w = m if spec["winner"] == g["home"] else -m if spec["winner"] == g["away"] else np.abs(m)
    if spec["winner"] != "none":
        ok &= w > 0
    if spec["margin_min"] is not None: ok &= w >= spec["margin_min"]
    if spec["margin_max"] is not None: ok &= w <= spec["margin_max"]
    if g["total"]:
        if spec["total_min"] is not None: ok &= g["total"] + d >= spec["total_min"]
        if spec["total_max"] is not None: ok &= g["total"] + d <= spec["total_max"]
    return ok


def find(sport, spec):
    c = scanner.CTX.get(sport, {}).get(spec["game"])
    if not c:
        raise ValueError("That game isn't in the current scan. Scan the board again.")
    g, M, st = c["g"], c["M"], en.CFG[sport]["stats"]
    if (spec["total_min"] is not None or spec["total_max"] is not None) and not g["total"]:
        raise ValueError("There is no market total for this game yet, so the total points limits can't be used.")
    req, C = [], c["C"]
    for q in spec["picks"]:
        fits = lambda x: x["over"] == (q["side"] == "more") and q["stat"] in ("any", x["stat"])
        C = [x for x in C if x["name"] != q["player"] or fits(x)]
        if not any(x["name"] == q["player"] for x in C):
            raise ValueError("PrizePicks doesn't offer %s %s on %s." % (q["side"], "" if q["stat"] == "any" else q["stat"], q["player"]))
    req = [np.array([x["name"] == q["player"] for x in C]) for q in spec["picks"]]
    props, rep = {}, []
    for x in C:
        if (x["pid"], x["stat"]) not in props:
            props[(x["pid"], x["stat"])] = len(rep); rep.append((x["role"], x["ishome"], st.index(x["stat"]), x["pid"]))
    z, m, d = en.simulate(M, rep, g["spread"], 60000, seed=3)
    ok = mask(spec, g, m, d)
    if ok.sum() < 600:
        raise ValueError("That script happens in only %.1f%% of simulated games, too few to search. Loosen the margin or total." % (100 * ok.mean()))
    H = en.hits(z[:, [props[(x["pid"], x["stat"])] for x in C]], [x["p"] for x in C], [x["over"] for x in C])[ok][:12000]
    who, team = np.array([x["pid"] for x in C]), np.array([x["team"] for x in C])
    out, any_ = [], ok.all()
    for s in en.diverse(en.beam(H, who, team, width=80, req=req), 4 if len(req) < 4 else 5, 6):
        legs = [C[j] for j in s]
        r = scanner.finish(sport, M, [(list(legs), g)], "Game script")
        J, m2, d2 = scanner.joint(M, legs, [x["p"] for x in legs], g["spread"], 150000, 11)
        k, w = mask(spec, g, m2, d2), J.all(1)
        r["script"] = dict(p=float(k.mean()), hit=float(w[k].mean()), miss=0.0 if any_ else float(w[~k].mean()), any=bool(any_))
        out.append(r)
    if not out:
        raise ValueError("No six-pick slip fits those picks. Remove one and try again.")
    return sorted(out, key=lambda r: -r["script"]["hit"])
