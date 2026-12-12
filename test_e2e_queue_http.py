"""Regression tests for the disposable HTTP queue E2E."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import e2e_queue_http
import queue_store as Q


class QueueHttpE2ETest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cc_queue_existing_")
        self.addCleanup(self.tmp.cleanup)
        self.paths = mock.patch.multiple(Q, QUEUE_DIR=self.tmp.name,
                                         DB_PATH=os.path.join(self.tmp.name, "queue.db"))
        self.paths.start()
        self.addCleanup(self.paths.stop)
        Q.init_db()
        task = Q.create_task("calitoy", "existing task", "existing-create")
        Q.transition("calitoy", task["queue_id"], "ready", "existing-transition")
        Q.emergency_stop("calitoy", True, "existing-stop")
        self.before = Q.board("calitoy")
        self.before.pop("generated_at")
        self.audit = Q.audit_history("calitoy")
        # Match the existing route tests' workaround for the missing area_detail module.
        stub = types.ModuleType("area_detail")
        self.modules = mock.patch.dict(sys.modules, {"area_detail": stub})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def assert_existing_queue_unchanged(self):
        board = Q.board("calitoy")
        board.pop("generated_at")
        self.assertEqual(board, self.before)
        self.assertEqual(Q.audit_history("calitoy"), self.audit)

    def test_runs_against_disposable_queue(self):
        e2e_queue_http.main()
        self.assert_existing_queue_unchanged()

    def test_failed_reorder_aborts_before_claim_or_stop(self):
        with mock.patch.object(Q, "reorder", side_effect=Q.Conflict("setup failed")), \
             mock.patch.object(Q, "claim") as claim, \
             mock.patch.object(Q, "emergency_stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "/api/queue/reorder returned 400"):
                e2e_queue_http.main()
            claim.assert_not_called()
            stop.assert_not_called()
        self.assert_existing_queue_unchanged()


if __name__ == "__main__":
    unittest.main()
