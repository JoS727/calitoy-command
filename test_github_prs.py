import os
import tempfile
import unittest
from unittest import mock

import github_prs as G


class GithubPRDeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="monitor_github_prs_")
        self.addCleanup(self.tmp.cleanup)
        self.db_patch = mock.patch.object(G, "_db_path", return_value=os.path.join(self.tmp.name, "reviews.db"))
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.cfg = {"GITHUB_PR_REPOS": "JoS727/calitoy-command"}
        self.pr = {"number": 25, "title": "Monitor PR desk", "html_url": "https://github.com/JoS727/calitoy-command/pull/25",
                   "state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean",
                   "head": {"sha": "abc123", "ref": "feature"}, "base": {"ref": "main"}}

    def test_auto_requests_review_once_per_head_sha(self):
        responses = [
            (200, [self.pr]),
            (201, {"state": "PENDING"}),
            (200, []),
            (200, {"check_runs": []}),
            (200, {"total_count": 0, "statuses": []}),
        ]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            first = G.list_pull_requests(self.cfg)
            self.assertEqual(first["pull_requests"][0]["copilot"]["state"], "pending")
            self.assertEqual(api.call_args_list[1].args[:2], ("POST", "/repos/JoS727/calitoy-command/pulls/25/copilot-code-review"))
        responses = [(200, [self.pr]), (200, []), (200, {"check_runs": []}), (200, {"total_count": 0, "statuses": []})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            second = G.list_pull_requests(self.cfg)
            self.assertEqual(second["pull_requests"][0]["copilot"]["state"], "pending")
            self.assertFalse(any(call.args[0] == "POST" for call in api.call_args_list))

    def test_new_head_sha_gets_new_review_request(self):
        G._save_review_record("JoS727/calitoy-command", 25, "oldsha", "complete", "old review")
        pr = dict(self.pr)
        pr["head"] = {"sha": "newsha", "ref": "feature"}
        responses = [(201, {"state": "PENDING"}), (200, []), (200, {"check_runs": []}), (200, {"total_count": 0, "statuses": []})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            G._summarize_pr("JoS727/calitoy-command", pr, auto_request=True)
            self.assertEqual(api.call_args_list[0].args[0], "POST")

    def test_merge_requires_completed_copilot_and_clean_checks(self):
        G._save_review_record("JoS727/calitoy-command", 25, "abc123", "pending", "waiting")
        responses = [(200, self.pr), (200, []), (200, {"check_runs": []}), (200, {"total_count": 0, "statuses": []})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            with self.assertRaisesRegex(RuntimeError, "Copilot review is pending"):
                G.merge_pull_request(self.cfg, "JoS727/calitoy-command", 25, "abc123")
            self.assertFalse(any(call.args[0] == "PUT" for call in api.call_args_list))

    def test_merge_requires_exact_head_sha(self):
        with mock.patch.object(G, "_call", return_value=(200, self.pr)) as api:
            with self.assertRaisesRegex(RuntimeError, "head changed"):
                G.merge_pull_request(self.cfg, "JoS727/calitoy-command", 25, "oldsha")
            self.assertEqual(api.call_count, 1)

    def test_merge_is_squash_and_pins_expected_sha(self):
        G._save_review_record("JoS727/calitoy-command", 25, "abc123", "pending", "waiting")
        import datetime
        submitted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).isoformat()
        reviews = [{"user": {"login": G.COPILOT_LOGIN}, "commit_id": "abc123",
                    "state": "COMMENTED", "submitted_at": submitted}]
        responses = [(200, self.pr), (200, reviews), (200, {"check_runs": []}),
                     (200, {"total_count": 0, "statuses": []}),
                     (200, {"merged": True, "sha": "merge123", "message": "merged"})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            result = G.merge_pull_request(self.cfg, "JoS727/calitoy-command", 25, "abc123")
            self.assertTrue(result["merged"])
            self.assertEqual(api.call_args_list[-1].args[0], "PUT")
            self.assertEqual(api.call_args_list[-1].args[2], {"merge_method": "squash", "sha": "abc123"})

    def test_legacy_commit_status_failure_blocks_merge(self):
        G._save_review_record("JoS727/calitoy-command", 25, "abc123", "pending", "waiting")
        import datetime
        submitted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).isoformat()
        reviews = [{"user": {"login": G.COPILOT_LOGIN}, "commit_id": "abc123",
                    "state": "COMMENTED", "submitted_at": submitted}]
        responses = [(200, self.pr), (200, reviews), (200, {"check_runs": []}),
                     (200, {"total_count": 1, "statuses": [{"context":"legacy-ci","state":"failure"}]})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            with self.assertRaisesRegex(RuntimeError, "Checks are failed"):
                G.merge_pull_request(self.cfg, "JoS727/calitoy-command", 25, "abc123")
            self.assertFalse(any(call.args[0] == "PUT" for call in api.call_args_list))

    def test_failed_checks_block_merge(self):
        G._save_review_record("JoS727/calitoy-command", 25, "abc123", "pending", "waiting")
        import datetime
        submitted = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).isoformat()
        reviews = [{"user": {"login": G.COPILOT_LOGIN}, "commit_id": "abc123",
                    "state": "COMMENTED", "submitted_at": submitted}]
        responses = [(200, self.pr), (200, reviews),
                     (200, {"check_runs": [{"name": "unit", "status": "completed", "conclusion": "failure"}]}),
                     (200, {"total_count": 0, "statuses": []})]
        with mock.patch.object(G, "_call", side_effect=responses) as api:
            with self.assertRaisesRegex(RuntimeError, "Checks are failed"):
                G.merge_pull_request(self.cfg, "JoS727/calitoy-command", 25, "abc123")
            self.assertFalse(any(call.args[0] == "PUT" for call in api.call_args_list))


if __name__ == "__main__":
    unittest.main()
