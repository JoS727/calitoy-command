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


if __name__ == "__main__":
    port = int(CFG.get("PORT", "7007"))
    app.run(host="127.0.0.1", port=port)
