"""Out-of-sample test: fit on older seasons, build slips on later seasons, compare with what happened."""
import json, sys, time
import numpy as np
import engine as en

# Only stats that also trade on Kalshi, matching what the scanner is allowed to use.
USE = {"NBA": list(range(8)), "NFL": [0, 1, 2, 6, 7, 8, 9, 10]}


def run(sport, games, train, test, every=1, per_game=3, shard=(0, 1)):
    rows, _ = en.build_rows(sport, games)
    model = en.fit(sport, [r for r in rows if r[0]["season"] in train])
    T = [r for r in rows if r[0]["season"] in test and len(r[1]) >= 8][::every]
    out = []
    for gi, (g, rec) in enumerate(T):
        if gi % shard[1] != shard[0]:
            continue
        P, meta = [], []
        for w, q in enumerate(rec):
            for s in USE[sport]:
                if not en.applicable(sport, q["role"], s):
                    continue
                mu, sd = q["f"]["mu"][s], q["f"]["sd"][s]
                c = [np.floor(mu) + d for d in (-1.5, -.5, .5, 1.5)]
                pr = [en.p_over(model, q["role"], s, mu, sd, l) for l in c]
                j = int(np.argmin(np.abs(np.array(pr) - .5)))
                if c[j] > 0 and abs(pr[j] - .5) <= .04:   # keep only lines close to a true coin flip
                    P.append((q["role"], q["home"], s, w)); meta.append((q["x"][s] > c[j], pr[j], q["home"]))
        if len(P) < 12:
            continue
        z, m, dt = en.simulate(model, P, g["spread"], 6000, seed=gi)
        p = np.array([a[1] for a in meta])
        pp, ov = np.r_[p, 1 - p], np.r_[np.ones(len(p), bool), np.zeros(len(p), bool)]
        H = en.hits(np.c_[z, z], pp, ov)
        who = np.array([a[3] for a in P] * 2); team = np.array([a[2] for a in meta] * 2)
        act = np.array([a[0] for a in meta]); act = np.r_[act, ~act]
        z2, _, _ = en.simulate(model, P, g["spread"], 12000, seed=10 ** 6 + gi)   # fresh draws: no search bias
        H2 = en.hits(np.c_[z2, z2], pp, ov)
        for s in en.diverse(en.beam(H, who, team, width=40), 3, per_game):
            s = list(s)
            out.append((gi, float(H2[:, s].all(1).mean()), float(np.prod(pp[s])), bool(act[s].all()), float(act[s].mean()), int(act[s].sum())))
    return out


def summarize(out, sport, train, test, seed=0):
    a = np.array(out, float)
    ids = np.unique(a[:, 0]); by = [a[a[:, 0] == i] for i in ids]
    rng = np.random.default_rng(seed)
    bs = [np.concatenate([by[j] for j in rng.integers(0, len(by), len(by))])[:, 3].mean() for _ in range(2000)]
    q = np.quantile(a[:, 1], [0, 1 / 3, 2 / 3, 1]); bins = []
    for i in range(3):
        k = (a[:, 1] >= q[i]) & ((a[:, 1] < q[i + 1]) if i < 2 else (a[:, 1] <= q[i + 1]))
        bins.append(dict(n=int(k.sum()), pred=a[k, 1].mean(), actual=a[k, 3].mean()))
    leg = a[:, 4].mean()
    return dict(sport=sport, train=train, test=test, games=len(ids), slips=len(a), pred=a[:, 1].mean(), indep=a[:, 2].mean(),
                actual=a[:, 3].mean(), lo=float(np.quantile(bs, .025)), hi=float(np.quantile(bs, .975)), leg_rate=leg,
                indep_at_actual_leg=leg ** 6, dist=[int((a[:, 5] == i).sum()) for i in range(7)], bins=bins)
