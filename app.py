"""
Calitoy Command Center — single-user, text-based, mobile web app for 7.calitoy.com.

Owner-only. Routes the owner's prompts to the OVH team, CALQ, this Mac, the
SuperComputer (the agent), and the core8 VPS; fills in GitHub when necessary; and
auto-updates a running board so nothing is ever lost.

Access control (two layers, owner-only either way):
  1. Cloudflare Access (production front door): Cloudflare injects
     'Cf-Access-Authenticated-User-Email'. If present, it MUST equal OWNER_EMAIL.
  2. App access code (for the native URL before Cloudflare Access is wired):
     the owner enters OWNER_ACCESS_CODE once; a signed cookie keeps the session.
"""
import hashlib
import hmac
import json
import os
import time

from flask import (Flask, request, jsonify, render_template,
                   make_response, redirect, url_for)

import adapters
import board
import dashboard_data
import monitor_data
import blocker_actions
import area_detail
import server_metrics
import cost_engine
import summary_data
import queue_store
import github_prs

ROOT = os.path.dirname(os.path.abspath(__file__))


def load_config():
    cfg = {}
    path = os.path.join(ROOT, "config.env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    # Pull the access code from the secret store if not inline in config.
    if not cfg.get("OWNER_ACCESS_CODE"):
        try:
            d = json.load(open("/home/ubuntu/.config/abacusai_auth_secrets.json"))
            for sk in ("calitoy command", "calitoy-command"):
                if sk in d:
                    v = d[sk]["secrets"].get("owner_access_code", {}).get("value", "")
                    if v:
                        cfg["OWNER_ACCESS_CODE"] = v
                        break
        except Exception:
            pass
    return cfg


CFG = load_config()
OWNER_EMAIL = CFG.get("OWNER_EMAIL", "").lower()
ACCESS_CODE = CFG.get("OWNER_ACCESS_CODE", "")
# Secret for signing the session cookie — derived, never shipped in a file.
_SIGN_KEY = hashlib.sha256(
    ("calitoy-command|" + (ACCESS_CODE or "unset") + "|" + OWNER_EMAIL).encode()).digest()

app = Flask(__name__)

# Durable founder queue (calitoy-command #23). Creates the SQLite schema if absent.
try:
    queue_store.init_db()
except Exception as _qe:  # never block app start on queue init
    app.logger.warning("queue_store init failed: %s", _qe)


def _sign(val):
    return hmac.new(_SIGN_KEY, val.encode(), hashlib.sha256).hexdigest()


def _make_session_cookie():
    val = f"{OWNER_EMAIL}:{int(time.time())}"
    return f"{val}.{_sign(val)}"


def _valid_session_cookie(c):
    if not c or "." not in c:
        return False
    val, sig = c.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(val)):
        return False
    try:
        email, ts = val.rsplit(":", 1)
    except ValueError:
        return False
    # 30-day sessions
    return email == OWNER_EMAIL and (time.time() - int(ts)) < 30 * 86400


def cf_email():
    """Email asserted by Cloudflare Access, if the app is behind it."""
    return (request.headers.get("Cf-Access-Authenticated-User-Email", "") or "").lower()


def authed():
    """Owner-only. True iff Cloudflare Access says owner, OR a valid app session."""
    e = cf_email()
    if e:
        return e == OWNER_EMAIL  # behind CF Access: must be the owner
    return _valid_session_cookie(request.cookies.get("cc_session", ""))


@app.route("/health")
def health():
    return "ok", 200


@app.route("/login", methods=["GET", "POST"])
def login():
    # If Cloudflare Access already authenticated the owner, skip the code screen.
    e = cf_email()
    if e == OWNER_EMAIL:
        resp = make_response(redirect(url_for("index")))
        resp.set_cookie("cc_session", _make_session_cookie(), max_age=30 * 86400,
                        httponly=True, samesite="Lax", secure=True)
        return resp
    if e and e != OWNER_EMAIL:
        return render_template("login.html", error="This command center is owner-only."), 403
    error = None
    if request.method == "POST":
        code = request.form.get("code", "")
        if ACCESS_CODE and hmac.compare_digest(code, ACCESS_CODE):
            resp = make_response(redirect(url_for("index")))
            resp.set_cookie("cc_session", _make_session_cookie(), max_age=30 * 86400,
                            httponly=True, samesite="Lax", secure=True)
            return resp
        error = "Wrong code." if ACCESS_CODE else "No access code is set yet — configure OWNER_ACCESS_CODE."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    resp = make_response(redirect(url_for("login")))
    resp.delete_cookie("cc_session")
    return resp


@app.route("/")
def index():
    if not authed():
        return redirect(url_for("login"))
    targets = [t for t in CFG.get("TARGETS", "").split(",") if t]
    tlist = [{"key": t, "label": adapters.LABELS.get(t, t)} for t in targets]
    return render_template("index.html", targets=tlist, owner=OWNER_EMAIL)


@app.route("/dashboard")
def dashboard():
    if not authed():
        return redirect(url_for("login"))
    try:
        ctx = dashboard_data.build()
    except Exception as e:
        ctx = {"error": str(e), "delivs": [], "assignments": [], "reassignments": [],
               "approvals": [], "completed": [], "blocked_items": [], "receipts": [],
               "overall_done": 0, "overall_total": 0, "blocker_count": 0}
    return render_template("dashboard.html", owner=OWNER_EMAIL, **ctx)


@app.route("/api/dashboard")
def api_dashboard():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(dashboard_data.build())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/feed")
def feed():
    if not authed():
        return redirect(url_for("login"))
    try:
        events = dashboard_data.feed()
    except Exception:
        events = []
    return render_template("feed.html", owner=OWNER_EMAIL, events=events)


@app.route("/api/feed")
def api_feed():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify({"events": dashboard_data.feed()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/monitor")
def monitor():
    if not authed():
        return redirect(url_for("login"))
    return render_template("monitor.html", owner=OWNER_EMAIL, csrf_token=_csrf_token())


@app.route("/api/monitor")
def api_monitor():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(monitor_data.build())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/github/pulls")
def api_github_pulls():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        result = github_prs.list_pull_requests(CFG)
        result["csrf"] = _csrf_token()
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 500


@app.route("/api/github/pulls/review", methods=["POST"])
def api_github_pull_review():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    if not _csrf_ok():
        return jsonify({"error": "csrf token missing or invalid"}), 403
    data = request.get_json(force=True, silent=True) or {}
    repo = (data.get("repo") or "").strip()
    number = data.get("number")
    sha = (data.get("head_sha") or "").strip()
    if repo not in github_prs._repo_list(CFG) or not isinstance(number, int) or not sha:
        return jsonify({"error": "invalid repository, PR number, or head SHA"}), 400
    try:
        status, current = github_prs._call("GET", "/repos/%s/pulls/%s" % (repo, number))
        if status != 200:
            return jsonify({"error": current.get("message", "Could not fetch PR")}), 409
        current_sha = (current.get("head") or {}).get("sha") or ""
        if current.get("state") != "open" or current.get("draft") or current_sha != sha:
            return jsonify({"error": "PR is closed, draft, or its head SHA changed. Refresh first."}), 409
        result = github_prs.request_copilot_review(repo, number, sha, force=True)
        return jsonify({"ok": result.get("state") in ("pending", "complete"), "review": result})
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 500


@app.route("/api/github/pulls/merge", methods=["POST"])
def api_github_pull_merge():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    if not _csrf_ok():
        return jsonify({"error": "csrf token missing or invalid"}), 403
    data = request.get_json(force=True, silent=True) or {}
    repo = (data.get("repo") or "").strip()
    number = data.get("number")
    sha = (data.get("head_sha") or "").strip()
    method = (data.get("merge_method") or "squash").strip().lower()
    if repo not in github_prs._repo_list(CFG) or not isinstance(number, int) or not sha:
        return jsonify({"error": "invalid repository, PR number, or head SHA"}), 400
    try:
        result = github_prs.merge_pull_request(CFG, repo, number, sha, method)
        return jsonify({"ok": True, "merge": result})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 409


@app.route("/api/blockers")
def api_blockers():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify({"blockers": blocker_actions.list_blockers()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/blocker/<action>", methods=["POST"])
def api_blocker_action(action):
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(force=True, silent=True) or {}
    fp = (data.get("fp") or "").strip()
    if not fp:
        return jsonify({"ok": False, "detail": "missing fp"}), 400
    try:
        if action == "recheck":
            return jsonify(blocker_actions.recheck(fp))
        if action == "squash":
            return jsonify(blocker_actions.squash(fp, data.get("note", "")))
        if action == "dispatch":
            return jsonify(blocker_actions.dispatch_fix(
                fp, data.get("target", "supercomputer"), data.get("note", "")))
        return jsonify({"ok": False, "detail": "unknown action"}), 400
    except Exception as e:
        return jsonify({"ok": False, "detail": str(e)[:160]}), 500


@app.route("/api/stats")
def api_stats():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(area_detail.stats_series())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/heat")
def api_heat():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        import datetime as _dt
        return jsonify({"projects": monitor_data.compute_project_heat(),
                        "generated": _dt.datetime.now(_dt.timezone.utc).isoformat()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/servers")
def api_servers():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(server_metrics.collect())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/costs")
def api_costs():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(cost_engine.cost_overview())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/costs/alerts")
def api_cost_alerts():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        alerts = cost_engine.compute_alerts()
        # persist fresh ones (deduped) for the record; never blocks the response
        try:
            cost_engine.write_alerts(alerts)
        except Exception:
            pass
        return jsonify({"alerts": alerts, "count": len(alerts),
                        "estimate_based": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/costs/review", methods=["POST"])
def api_costs_review():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(force=True, silent=True) or {}
    idea_id = (data.get("idea_id") or "").strip()
    action = (data.get("action") or "").strip()
    note = data.get("note", "")
    if action == "queue":
        return jsonify({"queue": cost_engine.review_queue()})
    res = cost_engine.set_review(idea_id, action, note)
    code = 200 if res.get("ok") else 400
    return jsonify(res), code


@app.route("/api/summary")
def api_summary():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    window = (request.args.get("window") or "day").strip().lower()
    hl = request.args.get("headline", "1") != "0"
    try:
        return jsonify(summary_data.summarize(window, with_headline=hl))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/area/<node_id>")
def api_area(node_id):
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(area_detail.area_summary(node_id))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/area/<node_id>/conversation")
def api_area_conversation(node_id):
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    try:
        return jsonify(area_detail.area_conversation(node_id))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/send", methods=["POST"])
def api_send():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(force=True, silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    targets = data.get("targets") or []
    title = (data.get("title") or "").strip()
    if not prompt:
        return jsonify({"error": "empty prompt"}), 400
    if not targets:
        return jsonify({"error": "no targets selected"}), 400
    meta = {"title": title, "owner": OWNER_EMAIL,
            "via": "cloudflare" if cf_email() else "access-code"}
    results = adapters.dispatch(CFG, targets, prompt, meta)
    entry = board.append_entry({"title": title or None, "prompt": prompt,
                                "targets": targets, "results": results, "meta": meta})
    gh = board.commit_to_github(CFG)
    return jsonify({"ok": True, "entry": entry, "board_commit": gh})


@app.route("/api/board")
def api_board():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"entries": list(reversed(board.read_ledger(limit=100)))})


# ============================================================================
#  Durable founder Queue (calitoy-command #23)
#  Owner-only, CSRF-token guarded, idempotent on request_id. The queue owns
#  order/priority/lanes/leases; the canonical Core ledger owns task identity.
# ============================================================================
def _csrf_token():
    """Scoped CSRF token bound to the current signed session cookie."""
    cookie = request.cookies.get("cc_session", "")
    return hmac.new(_SIGN_KEY, ("csrf|" + cookie).encode(), hashlib.sha256).hexdigest()[:32]


def _csrf_ok():
    sent = request.headers.get("X-CC-CSRF", "")
    return bool(sent) and hmac.compare_digest(sent, _csrf_token())


def _queue_guard():
    """Return (company, None) or (None, error_response)."""
    if not authed():
        return None, (jsonify({"error": "unauthorized"}), 401)
    if not _csrf_ok():
        return None, (jsonify({"error": "csrf token missing or invalid"}), 403)
    data = request.get_json(force=True, silent=True) or {}
    company = (data.get("company") or request.args.get("company") or "calitoy").lower()
    if company not in queue_store.COMPANIES:
        return None, (jsonify({"error": "unknown company"}), 400)
    return (company, data), None


def _qid_guard():
    if not authed():
        return None, (jsonify({"error": "unauthorized"}), 401)
    if not _csrf_ok():
        return None, (jsonify({"error": "csrf token missing or invalid"}), 403)
    data = request.get_json(force=True, silent=True) or {}
    company = (data.get("company") or request.args.get("company") or "calitoy").lower()
    if company not in queue_store.COMPANIES:
        return None, (jsonify({"error": "unknown company"}), 400)
    return (company, data), None


@app.route("/api/queue")
def api_queue():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    company = (request.args.get("company") or "calitoy").lower()
    if company not in queue_store.COMPANIES:
        return jsonify({"error": "unknown company"}), 400
    try:
        view = queue_store.board(company)
        view["tasks"] = queue_store.list_tasks(
            company,
            status=request.args.get("status") or None,
            priority=request.args.get("priority") or None,
            q=request.args.get("q") or None)
        view["csrf"] = _csrf_token()
        view["lanes_order"] = list(queue_store.LANES)
        return jsonify(view)
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/queue/create", methods=["POST"])
def api_queue_create():
    g, err = _queue_guard()
    if err:
        return err
    company, data = g
    try:
        task = queue_store.create_task(
            company,
            data.get("title", ""),
            data.get("request_id", ""),
            actor=OWNER_EMAIL or "founder",
            description=data.get("description", ""),
            status=data.get("status", "backlog"),
            priority_class=data.get("priority_class", "P3"),
            owner=data.get("owner"),
            due_at=data.get("due_at"),
            deps=data.get("deps"),
            canonical_task_id=data.get("canonical_task_id"),
            source_link=data.get("source_link", ""),
            capability=data.get("capability"))
        return jsonify({"ok": True, "task": task})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/<queue_id>/update", methods=["POST"])
def api_queue_update(queue_id):
    g, err = _qid_guard()
    if err:
        return err
    company, data = g
    fields = {k: v for k, v in data.items()
              if k not in ("company", "request_id", "reason", "expected_version")}
    try:
        if data.get("expected_version") is None:
            return jsonify({"error": "expected_version is required; refresh the task"}), 409
        task = queue_store.update_task(
            company, queue_id, data.get("request_id", ""),
            actor=OWNER_EMAIL or "founder", reason=data.get("reason", ""),
            expected_version=data.get("expected_version"), **fields)
        return jsonify({"ok": True, "task": task})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/reorder", methods=["POST"])
def api_queue_reorder():
    g, err = _queue_guard()
    if err:
        return err
    company, data = g
    try:
        if not isinstance(data.get("expected_versions"), dict):
            return jsonify({"error": "expected_versions is required; refresh the queue"}), 409
        out = queue_store.reorder(
            company, data.get("status", ""), data.get("order") or [],
            data.get("request_id", ""), actor=OWNER_EMAIL or "founder",
            reason=data.get("reason", ""), expected_versions=data.get("expected_versions"))
        return jsonify({"ok": True, "result": out})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/<queue_id>/transition", methods=["POST"])
def api_queue_transition(queue_id):
    g, err = _qid_guard()
    if err:
        return err
    company, data = g
    try:
        if data.get("expected_version") is None:
            return jsonify({"error": "expected_version is required; refresh the task"}), 409
        task = queue_store.transition(
            company, queue_id, data.get("status", ""), data.get("request_id", ""),
            actor=OWNER_EMAIL or "founder", reason=data.get("reason", ""),
            expected_version=data.get("expected_version"))
        return jsonify({"ok": True, "task": task})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/<queue_id>/archive", methods=["POST"])
def api_queue_archive(queue_id):
    g, err = _qid_guard()
    if err:
        return err
    company, data = g
    try:
        if data.get("expected_version") is None:
            return jsonify({"error": "expected_version is required; refresh the task"}), 409
        task = queue_store.set_archived(
            company, queue_id, bool(data.get("archived", True)), data.get("request_id", ""),
            actor=OWNER_EMAIL or "founder", reason=data.get("reason", ""),
            expected_version=data.get("expected_version"))
        return jsonify({"ok": True, "task": task})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/<queue_id>/audit")
def api_queue_audit(queue_id):
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    company = (request.args.get("company") or "calitoy").lower()
    if company not in queue_store.COMPANIES:
        return jsonify({"error": "unknown company"}), 400
    try:
        return jsonify({"events": queue_store.audit_history(company, queue_id)})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/stop", methods=["POST"])
def api_queue_stop():
    g, err = _queue_guard()
    if err:
        return err
    company, data = g
    try:
        out = queue_store.emergency_stop(
            company, bool(data.get("stopped", True)), data.get("request_id", ""),
            actor=OWNER_EMAIL or "founder", reason=data.get("reason", ""))
        return jsonify({"ok": True, "control": out})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/claim", methods=["POST"])
def api_queue_claim():
    g, err = _queue_guard()
    if err:
        return err
    company, data = g
    try:
        task = queue_store.claim(
            company, data.get("worker", "coo"), data.get("request_id", ""),
            ack_seconds=int(data.get("ack_seconds", queue_store.DEFAULT_ACK_SECONDS)),
            lease_seconds=int(data.get("lease_seconds", queue_store.DEFAULT_LEASE_SECONDS)))
        return jsonify({"ok": True, "task": task})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/<queue_id>/ack", methods=["POST"])
def api_queue_ack(queue_id):
    g, err = _qid_guard()
    if err:
        return err
    company, data = g
    try:
        out = queue_store.acknowledge(
            company, queue_id, data.get("worker", ""), data.get("request_id", ""))
        return jsonify({"ok": True, "lease": out})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/queue/sweep", methods=["POST"])
def api_queue_sweep():
    g, err = _queue_guard()
    if err:
        return err
    company, data = g
    try:
        out = queue_store.expire_leases(company, data.get("request_id", ""))
        return jsonify({"ok": True, "recovered": out})
    except queue_store.QueueError as e:
        return jsonify({"error": str(e)}), 400


# ============================================================================
#  Conversational voice assistant ("🎙️ Talk")
#  Browser does all audio (Web Speech API). This route only turns the running
#  conversation into an LLM reply, grounded in live command-center context.
# ============================================================================
import urllib.request as _urlreq  # noqa: E402

_IMDS = "http://169.254.169.254/latest"
_META_CACHE = {"ts": 0.0, "token": "", "user_data": None}
_META_TTL = 300  # 5 min


def _imds_meta():
    """Cached IMDSv2 token + user-data (refreshed every ~5 min). Minting a new
    token invalidates the previous one, so we reuse within the TTL."""
    now = time.time()
    if _META_CACHE["user_data"] is not None and (now - _META_CACHE["ts"]) < _META_TTL:
        return _META_CACHE["user_data"]
    # mint token
    req = _urlreq.Request(_IMDS + "/api/token", method="PUT",
                          headers={"X-abacus-vm-metadata-token-ttl-seconds": "600"})
    with _urlreq.urlopen(req, timeout=3) as r:
        token = r.read().decode().strip()
    req2 = _urlreq.Request(_IMDS + "/user-data",
                           headers={"X-abacus-vm-metadata-token": token})
    with _urlreq.urlopen(req2, timeout=3) as r:
        user_data = json.loads(r.read().decode())
    _META_CACHE.update({"ts": now, "token": token, "user_data": user_data})
    return user_data


def _talk_context():
    """Concise live command-center snapshot for the system prompt."""
    try:
        m = monitor_data.build()
    except Exception as e:
        return f"(live monitor context unavailable: {str(e)[:80]})"
    offices = [n for n in m.get("nodes", []) if n.get("kind") == "office"]
    working = [n["name"] for n in offices if n.get("status") == "working"]
    blocked = [f"{n['name']}: {n.get('blocker') or 'blocked'}" for n in offices if n.get("blocked")]
    hb = m.get("hb_age_min")
    lines = [
        f"JEV health score: {m.get('jev_score')}/100.",
        f"Cycle: {m.get('cycle')} ({m.get('pst') or 'n/a'} PST).",
        f"Worker/bridge responsive: {'yes' if m.get('responsive') else 'NO (worker down)'}.",
        f"Heartbeat age: {str(hb) + ' min' if hb is not None else 'unknown'}.",
        f"Active blockers: {m.get('blocker_count', 0)}.",
    ]
    if blocked:
        lines.append("Blocked offices — " + "; ".join(blocked[:6]) + ".")
    if working:
        lines.append("Working now — " + ", ".join(working[:8]) + ".")
    return "\n".join(lines)


_TALK_SYSTEM = (
    "You are Joss Calitoy's voice oversight assistant for the Calitoy autonomous "
    "workforce (CALQ, Schedule Guardian, the Hermes offices, OVH team, and the "
    "SuperComputer agent). You are spoken aloud, so reply in a few short sentences, "
    "plain language, no markdown, no lists unless asked. Be factual and terse. When "
    "Joss faces a choice, give 2-3 options and recommend one. Prefer concrete next "
    "actions. You may answer general questions too, but stay brief. Current live "
    "command-center status:\n{ctx}"
)


def _llm_reply(messages, timeout=4.0):
    """Call the VM LLM (gemini-3.8-flash) with a context-grounded system prompt.
    Returns (reply_text, error_bool)."""
    ctx = _talk_context()
    sys_msg = {"role": "system", "content": _TALK_SYSTEM.format(ctx=ctx)}
    # keep only role/content, cap to last 12 turns
    clean = []
    for m in (messages or [])[-12:]:
        role = m.get("role")
        content = (m.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            clean.append({"role": role, "content": content[:4000]})
    if not clean:
        return ("I didn't catch that — say it again?", False)
    payload = {"model": "gemini-3.8-flash", "messages": [sys_msg] + clean,
               "temperature": 0.4}
    try:
        ud = _imds_meta()
        base = ud.get("llm_base_url", "https://routellm.abacus.ai/v1").rstrip("/")
        key = os.environ.get("ABACUS_API_KEY") or ud.get("abacus_api_key", "")
    except Exception as e:
        return (f"I can't reach my language service right now ({str(e)[:50]}).", True)

    def _post(model):
        body = dict(payload); body["model"] = model
        req = _urlreq.Request(base + "/chat/completions",
                              data=json.dumps(body).encode(),
                              headers={"Authorization": "Bearer " + key,
                                       "Content-Type": "application/json"},
                              method="POST")
        with _urlreq.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        return data["choices"][0]["message"]["content"].strip()

    try:
        return (_post("gemini-3.8-flash"), False)
    except Exception:
        try:
            return (_post("gpt-5.4-mini"), False)  # fallback model
        except Exception as e:
            return (f"My language service didn't respond just now ({str(e)[:50]}). "
                    "Try again in a moment.", True)


@app.route("/api/talk", methods=["POST"])
def api_talk():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(force=True, silent=True) or {}
    messages = data.get("messages") or []
    reply, err = _llm_reply(messages)
    out = {"reply": reply}
    if err:
        out["error"] = True
    return jsonify(out), 200


# ============================================================================
#  Twitter Opportunity Scanner — review queue endpoints
#  Surfaces 🟡 REVIEW items on the monitor with one-click Signal / Noise buttons.
# ============================================================================
_SCANNER_DIR = os.path.join(os.path.dirname(ROOT), "twitter_scanner")


def _scanner_path(name):
    return os.path.join(_SCANNER_DIR, name)


def _load_scanner_jsonl(name, limit=100):
    path = _scanner_path(name)
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out[-limit:]


def _rewrite_scanner_jsonl(name, records):
    path = _scanner_path(name)
    os.makedirs(_SCANNER_DIR, exist_ok=True)
    with open(path, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


@app.route("/api/scanner/review")
def api_scanner_review():
    """Return open REVIEW items for the monitor quick-action panel."""
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    items = _load_scanner_jsonl("review.jsonl")
    # Only surface items not yet actioned
    open_items = [i for i in items if not i.get("actioned")]
    return jsonify({"items": open_items, "total": len(open_items)})


@app.route("/api/scanner/signals")
def api_scanner_signals():
    """Return recent SIGNAL items."""
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    items = _load_scanner_jsonl("signals.jsonl", limit=50)
    return jsonify({"items": list(reversed(items)), "total": len(items)})


@app.route("/api/scanner/runs")
def api_scanner_runs():
    """Return recent run summaries."""
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    items = _load_scanner_jsonl("runs.jsonl", limit=20)
    return jsonify({"runs": list(reversed(items))})


@app.route("/api/scanner/action", methods=["POST"])
def api_scanner_action():
    """
    One-click action on a REVIEW item.
    Body: {tweet_url: str, action: "signal" | "noise"}
    Moves the item from review.jsonl to signals.jsonl or noise.jsonl.
    """
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(force=True, silent=True) or {}
    tweet_url = (data.get("tweet_url") or "").strip()
    action = (data.get("action") or "").strip()
    if not tweet_url or action not in ("signal", "noise"):
        return jsonify({"ok": False, "detail": "need tweet_url and action=signal|noise"}), 400

    items = _load_scanner_jsonl("review.jsonl")
    target = None
    remaining = []
    for item in items:
        if item.get("tweet_url") == tweet_url and not item.get("actioned"):
            target = item
        else:
            remaining.append(item)

    if not target:
        return jsonify({"ok": False, "detail": "item not found in review queue"}), 404

    target["actioned"] = action
    target["actioned_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    target["actioned_by"] = "joss"

    if action == "signal":
        target["label"] = "SIGNAL"
        with open(_scanner_path("signals.jsonl"), "a") as f:
            f.write(json.dumps(target) + "\n")
    else:
        target["label"] = "NOISE"
        with open(_scanner_path("noise.jsonl"), "a") as f:
            f.write(json.dumps(target) + "\n")

    _rewrite_scanner_jsonl("review.jsonl", remaining)
    return jsonify({"ok": True, "action": action, "remaining": len(remaining)})


import datetime  # noqa: E402 — ensure datetime available for scanner routes


if __name__ == "__main__":
    port = int(CFG.get("PORT", "7007"))
    app.run(host="127.0.0.1", port=port)
