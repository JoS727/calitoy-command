"""CALQ hourly report feed: merges the SuperComputer shared feed with the
repo-committed feed (board/hourly_reports.jsonl, written by CALQ through the
GitHub Contents API). Rows are de-duplicated by ts and returned oldest-first,
so the newest cycle wins regardless of which store it landed in."""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))
SOURCES = [
    os.path.expanduser("~/shared/comms/hourly_reports.jsonl"),
    os.path.abspath(os.path.join(ROOT, "..", "shared", "comms", "hourly_reports.jsonl")),
    os.path.join(ROOT, "board", "hourly_reports.jsonl"),
]


def _read(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except Exception:
        pass
    return out


def load_reports(limit=None):
    seen, rows = set(), []
    for src in dict.fromkeys(SOURCES):  # dedupe identical paths, keep order
        for r in _read(src):
            key = r.get("ts") or json.dumps(r, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            rows.append(r)
    rows.sort(key=lambda r: str(r.get("ts", "")))
    return rows[-limit:] if limit else rows
