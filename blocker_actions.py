"""
Blocker resolution layer for the Monitor view.

Lets Joss SOLVE blockers from the screen. Each blocker gets:
  - a live RE-CHECK (read-only; e.g. query GitHub PR state to see if it cleared)
  - a DISPATCH-TO-AGENT (route a work prompt to an agent to work the blocker)
  - a SQUASH / RESOLVE (acknowledge + clear the fingerprint -> node goes blue)
  - for actions that must be done by Joss (merge/undraft, spend money, post as
    Joss) we DO NOT act: we return a link + `needs_joss=True` so the UI shows a
    "do it yourself" button instead. (Autonomy rule: no money / no delete / no
    posting in Joss's name without a 24h hold.)

All state changes are logged to board/ledger.jsonl and resolutions.jsonl, and
are reversible (squash is un-squashable from the same screen).
"""
import json, os, re, time, datetime as dt
import urllib.request, urllib.error, urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.abspath(os.path.join(ROOT, "..", "shared"))
STATE = os.path.join(SHARED, "comms", "hourly_state.json")
RESOLUTIONS = os.path.join(ROOT, "board", "resolutions.jsonl")

import adapters  # reuse dispatch + _pat

def _now_iso(): return dt.datetime.now(dt.timezone.utc).isoformat()
def _pst(): return time.strftime("%Y-%m-%d %H:%M PST")

def _load(path, default):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return default

def _log(entry):
    entry = {"ts": _now_iso(), "pst": _pst(), **entry}
    os.makedirs(os.path.dirname(RESOLUTIONS), exist_ok=True)
    with open(RESOLUTIONS, "a") as f: f.write(json.dumps(entry) + "\n")
    return entry

# --- classify a blocker -> what kind of action can solve it ------------------
def _parse_pr(desc):
    """Return (repo, pr_number) if the blocker references a GitHub PR."""
    m = re.search(r"PR\s*#?(\d+)\s+on\s+([\w.-]+/[\w.-]+)", desc, re.I)
    if m: return (m.group(2), int(m.group(1)))
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)", desc, re.I)
    if m: return (m.group(1), int(m.group(2)))
    # bare "PR #13 on JoS727/Tarosyn-Production ..."
    m = re.search(r"([\w.-]+/[\w.-]+)", desc)
    m2 = re.search(r"#(\d+)", desc)
    if m and m2 and ("pr" in desc.lower() or "pull" in desc.lower()):
        return (m.group(1), int(m2.group(1)))
    return (None, None)

def _parse_label_error(desc):
    """Return (repo, label) for a 'gh issue create ... could not add label: X not found'
    error. The repo EXISTS here — only the label is missing, so this is auto-fixable."""
    m = re.search(r"could not add label:\s*['\"]?([^'\"]+?)['\"]?\s+not found", desc, re.I)
    if not m:
        return (None, None)
    label = m.group(1).strip()
    rm = re.search(r"\bon ([\w.-]+/[\w.-]+)", desc)
    return ((rm.group(1) if rm else None), label)

def _parse_missing_repo(desc):
    """Return owner/repo when a blocker is a 'repo does not exist / cannot resolve' error."""
    low = desc.lower()
    # A 'could not add label: X not found' is a MISSING LABEL, not a missing repo.
    if "label" in low and "not found" in low:
        return None
    if not any(k in low for k in ("could not resolve to a repository",
                                  "does not exist", "no repository")):
        return None
    # Prefer the quoted name GitHub reports:  ...name 'JoS727/C727'
    m = re.search(r"name ['\"]([\w.-]+/[\w.-]+)['\"]", desc)
    if m: return m.group(1)
    # Fallback: "... on OWNER/REPO failed"
    m = re.search(r"\bon ([\w.-]+/[\w.-]+)\b", desc)
    if m: return m.group(1)
    return None

def classify(fp, meta):
    desc = meta.get("desc", ""); cat = meta.get("category", "")
    repo, pr = _parse_pr(desc)
    hay = (cat + " " + desc).lower()
    needs_joss = any(k in hay for k in ("merge", "undraft", "approval", "approve", "spend", "pay", "$"))
    link = None; joss_action = None; fix = None
    lbl_repo, lbl_name = _parse_label_error(desc)
    missing_repo = _parse_missing_repo(desc)

    if lbl_repo and lbl_name:
        # Repo exists; a label it references is missing. Safe to auto-create.
        repo = lbl_repo
        needs_joss = False
        link = f"https://github.com/{lbl_repo}/labels"
        fix = (f"The repo {lbl_repo} exists, but the label '{lbl_name}' it needs "
               f"doesn't. Hit 'Dispatch' — it creates the label on the repo and "
               f"clears this. (The hourly runbook now self-heals labels too.)")
        return {"fp": fp, "category": cat, "desc": desc, "repo": repo, "pr": None,
                "link": link, "needs_joss": False, "joss_action": None,
                "fix": fix, "label": lbl_name}
    if repo and pr:
        link = f"https://github.com/{repo}/pull/{pr}"
        if needs_joss:
            joss_action = "Undraft + merge PR on GitHub"
    elif missing_repo:
        # The agent is filing work on a repo that does not exist -> owner must
        # create it or the backlog must be repointed. Both are owner decisions.
        repo = missing_repo
        needs_joss = True
        owner, name = (missing_repo.split("/", 1) + [""])[:2]
        link = f"https://github.com/new?owner={owner}&name={name}"
        joss_action = f"Create the missing repo {missing_repo} on GitHub"
        fix = (f"Agent is filing work on {missing_repo}, which returns 404 on GitHub. "
               f"Two ways to clear it — pick one: "
               f"(a) create {missing_repo} at github.com/new, then hit Re-check; or "
               f"(b) repoint the C727 backlog items to an existing repo (e.g. "
               f"JoS727/Tarosyn-Production) in "
               f"shared/runbooks/calq_hourly_accountability/run.py.")
    elif "ovh" in hay or "offramp" in hay:
        link = "https://www.ovh.com/manager/"
        joss_action = "Confirm OVH access / go-ahead"

    return {
        "fp": fp, "category": cat, "desc": desc,
        "repo": repo, "pr": pr, "link": link,
        "needs_joss": needs_joss,
        "joss_action": joss_action,
        "fix": fix,
    }

def list_blockers():
    state = _load(STATE, {})
    fps = state.get("blocker_fingerprints", {}) or {}
    out = []
    for fp, meta in fps.items():
        c = classify(fp, meta)
        c["first_seen"] = meta.get("first_seen", "")
        c["last_seen"] = meta.get("last_seen", "")
        out.append(c)
    return out

# --- RE-CHECK (read-only) ----------------------------------------------------
def recheck(fp):
    state = _load(STATE, {})
    meta = (state.get("blocker_fingerprints", {}) or {}).get(fp)
    if not meta: return {"ok": False, "detail": "blocker not found (may already be cleared)"}
    c = classify(fp, meta)
    # Missing-label blocker: re-check whether the label now exists on the repo.
    if c.get("label") and c.get("repo"):
        pat = adapters._pat()
        if not pat:
            return {"ok": True, "cleared": False,
                    "detail": f"No token to verify — hit Dispatch to create '{c['label']}'."}
        url = f"https://api.github.com/repos/{c['repo']}/labels/{urllib.parse.quote(c['label'])}"
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": f"token {pat}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "calitoy-command/1.0"})
            urllib.request.urlopen(req, timeout=20).read()
            _squash_fp(state, fp, f"auto: label '{c['label']}' now exists on {c['repo']}")
            return {"ok": True, "cleared": True,
                    "detail": f"Label '{c['label']}' exists on {c['repo']} — cleared."}
        except Exception:
            return {"ok": True, "cleared": False,
                    "detail": f"Label '{c['label']}' still missing on {c['repo']} — hit Dispatch."}
    if c["repo"] and c["pr"]:
        pat = adapters._pat()
        if not pat: return {"ok": False, "detail": "no GitHub token to re-check"}
        url = f"https://api.github.com/repos/{c['repo']}/pulls/{c['pr']}"
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": f"token {pat}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "calitoy-command/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read().decode())
            st = ("MERGED" if j.get("merged") else
                  ("DRAFT" if j.get("draft") else j.get("state", "?").upper()))
            cleared = bool(j.get("merged")) or j.get("state") == "closed"
            detail = (f"PR #{c['pr']} is {st} · mergeable={j.get('mergeable')} · "
                      f"head={ (j.get('head') or {}).get('sha','')[:10] }")
            if cleared:
                _squash_fp(state, fp, "auto: PR merged/closed on re-check")
            return {"ok": True, "cleared": cleared, "status": st, "detail": detail}
        except Exception as e:
            return {"ok": False, "detail": f"GitHub re-check failed: {str(e)[:120]}"}
    # Missing-repository blocker: re-check whether the repo now exists on GitHub.
    if c.get("repo") and not c.get("pr") and _parse_missing_repo(c.get("desc", "")):
        pat = adapters._pat()
        if not pat:
            return {"ok": True, "cleared": False,
                    "detail": f"No GitHub token to verify {c['repo']} — create it, then Squash."}
        url = f"https://api.github.com/repos/{c['repo']}"
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": f"token {pat}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "calitoy-command/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                r.read()
            _squash_fp(state, fp, f"auto: repo {c['repo']} now exists on re-check")
            return {"ok": True, "cleared": True,
                    "detail": f"{c['repo']} now exists — blocker cleared."}
        except Exception as e:
            exists = "404" not in str(e)
            return {"ok": True, "cleared": False,
                    "detail": (f"{c['repo']} still 404 — create it or repoint the backlog."
                               if not exists else f"Re-check error: {str(e)[:100]}")}
    return {"ok": True, "cleared": False,
            "detail": "No automated check for this blocker type — use Dispatch or Squash."}

# --- DISPATCH to an agent to work the blocker --------------------------------
def _gh_create_label(repo, name, color="ededed"):
    """Idempotently create a label on a repo via the GitHub API. Returns (ok, detail)."""
    pat = adapters._pat()
    if not pat:
        return False, "no GitHub token to create the label"
    data = json.dumps({"name": name, "color": color}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/labels", data=data,
        headers={"Authorization": f"token {pat}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "calitoy-command/1.0"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True, f"created label '{name}' on {repo}"
    except urllib.error.HTTPError as e:
        if e.code == 422:      # already exists
            return True, f"label '{name}' already exists on {repo}"
        return False, f"GitHub HTTP {e.code} creating label"
    except Exception as e:
        return False, str(e)[:120]

def dispatch_fix(fp, target="supercomputer", note=""):
    state = _load(STATE, {})
    meta = (state.get("blocker_fingerprints", {}) or {}).get(fp)
    if not meta: return {"ok": False, "detail": "blocker not found"}
    c = classify(fp, meta)
    # Label-missing blockers are auto-fixable: create the label, then clear.
    if c.get("label") and c.get("repo"):
        ok, detail = _gh_create_label(c["repo"], c["label"])
        _log({"action": "dispatch_label_fix", "fp": fp, "repo": c["repo"],
              "label": c["label"], "ok": ok, "detail": detail})
        if ok:
            _squash_fp(state, fp, f"auto: created missing label '{c['label']}' on {c['repo']}")
        return {"ok": ok, "detail": detail}
    prompt = (f"[BLOCKER WORK ORDER from Monitor]\n"
              f"Category: {c['category']}\nDetail: {c['desc']}\n"
              + (f"Link: {c['link']}\n" if c["link"] else "")
              + (f"Owner note: {note}\n" if note else "")
              + "\nWork this blocker to resolution. Do NOT merge, spend money, or post "
                "as Joss — if it needs that, report back what you need from him.")
    res = adapters.dispatch(adapters.CFG if hasattr(adapters, "CFG") else {}, [target], prompt,
                            {"title": f"Blocker: {c['category']}", "kind": "blocker_dispatch"})
    _log({"action": "dispatch", "fp": fp, "target": target, "note": note, "result": res})
    one = res.get(target, {})
    return {"ok": one.get("status") in ("ok", "queued"),
            "detail": f"{target}: {one.get('status')} — {one.get('detail','')}"}

# --- SQUASH / RESOLVE (clear fingerprint -> node turns blue) -----------------
def _squash_fp(state, fp, reason):
    fps = state.get("blocker_fingerprints", {}) or {}
    removed = fps.pop(fp, None)
    state["blocker_fingerprints"] = fps
    with open(STATE, "w") as f: json.dump(state, f, indent=2)
    _log({"action": "squash", "fp": fp, "reason": reason, "removed": removed})
    return removed

def squash(fp, note=""):
    state = _load(STATE, {})
    if fp not in (state.get("blocker_fingerprints", {}) or {}):
        return {"ok": False, "detail": "already cleared"}
    removed = _squash_fp(state, fp, note or "manual squash from Monitor")
    return {"ok": True, "detail": "Squashed — node will go blue on next refresh.",
            "removed": removed}

if __name__ == "__main__":
    print(json.dumps(list_blockers(), indent=2))
