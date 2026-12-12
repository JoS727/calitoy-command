"""
Offline route tests for the Monitor queue API — Flask test client, no network.

Run:
    python3 -m unittest test_queue_api -v
"""
import os
import shutil
import tempfile
import unittest

import queue_store as Q

_TMP = tempfile.mkdtemp(prefix="cc_queue_api_")
Q.QUEUE_DIR = _TMP
Q.DB_PATH = os.path.join(_TMP, "queue.db")
Q.init_db()

# PRE-EXISTING DEFECT: app.py imports `area_detail`, which was never committed to this
# repository (git ls-files shows 0 matches), so a fresh clone cannot import app.py at all.
# This test-only stub keeps the queue routes testable without inventing a real module.
import sys  # noqa: E402
import types  # noqa: E402

if "area_detail" not in sys.modules:
    _stub = types.ModuleType("area_detail")
    _stub.stats_series = lambda *a, **k: {}
    _stub.area_summary = lambda *a, **k: {}
    _stub.area_conversation = lambda *a, **k: {}
    sys.modules["area_detail"] = _stub

import app as app_mod  # noqa: E402  (import after the store is redirected)


class QueueApiTest(unittest.TestCase):
    def setUp(self):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(Q.DB_PATH + suffix)
            except OSError:
                pass
        Q.init_db()
        self.client = app_mod.app.test_client()
        self.cookie = app_mod._make_session_cookie()
        self.client.set_cookie("cc_session", self.cookie)
        self.csrf = app_mod.hmac.new(
            app_mod._SIGN_KEY, ("csrf|" + self.cookie).encode(),
            app_mod.hashlib.sha256).hexdigest()[:32]

    def _post(self, path, payload):
        payload.setdefault("company", "calitoy")
        return self.client.post(path, json=payload, headers={"X-CC-CSRF": self.csrf})

    def test_unauthenticated_is_rejected(self):
        c = app_mod.app.test_client()
        self.assertEqual(c.get("/api/queue").status_code, 401)

    def test_missing_csrf_is_rejected(self):
        r = self.client.post("/api/queue/create", json={"company": "calitoy",
                                                        "title": "x", "request_id": "r1"})
        self.assertEqual(r.status_code, 403)

    def test_create_then_list(self):
        r = self._post("/api/queue/create", {"title": "api task", "request_id": "api-r1"})
        self.assertEqual(r.status_code, 200)
        qid = r.get_json()["task"]["queue_id"]
        listing = self.client.get("/api/queue?company=calitoy").get_json()
        self.assertIn(qid, [t["queue_id"] for t in listing["tasks"]])
        self.assertEqual(listing["counts"]["backlog"], 1)

    def test_create_is_idempotent(self):
        a = self._post("/api/queue/create", {"title": "dup", "request_id": "api-r2"}).get_json()
        b = self._post("/api/queue/create", {"title": "dup", "request_id": "api-r2"}).get_json()
        self.assertEqual(a["task"]["queue_id"], b["task"]["queue_id"])

    def test_transition_and_reorder(self):
        ids = []
        for i in range(3):
            r = self._post("/api/queue/create", {"title": "t%d" % i, "request_id": "api-c%d" % i})
            ids.append(r.get_json()["task"]["queue_id"])
        for i, qid in enumerate(ids):
            self._post("/api/queue/%s/transition" % qid,
                       {"status": "ready", "request_id": "api-tr%d" % i})
        r = self._post("/api/queue/reorder",
                       {"status": "ready", "order": list(reversed(ids)), "request_id": "api-ro"})
        self.assertEqual(r.status_code, 200)
        listing = self.client.get("/api/queue?company=calitoy&status=ready").get_json()
        self.assertEqual([t["queue_id"] for t in listing["tasks"]], list(reversed(ids)))

    def test_audit_endpoint(self):
        r = self._post("/api/queue/create", {"title": "aud", "request_id": "api-r3"})
        qid = r.get_json()["task"]["queue_id"]
        self._post("/api/queue/%s/transition" % qid,
                   {"status": "ready", "request_id": "api-tr-aud"})
        ev = self.client.get("/api/queue/%s/audit?company=calitoy" % qid).get_json()["events"]
        self.assertIn("create", [e["action"] for e in ev])
        self.assertIn("transition", [e["action"] for e in ev])

    def test_claim_and_stop(self):
        r = self._post("/api/queue/create", {"title": "cl", "request_id": "api-r4"})
        qid = r.get_json()["task"]["queue_id"]
        self._post("/api/queue/%s/transition" % qid,
                   {"status": "ready", "request_id": "api-tr-cl"})
        c = self._post("/api/queue/claim", {"worker": "coo", "request_id": "api-claim"}).get_json()
        self.assertEqual(c["task"]["queue_id"], qid)
        self._post("/api/queue/stop", {"stopped": True, "request_id": "api-stop"})
        self.assertTrue(self.client.get("/api/queue?company=calitoy").get_json()["stopped"])

    def test_unknown_company_rejected(self):
        r = self._post("/api/queue/create", {"company": "acme", "title": "x",
                                             "request_id": "api-r5"})
        self.assertEqual(r.status_code, 400)


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
