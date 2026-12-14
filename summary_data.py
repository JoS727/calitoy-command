"""
summary_data.py — Day / Week / Hourly activity summaries for the Agent Monitor.

Read-only aggregation over existing logs. No new deps. Fail-safe: any missing
file just contributes zeros. Optional 1-sentence natural-language headline via
the VM LLM (skipped silently on any error).

Sources:
  ~/shared/comms/hourly_reports.jsonl  per-cycle accountability snapshots
  board/ledger.jsonl                    {ts,title,summary} board notes
  board/resolutions.jsonl               blocker resolutions (may not exist)
  ~/comms/calq_reports.jsonl            worker heartbeats (up/down + last-seen)
  ~/twitter_scanner/{runs,signals,review,noise}.jsonl  scanner activity

Public:
  summarize(window)  window in {hour, day, week} -> metrics dict (+ headline)
"""
import json
import os
import time
import datetime as dt
from report_feed import load_reports

ROOT = os.path.dirname(os.path.abspath(__file__))
HOURLY = os.path.expanduser("~/shared/comms/hourly_reports.jsonl")
LEDGER = os.path.join(ROOT, "board", "ledger.jsonl")
RESOLUTIONS = os.path.join(ROOT, "board", "resolutions.jsonl")
CALQ = os.path.expanduser("~/comms/calq_reports.jsonl")
SCANNER_DIR = os.path.join(os.path.dirname(ROOT), "twitter_scanner")

WINDOWS = {"hour": 1.0 / 1.0, "day": 24.0, "week": 24.0 * 7.0}  # hours look-back
# "hour" is special-cased to "latest cycle"; day/week use the look-back hours.


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts=None):
    return (ts or _now()).isoformat()


def _parse(s):
    if not s:
        return None
    try:
        s = s.replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d
    except Exception:
        return None


def _load_jsonl(path, limit=None):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        return []
    if limit:
        out = out[-limit:]
    return out


def _within(rows, since, ts_key="ts"):
    out = []
    for r in rows:
        d = _parse(r.get(ts_key) or r.get("received_at") or r.get("observed_at"))
        if d is not None and d >= since:
            out.append(r)
    return out


def _round(x, n=1):
    try:
        return round(float(x), n)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
#  scanner counts in window
# --------------------------------------------------------------------------- #
def _scanner_counts(since):
    res = {"runs": 0, "signals": 0, "review": 0, "noise": 0}
    for name in res:
        rows = _load_jsonl(os.path.join(SCANNER_DIR, name + ".jsonl"))
        if not rows:
            continue
        # scanner rows may timestamp as ts / found_at / actioned_at
        c = 0
        for r in rows:
            d = (_parse(r.get("ts")) or _parse(r.get("found_at"))
                 or _parse(r.get("actioned_at")) or _parse(r.get("created_at")))
            if d is None or d >= since:
                c += 1  # count undated rows too (best-effort)
        res[name] = c
    return res


# --------------------------------------------------------------------------- #
#  core
# --------------------------------------------------------------------------- #
def summarize(window="day", with_headline=True):
    window = window if window in WINDOWS else "day"
    now = _now()

    hourly = load_reports()
    ledger = _load_jsonl(LEDGER)
    resolutions = _load_jsonl(RESOLUTIONS)

    if window == "hour":
        return _summ_hour(hourly, ledger, now, with_headline)

    hours = WINDOWS[window]
    since = now - dt.timedelta(hours=hours)
    win_reports = _within(hourly, since)
    win_ledger = _within(ledger, since)
    win_res = _within(resolutions, since)
    scan = _scanner_counts(since)

    cycles = len(win_reports)
    assignments = sum(len(r.get("assignments") or []) for r in win_reports)
    reassignments = sum(len(r.get("reassignments") or []) for r in win_reports)
    new_blockers = sum(len(r.get("new_blockers") or []) for r in win_reports)
    resolved = len(win_res)
    hb_ages = [r.get("hb_age_min") for r in win_reports
               if isinstance(r.get("hb_age_min"), (int, float))]
    avg_hb = _round(sum(hb_ages) / len(hb_ages), 1) if hb_ages else None
    responsive = [bool(r.get("worker_responsive")) for r in win_reports]
    up_rate = _round(100.0 * sum(responsive) / len(responsive), 0) if responsive else None
    bridge_ok_now = win_reports[-1].get("bridge_ok") if win_reports else None
    blocker_open_now = win_reports[-1].get("blocker_count") if win_reports else None

    # which offices were active (from assignment owners / titles)
    office_hits = {}
    for r in win_reports:
        for a in (r.get("assignments") or []):
            key = a.get("owner") or a.get("executor_kind") or "?"
            office_hits[key] = office_hits.get(key, 0) + 1
    top_offices = sorted(office_hits.items(), key=lambda kv: kv[1], reverse=True)[:5]

    out = {
        "window": window,
        "since": _iso(since),
        "generated": _iso(now),
        "estimate_based": False,
        "metrics": {
            "cycles_run": cycles,
            "assignments": assignments,
            "reassignments": reassignments,
            "blockers_opened": new_blockers,
            "blockers_resolved": resolved,
            "blockers_open_now": blocker_open_now,
            "avg_heartbeat_age_min": avg_hb,
            "worker_up_rate_pct": up_rate,
            "bridge_ok": bridge_ok_now,
            "board_notes": len(win_ledger),
            "scanner_signals": scan["signals"],
            "scanner_review_queue": scan["review"],
            "scanner_noise": scan["noise"],
            "scanner_runs": scan["runs"],
            "top_offices": [{"owner": k, "assignments": v} for k, v in top_offices],
        },
    }

    # week-only: cost spent estimate for the period
    if window == "week":
        out["metrics"]["period_cost_estimate_usd"] = _week_cost_estimate(win_reports)

    if with_headline:
        out["headline"] = _headline(window, out["metrics"])
    return out


def _summ_hour(hourly, ledger, now, with_headline):
    """Latest cycle snapshot."""
    latest = hourly[-1] if hourly else {}
    prev = hourly[-2] if len(hourly) >= 2 else {}
    assignments = latest.get("assignments") or []
    reassignments = latest.get("reassignments") or []
    new_blockers = latest.get("new_blockers") or []
    # scanner signals that hour
    since = now - dt.timedelta(hours=1)
    scan = _scanner_counts(since)

    metrics = {
        "cycle": latest.get("cycle"),
        "pst": latest.get("pst"),
        "assignments": len(assignments),
        "reassignments": len(reassignments),
        "blockers_open_now": latest.get("blocker_count"),
        "blockers_new": len(new_blockers),
        "new_blocker_titles": [str(b) for b in new_blockers][:5],
        "worker_responsive": bool(latest.get("worker_responsive")),
        "bridge_ok": latest.get("bridge_ok"),
        "heartbeat_age_min": latest.get("hb_age_min"),
        "hermes_eligible_count": latest.get("hermes_eligible_count"),
        "scanner_signals": scan["signals"],
        "assignment_list": [
            {"id": a.get("item_id"), "title": a.get("title"),
             "owner": a.get("owner"), "status": a.get("status")}
            for a in assignments[:8]
        ],
    }
    out = {
        "window": "hour",
        "generated": _iso(now),
        "cycle_ts": latest.get("ts"),
        "estimate_based": False,
        "metrics": metrics,
    }
    if with_headline:
        out["headline"] = _headline("hour", metrics)
    return out


def _week_cost_estimate(win_reports):
    """Estimate $ spent in the period from assignments x per-idea est cost."""
    try:
        import cost_engine
        ov = cost_engine.cost_overview()
        by_id = {r["id"]: r["est_cost_usd"] for r in ov["ideas"]}
    except Exception:
        by_id = {}
    total = 0.0
    for r in win_reports:
        for a in (r.get("assignments") or []):
            total += float(by_id.get(a.get("item_id"), 0.0) or 0.0)
    return _round(total, 2)


# --------------------------------------------------------------------------- #
#  optional LLM headline (fail-safe)
# --------------------------------------------------------------------------- #
def _headline(window, metrics):
    """1-2 sentence natural-language headline. Falls back to a deterministic
    template if the LLM is unavailable (never raises)."""
    tmpl = _fallback_headline(window, metrics)
    try:
        import app as _app  # reuse the LLM plumbing already in app.py
        label = {"hour": "the latest cycle", "day": "the last 24 hours",
                 "week": "the last 7 days"}.get(window, window)
        prompt = (
            "Write ONE short factual sentence (max 22 words) summarizing "
            f"{label} of an autonomous AI workforce, from these metrics. "
            "No preamble, no markdown. Metrics JSON: "
            + json.dumps(metrics)[:1200]
        )
        reply, err = _app._llm_reply([{"role": "user", "content": prompt}],
                                     timeout=4.0)
        if not err and reply and len(reply) < 300:
            return reply.strip()
    except Exception:
        pass
    return tmpl


def _fallback_headline(window, m):
    if window == "hour":
        return (f"Cycle {m.get('cycle')}: {m.get('assignments', 0)} assignments, "
                f"{m.get('blockers_open_now', 0)} blocker(s) open, worker "
                f"{'up' if m.get('worker_responsive') else 'DOWN'}.")
    if window == "day":
        return (f"24h: {m.get('cycles_run', 0)} cycles, {m.get('assignments', 0)} "
                f"assignments, {m.get('blockers_opened', 0)} blockers opened / "
                f"{m.get('blockers_resolved', 0)} resolved.")
    return (f"7d: {m.get('cycles_run', 0)} cycles, {m.get('assignments', 0)} "
            f"assignments, est ${m.get('period_cost_estimate_usd', 0)} spent.")


if __name__ == "__main__":
    import sys
    w = sys.argv[1] if len(sys.argv) > 1 else "day"
    print(json.dumps(summarize(w, with_headline=False), indent=2))
