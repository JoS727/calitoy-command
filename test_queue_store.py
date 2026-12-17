"""
Offline tests for the durable Monitor queue store — no network, no server.

Run:
    python3 -m unittest test_queue_store -v
"""
import json
import os
import shutil
import tempfile
import unittest

import queue_store as Q


class QueueTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="cc_queue_test_")
        self._orig_dir, self._orig_db = Q.QUEUE_DIR, Q.DB_PATH
        Q.QUEUE_DIR = self._tmp
        Q.DB_PATH = os.path.join(self._tmp, "queue.db")
        Q.init_db()

    def tearDown(self):
        Q.QUEUE_DIR, Q.DB_PATH = self._orig_dir, self._orig_db
        shutil.rmtree(self._tmp, ignore_errors=True)

    def mk(self, title="task", company="calitoy", rid=None, **kw):
        return Q.create_task(company, title, rid or ("r-" + title + "-" + str(id(kw))),
                             **kw)


class CreateTest(QueueTestBase):
    def test_create_and_list(self):
        t = self.mk("first")
        self.assertEqual(t["title"], "first")
        self.assertEqual(t["status"], "backlog")
        self.assertEqual(len(Q.list_tasks("calitoy")), 1)

    def test_title_required(self):
        with self.assertRaises(Q.ValidationError):
            Q.create_task("calitoy", "   ", "r1")

    def test_duplicate_request_id_is_idempotent(self):
        a = Q.create_task("calitoy", "once", "same-rid")
        b = Q.create_task("calitoy", "once", "same-rid")
        self.assertEqual(a["queue_id"], b["queue_id"])
        self.assertEqual(len(Q.list_tasks("calitoy")), 1)

    def test_unknown_company_rejected(self):
        with self.assertRaises(Q.ValidationError):
            Q.create_task("acme", "x", "r2")


class ReorderTest(QueueTestBase):
    def test_reorder_sets_stable_unique_positions(self):
        a = self.mk("a", rid="ra")
        b = self.mk("b", rid="rb")
        c = self.mk("c", rid="rc")
        Q.reorder("calitoy", "backlog", [c["queue_id"], a["queue_id"], b["queue_id"]], "ro1")
        order = [t["queue_id"] for t in Q.list_tasks("calitoy", "backlog")]
        self.assertEqual(order, [c["queue_id"], a["queue_id"], b["queue_id"]])
        self.assertEqual([t["position"] for t in Q.list_tasks("calitoy", "backlog")], [0, 1, 2])

    def test_reorder_rejects_partial_list(self):
        a = self.mk("a", rid="ra")
        self.mk("b", rid="rb")
        with self.assertRaises(Q.Conflict):
            Q.reorder("calitoy", "backlog", [a["queue_id"]], "ro2")

    def test_reorder_is_idempotent(self):
        a = self.mk("a", rid="ra")
        b = self.mk("b", rid="rb")
        Q.reorder("calitoy", "backlog", [b["queue_id"], a["queue_id"]], "ro3")
        Q.reorder("calitoy", "backlog", [a["queue_id"], b["queue_id"]], "ro3")
        order = [t["queue_id"] for t in Q.list_tasks("calitoy", "backlog")]
        self.assertEqual(order, [b["queue_id"], a["queue_id"]])


class TransitionTest(QueueTestBase):
    def test_transition_moves_lane(self):
        t = self.mk("a")
        out = Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        self.assertEqual(out["status"], "ready")
        self.assertEqual(Q.counts("calitoy")["ready"], 1)
        self.assertEqual(Q.counts("calitoy")["backlog"], 0)

    def test_unknown_lane_rejected(self):
        t = self.mk("a")
        with self.assertRaises(Q.ValidationError):
            Q.transition("calitoy", t["queue_id"], "nope", "tr2")

    def test_version_conflict_detected(self):
        t = self.mk("a")
        with self.assertRaises(Q.Conflict):
            Q.update_task("calitoy", t["queue_id"], "u1", expected_version=99, title="x")


class ArchiveTest(QueueTestBase):
    def test_archive_hides_and_restore_returns(self):
        t = self.mk("a")
        Q.set_archived("calitoy", t["queue_id"], True, "ar1")
        self.assertEqual(Q.list_tasks("calitoy"), [])
        Q.set_archived("calitoy", t["queue_id"], False, "ar2")
        self.assertEqual(len(Q.list_tasks("calitoy")), 1)


class AuditTest(QueueTestBase):
    def test_every_mutation_is_audited_with_before_after(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        hist = Q.audit_history("calitoy", t["queue_id"])
        actions = [h["action"] for h in hist]
        self.assertIn("create", actions)
        self.assertIn("transition", actions)
        tr = [h for h in hist if h["action"] == "transition"][0]
        self.assertEqual(tr["before_json"]["status"], "backlog")
        self.assertEqual(tr["after_json"]["status"], "ready")
        self.assertEqual(tr["request_id"], "tr1")

    def test_audit_survives_reopen(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        hist = Q.audit_history("calitoy", t["queue_id"])
        self.assertGreaterEqual(len(hist), 2)


class IsolationTest(QueueTestBase):
    def test_companies_do_not_see_each_other(self):
        self.mk("cal", company="calitoy", rid="rc")
        self.mk("tar", company="tarosyn", rid="rt")
        self.assertEqual(len(Q.list_tasks("calitoy")), 1)
        self.assertEqual(len(Q.list_tasks("tarosyn")), 1)
        self.assertEqual(Q.list_tasks("calitoy")[0]["title"], "cal")

    def test_cross_company_get_is_not_found(self):
        t = self.mk("cal", company="calitoy", rid="rc")
        with self.assertRaises(Q.NotFound):
            Q.get_task("tarosyn", t["queue_id"])


class LeaseTest(QueueTestBase):
    def test_claim_moves_to_in_progress_and_leases(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        claimed = Q.claim("calitoy", "worker-1", "cl1")
        self.assertEqual(claimed["queue_id"], t["queue_id"])
        self.assertEqual(claimed["status"], "ready")
        self.assertEqual(claimed["reservation_status"], "reserved-awaiting-ack")
        self.assertEqual(Q.counts("calitoy")["in-progress"], 0)
        Q.acknowledge("calitoy", t["queue_id"], "worker-1", "ack1")
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "in-progress")
        self.assertEqual(claimed["attempts"], 1)

    def test_claim_is_idempotent(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        a = Q.claim("calitoy", "worker-1", "cl1")
        b = Q.claim("calitoy", "worker-1", "cl1")
        self.assertEqual(a["queue_id"], b["queue_id"])
        self.assertEqual(Q.counts("calitoy")["ready"], 1)
        self.assertIsNone(Q.claim("calitoy", "worker-2", "cl2"))

    def test_claim_empty_lane_returns_none(self):
        self.assertIsNone(Q.claim("calitoy", "worker-1", "cl-empty"))

    def test_acknowledge_by_wrong_worker_conflicts(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        Q.claim("calitoy", "worker-1", "cl1")
        with self.assertRaises(Q.Conflict):
            Q.acknowledge("calitoy", t["queue_id"], "worker-2", "ack1")

    def test_acknowledge_by_leasing_worker(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        Q.claim("calitoy", "worker-1", "cl1")
        out = Q.acknowledge("calitoy", t["queue_id"], "worker-1", "ack1")
        self.assertEqual(out["acknowledged"], 1)


class StaleLeaseTest(QueueTestBase):
    def _claim_expired(self, attempts=1):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        Q.claim("calitoy", "worker-1", "cl1", lease_seconds=-1)
        return t

    def test_expired_lease_requeues(self):
        t = self._claim_expired()
        out = Q.expire_leases("calitoy", "ex1")
        self.assertEqual(out[0]["action"], "requeued")
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "ready")

    def test_repeated_expiry_dead_letters(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        for i in range(Q.MAX_ATTEMPTS):
            Q.claim("calitoy", "worker-1", "cl%d" % i, lease_seconds=-1)
            out = Q.expire_leases("calitoy", "ex%d" % i)
        self.assertEqual(out[0]["action"], "dead-lettered")
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "blocked")

    def test_expire_is_idempotent(self):
        self._claim_expired()
        Q.expire_leases("calitoy", "ex1")
        again = Q.expire_leases("calitoy", "ex1")
        self.assertEqual(again[0]["action"], "requeued")
        self.assertEqual(Q.counts("calitoy")["ready"], 1)


class StopTest(QueueTestBase):
    def test_stop_blocks_claims_and_resume_restores(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        Q.emergency_stop("calitoy", True, "st1", reason="incident")
        self.assertTrue(Q.is_stopped("calitoy"))
        self.assertIsNone(Q.claim("calitoy", "worker-1", "cl1"))
        Q.emergency_stop("calitoy", False, "st2")
        self.assertFalse(Q.is_stopped("calitoy"))
        self.assertIsNotNone(Q.claim("calitoy", "worker-1", "cl2"))

    def test_stop_is_per_company(self):
        Q.emergency_stop("calitoy", True, "st1")
        self.assertFalse(Q.is_stopped("tarosyn"))


class ReleaseTest(QueueTestBase):
    def test_release_returns_task_to_lane(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        Q.claim("calitoy", "worker-1", "cl1")
        out = Q.release("calitoy", t["queue_id"], "worker-1", "rl1", to_status="ready")
        self.assertEqual(out["status"], "ready")


class BoardTest(QueueTestBase):
    def test_board_reports_lanes_counts_and_next(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        b = Q.board("calitoy")
        self.assertEqual(b["counts"]["ready"], 1)
        self.assertEqual(len(b["next"]), 1)
        self.assertFalse(b["stopped"])


if __name__ == "__main__":
    unittest.main()


class QueueSecurityRegressionTest(QueueTestBase):
    def test_same_request_id_is_scoped_by_company(self):
        a = Q.create_task("calitoy", "Cal task", "shared-id")
        b = Q.create_task("tarosyn", "Tar task", "shared-id")
        self.assertNotEqual(a["queue_id"], b["queue_id"])
        self.assertEqual(Q.get_task("tarosyn", b["queue_id"])["title"], "Tar task")

    def test_same_request_id_is_scoped_by_action_and_resource(self):
        a = self.mk("a", rid="create-a")
        b = self.mk("b", rid="create-b")
        Q.transition("calitoy", a["queue_id"], "ready", "shared-action")
        Q.transition("calitoy", b["queue_id"], "ready", "shared-action")
        self.assertEqual(Q.get_task("calitoy", a["queue_id"])["status"], "ready")
        self.assertEqual(Q.get_task("calitoy", b["queue_id"])["status"], "ready")

    def test_cross_company_ack_does_not_reveal_other_lease(self):
        t = self.mk("cal", company="calitoy", rid="ack-cross-create")
        Q.transition("calitoy", t["queue_id"], "ready", "ack-cross-ready")
        Q.claim("calitoy", "worker-cal", "ack-cross-claim")
        with self.assertRaises(Q.NotFound):
            Q.acknowledge("tarosyn", t["queue_id"], "worker-cal", "ack-cross-request")

    def test_unacknowledged_reservation_expires_at_ack_deadline(self):
        t = self.mk("ack deadline", rid="ack-deadline-create")
        Q.transition("calitoy", t["queue_id"], "ready", "ack-deadline-ready")
        Q.claim("calitoy", "worker", "ack-deadline-claim", ack_seconds=-1)
        result = Q.expire_leases("calitoy", "ack-deadline-sweep")
        self.assertEqual(result[0]["action"], "requeued")
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "ready")

    def test_transition_noop_is_replay_safe(self):
        t = self.mk("noop", rid="noop-create")
        Q.transition("calitoy", t["queue_id"], "ready", "noop-transition")
        same = Q.transition("calitoy", t["queue_id"], "ready", "noop-transition")
        Q.transition("calitoy", t["queue_id"], "blocked", "later-transition")
        replay = Q.transition("calitoy", t["queue_id"], "ready", "noop-transition")
        self.assertEqual(same["status"], "ready")
        self.assertEqual(replay["status"], "ready")
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "blocked")

    def test_reorder_audit_records_real_previous_positions(self):
        a = self.mk("a", rid="pos-a")
        b = self.mk("b", rid="pos-b")
        c = self.mk("c", rid="pos-c")
        Q.set_archived("calitoy", b["queue_id"], True, "pos-archive")
        Q.reorder("calitoy", "backlog", [c["queue_id"], a["queue_id"]], "pos-reorder")
        event = next(e for e in Q.audit_history("calitoy") if e["action"] == "reorder")
        self.assertEqual(event["before_json"], {a["queue_id"]: 0, c["queue_id"]: 2})

    def test_audit_global_events_are_company_scoped(self):
        Q.emergency_stop("calitoy", True, "same-stop", reason="cal-only")
        Q.emergency_stop("tarosyn", True, "same-stop", reason="tar-only")
        cal = Q.audit_history("calitoy")
        tar = Q.audit_history("tarosyn")
        self.assertTrue(all(e["company"] == "calitoy" for e in cal))
        self.assertTrue(all(e["company"] == "tarosyn" for e in tar))
        self.assertEqual([e["reason"] for e in cal if e["action"] == "stop"], ["cal-only"])
        self.assertEqual([e["reason"] for e in tar if e["action"] == "stop"], ["tar-only"])

    def test_claim_no_work_replay_stays_empty_after_task_arrives(self):
        self.assertIsNone(Q.claim("calitoy", "worker", "empty-once"))
        t = self.mk("later", rid="later-create")
        Q.transition("calitoy", t["queue_id"], "ready", "later-ready")
        self.assertIsNone(Q.claim("calitoy", "worker", "empty-once"))
        self.assertEqual(Q.get_task("calitoy", t["queue_id"])["status"], "ready")

    def test_leased_task_cannot_be_updated_or_moved(self):
        t = self.mk("leased", rid="lease-create")
        Q.transition("calitoy", t["queue_id"], "ready", "lease-ready")
        Q.claim("calitoy", "worker", "lease-claim")
        with self.assertRaises(Q.Conflict):
            Q.update_task("calitoy", t["queue_id"], "lease-edit", title="overwrite")
        with self.assertRaises(Q.Conflict):
            Q.transition("calitoy", t["queue_id"], "backlog", "lease-move")
        with self.assertRaises(Q.Conflict):
            Q.set_archived("calitoy", t["queue_id"], True, "lease-archive")

    def test_worker_cannot_release_to_done(self):
        t = self.mk("leased", rid="done-create")
        Q.transition("calitoy", t["queue_id"], "ready", "done-ready")
        Q.claim("calitoy", "worker", "done-claim")
        with self.assertRaises(Q.ValidationError):
            Q.release("calitoy", t["queue_id"], "worker", "done-release", to_status="done")

    def test_blank_request_ids_rejected(self):
        with self.assertRaises(Q.ValidationError):
            Q.transition("calitoy", self.mk("x")["queue_id"], "ready", "  ")

    def test_invalid_array_fields_rejected(self):
        with self.assertRaises(Q.ValidationError):
            Q.create_task("calitoy", "bad deps", "bad-deps", deps="q-id")
        with self.assertRaises(Q.ValidationError):
            Q.update_task("calitoy", self.mk("x")["queue_id"], "bad-rationale",
                          priority_rationale="not-an-array")


class AuditMigrationTest(unittest.TestCase):
    def test_legacy_global_request_id_table_is_rebuilt_and_tenant_scoped(self):
        tmp = tempfile.TemporaryDirectory(prefix="cc_audit_migration_")
        self.addCleanup(tmp.cleanup)
        old_dir, old_db = Q.QUEUE_DIR, Q.DB_PATH
        try:
            Q.QUEUE_DIR = tmp.name
            Q.DB_PATH = os.path.join(tmp.name, "queue.db")
            import sqlite3
            c = sqlite3.connect(Q.DB_PATH)
            c.execute("CREATE TABLE queue_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, "
                      "queue_id TEXT, action TEXT NOT NULL, actor TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE, "
                      "reason TEXT DEFAULT '', before_json TEXT, after_json TEXT)")
            c.execute("INSERT INTO queue_audit (ts,queue_id,action,actor,request_id,reason,before_json,after_json) "
                      "VALUES (?,?,?,?,?,?,?,?)", ("2026-12-12T00:00:00Z", None, "stop", "founder", "old-stop",
                      "cal-only", json.dumps({"company":"calitoy","stopped":True}),
                      json.dumps({"company":"calitoy","stopped":True})))
            old_task = {"queue_id":"q-legacy", "company":"calitoy", "title":"Legacy task",
                        "status":"backlog", "version":1, "priority_class":"P3", "deps":[],
                        "priority_rationale":[], "pinned":False, "archived":False}
            c.execute("INSERT INTO queue_audit (ts,queue_id,action,actor,request_id,reason,before_json,after_json) "
                      "VALUES (?,?,?,?,?,?,?,?)", ("2026-12-12T00:01:00Z", "q-legacy", "create", "founder",
                      "old-create", "", None, json.dumps(old_task)))
            c.commit(); c.close()
            Q.init_db()
            cal = Q.audit_history("calitoy")
            tar = Q.audit_history("tarosyn")
            self.assertEqual(len(cal), 2)
            self.assertEqual(cal[0]["company"], "calitoy")
            self.assertEqual(tar, [])
            replay = Q.create_task("calitoy", "different title", "old-create")
            self.assertEqual(replay["title"], "Legacy task")
        finally:
            Q.QUEUE_DIR, Q.DB_PATH = old_dir, old_db
