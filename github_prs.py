"""Founder-controlled GitHub PR desk for the Monitor.

Copilot is invoked only through GitHub's dedicated Copilot code-review endpoint.
It is never assigned as a coding agent and no Copilot change is applied automatically.
Merges require a fresh head SHA, completed Copilot review, passing checks (when
checks exist), a clean mergeable PR, and an explicit founder action in the UI.
"""
import datetime
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

import adapters

API = "https://api.github.com"
USER_AGENT = "calitoy-command-monitor/1.0"
COPILOT_LOGIN = "copilot-pull-request-reviewer[bot]"


def _repo_list(cfg):
    raw = cfg.get("GITHUB_PR_REPOS") or cfg.get("GITHUB_BOARD_REPO", "")
    return list(dict.fromkeys(x.strip() for x in raw.split(",") if x.strip()))


def _headers():
    token = adapters._pat()
    if not token:
        raise RuntimeError("GitHub token unavailable on Monitor host")
    return {"Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": USER_AGENT}


def _call(method, path, payload=None):
    headers = _headers()
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            raw = response.read().decode("utf-8", "replace")
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {"message": raw[:300]}
        body["_http_status"] = exc.code
        return exc.code, body


def _db_path():
    from queue_store import QUEUE_DIR
    os.makedirs(QUEUE_DIR, exist_ok=True)
    return os.path.join(QUEUE_DIR, "github_pr_reviews.db")


def _db():
    c = sqlite3.connect(_db_path(), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS copilot_review_requests (
        repo TEXT NOT NULL, pr_number INTEGER NOT NULL, head_sha TEXT NOT NULL,
        state TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL,
        PRIMARY KEY(repo, pr_number, head_sha))""")
    return c


def _review_record(repo, number, sha):
    c = _db()
    try:
        row = c.execute("SELECT * FROM copilot_review_requests WHERE repo=? AND pr_number=? AND head_sha=?",
                        (repo, number, sha)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def _save_review_record(repo, number, sha, state, detail=""):
    c = _db()
    try:
        c.execute("INSERT INTO copilot_review_requests (repo,pr_number,head_sha,state,detail,updated_at) "
                  "VALUES (?,?,?,?,?,?) ON CONFLICT(repo,pr_number,head_sha) DO UPDATE SET "
                  "state=excluded.state,detail=excluded.detail,updated_at=excluded.updated_at",
                  (repo, number, sha, state, detail[:500], int(time.time())))
        c.commit()
    finally:
        c.close()


def request_copilot_review(repo, number, sha, force=False):
    """Request a review-only Copilot pass once per head SHA unless explicitly retried."""
    old = _review_record(repo, number, sha)
    if old and not force:
        return {"state": old["state"], "detail": old["detail"]}
    path = "/repos/%s/pulls/%s/copilot-code-review" % (repo, int(number))
    status, body = _call("POST", path, {})
    if status == 201:
        state, detail = "pending", "Copilot code review requested for this commit."
    elif status == 409:
        state, detail = "pending", "Copilot review is already pending for this commit."
    else:
        state = "unavailable"
        detail = body.get("message") or body.get("failure_reason") or ("GitHub HTTP %s" % status)
    _save_review_record(repo, number, sha, state, detail)
    return {"state": state, "detail": detail}


def _checks(repo, sha):
    encoded = urllib.parse.quote(sha, safe="")
    status, checks = _call("GET", "/repos/%s/commits/%s/check-runs?per_page=100" % (repo, encoded))
    if status != 200:
        return {"state": "unknown", "total": 0, "items": [],
                "detail": checks.get("message", "Could not read check runs.")}
    legacy_status, combined = _call("GET", "/repos/%s/commits/%s/status" % (repo, encoded))
    if legacy_status != 200:
        return {"state": "unknown", "total": 0, "items": [],
                "detail": combined.get("message", "Could not read commit statuses.")}
    items = checks.get("check_runs") or []
    statuses = combined.get("statuses") or []
    bad = [x for x in items if x.get("status") == "completed" and
           x.get("conclusion") not in ("success", "neutral", "skipped")]
    pending = [x for x in items if x.get("status") != "completed"]
    legacy_bad = [x for x in statuses if x.get("state") in ("failure", "error")]
    legacy_pending = [x for x in statuses if x.get("state") == "pending"]
    if bad or legacy_bad:
        state = "failed"
    elif pending or legacy_pending:
        state = "pending"
    elif items or statuses:
        state = "success"
    else:
        state = "none"
    all_items = [{"name": x.get("name", "check"), "status": x.get("status"),
                  "conclusion": x.get("conclusion")} for x in items]
    all_items.extend({"name": x.get("context", "status"), "status": x.get("state"),
                      "conclusion": x.get("state")} for x in statuses)
    return {"state": state, "total": len(items) + len(statuses),
            "items": all_items,
            "detail": "%d check/status result(s): %s" % (len(all_items), state)}


def _copilot_review(repo, number, sha, review_record):
    status, reviews = _call("GET", "/repos/%s/pulls/%s/reviews?per_page=100" % (repo, int(number)))
    if status != 200:
        return {"state": "unknown", "detail": reviews.get("message", "Could not read reviews."),
                "decision": "unknown"}
    current = [r for r in (reviews or []) if
               (r.get("user") or {}).get("login", "").lower() == COPILOT_LOGIN and
               (r.get("commit_id") or "") == sha]
    if current:
        latest = max(current, key=lambda r: r.get("submitted_at") or r.get("updated_at") or "")
        decision = (latest.get("state") or "").upper()
        if decision == "DISMISSED":
            return {"state": "not_requested", "decision": decision,
                    "detail": "Copilot review was dismissed; a fresh review is required."}
        submitted = latest.get("submitted_at") or latest.get("updated_at") or ""
        try:
            submitted_epoch = datetime.datetime.fromisoformat(submitted.replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError):
            submitted_epoch = 0
        if review_record and review_record["state"] == "pending" and review_record["updated_at"] > submitted_epoch:
            return {"state": "pending", "decision": "none",
                    "detail": "A newer Copilot review request is pending for this commit."}
        state = "changes_requested" if decision == "CHANGES_REQUESTED" else "complete"
        return {"state": state, "decision": decision,
                "detail": "Copilot review: " + (decision.lower().replace("_", " ") or "complete")}
    if review_record:
        return {"state": review_record["state"], "decision": "none",
                "detail": review_record["detail"]}
    return {"state": "not_requested", "decision": "none", "detail": "No Copilot review recorded."}


def _summarize_pr(repo, pr, auto_request=True):
    number = int(pr["number"])
    sha = ((pr.get("head") or {}).get("sha") or "")
    if not sha:
        raise RuntimeError("PR #%s has no head SHA" % number)
    review_record = _review_record(repo, number, sha)
    if auto_request and not pr.get("draft") and not review_record:
        request_copilot_review(repo, number, sha)
        review_record = _review_record(repo, number, sha)
    copilot = _copilot_review(repo, number, sha, review_record)
    checks = _checks(repo, sha)
    state = pr.get("state", "open")
    mergeable_state = pr.get("mergeable_state") or "unknown"
    reasons = []
    if state != "open": reasons.append("PR is not open")
    if pr.get("draft"): reasons.append("PR is draft")
    if pr.get("mergeable") is not True: reasons.append("GitHub has not confirmed mergeability")
    if mergeable_state != "clean": reasons.append("Merge state is %s, not clean" % mergeable_state)
    if checks["state"] in ("failed", "pending", "unknown"):
        reasons.append("Checks are %s" % checks["state"])
    if copilot["state"] != "complete":
        reasons.append("Copilot review is %s" % copilot["state"].replace("_", " "))
    if copilot.get("decision") == "CHANGES_REQUESTED":
        reasons.append("Copilot requested changes")
    return {
        "repo": repo, "number": number, "title": pr.get("title", ""),
        "url": pr.get("html_url", ""), "state": state, "draft": bool(pr.get("draft")),
        "head_ref": (pr.get("head") or {}).get("ref", ""),
        "base_ref": (pr.get("base") or {}).get("ref", ""),
        "head_sha": sha, "mergeable": pr.get("mergeable"),
        "mergeable_state": mergeable_state, "checks": checks,
        "copilot": copilot, "can_merge": not reasons,
        "merge_blockers": reasons,
    }


def list_pull_requests(cfg):
    out = []
    errors = []
    for repo in _repo_list(cfg):
        status, prs = _call("GET", "/repos/%s/pulls?state=open&per_page=100" % repo)
        if status != 200:
            errors.append({"repo": repo, "detail": prs.get("message", "GitHub request failed")})
            continue
        for pr in prs:
            try:
                out.append(_summarize_pr(repo, pr, auto_request=True))
            except Exception as exc:
                errors.append({"repo": repo, "number": pr.get("number"), "detail": str(exc)[:240]})
    out.sort(key=lambda x: (x["repo"], x["number"]))
    return {"pull_requests": out, "errors": errors, "copilot_mode": "review-only"}


def merge_pull_request(cfg, repo, number, expected_head_sha, merge_method="squash"):
    if repo not in _repo_list(cfg):
        raise ValueError("Repository is not enabled in Monitor GitHub settings")
    if merge_method not in ("squash", "merge", "rebase"):
        raise ValueError("Unsupported merge method")
    status, pr = _call("GET", "/repos/%s/pulls/%s" % (repo, int(number)))
    if status != 200:
        raise RuntimeError(pr.get("message", "Could not fetch PR"))
    if ((pr.get("head") or {}).get("sha") or "") != expected_head_sha:
        raise RuntimeError("PR head changed since the Monitor loaded it. Refresh and review again.")
    summary = _summarize_pr(repo, pr, auto_request=True)
    if not summary["can_merge"]:
        raise RuntimeError("Merge blocked: " + "; ".join(summary["merge_blockers"]))
    status, result = _call("PUT", "/repos/%s/pulls/%s/merge" % (repo, int(number)),
                           {"merge_method": merge_method, "sha": expected_head_sha})
    if status not in (200, 201) or not result.get("merged"):
        raise RuntimeError(result.get("message", "GitHub did not merge the pull request"))
    return {"merged": True, "sha": result.get("sha"),
            "message": result.get("message", "Pull request merged.")}
