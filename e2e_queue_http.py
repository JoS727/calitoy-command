"""Real HTTP E2E against a disposable Monitor app and queue."""
import json
import os
import secrets
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def run_checks(base, access_code):
    opener = urllib.request.build_opener(NoRedirect())
    cookie = None
    csrf = None

    def call(path, data=None, expected=200):
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if data is not None:
            if path == "/login":
                body = urllib.parse.urlencode(data).encode()
            else:
                body = json.dumps(data).encode()
                headers.update({"Content-Type": "application/json", "X-CC-CSRF": csrf})
        else:
            body = None
        req = urllib.request.Request(base + path, data=body, headers=headers)
        try:
            response = opener.open(req, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result = response.read().decode()
            if response.status != expected:
                raise RuntimeError("%s returned %s: %s" % (path, response.status, result))
            return result, response.headers

    _, headers = call("/login", {"code": access_code}, expected=302)
    session = SimpleCookie()
    session.load(headers.get("Set-Cookie", ""))
    if "cc_session" not in session:
        raise RuntimeError("login did not set a session cookie")
    # The disposable server uses HTTP, so explicitly send its Secure session cookie.
    cookie = "cc_session=" + session["cc_session"].value
    body, _ = call("/api/queue?company=calitoy")
    board = json.loads(body)
    csrf = board["csrf"]
    if not csrf or board["tasks"]:
        raise RuntimeError("expected an empty disposable queue and a CSRF token")

    def post(path, payload):
        body, _ = call(path, payload)
        result = json.loads(body)
        if not result.get("ok"):
            raise RuntimeError("%s failed: %s" % (path, result))
        return result

    ids = []
    for i, (title, prio) in enumerate([("E2E alpha", "P1"), ("E2E beta", "P3"),
                                       ("E2E gamma", "P2")]):
        result = post("/api/queue/create", {"company": "calitoy", "title": title,
                      "priority_class": prio, "request_id": "e2e-c%d" % i})
        ids.append(result["task"]["queue_id"])

    for i, qid in enumerate(ids):
        current = json.loads(call("/api/queue?company=calitoy")[0])["tasks"]
        task = next(t for t in current if t["queue_id"] == qid)
        result = post("/api/queue/%s/transition" % qid,
                      {"company": "calitoy", "status": "ready", "expected_version": task["version"],
                       "request_id": "e2e-t%d" % i})
        if result["task"]["status"] != "ready":
            raise RuntimeError("transition did not move task to ready")

    order = list(reversed(ids))
    current_ready = json.loads(call("/api/queue?company=calitoy&status=ready")[0])["tasks"]
    versions = {t["queue_id"]: t["version"] for t in current_ready}
    result = post("/api/queue/reorder", {"company": "calitoy", "status": "ready",
                  "order": order, "expected_versions": versions, "request_id": "e2e-ro"})
    if result["result"]["order"] != order:
        raise RuntimeError("reorder returned an unexpected order")
    body, _ = call("/api/queue?company=calitoy&status=ready")
    if [task["queue_id"] for task in json.loads(body)["tasks"]] != order:
        raise RuntimeError("reorder did not persist")

    claim = {"company": "calitoy", "worker": "coo", "request_id": "e2e-claim"}
    task = post("/api/queue/claim", claim)["task"]
    if not task or task["queue_id"] not in ids:
        raise RuntimeError("claim did not return an E2E task")
    if task["status"] != "ready" or task.get("reservation_status") != "reserved-awaiting-ack":
        raise RuntimeError("claim exposed work as started before acknowledgement")
    if post("/api/queue/claim", claim)["task"] != task:
        raise RuntimeError("claim replay returned a different task")
    ack = post("/api/queue/%s/ack" % task["queue_id"],
               {"company": "calitoy", "worker": "coo", "request_id": "e2e-ack"})
    if ack["lease"]["acknowledged"] != 1:
        raise RuntimeError("worker acknowledgement was not persisted")

    result = post("/api/queue/stop", {"company": "calitoy", "stopped": True,
                  "request_id": "e2e-stop"})
    if not result["control"]["stopped"]:
        raise RuntimeError("queue did not stop")
    if post("/api/queue/claim", {"company": "calitoy", "worker": "coo",
            "request_id": "e2e-claim2"})["task"] is not None:
        raise RuntimeError("stopped queue returned a task")
    result = post("/api/queue/stop", {"company": "calitoy", "stopped": False,
                  "request_id": "e2e-resume"})
    if result["control"]["stopped"]:
        raise RuntimeError("queue did not resume")

    body, _ = call("/api/queue/%s/audit?company=calitoy" % ids[0])
    if not json.loads(body)["events"]:
        raise RuntimeError("missing audit events")
    body, _ = call("/monitor")
    if "/static/queue/queue.js" not in body:
        raise RuntimeError("monitor does not reference queue.js")
    call("/static/queue/queue.js")
    call("/api/board", expected=404)
    print("Disposable HTTP queue E2E passed")


def main():
    import queue_store
    from werkzeug.serving import make_server

    original_dir, original_db = queue_store.QUEUE_DIR, queue_store.DB_PATH
    try:
        with tempfile.TemporaryDirectory(prefix="cc_queue_e2e_") as tmp:
            queue_store.QUEUE_DIR = tmp
            queue_store.DB_PATH = os.path.join(tmp, "queue.db")
            # app imports queue_store and initializes it immediately.
            import app as app_mod

            original_auth = app_mod.OWNER_EMAIL, app_mod.ACCESS_CODE, app_mod._SIGN_KEY
            try:
                app_mod.OWNER_EMAIL = "e2e@example.invalid"
                app_mod.ACCESS_CODE = secrets.token_urlsafe(32)
                app_mod._SIGN_KEY = secrets.token_bytes(32)
                queue_store.init_db()

                def isolated_app(environ, start_response):
                    path = environ.get("PATH_INFO", "")
                    if (path in ("/login", "/monitor", "/static/queue/queue.js", "/api/queue")
                            or path.startswith("/api/queue/")):
                        return app_mod.app(environ, start_response)
                    start_response("404 Not Found", [("Content-Length", "0")])
                    return [b""]

                server = make_server("127.0.0.1", 0, isolated_app)
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    run_checks("http://127.0.0.1:%d" % server.server_port, app_mod.ACCESS_CODE)
                finally:
                    server.shutdown()
                    thread.join()
                    server.server_close()
            finally:
                app_mod.OWNER_EMAIL, app_mod.ACCESS_CODE, app_mod._SIGN_KEY = original_auth
    finally:
        queue_store.QUEUE_DIR, queue_store.DB_PATH = original_dir, original_db


if __name__ == "__main__":
    main()
