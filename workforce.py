"""Owner monitor. Separate organization snapshots and conversations, one SOUL identity."""

import json
import math
import os
import sqlite3
import time
import urllib.request
from contextlib import closing
from datetime import datetime
from pathlib import Path

from flask import Blueprint, jsonify, request
from report_feed import load_reports

TEAMS = ("CALITOY", "TAROSYN")
ROLES = {
    "STAMP": ["Growth", "Sales", "Outreach"],
    "COO": ["Operations", "Finance", "Staffing"],
    "MUSE": ["Creative", "Content", "Media"],
    "SOUL": ["Assurance", "Standards"],
    "CALQ": ["Engineering", "Research", "Infrastructure"],
}
METRICS = [
    "Revenue",
    "Operations",
    "New business",
    "Outreach",
    "Leads generated",
    "Contacted",
    "Called",
    "Sold",
]
ROOT = Path(os.environ.get("WORKFORCE_DIR", Path.home() / "shared/comms/workforce"))
DAY = 86400


def epoch(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d.timestamp() if d.tzinfo else None
    except (ValueError, AttributeError, OverflowError):
        return None


def health(agent, now, fresh=True):
    """Union confirmed work intervals against the preceding 24h at snapshot time."""
    pct = None
    if (
        fresh
        and agent.get("complete24h") is True
        and isinstance(agent.get("intervals"), list)
    ):
        spans = []
        for pair in agent["intervals"]:
            if not isinstance(pair, list) or len(pair) != 2:
                break
            a, b = map(epoch, pair)
            if a is None or b is None or b < a or b > now:
                break
            spans.append((a, b))
        else:
            cursor, seconds = now - DAY, 0
            for a, b in sorted(spans):
                seconds += max(0, b - max(cursor, a))
                cursor = max(cursor, b)
            pct = math.floor(seconds * 1000 / DAY) / 10
    color = (
        "unknown"
        if pct is None
        else "green" if pct >= 80 else "yellow" if pct >= 50 else "blue"
    )
    if fresh and agent.get("blocked"):
        color = (
            "orange"
            if agent.get("otherWorking") is True
            else "red" if agent.get("otherAssigned") is False else "pending"
        )
    return dict(percent=pct, color=color, duty=pct is not None and pct < 50)


def db():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(ROOT / "desk.sqlite")
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS log(
        id INTEGER PRIMARY KEY, team TEXT, chief TEXT, kind TEXT,
        body TEXT, stamp INTEGER, token TEXT UNIQUE)""")
    return con


def history(team, chief, limit=40):
    with closing(db()) as con:
        rows = con.execute(
            "SELECT id,kind,body,stamp,chief FROM log WHERE team=? AND chief=? ORDER BY id DESC LIMIT ?",
            (team, chief, limit),
        )
        return list(reversed([dict(r) for r in rows]))


def record(team, chief, kind, body, token=None):
    with closing(db()) as con, con:
        con.execute(
            "INSERT OR IGNORE INTO log(team,chief,kind,body,stamp,token) VALUES(?,?,?,?,?,?)",
            (team, chief, kind, body, int(time.time()), token),
        )


def source(team):
    try:
        data = json.loads((ROOT / (team + ".json")).read_text())
        if isinstance(data, dict) and data.get("team") == team:
            return data
    except (OSError, ValueError):
        pass
    return {}


def snapshot(team, now, reports):
    data = source(team)
    ts = epoch(data.get("ts"))
    fresh = ts is not None and 0 <= now - ts <= 5400
    chiefs = {}
    for role, departments in ROLES.items():
        identity = "Joseph Calitoy · SOUL" if role == "SOUL" else team + " / " + role
        info = data.get("chiefs", {}).get(role, {})
        chiefs[role] = dict(
            identity=identity,
            focus=info.get("focus"),
            **health(info, ts, fresh),
            blocked=info.get("blocked"),
            departments={},
            tasks=[],
            connected=bool(endpoint(team, role)),
        )
        for name in departments:
            dep = data.get("departments", {}).get(name, {})
            agents = [
                dict(
                    profile=a.get("profile"),
                    task=a.get("task"),
                    blocked=a.get("blocked"),
                    **health(a, ts, fresh),
                )
                for a in dep.get("agents", [])
            ]
            busy = sum(
                a["color"] in ("green", "orange") or (a["percent"] or 0) > 0
                for a in agents
            )
            measured = agents and all(a["percent"] is not None for a in agents)
            hot = bool(
                measured
                and dep.get("rosterComplete") is True
                and dep.get("demand") is True
                and all(a["color"] in ("yellow", "blue") for a in agents)
            )
            chiefs[role]["departments"][name] = dict(
                agents=agents,
                hot=hot,
                engagement=round(100 * busy / len(agents)) if measured else None,
                audit=dep.get("audit") if isinstance(dep.get("audit"), dict) else {},
            )
    tasks = []
    for item in data.get("tasks", []):
        if item.get("team", team) == team:
            tasks.append(dict(item, asof=data.get("ts")))
    for report in reports:
        for item in report.get("assignments", []) or []:
            if item.get("team", item.get("company", report.get("team"))) == team:
                tasks.append(dict(item, asof=report.get("ts")))
    for task in tasks:
        owner = str(task.get("chief") or task.get("owner")).upper()
        if owner in chiefs:
            chiefs[owner]["tasks"].append(task)
    return dict(
        team=team,
        ts=data.get("ts"),
        fresh=fresh,
        chiefs=chiefs,
        tasks=tasks,
        metrics={k: data.get("metrics", {}).get(k) or {} for k in METRICS},
        billing=data.get("billing"),
        operations=data.get("operations"),
        research=data.get("research", []),
        audits=[x for x in history(team, "AUDIT", 100)],
        requests=[x for x in history(team, "RESEARCH", 60)],
    )


def audit():
    """Daily evidence checks, separate from actual SOUL compliance decisions."""
    now = time.time()
    for team in TEAMS:
        view = snapshot(team, now, [])
        for role, chief in view["chiefs"].items():
            for name, dep in chief["departments"].items():
                findings = []
                if not view["fresh"]:
                    findings.append("Missing or stale snapshot")
                if dep["engagement"] is None:
                    findings.append("Incomplete hours")
                if not dep["audit"].get("url"):
                    findings.append("No SOUL evidence link")
                if any(a["blocked"] for a in dep["agents"]):
                    findings.append("Blocked work")
                record(
                    team,
                    "AUDIT",
                    "coverage",
                    name + " · " + (", ".join(findings) or "Evidence present"),
                    f"{team}/{name}/{int(now//DAY)}",
                )


def endpoint(team, role):
    key = f"CORE_{team}_{role}"
    url, token = os.getenv(key + "_URL", ""), os.getenv(key + "_TOKEN")
    if url.startswith("https://") and token:
        return url, token


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def ask(team, role, message, kind):
    target = "CALQ" if kind == "research" else role
    route = endpoint(team, target)
    if not route:
        return None
    context = snapshot(team, time.time(), load_reports(limit=1))
    body = dict(
        team=team,
        chief=target,
        requester=role,
        kind=kind,
        message=message,
        profile=context["chiefs"][role],
        asof=context["ts"],
        fresh=context["fresh"],
        history=history(team, role, 12),
        research=[x for x in context["research"] if x.get("chief") == role],
    )
    req = urllib.request.Request(
        route[0],
        json.dumps(body).encode(),
        {"Authorization": "Bearer " + route[1], "Content-Type": "application/json"},
    )
    with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as response:
        result = json.loads(response.read(65536))
    if (
        result.get("team") == team
        and result.get("chief") == target
        and isinstance(result.get("reply"), str)
    ):
        return result["reply"][:6000]


def routes(authed):
    bp = Blueprint("workforce", __name__, url_prefix="/api/workforce")

    @bp.before_request
    def protect():
        if not authed():
            return jsonify(error="Unauthorized"), 401
        if request.method == "POST" and (
            not request.is_json or request.headers.get("X-Monitor") != "owner"
        ):
            return jsonify(error="Invalid request"), 403

    @bp.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @bp.get("")
    def overview():
        reports = load_reports(limit=1)
        latest = reports[-1] if reports else {}
        teams = {}
        for team in TEAMS:
            try:
                teams[team] = snapshot(team, time.time(), reports)
            except (TypeError, AttributeError, ValueError, KeyError):
                teams[team] = None
        return jsonify(
            teams=teams,
            cycle=latest.get("cycle"),
            ts=latest.get("ts"),
            summary=latest.get("summary"),
            blockers=latest.get("blockers"),
            assignments=latest.get("assignments"),
        )

    @bp.route("/<team>/<role>", methods=["GET", "POST"])
    def terminal(team, role):
        if team not in TEAMS or role not in ROLES:
            return jsonify(error="Unknown profile"), 404
        if request.method == "POST":
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or not isinstance(data.get("message"), str):
                return jsonify(error="Invalid message"), 400
            msg, kind = data["message"].strip(), data.get("kind")
            if not 0 < len(msg) <= 2000 or kind not in ("chat", "research"):
                return jsonify(error="Invalid message"), 400
            try:
                reply = ask(team, role, msg, kind)
            except (OSError, ValueError, TypeError, AttributeError):
                reply = None
            record(team, role, kind, msg)
            if kind == "research":
                record(
                    team,
                    "RESEARCH",
                    role,
                    msg
                    + " · "
                    + ("Response received" if reply else "Delivery unconfirmed"),
                )
            record(
                team,
                role,
                ("Research" if kind == "research" else role) if reply else "Local only",
                reply
                or "Saved here. No confirmed delivery. Check the core64 route before retrying.",
            )
        return jsonify(messages=history(team, role))

    return bp


if __name__ == "__main__":
    audit()
