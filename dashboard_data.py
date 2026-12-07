"""Founder dashboard aggregation — read-only over the live files the 2-hour
accountability loop produces. Never writes. Every read is defensive so a missing
or malformed file degrades gracefully instead of 500-ing the page."""
import json
import os
import re
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
    PST = ZoneInfo("America/Los_Angeles")
except Exception:
    PST = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SHARED = "/home/ubuntu/shared/comms"
COMMS = "/home/ubuntu/comms"
BOARD_MD = os.path.join(APP_DIR, "board", "HOURLY_ACCOUNTABILITY.md")
BLOCKER_MD = os.path.join(APP_DIR, "OVH_WORKFORCE_BLOCKER.md")

DELIV_NAMES = {
    1: "Agent profiles — identity / role / memory",
    2: "Shared Command Hub (individual + group convos)",
    3: "GitHub issue pickup + task ownership",
    4: "Hourly accountability + auto-reassignment",
    5: "Founder dashboard (approvals / blockers / completed)",
    6: "C727 release prep (PRIORITY)",
}


def _load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _load_jsonl(path, limit=None):
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    if limit:
        return rows[-limit:]
    return rows


def _backlog():
    d = _load_json(os.path.join(SHARED, "workforce_backlog.json"), [])
    if isinstance(d, dict):
        d = d.get("items", [])
    return d if isinstance(d, list) else []


def _latest_report():
    rows = _load_jsonl(os.path.join(SHARED, "hourly_reports.jsonl"))
    return rows[-1] if rows else {}


def _receipts(limit=12):
    rows = _load_jsonl(os.path.join(COMMS, "calq_reports.jsonl"))
    out = []
    for d in rows:
        r = d.get("report", d) if isinstance(d, dict) else {}
        if r.get("type") == "receipt":
            out.append({
                "command_id": (r.get("command_id") or "")[:12],
                "outcome": r.get("outcome") or "unknown",
                "worker": r.get("worker") or "—",
                "completed_at": r.get("completed_at") or "",
                "answer": (r.get("answer") or "")[:160],
            })
    return list(reversed(out[-limit:]))


def _heartbeat_age_min(report):
    hb = report.get("hb_age_min")
    try:
        return round(float(hb), 1)
    except Exception:
        return None


def build():
    backlog = _backlog()
    report = _latest_report()

    # Deliverables derived from the live backlog, grouped by deliverable number.
    delivs = []
    overall_done = 0
    overall_total = 0
    for n in range(1, 7):
        items = [i for i in backlog if i.get("deliverable") == n]
        total = len(items)
        done = sum(1 for i in items if i.get("status") == "done")
        in_prog = sum(1 for i in items if i.get("status") in ("in_progress", "assigned"))
        blocked = sum(1 for i in items if i.get("status") == "blocked")
        overall_done += done
        overall_total += total
        if total and done == total:
            state = "done"
        elif blocked:
            state = "blocked"
        elif done or in_prog:
            state = "progress"
        else:
            state = "todo"
        delivs.append({
            "n": n, "name": DELIV_NAMES[n], "state": state,
            "done": done, "total": total, "in_prog": in_prog, "blocked": blocked,
            "items": items,
        })

    # Blockers — from the latest cycle plus the standing blocker file if present.
    blocker_file = None
    if os.path.exists(BLOCKER_MD):
        try:
            with open(BLOCKER_MD) as f:
                blocker_file = f.read()[:4000]
        except Exception:
            blocker_file = None

    completed = [i for i in backlog if i.get("status") == "done"]
    blocked_items = [i for i in backlog if i.get("status") == "blocked"]

    # new_blockers / unchanged_blockers arrive as lists of fingerprint strings.
    def _aslist(v):
        if isinstance(v, list):
            return v
        return []
    new_bl = _aslist(report.get("new_blockers"))
    unch_bl = _aslist(report.get("unchanged_blockers"))

    # Normalise reassignment owner keys (old_owner/new_owner in the live report).
    reassigns = []
    for r in (report.get("reassignments") or []):
        reassigns.append({
            "item_id": r.get("item_id"),
            "title": r.get("title"),
            "from_owner": r.get("old_owner") or r.get("from_owner") or "?",
            "to_owner": r.get("new_owner") or r.get("to_owner") or "?",
            "reason": r.get("reason") or "—",
        })

    # Approvals awaiting the founder — surfaced explicitly, honest about state.
    approvals = [
        {"what": "PR #13 — Schedule Guardian (Tarosyn-Production)",
         "detail": "Open & DRAFT. Needs you to undraft + CI green before Hermes can pick it up. No merge without your go.",
         "link": "https://github.com/JoS727/Tarosyn-Production/pull/13"},
        {"what": "Founder dashboard spec (issue #4)",
         "detail": "This dashboard. Review and tell me what to add/remove.",
         "link": "https://github.com/JoS727/calitoy-command/issues/4"},
    ]

    return {
        "report": report,
        "cycle": report.get("cycle"),
        "pst": report.get("pst"),
        "blocker_count": report.get("blocker_count", 0),
        "new_blockers": new_bl,
        "unchanged_blockers": unch_bl,
        "new_blocker_count": len(new_bl),
        "unchanged_blocker_count": len(unch_bl),
        "worker_responsive": report.get("worker_responsive"),
        "bridge_ok": report.get("bridge_ok"),
        "hb_age_min": _heartbeat_age_min(report),
        "assignments": report.get("assignments", []),
        "reassignments": reassigns,
        "delivs": delivs,
        "overall_done": overall_done,
        "overall_total": overall_total,
        "completed": completed,
        "blocked_items": blocked_items,
        "backlog": backlog,
        "receipts": _receipts(),
        "blocker_file": blocker_file,
        "approvals": approvals,
    }


# ---------------------------------------------------------------------------
# Unified activity feed — one reverse-chronological stream across every agent,
# repo and cycle, so the founder never has to jump between files to see who did
# what. Read-only, defensive, newest first.
# ---------------------------------------------------------------------------

def _parse_dt(s):
    """Best-effort parse of the mixed timestamp formats across our files."""
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _disp(dt):
    """Human time in PST for display."""
    if not dt:
        return ""
    try:
        local = dt.astimezone(PST) if PST else dt
        return local.strftime("%a %b %-d · %-I:%M %p PST")
    except Exception:
        return dt.isoformat()


def _ago(dt, now):
    if not dt:
        return ""
    secs = (now - dt).total_seconds()
    if secs < 0:
        return "now"
    m = int(secs // 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m}m ago"
    h = m // 60
    if h < 24:
        return f"{h}h ago"
    return f"{h // 24}d ago"


# Normalise many owner/worker spellings to a single short actor label.
def _actor(name):
    if not name:
        return "SYSTEM"
    n = str(name).strip()
    low = n.lower()
    if "ollama" in low or "tarosyn-staging" in low:
        return "OVH WORKER"
    if low in ("calq", "core", "coo"):
        return n.upper()
    if "hermes" in low:
        return "HERMES"
    if "muse" in low:
        return "MUSE"
    if "jev" in low:
        return "JEv"
    if "grok" in low:
        return "Grok"
    return n


def feed(limit=120):
    events = []
    now = datetime.now(timezone.utc)

    # 1) Hourly cycles -> assignments, reassignments, blockers
    for rec in _load_jsonl(os.path.join(SHARED, "hourly_reports.jsonl")):
        dt = _parse_dt(rec.get("ts"))
        cyc = rec.get("cycle")
        for a in (rec.get("assignments") or []):
            status = a.get("status") or ""
            done = "COMPLET" in status.upper()
            events.append({
                "dt": dt, "kind": "done" if done else "assign",
                "icon": "✅" if done else "🧭",
                "actor": _actor(a.get("owner")),
                "text": f"{a.get('title') or a.get('item_id')}" + (f" — {status}" if status else ""),
                "detail": a.get("evidence") or "",
                "link": _first_url(a.get("evidence")),
                "cycle": cyc,
            })
        for r in (rec.get("reassignments") or []):
            events.append({
                "dt": dt, "kind": "reassign", "icon": "🔄",
                "actor": _actor(r.get("new_owner") or r.get("to_owner")),
                "text": f"Reassigned: {r.get('title') or r.get('item_id')}",
                "detail": f"{_actor(r.get('old_owner') or r.get('from_owner'))} → "
                          f"{_actor(r.get('new_owner') or r.get('to_owner'))} · {r.get('reason') or ''}",
                "link": None, "cycle": cyc,
            })
        for b in (rec.get("new_blockers") or []):
            events.append({"dt": dt, "kind": "blocker", "icon": "🚨", "actor": "BLOCKER",
                           "text": f"New blocker: {b}", "detail": "", "link": None, "cycle": cyc})

    # 2) Worker receipts (command outcomes)
    for d in _load_jsonl(os.path.join(COMMS, "calq_reports.jsonl")):
        r = d.get("report", d) if isinstance(d, dict) else {}
        if r.get("type") != "receipt":
            continue
        dt = _parse_dt(r.get("completed_at")) or _parse_dt(d.get("received_at"))
        outcome = r.get("outcome") or "unknown"
        events.append({
            "dt": dt, "kind": "receipt",
            "icon": "🧾" if outcome == "success" else ("❌" if outcome in ("failure", "error") else "⏳"),
            "actor": _actor(r.get("worker")),
            "text": f"Receipt {outcome} · {(r.get('command_id') or '')[:12]}",
            "detail": (r.get("answer") or "")[:200],
            "link": None, "cycle": None,
        })

    # 3) Command Hub ledger (cycle summaries + commands sent)
    for d in _load_jsonl(os.path.join(APP_DIR, "board", "ledger.jsonl")):
        dt = _parse_dt(d.get("ts"))
        events.append({"dt": dt, "kind": "ledger", "icon": "📨", "actor": "HUB",
                       "text": d.get("title") or "Board entry",
                       "detail": (d.get("summary") or "")[:200], "link": None, "cycle": None})

    # Sort newest first; undated events sink to the bottom.
    events.sort(key=lambda e: (e["dt"] is not None, e["dt"] or datetime.min.replace(tzinfo=timezone.utc)),
                reverse=True)
    out = []
    for e in events[:limit]:
        out.append({**e, "when": _disp(e["dt"]), "ago": _ago(e["dt"], now)})
    return out


def _first_url(s):
    if not s:
        return None
    m = re.search(r"https?://\S+", str(s))
    return m.group(0).rstrip(").,") if m else None
