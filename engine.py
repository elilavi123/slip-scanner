"""Correlation engine: history -> role/stat factor model -> game simulation -> 6-leg search.

Each player-stat gets a latent score:  z = B . f(margin, total) + residual
B (game-script loadings) and residual correlations are learned per role from past box scores.
A leg's win chance always equals the probability passed in; the model only supplies how legs move together.
"""
import csv, math, re, unicodedata
from collections import defaultdict, deque
import numpy as np

ALIAS = {"SA": "SAS", "NY": "NYK", "GS": "GSW", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}
NFL_ALIAS = {"JAX": "JAC", "LAR": "LA"}

NBA_STATS = ["Points", "Rebounds", "Assists", "Pts+Rebs+Asts", "Pts+Rebs", "Pts+Asts", "Rebs+Asts", "3-PT Made",
             "3-PT Attempted", "FG Made", "FG Attempted", "Two Pointers Made", "Two Pointers Attempted",
             "Free Throws Made", "Free Throws Attempted", "Turnovers", "Steals", "Blocked Shots", "Blks+Stls",
             "Personal Fouls", "Fantasy Score"]
NBA_ROLES = ["Star guard/wing", "Star big", "Starting guard/wing", "Starting big", "Bench"]
NFL_STATS = ["Pass Yards", "Pass Attempts", "Pass Completions", "Pass TDs", "INT", "Pass+Rush Yds", "Rush Yards",
             "Rush Attempts", "Receiving Yards", "Receptions", "Rush+Rec Yds", "Fantasy Score"]
NFL_ROLES = ["QB", "RB1", "RB2", "WR1", "WR2", "WR3", "TE1"]
NFL_OK = {"QB": {0, 1, 2, 3, 4, 5, 6, 11}, "RB1": {6, 7, 8, 9, 10, 11}, "RB2": {6, 7, 8, 9, 10, 11}}
CFG = {
    "NBA": dict(stats=NBA_STATS, roles=NBA_ROLES, cut=12.0, msd=13.5, tsd=18.0, mingames=6, blow=15),
    "NFL": dict(stats=NFL_STATS, roles=NFL_ROLES, cut=8.0, msd=13.0, tsd=13.5, mingames=4, blow=14),
}


def norm_name(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", "", s.replace("-", " "))
    return " ".join(w for w in s.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def load_nba(paths):
    games = {}
    for p in paths:
        with open(p, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["season_type"] not in ("2", "3") or not r["minutes"] or _f(r["minutes"]) <= 0:
                    continue
                pts, reb, ast = _f(r["points"]), _f(r["rebounds"]), _f(r["assists"])
                fgm, fga = _f(r["field_goals_made"]), _f(r["field_goals_attempted"])
                t3m, t3a = _f(r["three_point_field_goals_made"]), _f(r["three_point_field_goals_attempted"])
                stl, blk, tov = _f(r["steals"]), _f(r["blocks"]), _f(r["turnovers"])
                x = [pts, reb, ast, pts + reb + ast, pts + reb, pts + ast, reb + ast, t3m, t3a, fgm, fga, fgm - t3m,
                     fga - t3a, _f(r["free_throws_made"]), _f(r["free_throws_attempted"]), tov, stl, blk, stl + blk,
                     _f(r["fouls"]), pts + 1.2 * reb + 1.5 * ast + 3 * (stl + blk) - tov]
                tm = ALIAS.get(r["team_abbreviation"], r["team_abbreviation"])
                op = ALIAS.get(r["opponent_team_abbreviation"], r["opponent_team_abbreviation"])
                home = r["home_away"] == "home"
                g = games.setdefault(r["game_id"], dict(
                    id=r["game_id"], date=r["game_date"], season=int(r["season"]), home=tm if home else op,
                    away=op if home else tm, spread=None, total=None, players=[]))
                ts, os_ = _f(r["team_score"]), _f(r["opponent_team_score"])
                g["hm"], g["tot"] = (ts - os_ if home else os_ - ts), ts + os_
                g["players"].append(dict(pid=r["athlete_id"], name=r["athlete_display_name"], team=tm,
                                         pos=r["athlete_position_abbreviation"], starter=r["starter"].lower() == "true",
                                         min=_f(r["minutes"]), x=np.array(x)))
    out = sorted(games.values(), key=lambda g: (g["date"], g["id"]))
    out = [g for g in out if len(g["players"]) >= 12 and g["tot"] > 100]
    # No free closing-line archive for NBA: use running team ratings as the pre-game expectation.
    off, tots, season = defaultdict(float), defaultdict(lambda: None), None
    lg = 228.0
    for g in out:
        if g["season"] != season:
            season = g["season"]
            for k in off:
                off[k] *= 0.6
        h, a = g["home"], g["away"]
        g["spread"] = off[h] - off[a] + 2.2
        th, ta = tots[h] or lg, tots[a] or lg
        g["total"] = th + ta - lg
        e = max(-20, min(20, g["hm"] - g["spread"]))
        off[h] += 0.05 * e
        off[a] -= 0.05 * e
        d = g["tot"] - g["total"]
        tots[h], tots[a] = th + 0.06 * d, ta + 0.06 * d
        lg += 0.01 * (g["tot"] - lg)
    return out


def load_nfl(paths, games_csv):
    sched = {}
    with open(games_csv, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            sched[r["game_id"]] = r
    games = {}
    for p in paths:
        with open(p, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                s = sched.get(r["game_id"])
                if r["position"] not in ("QB", "RB", "FB", "WR", "TE") or not s or not s["result"] or not s["spread_line"]:
                    continue
                g = lambda k: _f(r[k])
                py, ry, cy = g("passing_yards"), g("rushing_yards"), g("receiving_yards")
                fs = (.04 * py + 4 * g("passing_tds") - g("passing_interceptions") + .1 * (ry + cy) + 6 * (g("rushing_tds")
                      + g("receiving_tds")) + g("receptions") - g("rushing_fumbles_lost") - g("receiving_fumbles_lost")
                      - g("sack_fumbles_lost") + 2 * (g("passing_2pt_conversions") + g("rushing_2pt_conversions") + g("receiving_2pt_conversions")))
                x = [py, g("attempts"), g("completions"), g("passing_tds"), g("passing_interceptions"), py + ry, ry,
                     g("carries"), cy, g("receptions"), ry + cy, fs]
                gm = games.setdefault(r["game_id"], dict(
                    id=r["game_id"], date=s["gameday"], season=int(s["season"]), home=NFL_ALIAS.get(s["home_team"], s["home_team"]),
                    away=NFL_ALIAS.get(s["away_team"], s["away_team"]), spread=_f(s["spread_line"]), total=_f(s["total_line"]) or 44.0,
                    hm=_f(s["result"]), tot=_f(s["total"]), players=[]))
                gm["players"].append(dict(pid=r["player_id"], name=r["player_display_name"], team=NFL_ALIAS.get(r["team"], r["team"]),
                                          pos=r["position"], tgt=g("targets"), x=np.array(x)))
    return sorted(games.values(), key=lambda g: (g["date"], g["id"]))


class State:
    """Rolling pre-game form for every player (never sees the game being predicted)."""

    def __init__(self, sport):
        self.sport = sport
        self.h = defaultdict(lambda: deque(maxlen=20))
        self.info = {}

    def form(self, pid):
        d = self.h[pid]
        if len(d) < CFG[self.sport]["mingames"]:
            return None
        X = np.array([q[0] for q in d])
        w = 0.93 ** np.arange(len(X))[::-1]
        w /= w.sum()
        mu = w @ X
        sd = np.sqrt(w @ (X - mu) ** 2)
        return dict(mu=mu, sd=np.maximum(sd, 0.35 * np.sqrt(np.abs(mu)) + 0.25), med=np.median(X[-15:], axis=0),
                    use=float(w @ np.array([q[1] for q in d])), start=np.mean([q[2] for q in list(d)[-3:]]))

    def update(self, g):
        for p in g["players"]:
            use = p["min"] if self.sport == "NBA" else p["tgt"]
            self.h[p["pid"]].append((p["x"], use, p.get("starter", False)))
            self.info[p["pid"]] = dict(name=p["name"], team=p["team"], pos=p["pos"], date=g["date"])

    def roles(self, plist):
        """plist: [(pid,pos,starter)] for one team -> {pid:(role_index, form)}"""
        F = [(pid, pos, st, self.form(pid)) for pid, pos, st in plist]
        F = [q for q in F if q[3] is not None]
        out = {}
        if self.sport == "NBA":
            st = sorted([q for q in F if q[2] and q[3]["use"] >= 18], key=lambda q: -q[3]["mu"][0])
            for i, q in enumerate(st):
                big = q[1] in ("C", "PF", "F-C", "C-F", "F", "FC")
                out[q[0]] = ((0 if i < 2 else 2) + int(big), q[3])
            for q in F:
                if not q[2] and q[3]["use"] >= 12:
                    out[q[0]] = (4, q[3])
        else:
            def top(poss, key, names, floor):
                c = sorted([q for q in F if q[1] in poss and key(q) >= floor], key=lambda q: -key(q))
                for q, n in zip(c, names):
                    out[q[0]] = (NFL_ROLES.index(n), q[3])
            top(("QB",), lambda q: q[3]["mu"][1], ["QB"], 12)
            top(("RB", "FB"), lambda q: q[3]["mu"][7] + q[3]["use"], ["RB1", "RB2"], 4)
            top(("WR",), lambda q: q[3]["use"], ["WR1", "WR2", "WR3"], 2)
            top(("TE",), lambda q: q[3]["use"], ["TE1"], 2)
        return out


def feats(sport, m, dt):
    c = CFG[sport]
    m, dt = np.asarray(m, float), np.asarray(dt, float)
    return np.stack([m / c["msd"], np.maximum(0, m - c["cut"]) / c["msd"], np.maximum(0, -m - c["cut"]) / c["msd"],
                     dt / c["tsd"]], -1)


def build_rows(sport, games, state=None):
    state = state or State(sport)
    rows = []
    for g in games:
        rec = []
        for tm in (g["home"], g["away"]):
            pl = [p for p in g["players"] if p["team"] == tm]
            R = state.roles([(p["pid"], p["pos"], p.get("starter", False)) for p in pl])
            for p in pl:
                if p["pid"] in R:
                    r, f = R[p["pid"]]
                    rec.append(dict(pid=p["pid"], name=p["name"], team=tm, home=tm == g["home"], role=r, f=f, x=p["x"]))
        rows.append((g, rec))
        state.update(g)
    return rows, state


def applicable(sport, role, s):
    return True if sport == "NBA" else s in NFL_OK.get(NFL_ROLES[role], {8, 9, 11})


from statistics import NormalDist
_ND = NormalDist()
_grid = np.linspace(1e-5, 1 - 1e-5, 20001)
_ppf = np.array([_ND.inv_cdf(float(q)) for q in _grid])


def ppf(u):
    return np.interp(u, _grid, _ppf)


def fit(sport, rows, seed=0):
    c = CFG[sport]
    nr, ns = len(c["roles"]), len(c["stats"])
    rng = np.random.default_rng(seed)
    P = [(gi, q) for gi, (_, rec) in enumerate(rows) for q in rec]
    role = np.array([q["role"] for _, q in P])
    gix = np.array([gi for gi, _ in P])
    home = np.array([q["home"] for _, q in P])
    X = np.array([q["x"] for _, q in P])
    R = (X - np.array([q["f"]["mu"] for _, q in P])) / np.array([q["f"]["sd"] for _, q in P])
    R += rng.normal(0, 1e-3, R.shape)
    hm = np.array([g["hm"] for g, _ in rows])
    dt = np.array([g["tot"] - g["total"] for g, _ in rows])
    A = np.c_[np.ones(len(P)), feats(sport, np.where(home, hm[gix], -hm[gix]), dt[gix])]
    B, E = np.zeros((nr, ns, 4)), np.full(R.shape, np.nan)
    S = np.ones((nr, ns))
    RQ = np.zeros((nr, ns, 201))
    for r in range(nr):
        ix = np.where(role == r)[0]
        for s in range(ns):
            if not applicable(sport, r, s) or len(ix) < 150:
                continue
            v = R[ix, s]
            z = ppf((v.argsort().argsort() + .5) / len(v))
            b, *_ = np.linalg.lstsq(A[ix], z, rcond=None)
            e = z - A[ix] @ b
            B[r, s], S[r, s] = b[1:], e.std()
            E[ix, s] = e / e.std()
            RQ[r, s] = np.quantile(v, np.linspace(0, 1, 201))
    # residual correlation for every (role,stat) pair, teammates and opponents separately
    C, N = np.zeros((2, nr, ns, nr, ns)), np.zeros((2, nr, nr))
    E0 = np.nan_to_num(E)
    order = np.argsort(gix, kind="stable")
    cuts = np.flatnonzero(np.diff(gix[order])) + 1
    buckets = defaultdict(lambda: ([], []))
    for grp in np.split(order, cuts):
        for a in grp:
            for b in grp:
                if a != b:
                    k = buckets[(int(home[a] != home[b]), role[a], role[b])]
                    k[0].append(a); k[1].append(b)
    for (o, ra, rb), (ia, ib) in buckets.items():
        n = len(ia)
        C[o, ra, :, rb, :] = (E0[ia].T @ E0[ib]) / n * (n / (n + 400.0))
        N[o, ra, rb] = n
    return dict(sport=sport, B=B, S=S, C=C, N=N, RQ=RQ, dm=np.array([g["hm"] - g["spread"] for g, _ in rows]), dt=dt)


def p_over(model, role, s, mu, sd, line):
    """History-only chance of beating a line, from how past results scattered around each player's form."""
    q = model["RQ"][role, s]
    return float(np.clip(1 - np.interp((line - mu) / sd, q, np.linspace(0, 1, 201)), .02, .98)) if q[-1] > q[0] else .5


def simulate(model, players, spread, n=12000, seed=1):
    """players: [(role, is_home, stat_index)], one entry per candidate prop. Returns latent (n, k), home margin, total deviation."""
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(model["dm"]), n)
    m, dt = spread + model["dm"][pick], model["dt"][pick]
    Fh, Fa = feats(model["sport"], m, dt), feats(model["sport"], -m, dt)
    role = np.array([p[0] for p in players]); hm = np.array([p[1] for p in players]); st = np.array([p[2] for p in players])
    who = np.array([p[3] for p in players])
    B, S = model["B"][role, st], model["S"][role, st]
    K = model["C"][(hm[:, None] != hm[None, :]).astype(int), role[:, None], st[:, None], role[None, :], st[None, :]].copy()
    K[who[:, None] == who[None, :]] = 0  # one leg per player, so own-stat correlation is never used
    np.fill_diagonal(K, 1)
    w, V = np.linalg.eigh((K + K.T) / 2)
    L = V * np.sqrt(np.maximum(w, 1e-6))
    L /= np.linalg.norm(L, axis=1, keepdims=True)
    e = rng.standard_normal((n, len(w))).astype(np.float32) @ L.T.astype(np.float32)
    return np.where(hm, Fh @ B.T, Fa @ B.T) + e * S, m, dt


def hits(z, probs, over):
    """Threshold each latent column so that leg j wins exactly probs[j] of the time."""
    H = np.empty(z.shape, dtype=bool)
    for j, (p, o) in enumerate(zip(probs, over)):
        H[:, j] = z[:, j] > np.quantile(z[:, j], 1 - p) if o else z[:, j] <= np.quantile(z[:, j], p)
    return H


def beam(H, who, team, size=6, width=80, weight=None, need_two=True, req=()):
    """Beam search for the leg set with the highest joint hit rate in H."""
    T = H.astype(np.float32)
    W = T if weight is None else T * weight[:, None].astype(np.float32)
    k = H.shape[1]
    first = np.argsort(-W.sum(0))
    first = [j for j in first if not req or req[0][j]][:width * 3]
    sets = [(int(j),) for j in first]
    for d in range(1, size):
        M = np.stack([np.all(H[:, s], axis=1) for s in sets]).astype(np.float32)
        J = M @ W
        if d < len(req):          # picks the user insists on are placed first
            J[:, ~req[d]] = -1
        for i, s in enumerate(sets):
            J[i, np.isin(who, who[list(s)])] = -1
            if need_two and d == size - 1 and len(set(team[list(s)])) == 1:
                J[i, team == team[s[0]]] = -1
        seen, nxt = set(), []
        for q in np.argsort(-J, axis=None)[:width * 12]:
            i, j = divmod(int(q), k)
            if J[i, j] <= 0:
                break
            s = tuple(sorted(sets[i] + (j,)))
            if s not in seen:
                seen.add(s); nxt.append(s)
            if len(nxt) >= width:
                break
        sets = nxt
        if not sets:
            return []
    return sets


def diverse(sets, max_shared, limit):
    out = []
    for s in sets:
        if all(len(set(s) & set(t)) <= max_shared for t in out):
            out.append(s)
        if len(out) >= limit:
            break
    return out


def scenario_weights(sport, m, dt, spread):
    b = CFG[sport]["blow"]
    fav = m if spread >= 0 else -m
    hi, lo = np.quantile(dt, .7), np.quantile(dt, .3)
    return {"Favorite blowout": fav >= b, "Underdog upset": fav < 0, "Shootout": (dt >= hi) & (np.abs(m) <= b),
            "Low-scoring grind": dt <= lo}
