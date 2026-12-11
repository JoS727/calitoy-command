"""Real HTTP E2E against the running Monitor app. Prints status codes and IDs only."""
import http.cookiejar
import json
import re
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:7099"
CFG = {}
for line in open("/Users/josephcalitoy/Abacus/cmd_repo/config.env"):
    m = re.match(r"^\s*([A-Z_]+)\s*=\s*(.*)$", line)
    if m:
        CFG[m.group(1)] = m.group(2).strip().strip('"').strip("'")

jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(path, data=None, headers=None, method=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(BASE + path, data=body, method=method or ("POST" if body else "GET"))
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with op.open(req, timeout=15) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


code, _ = call("/login", {"code": CFG.get("OWNER_ACCESS_CODE", "")})
print("login:", code)

# The session cookie is set with secure=True (correct behind Cloudflare/HTTPS), so a plain
# HTTP test client will not send it back. Install the same signed cookie directly.
import sys
sys.path.insert(0, "/Users/josephcalitoy/Abacus/cmd_repo")
import app as app_mod  # noqa: E402
jar.set_cookie(http.cookiejar.Cookie(
    0, "cc_session", app_mod._make_session_cookie(), None, False, "127.0.0.1", False, False,
    "/", True, False, None, True, None, None, {}))

code, body = call("/api/queue?company=calitoy")
print("queue GET:", code)
csrf = json.loads(body)["csrf"]
print("csrf present:", bool(csrf))

H = {"Content-Type": "application/json", "X-CC-CSRF": csrf}


def post(path, payload):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), method="POST")
    for k, v in H.items():
        req.add_header(k, v)
    try:
        with op.open(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


ids = []
for i, (title, prio) in enumerate([("E2E alpha", "P1"), ("E2E beta", "P3"), ("E2E gamma", "P2")]):
    s, j = post("/api/queue/create", {"company": "calitoy", "title": title,
                                      "priority_class": prio, "request_id": "e2e-c%d" % i})
    print("create %s: %s %s" % (title, s, j.get("task", {}).get("queue_id")))
    ids.append(j["task"]["queue_id"])

for i, qid in enumerate(ids):
    s, j = post("/api/queue/%s/transition" % qid,
                {"company": "calitoy", "status": "ready", "request_id": "e2e-t%d" % i})
    print("transition %s: %s -> %s" % (qid, s, j.get("task", {}).get("status")))

s, j = post("/api/queue/reorder", {"company": "calitoy", "status": "ready",
                                   "order": list(reversed(ids)), "request_id": "e2e-ro"})
print("reorder:", s, j.get("result", {}).get("order"))

s, body = call("/api/queue?company=calitoy&status=ready")
order = [t["queue_id"] for t in json.loads(body)["tasks"]]
print("lane order after reorder:", order)
print("order matches:", order == list(reversed(ids)))

s, j = post("/api/queue/claim", {"company": "calitoy", "worker": "coo",
                                 "request_id": "e2e-claim"})
print("claim:", s, j.get("task", {}).get("queue_id"), j.get("task", {}).get("status"))

s, j = post("/api/queue/claim", {"company": "calitoy", "worker": "coo",
                                 "request_id": "e2e-claim"})
print("claim replay idempotent:", s, j.get("task", {}).get("queue_id"))

s, j = post("/api/queue/stop", {"company": "calitoy", "stopped": True,
                                "request_id": "e2e-stop"})
print("stop:", s, j.get("control", {}).get("stopped"))
s, j = post("/api/queue/claim", {"company": "calitoy", "worker": "coo",
                                 "request_id": "e2e-claim2"})
print("claim while stopped (expect null):", s, j.get("task"))
s, j = post("/api/queue/stop", {"company": "calitoy", "stopped": False,
                                "request_id": "e2e-resume"})
print("resume:", s, j.get("control", {}).get("stopped"))

s, body = call("/api/queue/%s/audit?company=calitoy" % ids[0])
print("audit events:", s, len(json.loads(body)["events"]))

s, body = call("/monitor")
print("monitor page:", s, "queue.js referenced:", "/static/queue/queue.js" in body)
