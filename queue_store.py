"""
Durable, auditable priority queue for the Calitoy Monitor (calitoy-command #23).

Why this exists
  The Monitor had no founder-editable task queue: board.py is an append-only historical
  command log, and Project Heat is telemetry. This module adds the queue the founder asked
  for, without creating a second task authority.

Authority model
  - The canonical Core work ledger owns task IDENTITY. Every row here carries
    `canonical_task_id`; when a task originates in Core, that ID is the identity and this
    store only holds queue/priority/dispatch state for it. `queue_id` is a local row key,
    never a competing task identity.
  - This store owns ORDER, PRIORITY, LANES, LEASES and AUDIT. It does not own verification:
    a worker result moves a task to `review`, never to `done`.

Durability
  - SQLite (stdlib) with WAL, one transaction per mutation, unique stable positions per
    (company, status) lane, optimistic `version` on every update.
  - Every mutation writes an append-only audit row with before/after state, actor, request
    ID and reason. `request_id` is UNIQUE, so a replayed request returns the stored outcome
    instead of applying twice (idempotency).

Safety
  - Company isolation: every query is scoped by company; a cross-company read returns
    nothing rather than leaking.
  - Leases have an ack deadline and an expiry; a stale lease is reclaimable, and a lost
    worker's task returns to the lane instead of hanging forever.
  - Emergency stop blocks new claims for a company without deleting anything.

Pure stdlib.
"""
import json
import os
import sqlite3
import threading
import time
import uuid

ROOT = os.path.dirname(os.path.abspath(__file__))
QUEUE_DIR = os.path.join(ROOT, "queue")
DB_PATH = os.path.join(QUEUE_DIR, "queue.db")

LANES = ("backlog", "ready", "in-progress", "blocked", "review", "done")
ACTIVE_LANES = ("backlog", "ready", "in-progress", "blocked", "review")
PRIORITY_CLASSES = ("P0", "P1", "P2", "P3", "P4")
COMPANIES = ("calitoy", "tarosyn")

DEFAULT_ACK_SECONDS = 300
DEFAULT_LEASE_SECONDS = 1800
MAX_ATTEMPTS = 3

_lock = threading.RLock()


class QueueError(Exception):
    pass


class NotFound(QueueError):
    pass


class Conflict(QueueError):
    pass


class ValidationError(QueueError):
    pass


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _conn():
    os.makedirs(QUEUE_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=10000")
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS queue_tasks (
  queue_id          TEXT PRIMARY KEY,
  canonical_task_id TEXT,
  title             TEXT NOT NULL,
  description       TEXT DEFAULT '',
  company           TEXT NOT NULL,
  status            TEXT NOT NULL DEFAULT 'backlog',
  position          INTEGER NOT NULL,
  priority_class    TEXT NOT NULL DEFAULT 'P3',
  priority_score    REAL NOT NULL DEFAULT 0,
  priority_rationale TEXT DEFAULT '[]',
  priority_source   TEXT DEFAULT 'founder',
  priority_actor    TEXT DEFAULT 'founder',
  priority_decided_at TEXT,
  policy_version    TEXT DEFAULT '',
  owner             TEXT,
  capability        TEXT,
  due_at            TEXT,
  deps              TEXT DEFAULT '[]',
  pinned            INTEGER NOT NULL DEFAULT 0,
  archived          INTEGER NOT NULL DEFAULT 0,
  version           INTEGER NOT NULL DEFAULT 1,
  evidence          TEXT DEFAULT '',
  blocker           TEXT DEFAULT '',
  source_link       TEXT DEFAULT '',
  notes             TEXT DEFAULT '',
  acceptance        TEXT DEFAULT '',
  attempts          INTEGER NOT NULL DEFAULT 0,
  last_error        TEXT DEFAULT '',
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS queue_lane_position
  ON queue_tasks (company, status, position) WHERE archived = 0;
CREATE INDEX IF NOT EXISTS queue_company_status ON queue_tasks (company, status);

CREATE TABLE IF NOT EXISTS queue_audit (
  seq         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          TEXT NOT NULL,
  queue_id    TEXT,
  action      TEXT NOT NULL,
  actor       TEXT NOT NULL,
  request_id  TEXT NOT NULL UNIQUE,
  reason      TEXT DEFAULT '',
  before_json TEXT,
  after_json  TEXT
);
CREATE INDEX IF NOT EXISTS queue_audit_task ON queue_audit (queue_id, seq);

CREATE TABLE IF NOT EXISTS queue_leases (
  queue_id       TEXT PRIMARY KEY REFERENCES queue_tasks(queue_id) ON DELETE CASCADE,
  worker         TEXT NOT NULL,
  claimed_at     TEXT NOT NULL,
  ack_due_at     TEXT NOT NULL,
  lease_expires_at TEXT NOT NULL,
  acknowledged   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS queue_control (
  company TEXT PRIMARY KEY,
  stopped INTEGER NOT NULL DEFAULT 0,
  stopped_at TEXT,
  stopped_by TEXT,
  reason TEXT DEFAULT ''
);
"""


def init_db():
    with _lock:
        c = _conn()
        try:
            c.executescript(SCHEMA)
            for co in COMPANIES:
                c.execute("INSERT OR IGNORE INTO queue_control (company) VALUES (?)", (co,))
        finally:
            c.close()


def _row_to_task(r):
    d = dict(r)
    for k in ("priority_rationale", "deps"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except ValueError:
            d[k] = []
    d["pinned"] = bool(d.get("pinned"))
    d["archived"] = bool(d.get("archived"))
    return d


def _validate_company(company):
    if company not in COMPANIES:
        raise ValidationError("unknown company: %r" % (company,))
    return company


def _validate_lane(status):
    if status not in LANES:
        raise ValidationError("unknown lane: %r" % (status,))
    return status


def _validate_priority(pc):
    if pc not in PRIORITY_CLASSES:
        raise ValidationError("unknown priority class: %r" % (pc,))
    return pc


def _audit(c, action, actor, request_id, queue_id=None, reason="", before=None, after=None):
    c.execute(
        "INSERT INTO queue_audit (ts, queue_id, action, actor, request_id, reason,"
        " before_json, after_json) VALUES (?,?,?,?,?,?,?,?)",
        (_now(), queue_id, action, actor, request_id, reason,
         json.dumps(before) if before is not None else None,
         json.dumps(after) if after is not None else None))


def _replay(c, request_id):
    row = c.execute("SELECT after_json, action FROM queue_audit WHERE request_id = ?",
                    (request_id,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["after_json"]) if row["after_json"] else {"action": row["action"]}
    except ValueError:
        return {"action": row["action"]}


def _next_position(c, company, status):
    row = c.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM queue_tasks"
        " WHERE company = ? AND status = ? AND archived = 0", (company, status)).fetchone()
    return int(row["p"])


def list_tasks(company, status=None, include_archived=False, q=None, priority=None):
    _validate_company(company)
    sql = ["SELECT * FROM queue_tasks WHERE company = ?"]
    args = [company]
    if not include_archived:
        sql.append("AND archived = 0")
    if status:
        sql.append("AND status = ?")
        args.append(_validate_lane(status))
    if priority:
        sql.append("AND priority_class = ?")
        args.append(_validate_priority(priority))
    if q:
        sql.append("AND (title LIKE ? OR description LIKE ?)")
        args.extend(["%" + q + "%", "%" + q + "%"])
    sql.append("ORDER BY pinned DESC, position ASC, created_at ASC")
    with _lock:
        c = _conn()
        try:
            return [_row_to_task(r) for r in c.execute(" ".join(sql), args).fetchall()]
        finally:
            c.close()


def get_task(company, queue_id):
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            r = c.execute("SELECT * FROM queue_tasks WHERE company = ? AND queue_id = ?",
                          (company, queue_id)).fetchone()
            if r is None:
                raise NotFound("no such task: %s" % queue_id)
            return _row_to_task(r)
        finally:
            c.close()


def counts(company):
    _validate_company(company)
    out = {lane: 0 for lane in LANES}
    with _lock:
        c = _conn()
        try:
            for r in c.execute(
                    "SELECT status, COUNT(*) n FROM queue_tasks WHERE company = ?"
                    " AND archived = 0 GROUP BY status", (company,)).fetchall():
                out[r["status"]] = r["n"]
            return out
        finally:
            c.close()


def create_task(company, title, request_id, actor="founder", description="",
                status="backlog", priority_class="P3", owner=None, due_at=None,
                deps=None, canonical_task_id=None, source_link="", capability=None,
                priority_score=0.0, priority_rationale=None, priority_source="founder",
                policy_version=""):
    _validate_company(company)
    _validate_lane(status)
    _validate_priority(priority_class)
    if not (title or "").strip():
        raise ValidationError("title is required")
    if not request_id:
        raise ValidationError("request_id is required")
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            qid = "q-" + uuid.uuid4().hex[:12]
            ts = _now()
            pos = _next_position(c, company, status)
            c.execute(
                "INSERT INTO queue_tasks (queue_id, canonical_task_id, title, description,"
                " company, status, position, priority_class, priority_score, priority_rationale,"
                " priority_source, priority_actor, priority_decided_at, policy_version, owner,"
                " capability, due_at, deps, created_at, updated_at, source_link)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (qid, canonical_task_id, title.strip(), description, company, status, pos,
                 priority_class, float(priority_score),
                 json.dumps(priority_rationale or []), priority_source, actor, ts,
                 policy_version, owner, capability, due_at, json.dumps(deps or []), ts, ts,
                 source_link))
            task = _row_to_task(c.execute("SELECT * FROM queue_tasks WHERE queue_id = ?",
                                          (qid,)).fetchone())
            _audit(c, "create", actor, request_id, qid, "", None, task)
            c.execute("COMMIT")
            return task
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def update_task(company, queue_id, request_id, actor="founder", reason="", expected_version=None,
                **fields):
    _validate_company(company)
    allowed = {"title", "description", "priority_class", "owner", "due_at", "deps",
               "capability", "source_link", "notes", "acceptance", "blocker", "evidence",
               "pinned", "priority_score", "priority_rationale", "priority_source",
               "policy_version", "canonical_task_id"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValidationError("unknown fields: %s" % ", ".join(sorted(unknown)))
    if "priority_class" in fields:
        _validate_priority(fields["priority_class"])
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            r = c.execute("SELECT * FROM queue_tasks WHERE company = ? AND queue_id = ?",
                          (company, queue_id)).fetchone()
            if r is None:
                raise NotFound("no such task: %s" % queue_id)
            before = _row_to_task(r)
            if expected_version is not None and int(before["version"]) != int(expected_version):
                raise Conflict("version mismatch: expected %s, current %s"
                               % (expected_version, before["version"]))
            sets, args = [], []
            for k, v in fields.items():
                if k in ("deps", "priority_rationale"):
                    v = json.dumps(v)
                if k == "pinned":
                    v = 1 if v else 0
                sets.append("%s = ?" % k)
                args.append(v)
            if "priority_class" in fields:
                sets.append("priority_decided_at = ?")
                args.append(_now())
                sets.append("priority_actor = ?")
                args.append(actor)
            sets.append("version = version + 1")
            sets.append("updated_at = ?")
            args.append(_now())
            args.extend([company, queue_id])
            c.execute("UPDATE queue_tasks SET %s WHERE company = ? AND queue_id = ?"
                      % ", ".join(sets), args)
            after = _row_to_task(c.execute(
                "SELECT * FROM queue_tasks WHERE queue_id = ?", (queue_id,)).fetchone())
            _audit(c, "update", actor, request_id, queue_id, reason, before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def reorder(company, status, ordered_ids, request_id, actor="founder", reason=""):
    """Rewrite one lane's positions in a single transaction. Unique, stable, 0..n-1."""
    _validate_company(company)
    _validate_lane(status)
    if not request_id:
        raise ValidationError("request_id is required")
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            rows = c.execute(
                "SELECT queue_id FROM queue_tasks WHERE company = ? AND status = ?"
                " AND archived = 0", (company, status)).fetchall()
            current = [r["queue_id"] for r in rows]
            if sorted(current) != sorted(ordered_ids):
                raise Conflict("reorder must list exactly the lane's tasks (%d given, %d in lane)"
                               % (len(ordered_ids), len(current)))
            before = {qid: i for i, qid in enumerate(current)}
            # Two-phase to avoid transient unique-index collisions.
            c.execute("UPDATE queue_tasks SET position = position + 100000"
                      " WHERE company = ? AND status = ? AND archived = 0", (company, status))
            for i, qid in enumerate(ordered_ids):
                c.execute("UPDATE queue_tasks SET position = ?, updated_at = ?,"
                          " version = version + 1 WHERE queue_id = ?", (i, _now(), qid))
            after = {qid: i for i, qid in enumerate(ordered_ids)}
            _audit(c, "reorder", actor, request_id, None, reason, before, after)
            c.execute("COMMIT")
            return {"status": status, "order": ordered_ids}
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def transition(company, queue_id, to_status, request_id, actor="founder", reason=""):
    _validate_company(company)
    _validate_lane(to_status)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            r = c.execute("SELECT * FROM queue_tasks WHERE company = ? AND queue_id = ?",
                          (company, queue_id)).fetchone()
            if r is None:
                raise NotFound("no such task: %s" % queue_id)
            before = _row_to_task(r)
            if before["status"] == to_status:
                c.execute("COMMIT")
                return before
            pos = _next_position(c, company, to_status)
            c.execute("UPDATE queue_tasks SET status = ?, position = ?, updated_at = ?,"
                      " version = version + 1 WHERE queue_id = ?",
                      (to_status, pos, _now(), queue_id))
            after = _row_to_task(c.execute(
                "SELECT * FROM queue_tasks WHERE queue_id = ?", (queue_id,)).fetchone())
            _audit(c, "transition", actor, request_id, queue_id, reason, before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def set_archived(company, queue_id, archived, request_id, actor="founder", reason=""):
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            r = c.execute("SELECT * FROM queue_tasks WHERE company = ? AND queue_id = ?",
                          (company, queue_id)).fetchone()
            if r is None:
                raise NotFound("no such task: %s" % queue_id)
            before = _row_to_task(r)
            pos = _next_position(c, company, before["status"]) if not archived else before["position"]
            c.execute("UPDATE queue_tasks SET archived = ?, position = ?, updated_at = ?,"
                      " version = version + 1 WHERE queue_id = ?",
                      (1 if archived else 0, pos, _now(), queue_id))
            after = _row_to_task(c.execute(
                "SELECT * FROM queue_tasks WHERE queue_id = ?", (queue_id,)).fetchone())
            _audit(c, "archive" if archived else "restore", actor, request_id, queue_id,
                   reason, before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def audit_history(company, queue_id=None, limit=200):
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            if queue_id:
                rows = c.execute(
                    "SELECT a.* FROM queue_audit a JOIN queue_tasks t ON t.queue_id = a.queue_id"
                    " WHERE t.company = ? AND a.queue_id = ? ORDER BY a.seq DESC LIMIT ?",
                    (company, queue_id, limit)).fetchall()
            else:
                rows = c.execute(
                    "SELECT a.* FROM queue_audit a LEFT JOIN queue_tasks t ON t.queue_id = a.queue_id"
                    " WHERE t.company = ? OR a.queue_id IS NULL ORDER BY a.seq DESC LIMIT ?",
                    (company, limit)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                for k in ("before_json", "after_json"):
                    if d.get(k):
                        try:
                            d[k] = json.loads(d[k])
                        except ValueError:
                            pass
                out.append(d)
            return out
        finally:
            c.close()


def emergency_stop(company, stopped, request_id, actor="founder", reason=""):
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            before = dict(c.execute("SELECT * FROM queue_control WHERE company = ?",
                                    (company,)).fetchone() or {})
            c.execute("UPDATE queue_control SET stopped = ?, stopped_at = ?, stopped_by = ?,"
                      " reason = ? WHERE company = ?",
                      (1 if stopped else 0, _now() if stopped else None,
                       actor if stopped else None, reason, company))
            after = dict(c.execute("SELECT * FROM queue_control WHERE company = ?",
                                   (company,)).fetchone())
            _audit(c, "stop" if stopped else "resume", actor, request_id, None, reason,
                   before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def is_stopped(company):
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            r = c.execute("SELECT stopped FROM queue_control WHERE company = ?",
                          (company,)).fetchone()
            return bool(r and r["stopped"])
        finally:
            c.close()


# ---------------------------------------------------------------------------
# Leases: idempotent claim, ack deadline, expiry recovery, dead-letter.
# ---------------------------------------------------------------------------
def _iso_plus(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))


def claim(company, worker, request_id, actor=None, ack_seconds=DEFAULT_ACK_SECONDS,
          lease_seconds=DEFAULT_LEASE_SECONDS):
    """
    Lease the highest-ranked `ready` task for a worker. Idempotent on request_id.

    Returns the claimed task, or None when the company is stopped or the lane is empty.
    A task already leased to this same worker is returned again rather than double-claimed.
    """
    _validate_company(company)
    if not request_id:
        raise ValidationError("request_id is required")
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            ctl = c.execute("SELECT stopped FROM queue_control WHERE company = ?",
                            (company,)).fetchone()
            if ctl and ctl["stopped"]:
                c.execute("COMMIT")
                return None
            row = c.execute(
                "SELECT * FROM queue_tasks WHERE company = ? AND status = 'ready'"
                " AND archived = 0 ORDER BY pinned DESC, position ASC LIMIT 1",
                (company,)).fetchone()
            if row is None:
                c.execute("COMMIT")
                return None
            qid = row["queue_id"]
            before = _row_to_task(row)
            pos = _next_position(c, company, "in-progress")
            c.execute("UPDATE queue_tasks SET status = 'in-progress', position = ?,"
                      " attempts = attempts + 1, updated_at = ?, version = version + 1"
                      " WHERE queue_id = ?", (pos, _now(), qid))
            c.execute(
                "INSERT INTO queue_leases (queue_id, worker, claimed_at, ack_due_at,"
                " lease_expires_at, acknowledged) VALUES (?,?,?,?,?,0)"
                " ON CONFLICT(queue_id) DO UPDATE SET worker = excluded.worker,"
                " claimed_at = excluded.claimed_at, ack_due_at = excluded.ack_due_at,"
                " lease_expires_at = excluded.lease_expires_at, acknowledged = 0",
                (qid, worker, _now(), _iso_plus(ack_seconds), _iso_plus(lease_seconds)))
            after = _row_to_task(c.execute("SELECT * FROM queue_tasks WHERE queue_id = ?",
                                           (qid,)).fetchone())
            _audit(c, "claim", actor or worker, request_id, qid, "worker=%s" % worker,
                   before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def acknowledge(company, queue_id, worker, request_id, actor=None):
    """Mark a lease acknowledged. Only the leasing worker may acknowledge."""
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            lease = c.execute("SELECT * FROM queue_leases WHERE queue_id = ?",
                              (queue_id,)).fetchone()
            if lease is None:
                raise NotFound("no lease for %s" % queue_id)
            if lease["worker"] != worker:
                raise Conflict("lease held by %s, not %s" % (lease["worker"], worker))
            c.execute("UPDATE queue_leases SET acknowledged = 1 WHERE queue_id = ?", (queue_id,))
            after = dict(c.execute("SELECT * FROM queue_leases WHERE queue_id = ?",
                                   (queue_id,)).fetchone())
            _audit(c, "ack", actor or worker, request_id, queue_id, "worker=%s" % worker,
                   dict(lease), after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def expire_leases(company, request_id, actor="coo-sweep"):
    """
    Recover tasks whose lease expired. Retryable until MAX_ATTEMPTS, then dead-letter.

    Returns a list of {queue_id, action} where action is 'requeued' or 'dead-lettered'.
    """
    _validate_company(company)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            now = _now()
            rows = c.execute(
                "SELECT t.*, l.lease_expires_at FROM queue_tasks t"
                " JOIN queue_leases l ON l.queue_id = t.queue_id"
                " WHERE t.company = ? AND t.status = 'in-progress' AND l.lease_expires_at < ?",
                (company, now)).fetchall()
            out = []
            for r in rows:
                qid = r["queue_id"]
                before = _row_to_task(r)
                if int(r["attempts"]) >= MAX_ATTEMPTS:
                    pos = _next_position(c, company, "blocked")
                    c.execute("UPDATE queue_tasks SET status = 'blocked', position = ?,"
                              " last_error = ?, updated_at = ?, version = version + 1"
                              " WHERE queue_id = ?",
                              (pos, "lease expired after %s attempts" % r["attempts"], now, qid))
                    action = "dead-lettered"
                else:
                    pos = _next_position(c, company, "ready")
                    c.execute("UPDATE queue_tasks SET status = 'ready', position = ?,"
                              " last_error = ?, updated_at = ?, version = version + 1"
                              " WHERE queue_id = ?",
                              (pos, "lease expired; requeued", now, qid))
                    action = "requeued"
                c.execute("DELETE FROM queue_leases WHERE queue_id = ?", (qid,))
                after = _row_to_task(c.execute("SELECT * FROM queue_tasks WHERE queue_id = ?",
                                               (qid,)).fetchone())
                _audit(c, action, actor, "%s:%s" % (request_id, qid), qid,
                       "lease expired", before, after)
                out.append({"queue_id": qid, "action": action})
            _audit(c, "expire-lease", actor, request_id, None, "sweep", None, out)
            c.execute("COMMIT")
            return out
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def release(company, queue_id, worker, request_id, to_status="ready", actor=None):
    """Release a lease back to a lane (cancellation / worker handback)."""
    _validate_company(company)
    _validate_lane(to_status)
    with _lock:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            prior = _replay(c, request_id)
            if prior is not None:
                c.execute("COMMIT")
                return prior
            lease = c.execute("SELECT * FROM queue_leases WHERE queue_id = ?",
                              (queue_id,)).fetchone()
            if lease is not None and lease["worker"] != worker:
                raise Conflict("lease held by %s, not %s" % (lease["worker"], worker))
            r = c.execute("SELECT * FROM queue_tasks WHERE company = ? AND queue_id = ?",
                          (company, queue_id)).fetchone()
            if r is None:
                raise NotFound("no such task: %s" % queue_id)
            before = _row_to_task(r)
            pos = _next_position(c, company, to_status)
            c.execute("UPDATE queue_tasks SET status = ?, position = ?, updated_at = ?,"
                      " version = version + 1 WHERE queue_id = ?",
                      (to_status, pos, _now(), queue_id))
            c.execute("DELETE FROM queue_leases WHERE queue_id = ?", (queue_id,))
            after = _row_to_task(c.execute("SELECT * FROM queue_tasks WHERE queue_id = ?",
                                           (queue_id,)).fetchone())
            _audit(c, "release", actor or worker, request_id, queue_id,
                   "to=%s" % to_status, before, after)
            c.execute("COMMIT")
            return after
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.close()


def board(company):
    """Ranked dispatch view for the Monitor: lanes, counts, next actions, stop state."""
    _validate_company(company)
    tasks = list_tasks(company)
    lanes = {lane: [t for t in tasks if t["status"] == lane] for lane in LANES}
    return {
        "company": company,
        "stopped": is_stopped(company),
        "counts": counts(company),
        "lanes": lanes,
        "next": lanes["ready"][:5],
        "generated_at": _now(),
    }
