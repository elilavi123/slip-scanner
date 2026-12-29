"""Every suggested slip is logged and later graded from box scores, so the model has a forward record."""
import datetime as dt, glob, json, os, shutil, sqlite3, threading
import engine as en, sources as src

DB = os.path.join(os.environ.get("DATA_DIR") or os.path.expanduser("~/.pp-correlation"), "log.db")      # outside the app folder, so updates keep it
os.makedirs(os.path.dirname(DB), exist_ok=True)
if not os.path.exists(DB):
    _old = glob.glob(os.path.join(os.path.dirname(src.HOME), "pp-correlation*", "data", "log.db"))
    if _old:
        shutil.copy2(max(_old, key=os.path.getmtime), DB)
_l = threading.Lock()


def con():
    c = sqlite3.connect(DB, timeout=20); c.row_factory = sqlite3.Row
    c.execute("""create table if not exists slips(id text primary key, at text, start text, sport text, p real, indep real, priced int, tag text, body text,
                 taken int default 0, stake real, mult real, prices text default '{}', result text, legs_won int, legs_played int, detail text)""")
    return c


def log(slips):
    with _l, con() as c:
        for s in slips:
            c.execute("insert or ignore into slips(id,at,start,sport,p,indep,priced,tag,body) values(?,?,?,?,?,?,?,?,?)",
                      (s["id"], dt.datetime.now().astimezone().isoformat(timespec="seconds"), s["start"], s["sport"], s["p"], s["indep"], s["priced"], s["tag"], json.dumps(s)))


def update(i, **kw):
    ok = {k: v for k, v in kw.items() if k in ("taken", "stake", "mult", "prices")}
    with _l, con() as c:
        for k, v in ok.items():
            c.execute("update slips set %s=? where id=?" % k, (v, i))


def saved(ids):
    with _l, con() as c:
        q = c.execute("select id,taken,stake,mult,prices from slips where id in (%s)" % ",".join("?" * len(ids)), ids).fetchall()
    return {r["id"]: dict(r, prices=json.loads(r["prices"])) for r in q}


def results(ids):
    ids = [str(i)[:12] for i in ids][:300]
    with _l, con() as c:
        q = c.execute("select id,result,legs_won,legs_played from slips where id in (%s)" % ",".join("?" * len(ids)), ids).fetchall()
    return {r["id"]: dict(result=r["result"], won=r["legs_won"], played=r["legs_played"]) for r in q}


def grade(sport, games):
    idx, done = {}, set()
    for g in games:
        done.add((g["date"], g["home"])); done.add((g["date"], g["away"]))
        for p in g["players"]:
            idx[(g["date"], str(p["pid"]))] = p["x"]
    st, n = en.CFG[sport]["stats"], 0
    with _l, con() as c:
        for r in c.execute("select id,body from slips where result is null and sport=?", (sport,)).fetchall():
            b, won, played, det, ready = json.loads(r["body"]), 0, 0, [], True
            for l in b["legs"]:
                d = l["start"][:10]
                if (d, l["team"]) not in done:
                    ready = False; break
                x = idx.get((d, str(l["pid"])))
                if x is None:
                    det.append(None); continue      # did not play: PrizePicks drops the leg
                v = float(x[st.index(l["stat"])]); ok = (v > l["line"]) == l["over"]
                played += 1; won += ok; det.append(v)
            if ready:
                res = "reduced" if played < 6 and won == played else "win" if won == played else "loss"
                c.execute("update slips set result=?,legs_won=?,legs_played=?,detail=? where id=?", (res, won, played, json.dumps(det), r["id"])); n += 1
    return n


def report():
    with _l, con() as c:
        R = [dict(r) for r in c.execute("select * from slips order by start desc, p desc").fetchall()]
    full = [r for r in R if r["result"] and r["legs_played"] == 6]
    mine = [r for r in R if r["taken"]]
    s = [r for r in mine if r["result"] in ("win", "loss") and r["stake"]]
    legs = sum(r["legs_played"] or 0 for r in full)
    out = []
    for r in mine + [r for r in R if not r["taken"]][:60]:
        b = json.loads(r["body"])
        out.append(dict(id=r["id"], start=r["start"], sport=r["sport"], tag=r["tag"], p=r["p"], taken=r["taken"], stake=r["stake"], mult=r["mult"], result=r["result"],
                        won=r["legs_won"], played=r["legs_played"], legs=["%s %s %s %s" % (l["name"], "more" if l["over"] else "less", l["line"], l["stat"]) for l in b["legs"]]))
    return dict(logged=len(R), graded=len(full), hit=sum(r["result"] == "win" for r in full), expected=sum(r["p"] for r in full), indep=sum(r["indep"] for r in full),
                leg_rate=sum(r["legs_won"] for r in full) / legs if legs else None, staked=sum(r["stake"] for r in s),
                returned=sum(r["stake"] * (r["mult"] or 37.5) for r in s if r["result"] == "win"), rows=out)
