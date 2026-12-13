import json
import os
import tempfile
import unittest
from unittest import mock

import area_detail
import monitor_data
import board


class AreaDetailTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="area_detail_")
        self.addCleanup(self.tmp.cleanup)
        self.shared = os.path.join(self.tmp.name, "shared")
        os.makedirs(os.path.join(self.shared, "comms"))
        self.report_path = os.path.join(self.shared, "comms", "hourly_reports.jsonl")
        report = {"ts": "2026-12-12T12:00:00Z", "cycle": 7, "pst": "12:00",
                  "worker_responsive": True, "hb_age_min": 4,
                  "assignments": [
                      {"title": "Write article", "office_id": "off_content", "status": "complete"},
                      {"title": "Unknown assignment", "owner": "external-worker", "status": "working"}],
                  "summary": "One content task completed.", "new_blockers": [],
                  "unchanged_blockers": []}
        with open(self.report_path, "w") as f:
            f.write(json.dumps(report) + "\n")
        with mock.patch.object(monitor_data, "SHARED", self.shared), \
             mock.patch.object(board, "LEDGER", os.path.join(self.tmp.name, "ledger.jsonl")):
            self.stats = area_detail.stats_series()
            self.area = area_detail.area_summary("off_content")
            self.thread = area_detail.area_conversation("off_content")

    def test_stats_use_recorded_live_and_series_data(self):
        self.assertEqual(self.stats["live"]["cycle"], 7)
        self.assertEqual(self.stats["source_reports"], 1)
        self.assertEqual(self.stats["series"][0]["points"][0]["y"], 2)

    def test_area_activity_uses_explicit_mapping(self):
        self.assertEqual([a["title"] for a in self.area["activity"]], ["Write article"])
        self.assertEqual(self.area["health"]["completed"], 1)

    def test_conversation_uses_real_report(self):
        self.assertEqual(len(self.thread["thread"]), 1)
        self.assertEqual(self.thread["thread"][0]["summary"], "One content task completed.")

    def test_unknown_area_rejected(self):
        with mock.patch.object(monitor_data, "SHARED", self.shared):
            with self.assertRaises(ValueError):
                area_detail.area_summary("not-a-node")


if __name__ == "__main__":
    unittest.main()
