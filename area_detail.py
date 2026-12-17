"""Evidence-backed Monitor drill-downs built from the existing monitor sources.

This module deliberately reports only recorded hourly-report/board data. It does not
invent worker activity, utilization, conversations, or historical scores.
"""
import json
import os

import monitor_data
import board


def _reports(limit=24):
    return monitor_data._load_jsonl(
        monitor_data._p(monitor_data.SHARED, "comms", "hourly_reports.jsonl"), limit=limit)


def _read_jsonl(path, limit=100):
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except (ValueError, TypeError):
                    continue
    except OSError:
        return []
    return rows[-limit:]


def _node(node_id):
    graph = monitor_data.build()
    node = next((n for n in graph.get("nodes", []) if n.get("id") == node_id), None)
    if node is None:
        raise ValueError("unknown monitor area: %s" % node_id)
    return graph, node


def _belongs(assignment, node):
    """Use explicit source ownership fields only; do not infer activity round-robin."""
    ids = {node.get("id", ""), node.get("name", "")}
    for key in ("office_id", "office", "team", "department", "owner", "agent", "executor"):
        value = assignment.get(key)
        if value and str(value) in ids:
            return True
    return False


def _activity_for(node, assignments):
    if node.get("kind") in ("owner", "exec", "board", "ops"):
        return list(assignments)
    return [a for a in assignments if _belongs(a, node)]


def stats_series():
    """Current live KPIs plus historical points only where source records exist."""
    graph = monitor_data.build()
    reports = _reports(24)
    series = []
    definitions = (
        ("Assignments", lambda r: len(r.get("assignments") or []), "int"),
        ("Completed", lambda r: sum(1 for a in (r.get("assignments") or [])
                                     if "COMPLET" in str(a.get("status", "")).upper()), "int"),
        ("Heartbeat age (min)", lambda r: r.get("hb_age_min"), "float"),
    )
    for label, getter, fmt in definitions:
        points = []
        for r in reports:
            value = getter(r)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                points.append({"x": str(r.get("cycle") or r.get("ts") or len(points) + 1),
                               "y": value})
        series.append({"label": label, "fmt": fmt, "points": points})

    # Historical JEV is included only if the source report actually recorded it.
    jev_points = []
    for r in reports:
        value = r.get("jev_score", r.get("jev"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            jev_points.append({"x": str(r.get("cycle") or r.get("ts") or len(jev_points) + 1),
                               "y": value})
    if jev_points:
        series.insert(0, {"label": "JEV", "fmt": "int", "points": jev_points})

    return {
        "live": {
            "jev": graph.get("jev_score"),
            "cycle": graph.get("cycle"),
            "blocker_count": graph.get("blocker_count", 0),
            "hb_age_min": graph.get("hb_age_min"),
            "responsive": graph.get("responsive"),
            "pst": graph.get("pst", ""),
        },
        "series": series,
        "generated": graph.get("generated"),
        "source_reports": len(reports),
    }


def area_summary(node_id):
    graph, node = _node(node_id)
    reports = _reports(1)
    latest = reports[-1] if reports else {}
    assignments = latest.get("assignments") or []
    activity = _activity_for(node, assignments)
    children = [
        {"id": child["id"], "name": child["name"], "status": child.get("status", "idle"),
         "blocked": bool(child.get("blocked")), "load": child.get("speed", 0)}
        for child in graph.get("nodes", []) if node_id in (child.get("parents") or [])
    ]
    completed = sum(1 for a in activity
                    if "COMPLET" in str(a.get("status", "")).upper())
    headline = "%s is %s" % (node.get("name", node_id), node.get("status", "unknown"))
    if node.get("blocked"):
        headline += ": %s" % (node.get("blocker") or "blocker reported")
    if activity:
        note = "%d recorded assignment(s); %d marked complete in the latest report." % (
            len(activity), completed)
    elif assignments and node.get("kind") == "office":
        note = "The latest report has assignments but none explicitly mapped to this office."
    else:
        note = "No assignment records were recorded for this area in the latest report."
    return {
        "id": node_id,
        "name": node.get("name", node_id),
        "role": node.get("role", ""),
        "status": node.get("status", "unknown"),
        "blocked": bool(node.get("blocked")),
        "blocker": node.get("blocker", ""),
        "headline": headline,
        "cycle": latest.get("cycle"),
        "pst": latest.get("pst", ""),
        "health": {"jev": graph.get("jev_score"),
                   "blocker_count": graph.get("blocker_count", 0),
                   "completed": completed, "total": len(activity)},
        "children": children,
        "activity": activity[-30:],
        "activity_note": note,
        "source_timestamp": latest.get("ts"),
    }


def area_conversation(node_id):
    graph, node = _node(node_id)
    thread = []
    for report in reversed(_reports(24)):
        assignments = _activity_for(node, report.get("assignments") or [])
        if node.get("kind") in ("owner", "exec", "board", "ops") or assignments:
            thread.append({
                "cycle": report.get("cycle"),
                "pst": report.get("pst", report.get("ts", "")),
                "summary": report.get("summary", report.get("headline", "")),
                "assignments": assignments,
                "new_blockers": report.get("new_blockers") or [],
                "unchanged_blockers": report.get("unchanged_blockers") or [],
            })
    resolutions_path = os.path.join(board.ROOT, "board", "resolutions.jsonl")
    resolutions = _read_jsonl(resolutions_path, 100)
    ledger = board.read_ledger(200)
    if node.get("kind") in ("owner", "exec", "board", "ops"):
        dispatches = ledger
        area_resolutions = resolutions
    else:
        dispatches = [e for e in ledger if any(
            e.get(k) == node_id for k in ("area_id", "office_id", "team_id"))]
        area_resolutions = [e for e in resolutions if any(
            e.get(k) == node_id for k in ("area_id", "office_id", "team_id"))]
    dispatches = [e for e in dispatches if any(k in e for k in ("prompt", "results", "target"))]
    return {
        "id": node_id,
        "name": node.get("name", node_id),
        "thread": thread,
        "dispatches": dispatches[-30:],
        "resolutions": area_resolutions[-30:],
        "source_reports": len(thread),
        "generated": graph.get("generated"),
    }
