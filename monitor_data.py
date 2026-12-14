"""
Monitor view data layer v2 — Joss hierarchy + Hermes offices + neuron-highway passback.

TIERS (top -> bottom; escalation flows BOTTOM -> UP, oversight reaches Joss last):
    MOI (Joss)                      top
    EXEC:  Calq · Muse              above Board, carry the JEV score
    BOARD: 5 seats                  governance
    OPS:   Calq · COO · Muse        flat level below Board (office heads)
    OFFICES: Hermes instances       each a grouping / full office of workers
      workers...                    as many as capacity allows

Edge semantics (same as v1, now across big groups = the neuron highway):
    green = live assist (above<->below)   red = blocker escalating up
    blue  = squashed / clear path

Live sources:
  shared/comms/hourly_state.json      -> active blocker fingerprints
  shared/comms/hourly_reports.jsonl   -> latest cycle assignments / responsiveness
  board/ledger.jsonl                  -> worker activity (speed / movement)
"""
import json, os, datetime as dt, re, time, subprocess, urllib.request
from report_feed import load_reports

ROOT = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.abspath(os.path.join(ROOT, "..", "shared"))

def _p(*a): return os.path.join(*a)

def _load_json(path, default):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return default

def _load_jsonl(path, limit=None):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line: continue
                try: out.append(json.loads(line))
                except Exception: pass
    except Exception: pass
    if limit: out = out[-limit:]
    return out

# ---- Hermes offices (big groups). Headcount = capacity slots; dots light up
#      with live activity. Capacity is illustrative until per-worker telemetry
#      is wired — the view caps rendering so it never slows the loop. -----------
STALE_AFTER_MIN = float(os.environ.get("MONITOR_STALE_AFTER_MIN", "90"))

OFFICES = [
    ("off_content", "Hermes · Content", "ops_muse",  6),
    ("off_media",   "Hermes · Media",   "ops_muse",  6),
    ("off_web",     "Hermes · Web",     "ops_coo",   6),
    ("off_trading", "Hermes · Trading", "ops_coo",   5),
    ("off_books",   "Hermes · Books",   "ops_calq",  5),
    ("off_ops",     "Hermes · Ops/Merge","ops_calq", 6),
]

# blocker category -> which office it lands in (so the red light is precise)
BLOCKER_OFFICE = {
    "PR #13 Schedule Guardian": "off_ops",
    "OVH": "off_ops",
    "offramp": "off_ops",
    "content": "off_content",
    "media": "off_media",
    "book": "off_books",
    "trade": "off_trading",
}

def _now(): return dt.datetime.now(dt.timezone.utc)

def _age_min(ts_iso):
    try:
        t = dt.datetime.fromisoformat(ts_iso.replace("Z", "+00:00"))
        if t.tzinfo is None: t = t.replace(tzinfo=dt.timezone.utc)
        return max(0.0, (_now() - t).total_seconds() / 60.0)
    except Exception:
        return None

def _office_for_blocker(desc, category):
    hay = f"{category} {desc}".lower()
    for key, off in BLOCKER_OFFICE.items():
        if key.lower() in hay: return off
    return "off_ops"

# --- live PR verification: auto-suppress a blocker once its PR is merged/closed,
#     instead of waiting for the next guardian cycle. Cached + timeout-bounded so
#     it never slows the monitor loop. On any failure we FALL BACK to showing the
#     blocker (safe: never hide a real one). ------------------------------------
_PR_RE = re.compile(r'PR\s*#(\d+)\s+on\s+([\w.-]+/[\w.-]+)', re.I)
_PR_CACHE = {}  # "repo#num" -> (expires_epoch, resolved_or_None)

def _gh_token():
    try:
        out = subprocess.run(["git", "credential", "fill"],
                             input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, text=True, timeout=5)
        for line in out.stdout.splitlines():
            if line.startswith("password="): return line[len("password="):]
    except Exception: pass
    return None

def _pr_resolved(repo, num):
    """True = merged/closed (suppress). False = still open. None = unknown (show)."""
    key = f"{repo}#{num}"; now = time.time()
    hit = _PR_CACHE.get(key)
    if hit and hit[0] > now: return hit[1]
    resolved = None
    tok = _gh_token()
    if tok:
        try:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/pulls/{num}",
                headers={"Authorization": f"Bearer {tok}",
                         "Accept": "application/vnd.github+json",
                         "User-Agent": "calitoy-command-monitor"})
            with urllib.request.urlopen(req, timeout=4) as r:
                d = json.load(r)
            resolved = bool(d.get("merged")) or (d.get("state") == "closed")
        except Exception:
            resolved = None
    _PR_CACHE[key] = (now + (120 if resolved is not None else 20), resolved)
    return resolved

def _blocker_live_resolved(desc, category):
    m = _PR_RE.search(f"{category} {desc}")
    if not m: return False          # not a PR blocker -> leave as-is
    return _pr_resolved(m.group(2), m.group(1)) is True

def build():
    state   = _load_json(_p(SHARED, "comms", "hourly_state.json"), {})
    reports = load_reports(limit=1)
    latest  = reports[-1] if reports else {}
    assigns = latest.get("assignments", []) or []

    # --- activity from latest report --------------------------------------
    done_cnt = 0; work_cnt = 0; movements = []
    for a in assigns:
        st = (a.get("status") or "").upper()
        if "COMPLET" in st: done_cnt += 1
        else: work_cnt += 1
        movements.append(a.get("title") or a.get("item_id") or "—")
    total_items = len(assigns)

    # --- blockers ---------------------------------------------------------
    fps = (state.get("blocker_fingerprints") or {})
    office_blockers = {}   # office_id -> desc
    for fp, meta in fps.items():
        desc = meta.get("desc", ""); cat = meta.get("category", "")
        if _blocker_live_resolved(desc, cat):
            continue   # PR already merged/closed -> stale, auto-suppress
        off = _office_for_blocker(desc, cat)
        office_blockers[off] = desc or cat or "blocked"
    # CALQ repo feed carries escalated blockers per cycle (Contents-API path).
    for b in (latest.get("blockers") or []):
        desc = b.get("desc") or b.get("item_id") or "blocked"
        cat = b.get("category", "")
        if _blocker_live_resolved(desc, cat):
            continue
        office_blockers.setdefault(_office_for_blocker(desc, cat), desc)

    # --- JEV score: health rollup shown on the exec tier ------------------
    responsive = latest.get("worker_responsive", True)
    hb = _age_min(latest.get("ts", "")) if latest.get("ts") else None
    # Hourly cadence (temporary until Tarosyn launch): a report older than
    # STALE_AFTER_MIN means CALQ stopped; stale tasks must not light worker dots.
    stale = hb is None or hb > STALE_AFTER_MIN
    if stale:
        done_cnt = work_cnt = 0; movements = []
    done_ratio = (done_cnt / total_items) if total_items else 1.0
    jev = 100
    jev -= 25 * len(office_blockers)
    jev -= 0 if responsive else 30
    jev -= 15 if stale else 0
    jev = max(5, min(100, round(jev * (0.6 + 0.4 * done_ratio))))

    # ---- build nodes -----------------------------------------------------
    nodes = []
    def add(nid, name, role, parents, kind, **extra):
        n = {"id": nid, "name": name, "role": role,
             "parents": parents if isinstance(parents, list) else ([parents] if parents else []),
             "kind": kind, "status": "idle", "blocked": False, "blocker": "",
             "speed": 0, "movement": "", "members": None}
        n.update(extra); nodes.append(n); return n

    # top
    add("moi", "Moi", "Owner — final oversight", None, "owner")
    # exec tier (above board) — carry JEV score
    add("exec_calq", "Calq", "Autonomy exec", "moi", "exec", jev=jev)
    add("exec_muse", "Muse", "Creative exec", "moi", "exec", jev=jev)
    # board of 5
    add("board", "Board", "Governance (5)", ["exec_calq", "exec_muse"], "board",
        members=[{"id": f"b{i+1}", "on": (i < 3)} for i in range(5)])
    # ops flat level (office heads)
    add("ops_calq", "Calq",  "Autonomy / accountability", "board", "ops")
    add("ops_coo",  "COO",   "Operations",                "board", "ops")
    add("ops_muse", "Muse",  "Content & creative",        "board", "ops")

    # offices (Hermes instances) — big groups with worker dots
    # distribute live activity across offices round-robin so dots reflect the
    # real number of things moving this cycle.
    active_slots = {o[0]: 0 for o in OFFICES}
    i = 0
    for _ in range(work_cnt + done_cnt):
        oid = OFFICES[i % len(OFFICES)][0]; active_slots[oid] += 1; i += 1
    for oid, oname, parent, cap in OFFICES:
        blk = oid in office_blockers
        live = min(cap, active_slots.get(oid, 0))
        status = "blocked" if blk else ("working" if live > 0 else "idle")
        mv = (office_blockers[oid] if blk
              else (movements[0] if (live and movements) else ""))
        add(oid, oname, "Hermes office", parent, "office",
            status=status, blocked=blk, blocker=office_blockers.get(oid, ""),
            speed=live, movement=mv, capacity=cap,
            members=[{"id": f"{oid}-w{k+1}", "on": (k < live)} for k in range(cap)])

    # ---- status for upper tiers (escalate blocked up; assist down) --------
    by = {n["id"]: n for n in nodes}
    # mark escalation path red + set blocked flags upward
    escalate = set()
    for oid in office_blockers:
        cur = oid
        while by.get(cur) and by[cur]["parents"]:
            for par in by[cur]["parents"]:
                escalate.add((cur, par))
            # climb via first parent chain
            cur = by[cur]["parents"][0]
    # working rollup: any office working -> its ops/board/exec show working
    working_ids = {n["id"] for n in nodes if n["status"] == "working"}
    assist = set()
    for n in nodes:
        if n["status"] == "working":
            for par in n["parents"]:
                assist.add((n["id"], par))
    # set upper-tier status
    for n in nodes:
        if n["kind"] in ("owner", "exec", "board", "ops"):
            # blocked if any descendant escalates into it
            inbound_red = any(e[1] == n["id"] for e in escalate)
            inbound_grn = any(e[1] == n["id"] for e in assist)
            n["status"] = "blocked" if inbound_red else ("working" if inbound_grn else "idle")
            if inbound_red:
                n["blocked"] = True
                n["blocker"] = "escalated from below"

    # ---- edges with neuron-highway weight --------------------------------
    edges = []
    for n in nodes:
        for par in n["parents"]:
            if (n["id"], par) in escalate:
                color = "red"
            elif (n["id"], par) in assist:
                color = "green"
            else:
                color = "blue"
            # weight = how much passback traffic on this highway
            w = max(1, n.get("speed", 0)) if color != "blue" else 1
            edges.append({"from": n["id"], "to": par, "color": color, "weight": w})

    return {
        "generated": _now().isoformat(),
        "pst": latest.get("pst", ""),
        "cycle": latest.get("cycle"),
        "responsive": responsive,
        "hb_age_min": round(hb, 1) if hb is not None else None,
        "jev_score": jev,
        "blocker_count": len(office_blockers),
        "stale": stale,
        "stale_after_min": STALE_AFTER_MIN,
        # Dots = tasks in the latest CALQ cycle, NOT a Hermes headcount.
        # No per-worker Hermes telemetry is wired yet.
        "active_tasks": work_cnt + done_cnt,
        "hermes_telemetry": None,
        "nodes": nodes,
        "edges": edges,
    }

# ============================================================================
#  PROJECT HEAT — live, time-decayed activity ranking for the right-hand rail.
#  Recency DOMINATES (exponential decay, half-life ~2.5h), live state nudges,
#  blocked is tracked as its own flag. Hotter projects sort to the top.
# ============================================================================
HEAT_HALFLIFE_MIN = 150.0   # 2.5h: activity this old is worth half as much


def _heat_score(age_min, status, speed, blocked):
    """Pure, testable. Given identical live state, a SMALLER age_min (more
    recent) always yields a HIGHER heat. Returns a float clamped 0..100."""
    # --- recency term (dominant): 100 at age 0 -> decays toward 0 ------------
    if age_min is None:
        decay = 0.0
    else:
        decay = 0.5 ** (max(0.0, age_min) / HEAT_HALFLIFE_MIN)
    recency_term = 100.0 * decay
    # --- live-state nudge ---------------------------------------------------
    st = (status or "").lower()
    if st == "working" and (speed or 0) > 0:
        live_term = 18.0
    elif st == "working":
        live_term = 8.0
    elif st == "idle":
        live_term = -10.0
    else:
        live_term = 0.0
    heat = 0.80 * recency_term + live_term
    if blocked:
        heat += 6.0   # a blocker is live signal; UI marks it separately
    return max(0.0, min(100.0, heat))


def _office_last_activity(reports):
    """Map each office id -> newest ISO ts it had attributable activity, by
    replaying build()'s round-robin assignment distribution across cycles
    (newest first wins). Also returns a global newest report ts as fallback."""
    last = {}
    global_ts = None
    # reports are oldest..newest; walk newest first so first hit = most recent
    for r in reversed(reports):
        ts = r.get("ts")
        if not ts:
            continue
        if global_ts is None:
            global_ts = ts
        assigns = r.get("assignments", []) or []
        n = len(assigns)
        if n <= 0:
            continue
        # same round-robin build() uses to light office worker dots
        for i in range(n):
            oid = OFFICES[i % len(OFFICES)][0]
            if oid not in last:          # newest-first => keep most recent
                last[oid] = ts
    return last, global_ts


def compute_project_heat():
    """Ranked projects (offices + working ops_* heads) with a 0..100 heat score.
    Sorted hottest-first. Recency is time-decayed so the stack rises/falls live.
    """
    snap = build()
    nodes = {n["id"]: n for n in snap.get("nodes", [])}
    reports = load_reports(limit=24)
    ledger = _load_jsonl(_p(ROOT, "board", "ledger.jsonl"), limit=24)

    off_last, global_ts = _office_last_activity(reports)
    # ledger gives a global activity floor (newest ledger ts)
    ledger_ts = ledger[-1].get("ts") if ledger else None
    floor_ts = global_ts or ledger_ts

    def last_for(nid, node):
        if nid in off_last:
            return off_last[nid]
        if node["kind"] == "ops":
            # ops head inherits the freshest activity of its child offices
            kids = [off_last[o[0]] for o in OFFICES
                    if o[2] == nid and o[0] in off_last]
            if kids:
                return max(kids)
        # a blocked or working node with no attributable row still gets the floor
        if node.get("blocked") or node.get("status") == "working":
            return floor_ts
        return None

    items = []
    for nid, node in nodes.items():
        kind = node.get("kind")
        if kind == "office":
            include = True
        elif kind == "ops":
            include = node.get("status") == "working" or node.get("blocked")
        else:
            include = False
        if not include:
            continue
        la = last_for(nid, node)
        age = _age_min(la) if la else None
        heat = _heat_score(age, node.get("status"), node.get("speed", 0),
                           node.get("blocked", False))
        items.append({
            "id": nid,
            "name": node.get("name"),
            "heat": round(heat, 1),
            "status": node.get("status"),
            "speed": node.get("speed", 0),
            "blocked": bool(node.get("blocked")),
            "blocker": node.get("blocker", ""),
            "movement": node.get("movement", "") or (node.get("blocker", "") if node.get("blocked") else ""),
            "kind": kind,
            "last_activity": la,
            "age_min": round(age, 1) if age is not None else None,
        })
    # hottest first; stable tie-break by newer activity then name
    items.sort(key=lambda x: (-x["heat"],
                              x["age_min"] if x["age_min"] is not None else 1e9,
                              x["name"] or ""))
    return items


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "heat":
        print(json.dumps(compute_project_heat(), indent=2))
    else:
        print(json.dumps(build(), indent=2))
