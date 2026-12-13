"""
Offline route tests for the Monitor queue API — Flask test client, no network.

Run:
    python3 -m unittest test_queue_api -v
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import queue_store as Q

_TMP = tempfile.mkdtemp(prefix="cc_queue_api_")
Q.QUEUE_DIR = _TMP
Q.DB_PATH = os.path.join(_TMP, "queue.db")
Q.init_db()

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
            current = Q.get_task("calitoy", qid)
            self._post("/api/queue/%s/transition" % qid,
                       {"status": "ready", "expected_version": current["version"],
                        "request_id": "api-tr%d" % i})
        ready = Q.list_tasks("calitoy", status="ready")
        r = self._post("/api/queue/reorder",
                       {"status": "ready", "order": list(reversed(ids)),
                        "expected_versions": {t["queue_id"]: t["version"] for t in ready},
                        "request_id": "api-ro"})
        self.assertEqual(r.status_code, 200)
        listing = self.client.get("/api/queue?company=calitoy&status=ready").get_json()
        self.assertEqual([t["queue_id"] for t in listing["tasks"]], list(reversed(ids)))

    def test_update_requires_observed_version(self):
        created = self._post("/api/queue/create", {"title": "versioned", "request_id": "versioned-create"})
        qid = created.get_json()["task"]["queue_id"]
        missing = self._post("/api/queue/%s/update" % qid,
                             {"title": "stale edit", "request_id": "versioned-update"})
        self.assertEqual(missing.status_code, 409)
        valid = self._post("/api/queue/%s/update" % qid,
                           {"title": "updated", "expected_version": created.get_json()["task"]["version"],
                            "request_id": "versioned-update-ok"})
        self.assertEqual(valid.status_code, 200)
        stale = self._post("/api/queue/%s/update" % qid,
                           {"title": "overwrite", "expected_version": created.get_json()["task"]["version"],
                            "request_id": "versioned-update-stale"})
        self.assertEqual(stale.status_code, 400)
        self.assertEqual(Q.get_task("calitoy", qid)["title"], "updated")

    def test_audit_endpoint(self):
        r = self._post("/api/queue/create", {"title": "aud", "request_id": "api-r3"})
        qid = r.get_json()["task"]["queue_id"]
        current = Q.get_task("calitoy", qid)
        self._post("/api/queue/%s/transition" % qid,
                   {"status": "ready", "expected_version": current["version"],
                    "request_id": "api-tr-aud"})
        ev = self.client.get("/api/queue/%s/audit?company=calitoy" % qid).get_json()["events"]
        self.assertIn("create", [e["action"] for e in ev])
        self.assertIn("transition", [e["action"] for e in ev])

    def test_claim_and_stop(self):
        r = self._post("/api/queue/create", {"title": "cl", "request_id": "api-r4"})
        qid = r.get_json()["task"]["queue_id"]
        current = Q.get_task("calitoy", qid)
        self._post("/api/queue/%s/transition" % qid,
                   {"status": "ready", "expected_version": current["version"],
                    "request_id": "api-tr-cl"})
        c = self._post("/api/queue/claim", {"worker": "coo", "request_id": "api-claim"}).get_json()
        self.assertEqual(c["task"]["queue_id"], qid)
        self.assertEqual(c["task"]["status"], "ready")
        ack = self._post("/api/queue/%s/ack" % qid,
                         {"worker": "coo", "request_id": "api-ack"}).get_json()
        self.assertEqual(ack["lease"]["acknowledged"], 1)
        self.assertEqual(Q.get_task("calitoy", qid)["status"], "in-progress")
        self._post("/api/queue/stop", {"stopped": True, "request_id": "api-stop"})
        self.assertTrue(self.client.get("/api/queue?company=calitoy").get_json()["stopped"])

    def test_github_pull_list_endpoint(self):
        with mock.patch.object(app_mod.github_prs, "list_pull_requests",
                               return_value={"pull_requests": [], "errors": [], "copilot_mode": "review-only"}):
            response = self.client.get("/api/github/pulls")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["copilot_mode"], "review-only")
        self.assertTrue(response.get_json()["csrf"])

    def test_github_copilot_review_is_review_only_and_head_pinned(self):
        payload = {"repo": "JoS727/calitoy-command", "number": 25, "head_sha": "abc123"}
        with mock.patch.object(app_mod.github_prs, "_call", return_value=(200, {
                "state": "open", "draft": False, "head": {"sha": "abc123"}})), \
             mock.patch.object(app_mod.github_prs, "request_copilot_review",
                               return_value={"state": "pending", "detail": "review requested"}) as review:
            response = self._post("/api/github/pulls/review", payload)
        self.assertEqual(response.status_code, 200)
        review.assert_called_once_with("JoS727/calitoy-command", 25, "abc123", force=True)

    def test_github_copilot_review_rejects_stale_head(self):
        payload = {"repo": "JoS727/calitoy-command", "number": 25, "head_sha": "oldsha"}
        with mock.patch.object(app_mod.github_prs, "_call", return_value=(200, {
                "state": "open", "draft": False, "head": {"sha": "newsha"}})), \
             mock.patch.object(app_mod.github_prs, "request_copilot_review") as review:
            response = self._post("/api/github/pulls/review", payload)
        self.assertEqual(response.status_code, 409)
        review.assert_not_called()

    def test_github_merge_requires_csrf_and_calls_guarded_merge(self):
        payload = {"repo": "JoS727/calitoy-command", "number": 25,
                   "head_sha": "abc123", "merge_method": "squash"}
        missing = self.client.post("/api/github/pulls/merge", json=payload)
        self.assertEqual(missing.status_code, 403)
        with mock.patch.object(app_mod.github_prs, "merge_pull_request",
                               return_value={"merged": True, "sha": "merge123", "message": "merged"}) as merge:
            response = self._post("/api/github/pulls/merge", payload)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["merge"]["merged"])
        merge.assert_called_once_with(app_mod.CFG, "JoS727/calitoy-command", 25, "abc123", "squash")

    def test_github_merge_rejects_unconfigured_repository(self):
        response = self._post("/api/github/pulls/merge", {"repo": "somewhere/else", "number": 1,
                              "head_sha": "abc123", "merge_method": "squash"})
        self.assertEqual(response.status_code, 400)

    def test_monitor_area_detail_routes_use_real_module(self):
        stats = self.client.get("/api/stats")
        self.assertEqual(stats.status_code, 200)
        self.assertIn("live", stats.get_json())
        area = self.client.get("/api/area/off_content")
        self.assertEqual(area.status_code, 200)
        self.assertEqual(area.get_json()["id"], "off_content")
        conversation = self.client.get("/api/area/off_content/conversation")
        self.assertEqual(conversation.status_code, 200)
        self.assertIn("thread", conversation.get_json())

    def test_unknown_company_rejected(self):
        r = self._post("/api/queue/create", {"company": "acme", "title": "x",
                                             "request_id": "api-r5"})
        self.assertEqual(r.status_code, 400)


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
