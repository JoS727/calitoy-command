"""
server_metrics.py — lightweight server/workload + cost collector for the
Agent Monitor "Servers" panel.

Design goals (Joss is cost-sensitive): zero new dependencies, read-only, fast.
We never invent dollar amounts — costs come straight from servers_config.json,
which Joss edits. Live metrics are only read for the local VM (and optionally
RunPod); everything else is declared or heartbeat-derived.

Per-server shape returned by collect():
  {id, name, role, provider, status(up/down/unknown),
   workload_pct(or null), ram_used_gb, ram_total_gb, ram_pct(or null),
   vcpu, cost_usd_month, cost_source, metrics_source, last_seen, age_min, note}
Plus a fleet dict: {servers:[...], total_cost_usd_month, generated}
"""
import json
import os
import time
import datetime as dt

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "servers_config.json")
# CALQ heartbeat log (worker up/down + last-seen only)
CALQ_REPORTS = os.path.expanduser("~/comms/calq_reports.jsonl")
HEARTBEAT_STALE_MIN = 10.0  # worker considered down if newer than this not seen


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts):
    return ts.isoformat()


def _load_config():
    try:
        with open(CONFIG_PATH) as f:
            data = json.load(f)
        return data.get("servers", [])
    except Exception:
        return []


def _round(x, n=1):
    try:
        return round(float(x), n)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
#  local VM live metrics
# --------------------------------------------------------------------------- #
def _local_metrics():
    """Live workload + RAM for THIS VM. Never raises."""
    out = {"status": "up", "workload_pct": None, "ram_used_gb": None,
           "ram_total_gb": None, "ram_pct": None, "vcpu": None,
           "last_seen": _iso(_now()), "age_min": 0.0}
    # vCPU
    try:
        out["vcpu"] = os.cpu_count() or None
    except Exception:
        pass
    # loadavg -> workload %
    try:
        load1 = os.getloadavg()[0]
        n = out["vcpu"] or 1
        out["workload_pct"] = _round(min(100.0, (load1 / n) * 100.0), 1)
    except Exception:
        pass
    # RAM from /proc/meminfo
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    k = parts[0].strip()
                    v = parts[1].strip().split()[0]  # kB
                    mem[k] = float(v)
        total_kb = mem.get("MemTotal", 0.0)
        avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0.0))
        used_kb = max(0.0, total_kb - avail_kb)
        total_gb = total_kb / (1024.0 * 1024.0)
        used_gb = used_kb / (1024.0 * 1024.0)
        out["ram_total_gb"] = _round(total_gb, 1)
        out["ram_used_gb"] = _round(used_gb, 1)
        if total_gb > 0:
            out["ram_pct"] = _round((used_gb / total_gb) * 100.0, 1)
    except Exception:
        pass
    return out


# --------------------------------------------------------------------------- #
#  heartbeat (CALQ) metrics — up/down + last-seen only
# --------------------------------------------------------------------------- #
_HB_CACHE = {"ts": 0.0, "map": {}}
_HB_TTL = 20.0  # re-scan the log at most every 20s


def _heartbeat_map():
    """newest received_at per worker from calq_reports.jsonl. Cached ~20s."""
    now = time.time()
    if (now - _HB_CACHE["ts"]) < _HB_TTL and _HB_CACHE["map"]:
        return _HB_CACHE["map"]
    latest = {}
    try:
        with open(CALQ_REPORTS) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                rep = d.get("report", {}) or {}
                worker = rep.get("worker") or rep.get("host")
                if not worker:
                    continue
                seen = d.get("received_at") or rep.get("observed_at")
                if not seen:
                    continue
                # keep the newest timestamp per worker
                if worker not in latest or seen > latest[worker]:
                    latest[worker] = seen
    except Exception:
        latest = {}
    _HB_CACHE.update({"ts": now, "map": latest})
    return latest


def _parse_iso(s):
    try:
        s = s.replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d
    except Exception:
        return None


def _heartbeat_metrics(worker_id):
    out = {"status": "unknown", "workload_pct": None, "ram_used_gb": None,
           "ram_total_gb": None, "ram_pct": None, "vcpu": None,
           "last_seen": None, "age_min": None}
    hb = _heartbeat_map()
    seen = hb.get(worker_id)
    if not seen:
        out["status"] = "down"
        return out
    d = _parse_iso(seen)
    out["last_seen"] = seen
    if d is not None:
        age = (_now() - d).total_seconds() / 60.0
        out["age_min"] = _round(age, 1)
        out["status"] = "up" if age <= HEARTBEAT_STALE_MIN else "down"
    return out


# --------------------------------------------------------------------------- #
#  runpod — optional live status; else declared
# --------------------------------------------------------------------------- #
_RUNPOD_CACHE = {"ts": 0.0, "data": None}
_RUNPOD_TTL = 60.0


def _runpod_metrics():
    """Best-effort live RunPod endpoint health. Reads key at runtime, never
    hardcoded. On any failure returns status 'unknown' + declared note."""
    out = {"status": "unknown", "workload_pct": None, "ram_used_gb": None,
           "ram_total_gb": None, "ram_pct": None, "vcpu": None,
           "last_seen": None, "age_min": None, "live": False}
    now = time.time()
    if _RUNPOD_CACHE["data"] is not None and (now - _RUNPOD_CACHE["ts"]) < _RUNPOD_TTL:
        return dict(_RUNPOD_CACHE["data"])
    try:
        import urllib.request
        secrets_path = os.path.expanduser("~/.config/abacusai_auth_secrets.json")
        with open(secrets_path) as f:
            sec = json.load(f)
        rp = sec.get("runpod", {}).get("secrets", {})
        api_key = (rp.get("runpod_api_key", {}) or {}).get("value", "")
        endpoint_id = (rp.get("runpod_endpoint_id", {}) or {}).get("value", "")
        if api_key and endpoint_id:
            url = f"https://api.runpod.ai/v2/{endpoint_id}/health"
            req = urllib.request.Request(
                url, headers={"Authorization": "Bearer " + api_key})
            with urllib.request.urlopen(req, timeout=3) as r:
                health = json.loads(r.read().decode())
            workers = health.get("workers", {}) or {}
            ready = workers.get("ready", 0)
            running = workers.get("running", 0)
            out["status"] = "up" if (ready or running) else "down"
            out["last_seen"] = _iso(_now())
            out["age_min"] = 0.0
            out["live"] = True
            out["_rp_detail"] = {"ready": ready, "running": running,
                                 "idle": workers.get("idle", 0)}
    except Exception:
        pass  # leave status unknown
    _RUNPOD_CACHE.update({"ts": now, "data": dict(out)})
    return out


# --------------------------------------------------------------------------- #
#  main collector
# --------------------------------------------------------------------------- #
def collect():
    servers_cfg = _load_config()
    out = []
    total_cost = 0.0
    for c in servers_cfg:
        src = c.get("metrics_source", "config")
        base = {
            "id": c.get("id"),
            "name": c.get("name"),
            "role": c.get("role"),
            "provider": c.get("provider"),
            "metrics_source": src,
            "vcpu": c.get("vcpu"),
            "ram_total_gb": c.get("ram_total_gb"),
            "ram_used_gb": None,
            "ram_pct": None,
            "workload_pct": None,
            "status": "unknown",
            "last_seen": None,
            "age_min": None,
            "note": c.get("note", ""),
        }
        if src == "local":
            m = _local_metrics()
            base.update({k: m[k] for k in m})
        elif src == "heartbeat":
            m = _heartbeat_metrics(c.get("id"))
            base.update({k: m[k] for k in m if k in base})
            if m["status"] == "down":
                base["note"] = (base["note"] or "") + \
                    (" | " if base["note"] else "") + "no recent heartbeat"
        elif src == "runpod":
            m = _runpod_metrics()
            base.update({k: m[k] for k in m if k in base})
            if not m.get("live"):
                base["note"] = (base["note"] or "") + \
                    (" | " if base["note"] else "") + "declared (no live query)"
        # "config" -> leave declared defaults

        # cost — straight from config, never invented
        cost = c.get("monthly_cost_usd", 0) or 0
        try:
            cost = float(cost)
        except Exception:
            cost = 0.0
        base["cost_usd_month"] = cost
        base["cost_source"] = "configured" if cost > 0 else "unset"
        total_cost += cost
        out.append(base)

    return {
        "servers": out,
        "total_cost_usd_month": _round(total_cost, 2),
        "generated": _iso(_now()),
    }


if __name__ == "__main__":
    import sys
    data = collect()
    print(json.dumps(data, indent=2))
    sys.exit(0)
