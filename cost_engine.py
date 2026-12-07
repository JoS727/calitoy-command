"""
cost_engine.py — deterministic cost ESTIMATES for every idea in the workforce
backlog, plus budget/overspend alerting and a loose accounting-review layer.

IMPORTANT: everything here is an ESTIMATE. There is no live billing feed and no
QuickBooks connection. Costs are derived from est_hours x a blended rate per
executor_kind (rates in cost_config.json, Joss-editable) + a small flat tool
allowance. Joss can override the month figure with budget.actual_month_usd.

Public API:
  estimate_idea_cost(item)   -> {est_cost_usd, est_credits, basis}
  ensure_costs(items)        -> items with est_cost_usd/est_credits/cost_basis
                                 and accounting_status filled (idempotent)
  backfill_backlog()         -> write costs onto workforce_backlog.json (+ .bak)
  cost_overview()            -> per-idea rows + totals (what /api/costs serves)
  compute_alerts()           -> list of estimate-based overspend alerts
  write_alerts(alerts)       -> append fresh alerts to board/cost_alerts.jsonl
  set_review(idea_id, action, note) -> approve/hold an idea (accounting queue)
  review_queue()             -> current accounting review queue
"""
import json
import os
import time
import datetime as dt

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "cost_config.json")
BACKLOG_PATH = os.path.expanduser("~/shared/comms/workforce_backlog.json")
BOARD_DIR = os.path.join(ROOT, "board")
ALERTS_PATH = os.path.join(BOARD_DIR, "cost_alerts.jsonl")
REVIEW_PATH = os.path.join(BOARD_DIR, "accounting_review.jsonl")


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts=None):
    return (ts or _now()).isoformat()


def _pst():
    return time.strftime("%Y-%m-%d %H:%M PST")


def load_config():
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def _round(x, n=2):
    try:
        return round(float(x), n)
    except Exception:
        return 0.0


# --------------------------------------------------------------------------- #
#  core estimate
# --------------------------------------------------------------------------- #
def estimate_idea_cost(item, cfg=None):
    """Deterministic estimate for one backlog item.
    est_cost_usd = est_hours * blended_rate(executor_kind) + tool_allowance.
    Returns {est_cost_usd, est_credits, basis}."""
    cfg = cfg or load_config()
    rates = cfg.get("rates_usd_per_hour", {})
    default_rate = rates.get("_default", 12)
    allowance = float(cfg.get("tool_allowance_usd", 2.0))
    cpu = float(cfg.get("credits_per_usd", 50))

    kind = (item.get("executor_kind") or "_default")
    rate = float(rates.get(kind, default_rate))
    try:
        hours = float(item.get("est_hours") or 0.0)
    except Exception:
        hours = 0.0

    labor = hours * rate
    est = labor + allowance
    est = _round(est, 2)
    credits = int(round(est * cpu))
    basis = (f"{hours:g}h x ${rate:g}/h ({kind}) + ${allowance:g} tools "
             f"= ${est:g} (~{credits} credits @ {cpu:g}/$)")
    return {"est_cost_usd": est, "est_credits": credits, "basis": basis}


# --------------------------------------------------------------------------- #
#  accounting status (loose control)
# --------------------------------------------------------------------------- #
def accounting_status_for(est_cost_usd, cfg=None):
    """Loose control: small = auto_ok (no friction), mid = watch,
    big = needs_review. Nothing is HARD-blocked here."""
    cfg = cfg or load_config()
    b = cfg.get("budget", {})
    auto = float(b.get("per_idea_auto_approve_usd", 50))
    review = float(b.get("per_idea_review_usd", 200))
    c = float(est_cost_usd or 0.0)
    if c >= review:
        return "needs_review"
    if c <= auto:
        return "auto_ok"
    return "watch"


# --------------------------------------------------------------------------- #
#  ensure costs on a list of items (idempotent) — NEW ideas auto-get costs
# --------------------------------------------------------------------------- #
def ensure_costs(items, cfg=None):
    """Fill est_cost_usd/est_credits/cost_basis + accounting_status on any item
    missing them. Idempotent: existing values are preserved unless est_hours or
    executor_kind changed in a way that leaves cost unset. Respects a manual
    accounting override (accounting_locked=True keeps accounting_status)."""
    cfg = cfg or load_config()
    changed = False
    for it in items:
        if it.get("est_cost_usd") is None or "cost_basis" not in it:
            est = estimate_idea_cost(it, cfg)
            it["est_cost_usd"] = est["est_cost_usd"]
            it["est_credits"] = est["est_credits"]
            it["cost_basis"] = est["basis"]
            changed = True
        # accounting status (don't clobber a manual approve/hold)
        if not it.get("accounting_locked"):
            new_status = accounting_status_for(it.get("est_cost_usd"), cfg)
            if it.get("accounting_status") != new_status:
                it["accounting_status"] = new_status
                changed = True
    return items, changed


def load_backlog():
    try:
        with open(BACKLOG_PATH) as f:
            return json.load(f)
    except Exception:
        return []


def backfill_backlog():
    """Write est costs + accounting_status onto workforce_backlog.json.
    Keeps a timestamped .bak. Idempotent."""
    items = load_backlog()
    if not items:
        return {"ok": False, "detail": "backlog empty or unreadable"}
    cfg = load_config()
    items, changed = ensure_costs(items, cfg)
    if changed:
        bak = BACKLOG_PATH + ".bak." + str(int(time.time()))
        try:
            with open(BACKLOG_PATH) as f:
                orig = f.read()
            with open(bak, "w") as f:
                f.write(orig)
        except Exception:
            bak = None
        with open(BACKLOG_PATH, "w") as f:
            json.dump(items, f, indent=1)
        return {"ok": True, "updated": len(items), "backup": bak}
    return {"ok": True, "updated": 0, "backup": None, "detail": "already costed"}


# --------------------------------------------------------------------------- #
#  overview (what /api/costs serves)
# --------------------------------------------------------------------------- #
def cost_overview():
    """Per-idea rows + totals. Runs ensure_costs in-memory so costs are always
    populated even if the on-disk backfill hasn't run."""
    cfg = load_config()
    items = load_backlog()
    items, _changed = ensure_costs(items, cfg)

    rows = []
    total = 0.0
    total_credits = 0
    by_status = {}
    rev_spend = 0.0
    nonrev_spend = 0.0
    for it in items:
        est = float(it.get("est_cost_usd") or 0.0)
        total += est
        total_credits += int(it.get("est_credits") or 0)
        st = it.get("status") or "unknown"
        by_status[st] = _round(by_status.get(st, 0.0) + est, 2)
        if it.get("revenue"):
            rev_spend += est
        else:
            nonrev_spend += est
        rows.append({
            "id": it.get("id"),
            "title": it.get("title"),
            "revenue": bool(it.get("revenue")),
            "status": st,
            "owner": it.get("owner"),
            "executor_kind": it.get("executor_kind"),
            "est_hours": it.get("est_hours"),
            "est_cost_usd": _round(est, 2),
            "est_credits": int(it.get("est_credits") or 0),
            "cost_basis": it.get("cost_basis"),
            "accounting_status": it.get("accounting_status"),
        })
    # hottest-spend first
    rows.sort(key=lambda r: r["est_cost_usd"], reverse=True)

    b = cfg.get("budget", {})
    actual = b.get("actual_month_usd")
    # default: config override > estimate
    spend_for_budget = float(actual) if actual not in (None, "") else _round(total, 2)
    spend_is_actual = actual not in (None, "")
    spend_source = "config_actual" if spend_is_actual else "estimate"

    # REAL financials overlay — Mercury (read-only). Additive: never breaks the
    # estimate path. When Mercury is live, its MTD spend becomes the budget basis.
    mercury = {"ok": False, "error": "mercury feed unavailable"}
    try:
        import mercury_feed
        mercury = mercury_feed.get_mercury_finance()
    except Exception as e:
        mercury = {"ok": False, "error": f"mercury import/err: {str(e)[:80]}"}
    if mercury.get("ok"):
        spend_for_budget = _round(mercury.get("mtd_spend_usd", 0.0), 2)
        spend_is_actual = True
        spend_source = "mercury"

    return {
        "ideas": rows,
        "total_est_spend_usd": _round(total, 2),
        "total_est_credits": total_credits,
        "by_status_usd": by_status,
        "revenue_spend_usd": _round(rev_spend, 2),
        "nonrevenue_spend_usd": _round(nonrev_spend, 2),
        "count": len(rows),
        "monthly_budget_usd": b.get("monthly_budget_usd"),
        "spend_for_budget_usd": spend_for_budget,
        "spend_is_actual": spend_is_actual,
        "spend_source": spend_source,
        "mercury": mercury,
        "estimate_based": not spend_is_actual,
        "generated": _iso(),
    }


# --------------------------------------------------------------------------- #
#  overspend alerts (estimate-based)
# --------------------------------------------------------------------------- #
def compute_alerts():
    """Return current overspend alerts. Each alert has a stable fingerprint so
    the UI/log can dedupe. ALL alerts are estimate-based unless actual set."""
    ov = cost_overview()
    cfg = load_config()
    b = cfg.get("budget", {})
    budget = b.get("monthly_budget_usd")
    review_thresh = float(b.get("per_idea_review_usd", 200))
    alerts = []

    spend = ov["spend_for_budget_usd"]
    label = "actual" if ov["spend_is_actual"] else "estimate"

    if budget not in (None, "", 0):
        budget = float(budget)
        pct = (spend / budget * 100.0) if budget else 0.0
        if spend > budget:
            alerts.append({
                "fp": "budget-over",
                "severity": "CRITICAL",
                "kind": "budget",
                "title": f"Over monthly budget ({label}-based)",
                "detail": f"${spend:,.0f} {label} vs ${budget:,.0f} budget "
                          f"({pct:.0f}%).",
                "estimate_based": not ov["spend_is_actual"],
            })
        elif pct >= 80.0:
            alerts.append({
                "fp": "budget-warn",
                "severity": "HIGH",
                "kind": "budget",
                "title": f"Approaching monthly budget ({label}-based)",
                "detail": f"${spend:,.0f} {label} is {pct:.0f}% of "
                          f"${budget:,.0f} budget.",
                "estimate_based": not ov["spend_is_actual"],
            })

    # per-idea over the review threshold
    for r in ov["ideas"]:
        if float(r["est_cost_usd"] or 0.0) >= review_thresh:
            alerts.append({
                "fp": "idea-over-" + str(r["id"]),
                "severity": "HIGH",
                "kind": "idea",
                "idea_id": r["id"],
                "title": f"Idea over per-item review cap: {r['id']}",
                "detail": f"{(r['title'] or '')[:80]} — est ${r['est_cost_usd']:,.0f} "
                          f">= ${review_thresh:,.0f} review cap.",
                "estimate_based": True,
            })

    for a in alerts:
        a["generated"] = _iso()
        a["pst"] = _pst()
    return alerts


def write_alerts(alerts):
    """Append any alert whose fingerprint isn't already the latest state in the
    log (avoids duplicate floods). Returns count written."""
    if not alerts:
        return 0
    os.makedirs(BOARD_DIR, exist_ok=True)
    # last-seen fp set from existing log
    seen_today = set()
    today = _now().strftime("%Y-%m-%d")
    try:
        with open(ALERTS_PATH) as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if (d.get("generated") or "").startswith(today):
                    seen_today.add(d.get("fp"))
    except Exception:
        pass
    written = 0
    with open(ALERTS_PATH, "a") as f:
        for a in alerts:
            if a.get("fp") in seen_today:
                continue
            f.write(json.dumps(a) + "\n")
            written += 1
    return written


# --------------------------------------------------------------------------- #
#  accounting review queue (loose control)
# --------------------------------------------------------------------------- #
def review_queue():
    """Ideas that accounting (off_books) should eyeball: needs_review status,
    with any approve/hold decision already recorded."""
    ov = cost_overview()
    decisions = _latest_decisions()
    q = []
    for r in ov["ideas"]:
        if r["accounting_status"] == "needs_review" or r["id"] in decisions:
            dec = decisions.get(r["id"])
            q.append({
                "id": r["id"],
                "title": r["title"],
                "est_cost_usd": r["est_cost_usd"],
                "est_credits": r["est_credits"],
                "revenue": r["revenue"],
                "status": r["status"],
                "accounting_status": r["accounting_status"],
                "decision": dec["action"] if dec else None,
                "decision_note": dec.get("note") if dec else None,
                "decision_at": dec.get("ts") if dec else None,
            })
    return q


def _latest_decisions():
    """idea_id -> latest {action, note, ts} from accounting_review.jsonl."""
    out = {}
    try:
        with open(REVIEW_PATH) as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("idea_id"):
                    out[d["idea_id"]] = d
    except Exception:
        pass
    return out


def set_review(idea_id, action, note=""):
    """Record an owner approve/hold on an idea and persist accounting_status.
    action in {approve, hold}. 'Loose': this never deletes work; hold just flags
    it for Joss. Returns the recorded decision."""
    action = (action or "").strip().lower()
    if action not in ("approve", "hold"):
        return {"ok": False, "detail": "action must be approve|hold"}
    idea_id = (idea_id or "").strip()
    if not idea_id:
        return {"ok": False, "detail": "missing idea_id"}

    entry = {
        "idea_id": idea_id,
        "action": action,
        "note": (note or "").strip()[:300],
        "by": "accounting/off_books",
        "ts": _iso(),
        "pst": _pst(),
    }
    os.makedirs(BOARD_DIR, exist_ok=True)
    with open(REVIEW_PATH, "a") as f:
        f.write(json.dumps(entry) + "\n")

    # reflect onto backlog (locked so ensure_costs won't overwrite)
    try:
        items = load_backlog()
        for it in items:
            if it.get("id") == idea_id:
                it["accounting_status"] = "approved" if action == "approve" else "held"
                it["accounting_locked"] = True
                it["accounting_note"] = entry["note"]
                break
        with open(BACKLOG_PATH, "w") as f:
            json.dump(items, f, indent=1)
    except Exception as e:
        entry["_backlog_write_warn"] = str(e)[:100]
    entry["ok"] = True
    return entry


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "backfill":
        print(json.dumps(backfill_backlog(), indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "alerts":
        al = compute_alerts()
        print(json.dumps(al, indent=2))
    else:
        print(json.dumps(cost_overview(), indent=2))
