"""Turns the live board into ranked 6-leg slips."""
import datetime as dt, hashlib, itertools, threading, time
import numpy as np
import engine as en, sources as src

MODELS, LOCK, CTX = {}, threading.Lock(), {}


def model(sport, say=lambda s: None):
    with LOCK:
        m = MODELS.get(sport)
        if m and time.time() - m["at"] < 6 * 3600:
            return m
        say("Loading %s box scores (the first run downloads about 60 MB)" % sport)
        games = src.history(sport)
        say("Learning %s correlations from %d games" % (sport, len(games)))
        rows, state = en.build_rows(sport, games)
        byname = {}
        for pid, i in state.info.items():
            k = en.norm_name(i["name"])
            if k not in byname or i["date"] > state.info[byname[k]]["date"]:
                byname[k] = pid
        MODELS[sport] = dict(at=time.time(), fit=en.fit(sport, rows), state=state, byname=byname, games=len(rows), last=games[-1]["date"], hist=games)
        return MODELS[sport]


def joint(M, legs, ps, spread, n=60000, seed=7):
    st = en.CFG[M["sport"]]["stats"]
    P = [(l["role"], l["ishome"], st.index(l["stat"]), i) for i, l in enumerate(legs)]
    z, m, d = en.simulate(M, P, spread, n, seed)
    return en.hits(z, ps, [l["over"] for l in legs]), m, d


def story(sport, legs, H, m, d, spread, g):
    w = H.all(1)
    if w.sum() < 50:
        return "Mixed script", "Too few simulated wins to describe a clear script."
    b = en.CFG[sport]["blow"]
    base, win = float(np.mean(np.abs(m) >= b)), float(np.mean(np.abs(m[w]) >= b))
    dm, dt_ = float(m[w].mean() - m.mean()), float(d[w].mean() - d.mean())
    side = g["home"] if m[w].mean() > 0 else g["away"]
    tag = ("%s blowout" % side if win > base * 1.25 and abs(m[w].mean()) > 4 else "Shootout" if dt_ > 4 else "Low-scoring grind" if dt_ < -4
           else "%s control" % (g["home"] if dm > 0 else g["away"]) if abs(dm) > 3 else "Usage stack")
    return tag, ("When this slip wins, the total averages %+.0f points versus expected, %s, and a %d+ point margin happens %.0f%% of the time (normally %.0f%%)."
                 % (dt_, "%s wins by %.0f on average" % (side, abs(m[w].mean())) if abs(m[w].mean()) >= 1 else "the game is roughly even", b, 100 * win, 100 * base))


def finish(sport, M, parts, kind):
    """parts: [(legs, game)] simulated independently per game."""
    pj, tags, texts, legs, corr = 1.0, [], [], [], []
    rj, rp, rl, rok = 1.0, 1.0, [], True
    for q, (L, g) in enumerate(parts):
        ps = [l["p"] for l in L]
        H, m, d = joint(M, L, ps, g["spread"])
        pj *= H.all(1).mean()
        t, x = story(sport, L, H, m, d, g["spread"], g)
        tags.append(t); texts.append(x)
        corr.append(np.round(np.corrcoef(H.T.astype(float)), 2).tolist())
        K = [l for l in L if l.get("rung")]
        if K:
            rps = [l["rung"]["mid"] if l["over"] else 1 - l["rung"]["mid"] for l in K]
            rj *= joint(M, K, rps, g["spread"])[0].all(1).mean(); rp *= np.prod(rps); rl += K
        legs += L
    key = "|".join(sorted("%s %s %s %s %s" % (l["name"], l["stat"], l["line"], l["over"], l["start"][:10]) for l in legs))
    out = []
    for l in legs:
        e = {k: l[k] for k in ("ppid", "name", "team", "game", "start", "stat", "line", "over", "p", "priced", "psrc", "hist", "rolename", "pid")}
        e["rung"] = l.get("rung"); out.append(e)
    ind = float(np.prod([l["p"] for l in legs]))
    return dict(id=hashlib.sha1(key.encode()).hexdigest()[:12], sport=sport, kind=kind, games=[g["key"] for _, g in parts], start=min(l["start"] for l in legs),
                tag=" + ".join(tags), text=" ".join(texts) if len(parts) == 1 else " ".join("%s: %s" % (g["key"], x) for (_, g), x in zip(parts, texts)),
                legs=out, corr=corr, p=float(pj), indep=ind, lift=float(pj / ind), priced=sum(l["priced"] for l in legs),
                kalshi=dict(n=len(rl), model=float(rj), indep=float(rp)) if len(rl) >= 2 else None)


def scan(sport, say=lambda s: None):
    MM = model(sport, say)
    M, state = MM["fit"], MM["state"]
    say("Reading the PrizePicks board")
    legs, skipped = src.board(sport)
    games = {}
    for l in legs:
        g = games.setdefault(l["game"], dict(key=l["game"], home=l["home"], away=l["away"], start=l["start"], names=set()))
        g["names"].add(l["name"])
    say("Pricing legs on Kalshi and Polymarket")
    lad, sp, tot, notes = src.markets(sport, games) if games else ({}, {}, {}, [])
    ctx = {}
    unmatched, slips, halves, info, nomkt = set(), [], [], [], 0
    for gi, (k, g) in enumerate(sorted(games.items(), key=lambda q: q[1]["start"])):
        say("Simulating %s (%d of %d)" % (k, gi + 1, len(games)))
        L = [dict(l) for l in legs if l["game"] == k]
        roles = {}
        for tm in (g["home"], g["away"]):
            plist = []
            for n in {l["name"] for l in L if l["team"] == tm}:
                pid = MM["byname"].get(en.norm_name(n))
                if pid is None:
                    unmatched.add(n); continue
                f = state.form(pid)
                plist.append((pid, state.info[pid]["pos"], bool(f and f["start"] >= .5)))
            roles.update(state.roles(plist))
        g["spread"], g["total"], g["spread_src"] = sp.get(k), tot.get(k), "Kalshi"
        if g["spread"] is None:
            g["spread"], g["spread_src"] = 0.0, "no market, assumed even"
        C = []
        for l in L:
            pid = MM["byname"].get(en.norm_name(l["name"]))
            if pid not in roles:
                continue
            r, f = roles[pid]
            s = en.CFG[sport]["stats"].index(l["stat"])
            if not en.applicable(sport, r, s):
                continue
            rungs = lad.get((k, en.norm_name(l["name"]), l["stat"]), [])
            pr = src.price(rungs, l["line"])
            if not pr:
                nomkt += 1; continue    # every leg must be priced by another market
            po = pr["p"]
            hist = en.p_over(M, r, s, f["mu"][s], f["sd"][s], l["line"])
            if not .3 <= pr["raw"] <= .7:
                continue    # a line this far off is usually injury news or a bad match, not an edge
            kr = [q for q in rungs if q["src"] == "Kalshi" and q["ask"] - q["bid"] <= .12]
            rung = min(kr, key=lambda q: abs(q["x"] - l["line"])) if kr else None
            for over in ((True, False) if l["under"] else (True,)):
                C.append(dict(l, over=over, p=po if over else 1 - po, priced=True, psrc="%s, %.0f¢ wide" % (pr["src"], 100 * pr["width"]),
                              hist=hist if over else 1 - hist, role=r, rolename=en.CFG[sport]["roles"][r], ishome=l["team"] == g["home"], pid=pid, rung=rung))
        n_players = len({c["pid"] for c in C})
        info.append(dict(key=k, start=g["start"], ready=n_players >= 6 and len({c["team"] for c in C}) > 1, spread=g["spread"], total=g["total"], spread_src=g["spread_src"], props=len(C), players=n_players,
                         priced=sum(c["priced"] for c in C)))
        if n_players < 6 or len({c["team"] for c in C}) < 2:
            continue
        ctx[k] = dict(C=C, g=g, M=M, names={l["team"]: (l["city"], l["nick"]) for l in L})
        C = [c for c in C if c["p"] >= .44]
        st = en.CFG[sport]["stats"]
        # over and under of the same prop must share one latent draw
        props = {}
        for c in C:
            props.setdefault((c["pid"], c["stat"]), len(props))
        rep = {}
        for c in C:
            rep.setdefault(props[(c["pid"], c["stat"])], (c["role"], c["ishome"], st.index(c["stat"]), c["pid"]))
        z, m, d = en.simulate(M, [rep[i] for i in range(len(rep))], g["spread"], 8000, seed=gi)
        H = en.hits(z[:, [props[(c["pid"], c["stat"])] for c in C]], [c["p"] for c in C], [c["over"] for c in C])
        who = np.array([c["pid"] for c in C]); team = np.array([c["team"] for c in C])
        found = []
        for nm, w in [("best", None)] + list(en.scenario_weights(sport, m, d, g["spread"]).items()):
            if w is not None and w.sum() < 300:
                continue
            found += en.diverse(en.beam(H, who, team, width=50, weight=w), 3, 4 if w is None else 2)
        for s in en.diverse(list(dict.fromkeys(found)), 4, 10):
            slips.append(finish(sport, M, [([C[j] for j in s], g)], "Single game"))
        for s in en.diverse(en.beam(H, who, team, size=3, width=50, need_two=False), 1, 2):
            halves.append((float(H[:, list(s)].all(1).mean()), [C[j] for j in s], g))
    halves.sort(key=lambda h: -h[0])
    pairs = [(a, b) for a, b in itertools.combinations(halves[:10], 2) if a[2]["key"] != b[2]["key"] and len({c["team"] for c in a[1] + b[1]}) > 1]
    for a, b in sorted(pairs, key=lambda q: -q[0][0] * q[1][0])[:10]:
        slips.append(finish(sport, M, [(a[1], a[2]), (b[1], b[2])], "Two games, 3 + 3"))
    CTX[sport] = ctx
    slips.sort(key=lambda s: -s["p"])
    if nomkt:
        notes.append("%d props had no usable price on another market and were left out" % nomkt)
    if unmatched:
        notes.append("%d board players had no usable history and were left out" % len(unmatched))
    return dict(sport=sport, at=dt.datetime.now().astimezone().isoformat(timespec="seconds"), slips=slips, games=info, notes=notes, skipped=skipped,
                props=len(legs), history=dict(games=MM["games"], last=MM["last"]))
