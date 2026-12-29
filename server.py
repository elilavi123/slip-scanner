"""Local web app. Listens on this computer only."""
import collections, gzip, json, os, sys, threading, traceback, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time
import scanner, script, sources as src, tracker

PORT = int(os.environ.get("PORT", 8765))
WEB = os.path.join(src.HOME, "web", "index.html")
STATE = {s: dict(busy=False, step="", error=None, result=None) for s in ("NBA", "NFL")}
SCRIPTS, BOARD = collections.OrderedDict(), {}

# Public mode: one shared board refreshed on a timer, no shared bet log, no key entry, capped AI use.
PUBLIC = os.environ.get("PUBLIC") == "1"
EVERY = max(10, int(os.environ.get("SCAN_MINUTES", 15)))
AI_DAY, AI_VISITOR = int(os.environ.get("AI_DAILY_LIMIT", 100)), int(os.environ.get("AI_VISITOR_LIMIT", 5))
HEAVY, RL, USE = threading.BoundedSemaphore(2), threading.Lock(), {}


def allow(bucket, who, limit, window):
    """Fixed-window limit. Returns False once `who` has used up `limit` in this window."""
    w = int(time.time() // window)
    with RL:
        for k in [k for k in USE if k[2] < int(time.time() // k[3])]:
            del USE[k]
        if len(USE) > 50000:
            return False
        k = (bucket, who, w, window)
        USE[k] = USE.get(k, 0) + 1
        return USE[k] <= limit


def timer():
    while True:
        for s in STATE:
            STATE[s].update(busy=True, error=None, step="Starting")
            run(s)
        time.sleep(EVERY * 60)


def find_slip(i):
    return SCRIPTS.get(i) or next((s for S in STATE.values() if S["result"] for s in S["result"]["slips"] if s["id"] == i), None)


def pp_link(s):
    """PrizePicks entry link: ?projections=<id>-<o|u>-<line>,... Checked against the live board first."""
    t, legs = BOARD.get(s["sport"], (0, None))
    if time.time() - t > 45:
        legs = {l["ppid"]: l for l in src.board(s["sport"])[0]}
        BOARD[s["sport"]] = (time.time(), legs)
    bad = []
    for l in s["legs"]:
        now = legs.get(l["ppid"])
        if not now:
            new = next((q for q in legs.values() if q["name"] == l["name"] and q["stat"] == l["stat"]), None)
            bad.append("%s %s moved from %s to %s" % (l["name"], l["stat"], l["line"], new["line"]) if new else "%s %s is off the board" % (l["name"], l["stat"]))
        elif now["line"] != l["line"]:
            bad.append("%s %s moved from %s to %s" % (l["name"], l["stat"], l["line"], now["line"]))
    if bad:
        raise ValueError("This slip is out of date: " + "; ".join(bad) + ". Scan the board again.")
    return "https://app.prizepicks.com/?projections=" + ",".join("%s-%s-%g" % (l["ppid"], "o" if l["over"] else "u", l["line"]) for l in s["legs"])


def run(sport):
    S = STATE[sport]
    try:
        r = scanner.scan(sport, lambda t: S.update(step=t))
        tracker.log(r["slips"])
        tracker.grade(sport, scanner.MODELS[sport]["hist"])
        S["result"] = r
    except Exception as e:
        traceback.print_exc()
        S["error"] = str(e) or e.__class__.__name__
    S["busy"] = False


class H(BaseHTTPRequestHandler):
    timeout = 30

    def who(self):
        return (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()[:45]

    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        b = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        zip_ = len(b) > 2000 and "gzip" in self.headers.get("Accept-Encoding", "")
        if zip_:
            b = gzip.compress(b, 5)
        self.send_response(code)
        if zip_:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Type", ctype + "; charset=utf-8"); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)

    def ok(self):
        return PUBLIC or self.headers.get("Host", "") in ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT)

    def do_GET(self):
        if not self.ok():
            return self.send({"error": "bad host"}, 403)
        try:
            u = self.path.split("?")[0]
            if u == "/healthz":
                return self.send({"ok": True})
            if PUBLIC and not allow("get", self.who(), 120, 60):
                return self.send({"error": "Too many requests. Wait a minute."}, 429)
            if u == "/":
                return self.send(open(WEB, "rb").read(), ctype="text/html")
            if u.startswith("/api/state/") and u[11:] in STATE:
                S = dict(STATE[u[11:]])
                if PUBLIC:
                    S.update(public=True, every=EVERY, kalshi_key=False, error="The last refresh failed. Showing the previous one." if S["error"] else None)
                    return self.send(S)
                if S["result"]:
                    S["saved"] = tracker.saved([s["id"] for s in S["result"]["slips"]])
                mine = [i for i, s in list(SCRIPTS.items()) if s["sport"] == u[11:]][-200:]
                if mine:
                    S["saved"] = {**S.get("saved", {}), **tracker.saved(mine)}
                S["kalshi_key"] = src.kalshi_ready()
                return self.send(S)
            if u.startswith("/api/games/") and u[11:] in STATE:
                return self.send({"games": script.games(u[11:]), "ai": script.connected()})
            if u == "/api/log":
                r = tracker.report()
                if PUBLIC:
                    r["staked"] = r["returned"] = 0
                return self.send(r)
            if u == "/api/proof":
                return self.send(json.load(open(os.path.join(src.HOME, "data", "backtest.json"))))
            self.send({"error": "not found"}, 404)
        except Exception as e:
            traceback.print_exc(); self.send({"error": "Something went wrong." if PUBLIC else str(e)}, 500)

    def script(self, sp, d, text, ai):
        spec = script.clean(d["spec"], sp, script.games(sp)) if d.get("spec") else script.read(text, sp, d.get("game"), ai)
        out = {"spec": spec, "slips": [], "error": None}
        try:
            out["slips"] = script.find(sp, spec)
            for s in out["slips"]:
                SCRIPTS[s["id"]] = s
            while len(SCRIPTS) > 3000:
                SCRIPTS.popitem(last=False)
            if not PUBLIC:
                tracker.log(out["slips"])
                out["saved"] = tracker.saved([s["id"] for s in out["slips"]])
        except ValueError as e:
            out["error"] = str(e)
        return self.send(out)

    def do_POST(self):
        # The custom header stops other websites from posting here through the browser.
        if not self.ok() or self.headers.get("X-App") != "pp":
            return self.send({"error": "refused"}, 403)
        try:
            d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100000)) or b"{}")
            if PUBLIC:
                if self.path not in ("/api/open", "/api/script", "/api/results"):
                    return self.send({"error": "Not available on the public site."}, 403)
                if not allow("post", self.who(), 20, 60):
                    return self.send({"error": "Too many requests. Wait a minute."}, 429)
            if self.path == "/api/results":
                return self.send(tracker.results(d.get("ids") or []))
            if self.path == "/api/scan" and d.get("sport") in STATE:
                S = STATE[d["sport"]]
                if not S["busy"]:
                    S.update(busy=True, error=None, step="Starting")
                    threading.Thread(target=run, args=(d["sport"],), daemon=True).start()
                return self.send({"ok": True})
            if self.path == "/api/slip":
                kw = {}
                if "taken" in d: kw["taken"] = int(bool(d["taken"]))
                for k in ("stake", "mult"):
                    if k in d: kw[k] = None if d[k] in (None, "") else max(0.0, float(d[k]))
                if "prices" in d: kw["prices"] = json.dumps({k: float(v) for k, v in d["prices"].items() if k in ("Novig", "ProphetX", "Polymarket", "Kalshi") and v})
                tracker.update(str(d["id"]), **kw)
                return self.send({"ok": True})
            if self.path == "/api/open":
                s = find_slip(d.get("id"))
                return self.send({"url": pp_link(s)}) if s else self.send({"error": "Scan the board again first."}, 400)
            if self.path == "/api/aikey":
                script.save_key(d.get("key"))
                return self.send({"ai": script.connected()})
            if self.path == "/api/script" and d.get("sport") in STATE:
                sp = d["sport"]
                text, ai = str(d.get("text") or ""), True
                if PUBLIC and not d.get("spec"):
                    text = text[:1000]
                    ai = script.connected() and allow("ai", self.who(), AI_VISITOR, 86400) and allow("ai-all", "", AI_DAY, 86400)
                if not HEAVY.acquire(timeout=20):
                    return self.send({"error": "The site is busy. Try again in a few seconds."}, 503)
                try:
                    return self.script(sp, d, text, ai)
                finally:
                    HEAVY.release()
            if self.path == "/api/grade":
                n = 0
                for s in STATE:
                    if any(r["sport"] == s and not r["result"] for r in tracker.report()["rows"]):
                        n += tracker.grade(s, src.history(s, 1))
                return self.send({"graded": n})
            if self.path == "/api/kalshi":
                if not src.kalshi_ready():
                    return self.send({"error": "No Kalshi key is set up on this computer. See the README."}, 400)
                s = find_slip(d["id"])
                legs = [dict(ticker=l["rung"]["ticker"], event=l["rung"]["event"], side="yes" if l["over"] else "no") for l in (s or {"legs": []})["legs"] if l["rung"]]
                if len(legs) < 2:
                    return self.send({"error": "Fewer than two of these legs exist on Kalshi."}, 400)
                return self.send(src.combo_quote(legs))
            self.send({"error": "not found"}, 404)
        except ValueError as e:
            self.send({"error": str(e)}, 400)
        except Exception as e:
            traceback.print_exc(); self.send({"error": "Something went wrong. Try again." if PUBLIC else str(e)}, 500)


if __name__ == "__main__" and PUBLIC:
    threading.Thread(target=timer, daemon=True).start()
    print("Public site listening on port %d" % PORT, flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
elif __name__ == "__main__":
    url = "http://127.0.0.1:%d" % PORT
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print("PrizePicks correlation scanner is running at %s  (Ctrl+C to stop)" % url)
    if "--no-browser" not in sys.argv:
        threading.Timer(.6, webbrowser.open, (url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
