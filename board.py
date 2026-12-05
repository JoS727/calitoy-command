"""
Running board — the single source of truth for "what we are building together
and where it currently is". Every prompt and every target's result is appended
here (JSONL, append-only, so nothing is ever lost), rendered to markdown, and
committed to GitHub.
"""
import json
import os
import re
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
BOARD_DIR = os.path.join(ROOT, "board")
LEDGER = os.path.join(BOARD_DIR, "ledger.jsonl")
BOARD_MD = os.path.join(BOARD_DIR, "RUNNING_BOARD.md")
PUBLISH = os.path.join(ROOT, "publish")

_lock = threading.Lock()


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def append_entry(entry):
    """Append one immutable entry to the ledger. Returns the stored entry."""
    os.makedirs(BOARD_DIR, exist_ok=True)
    entry.setdefault("ts", _now())
    with _lock:
        with open(LEDGER, "a") as f:
            f.write(json.dumps(entry) + "\n")
    return entry


def read_ledger(limit=200):
    if not os.path.exists(LEDGER):
        return []
    out = []
    with open(LEDGER) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out[-limit:]


def render_markdown():
    entries = read_ledger(limit=500)
    L = ["# Calitoy — Running Board",
         "",
         "_The live ledger of everything routed through the command center, newest first. "
         "Append-only — nothing is ever lost._",
         "",
         f"_Last update: {_now()} · {len(entries)} entries_",
         ""]
    for e in reversed(entries):
        L.append(f"## {e.get('ts','?')} — {e.get('title') or (e.get('prompt','')[:60])}")
        if e.get("prompt"):
            L.append("")
            L.append("> " + e["prompt"].replace("\n", "\n> "))
        results = e.get("results") or {}
        if results:
            L.append("")
            L.append("| Target | Status | Detail |")
            L.append("|---|---|---|")
            for tgt, r in results.items():
                status = r.get("status", "?")
                detail = (r.get("detail", "") or "").replace("|", "\\|").replace("\n", " ")
                if len(detail) > 120:
                    detail = detail[:117] + "..."
                L.append(f"| {tgt} | {status} | {detail} |")
        L.append("")
    return "\n".join(L)


def write_markdown():
    os.makedirs(BOARD_DIR, exist_ok=True)
    md = render_markdown()
    with open(BOARD_MD, "w") as f:
        f.write(md)
    return BOARD_MD


def _pat():
    try:
        d = json.load(open("/home/ubuntu/.config/abacusai_auth_secrets.json"))
        s = (d.get("github pat") or d.get("github"))["secrets"]
        return s.get("token", {}).get("value", "")
    except Exception:
        return ""


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def commit_to_github(cfg):
    """Commit the board + ledger to the GitHub board repo. Non-fatal on failure."""
    repo = cfg.get("GITHUB_BOARD_REPO")
    if not repo:
        return {"status": "skipped", "detail": "no GITHUB_BOARD_REPO"}
    pat = _pat()
    if not pat:
        return {"status": "skipped", "detail": "no PAT in secrets"}
    write_markdown()
    os.makedirs(PUBLISH, exist_ok=True)
    name = cfg.get("GIT_NAME", "JoS727")
    url = f"https://{name}:{pat}@github.com/{repo}.git"
    if not os.path.isdir(os.path.join(PUBLISH, ".git")):
        _run(f"git -C '{PUBLISH}' init -q")
        _run(f"git -C '{PUBLISH}' remote add origin '{url}'")
        _run(f"git -C '{PUBLISH}' fetch -q origin main && git -C '{PUBLISH}' checkout -q -B main origin/main", timeout=40)
    else:
        _run(f"git -C '{PUBLISH}' remote set-url origin '{url}'")
    _run(f"git -C '{PUBLISH}' checkout -q -B main")
    _run(f"cp '{BOARD_MD}' '{os.path.join(PUBLISH, 'RUNNING_BOARD.md')}'")
    _run(f"cp '{LEDGER}' '{os.path.join(PUBLISH, 'ledger.jsonl')}'")
    _run(f"git -C '{PUBLISH}' add -A")
    rc, out, err = _run(
        f"git -C '{PUBLISH}' -c user.email='{cfg.get('GIT_EMAIL')}' "
        f"-c user.name='{name}' commit -q -m 'board update {_now()}'")
    rc, out, err = _run(f"git -C '{PUBLISH}' push origin main", timeout=60)
    # scrub token from on-disk remote
    _run(f"git -C '{PUBLISH}' remote set-url origin 'https://github.com/{repo}.git'")
    if rc == 0:
        return {"status": "ok", "detail": f"pushed to {repo}"}
    # "nothing to commit" is a benign no-op
    if "nothing to commit" in (out + err).lower():
        return {"status": "ok", "detail": "no change"}
    return {"status": "warn", "detail": (err or out)[:160]}
