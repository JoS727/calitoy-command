import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask
import workforce as w


def iso(s):
    return dt.datetime.fromtimestamp(s, dt.timezone.utc).isoformat()


def worker(seconds):
    return dict(
        profile="reviewer",
        complete24h=True,
        intervals=[[iso(w.DAY - seconds), iso(w.DAY)]],
    )


class Desk(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(w, "ROOT", Path(folder.name)))
        self.enterContext(patch.object(w, "load_reports", return_value=[]))
        self.enterContext(patch.object(w, "endpoint", return_value=None))
        app = Flask(__name__)
        self.allowed = True
        app.register_blueprint(w.routes(lambda: self.allowed))
        self.client = app.test_client()

    def test_boundaries(self):
        for seconds, color in [
            (0, "blue"),
            (43199, "blue"),
            (43200, "yellow"),
            (69119, "yellow"),
            (69120, "green"),
            (86400, "green"),
        ]:
            self.assertEqual(w.health(worker(seconds), w.DAY)["color"], color)

    def test_overlap_and_stale(self):
        a = worker(43200)
        a["intervals"] += [[iso(58000), iso(60000)], [iso(-300), iso(0)]]
        self.assertEqual(w.health(a, w.DAY)["percent"], 50)
        self.assertIsNone(w.health(a, w.DAY, False)["percent"])
        self.assertIsNone(w.health({}, w.DAY)["percent"])

    def test_blockers(self):
        for expected, kwargs in [
            ("red", dict(otherAssigned=False)),
            ("orange", dict(otherWorking=True)),
            ("pending", {}),
        ]:
            self.assertEqual(
                w.health(dict(worker(86400), blocked="stop", **kwargs), w.DAY)["color"],
                expected,
            )

    def test_demand(self):
        for a, expected in [
            (worker(45000), True),
            (worker(75000), False),
            ({}, False),
            (dict(worker(0), blocked=True, otherAssigned=False), False),
        ]:
            dep = dict(rosterComplete=True, demand=True, agents=[a])
            with patch.object(
                w,
                "source",
                return_value=dict(ts=iso(w.DAY), departments={"Growth": dep}),
            ):
                v = w.snapshot("CALITOY", w.DAY, [])
                self.assertEqual(
                    v["chiefs"]["STAMP"]["departments"]["Growth"]["hot"], expected
                )

    def test_owner(self):
        self.allowed = False
        self.assertEqual(self.client.get("/api/workforce").status_code, 401)
        self.assertEqual(
            self.client.post("/api/workforce/CALITOY/SOUL").status_code, 401
        )

    def test_separate_memory(self):
        url = "/api/workforce/CALITOY/SOUL"
        body = dict(kind="chat", message="private")
        self.assertEqual(self.client.post(url, json=body).status_code, 403)
        self.client.post(url, json=body, headers={"X-Monitor": "owner"})
        self.assertIn(b"private", self.client.get(url).data)
        self.assertNotIn(
            b"private", self.client.get(url.replace("CALITOY", "TAROSYN")).data
        )
        self.assertNotIn(b"private", self.client.get(url.replace("SOUL", "COO")).data)

    def test_audit(self):
        w.audit()
        w.audit()
        self.assertEqual(
            len(w.history("CALITOY", "AUDIT")), sum(map(len, w.ROLES.values()))
        )

    def test_scope(self):
        r = [
            {
                "assignments": [
                    dict(team="TAROSYN", owner="MUSE", title="art"),
                    dict(title="missing"),
                ]
            }
        ]
        self.assertFalse(w.snapshot("CALITOY", 0, r)["tasks"])
        self.assertEqual(len(w.snapshot("TAROSYN", 0, r)["chiefs"]["MUSE"]["tasks"]), 1)
