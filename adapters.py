"""
Dispatch adapters. Each takes (cfg, prompt, meta) and returns
{"status": "...", "detail": "..."}.

Status vocabulary:
  ok        — delivered / actioned
  queued    — recorded locally for the agent to pick up
  inert     — target not configured yet (no channel set) — nothing lost, just not routed
  error     — tried and failed (reason in detail)
"""
import json
import os
import subprocess
import time
import urllib.request


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:
        return 1, "", str(e)


def _pat():
    try:
        d = json.load(open("/home/ubuntu/.config/abacusai_auth_secrets.json"))
        s = (d.get("github pat") or d.get("github"))["secrets"]
        return s.get("token", {}).get("value", "")
    except Exception:
        return ""


def _post_json(url, payload, timeout=20, extra_headers=None):
    data = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json",
               "User-Agent": "calitoy-command/1.0"}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(2000).decode("utf-8", "replace")


def _calq_bridge_token(path="/home/ubuntu/.config/calq_bridge_token"):
    """Read the shared bridge bearer token at REQUEST time. Never cached, never
    logged. Returns '' when the token file is absent (bridge ships token-less)."""
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return ""


# ---------------------------------------------------------------- SuperComputer
def send_supercomputer(cfg, prompt, meta):
    """Drop the prompt into an inbox file the agent reads in future conversations."""
    inbox = cfg.get("SC_INBOX", "/home/ubuntu/comms/command_inbox.jsonl")
    try:
        os.makedirs(os.path.dirname(inbox), exist_ok=True)
        with open(inbox, "a") as f:
            f.write(json.dumps({"ts": _now(), "from": "7.calitoy.com",
                                "prompt": prompt, "meta": meta}) + "\n")
        return {"status": "queued", "detail": f"written to agent inbox ({os.path.basename(inbox)})"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


# ------------------------------------------------------------------------ core8
def send_core8(cfg, prompt, meta):
    host = cfg.get("CORE8_HOST"); user = cfg.get("CORE8_USER", "root")
    port = cfg.get("CORE8_SSH_PORT", "22"); key = cfg.get("CORE8_KEY")
    remote = cfg.get("CORE8_REMOTE_INBOX", "/root/command_inbox.jsonl")
    if not host:
        return {"status": "inert", "detail": "CORE8_HOST not set"}
    payload = json.dumps({"ts": _now(), "from": "7.calitoy.com", "prompt": prompt, "meta": meta})
    # Append the JSON line to the remote inbox over ssh (stdin), no TTY.
    cmd = (f"printf %s {_shq(payload + chr(10))} | ssh -i {_shq(key)} -p {port} "
           f"-o StrictHostKeyChecking=no -o ConnectTimeout=12 -o BatchMode=yes "
           f"{user}@{host} {_shq('cat >> ' + remote)}")
    rc, out, err = _run(cmd, timeout=25)
    if rc == 0:
        return {"status": "ok", "detail": f"queued on core8 ({remote})"}
    reason = err or out or f"rc={rc}"
    if "permission denied" in reason.lower() or "publickey" in reason.lower():
        return {"status": "error", "detail": "core8 SSH key not authorized yet — authorize ~/.ssh/core8.pub on core8"}
    return {"status": "error", "detail": reason[:160]}


def _shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


# ----------------------------------------------------------------------- GitHub
def send_github(cfg, prompt, meta):
    """Open an issue on the board repo — 'fill in github when necessary'."""
    repo = cfg.get("GITHUB_BOARD_REPO")
    if not repo:
        return {"status": "inert", "detail": "GITHUB_BOARD_REPO not set"}
    pat = _pat()
    if not pat:
        return {"status": "error", "detail": "no PAT in secrets"}
    title = (meta.get("title") or prompt.strip().splitlines()[0] if prompt.strip() else "Command")[:80]
    body = f"Routed from 7.calitoy.com command center at {_now()}.\n\n{prompt}"
    data = json.dumps({"title": f"[command] {title}", "body": body,
                       "labels": ["command-center"]}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues", data=data,
                                 headers={"Authorization": f"token {pat}",
                                          "Accept": "application/vnd.github+json",
                                          "User-Agent": "calitoy-command/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            j = json.loads(r.read().decode())
            return {"status": "ok", "detail": f"issue #{j.get('number')}: {j.get('html_url','')}"}
    except Exception as e:
        return {"status": "error", "detail": str(e)[:160]}


# --------------------------------------------------------------------- OVH team
def send_ovh_team(cfg, prompt, meta):
    webhook = cfg.get("OVH_TEAM_WEBHOOK")
    email = cfg.get("OVH_TEAM_EMAIL")
    if webhook:
        try:
            st, _ = _post_json(webhook, {"from": "7.calitoy.com", "prompt": prompt, "meta": meta})
            return {"status": "ok" if st < 300 else "error", "detail": f"webhook HTTP {st}"}
        except Exception as e:
            return {"status": "error", "detail": str(e)[:160]}
    if email:
        return _send_platform_email(email, meta.get("title") or "Command from 7.calitoy.com", prompt)
    return {"status": "inert", "detail": "OVH channel not configured (set OVH_TEAM_EMAIL or OVH_TEAM_WEBHOOK)"}


# ------------------------------------------------------------------------- CALQ
def send_calq(cfg, prompt, meta):
    webhook = cfg.get("CALQ_WEBHOOK")
    if not webhook:
        return {"status": "inert", "detail": "CALQ channel not configured (set CALQ_WEBHOOK)"}
    token = _calq_bridge_token()
    if not token:
        return {"status": "inert",
                "detail": "CALQ bridge token not placed yet (expected at "
                          "/home/ubuntu/.config/calq_bridge_token) — nothing routed, nothing lost"}
    try:
        st, _ = _post_json(webhook, {"from": "7.calitoy.com", "prompt": prompt, "meta": meta},
                           extra_headers={"Authorization": f"Bearer {token}"})
        return {"status": "ok" if st < 300 else "error", "detail": f"bridge HTTP {st}"}
    except Exception as e:
        return {"status": "error", "detail": str(e)[:160]}


# -------------------------------------------------------------------------- Mac
def send_mac(cfg, prompt, meta):
    webhook = cfg.get("MAC_WEBHOOK")
    if not webhook:
        return {"status": "inert",
                "detail": "Mac not reachable from the cloud VM — set MAC_WEBHOOK (relay on the Mac / desktop app) to activate"}
    try:
        st, _ = _post_json(webhook, {"from": "7.calitoy.com", "prompt": prompt, "meta": meta})
        return {"status": "ok" if st < 300 else "error", "detail": f"webhook HTTP {st}"}
    except Exception as e:
        return {"status": "error", "detail": str(e)[:160]}


def _send_platform_email(to, subject, body):
    key = os.environ.get("ABACUS_API_KEY", "")
    base = os.environ.get("ABACUS_API_BASE_URL", "")
    if not key or not base:
        return {"status": "error", "detail": "platform email env not available"}
    cmd = (f"curl -s -o /dev/null -w '%{{http_code}}' -X POST '{base}/api/sendEmail' "
           f"-H 'apiKey: {key}' -F email={_shq(to)} -F subject={_shq(subject)} "
           f"-F body={_shq(body)}")
    rc, out, err = _run(cmd, timeout=25)
    if rc == 0 and out.startswith(("2", "20")):
        return {"status": "ok", "detail": f"emailed {to}"}
    return {"status": "error", "detail": f"email HTTP {out or err}"[:160]}


ADAPTERS = {
    "supercomputer": send_supercomputer,
    "core8": send_core8,
    "github": send_github,
    "ovh_team": send_ovh_team,
    "calq": send_calq,
    "mac": send_mac,
}

LABELS = {
    "supercomputer": "SuperComputer (agent)",
    "core8": "core8 (OVH VPS)",
    "github": "GitHub",
    "ovh_team": "OVH team",
    "calq": "CALQ",
    "mac": "This Mac",
}


def dispatch(cfg, targets, prompt, meta):
    results = {}
    for t in targets:
        fn = ADAPTERS.get(t)
        if not fn:
            results[t] = {"status": "error", "detail": "unknown target"}
            continue
        try:
            results[t] = fn(cfg, prompt, meta)
        except Exception as e:
            results[t] = {"status": "error", "detail": str(e)[:160]}
    return results
