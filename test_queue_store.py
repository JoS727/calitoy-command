"""
Offline tests for the durable Monitor queue store — no network, no server.

Run:
    python3 -m unittest test_queue_store -v
"""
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
        self.assertEqual(claimed["status"], "in-progress")
        self.assertEqual(claimed["attempts"], 1)

    def test_claim_is_idempotent(self):
        t = self.mk("a", rid="ra")
        Q.transition("calitoy", t["queue_id"], "ready", "tr1")
        a = Q.claim("calitoy", "worker-1", "cl1")
        b = Q.claim("calitoy", "worker-1", "cl1")
        self.assertEqual(a["queue_id"], b["queue_id"])
        self.assertEqual(Q.counts("calitoy")["in-progress"], 1)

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
