"""One SQLite queue per audit. The coordinator binds workers to real session IDs.

Only the worker's opaque token and its current lease are accepted on writes.
No semantic labels are generated here.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
import zlib

RESULT_FIELDS = {"row_id", "label", "issue_categories", "evidence", "policy_references"}
POLICY_ISSUES = {"S09", "S10", "R06", "R07", "R11"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def validate(row_id, packet, result):
    """Validate a worker submission without exposing other judgments to the worker."""
    if not isinstance(result, dict) or set(result) != RESULT_FIELDS or result["row_id"] != row_id:
        raise ValueError("Submission fields or row_id do not match the assignment")
    label = result["label"]
    if label not in ("P", "X", "M", "U"):
        raise ValueError("Expected one of P, X, M, U")
    note = result["evidence"]
    if not isinstance(note, str) or not 3 <= len(note.strip()) <= 1000 or len(note) > 1000:
        raise ValueError("Provide a concrete observation of 3–1000 characters")
    issues = result["issue_categories"]
    pattern = r"S(?:0[1-9]|1[0-3])" if packet["split"] == "sft" else r"R(?:0[1-9]|1[0-2])"
    if (not isinstance(issues, list)
            or any(not isinstance(i, str) or not re.fullmatch(pattern, i) for i in issues)
            or len(set(issues)) != len(issues) or (label == "P") != (not issues)):
        raise ValueError("Expected distinct issue categories matching split and label")
    refs = result["policy_references"]
    if not isinstance(refs, list) or len(refs) > 8 or (POLICY_ISSUES.intersection(issues) and not refs):
        raise ValueError("Provide policy references for policy issues (up to 8)")
    lines = packet["policy"].splitlines(keepends=True)
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {"location", "quote"}:
            raise ValueError("Each policy reference needs location and quote")
        location, quote = ref["location"], ref["quote"]
        if not isinstance(location, str) or not isinstance(quote, str):
            raise ValueError("Invalid policy reference types")
        match = re.fullmatch(r"L([1-9]\d{0,8})(?:-L([1-9]\d{0,8}))?", location)
        if not match or not quote.strip() or len(quote) > 1000:
            raise ValueError("Use L1 or L1-L3 with a short verbatim quote")
        start, end = int(match[1]), int(match[2] or match[1])
        if not start <= end <= len(lines) or quote not in "".join(lines[start - 1:end]):
            raise ValueError("Quote does not occur in the specified policy lines")


def connect(path):
    db = sqlite3.connect(path, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    return db


def init(db, rounds=3, lease_seconds=900):
    if any(type(n) is not int or n < 1 for n in (rounds, lease_seconds)):
        raise ValueError("rounds and lease_seconds must be positive integers")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(
            id INTEGER PRIMARY KEY CHECK(id=1), rounds INTEGER, lease_seconds INTEGER);
        CREATE TABLE IF NOT EXISTS packets(
            row_id TEXT PRIMARY KEY, digest TEXT NOT NULL, body BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS workers(
            worker_id TEXT PRIMARY KEY, session_id TEXT UNIQUE NOT NULL, token_hash TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(
            job_id INTEGER PRIMARY KEY, row_id TEXT NOT NULL REFERENCES packets,
            round INTEGER NOT NULL, dialog TEXT, turn INTEGER NOT NULL,
            worker_id TEXT REFERENCES workers, lease_id TEXT, deadline INTEGER,
            result TEXT, checksum TEXT,
            UNIQUE(row_id,round), UNIQUE(row_id,worker_id));
        CREATE INDEX IF NOT EXISTS ready ON jobs(turn,row_id,round) WHERE worker_id IS NULL;
        CREATE INDEX IF NOT EXISTS completed ON jobs(worker_id,turn,row_id) WHERE result IS NOT NULL;
        CREATE INDEX IF NOT EXISTS expiring ON jobs(deadline) WHERE deadline IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS active ON jobs(worker_id)
            WHERE worker_id IS NOT NULL AND result IS NULL;
        CREATE TABLE IF NOT EXISTS seen(
            worker_id TEXT REFERENCES workers, dialog TEXT, turn INTEGER,
            PRIMARY KEY(worker_id,dialog));
        CREATE TABLE IF NOT EXISTS events(
            event_id INTEGER PRIMARY KEY, ts INTEGER, event TEXT, job_id INTEGER REFERENCES jobs,
            worker_id TEXT REFERENCES workers, deadline INTEGER);
    """)
    with db:
        db.execute("INSERT OR IGNORE INTO settings VALUES(1,?,?)", (rounds, lease_seconds))
        if tuple(db.execute("SELECT rounds, lease_seconds FROM settings").fetchone()) != (rounds, lease_seconds):
            raise ValueError("Incompatible queue settings, use a distinct run")


def add(db, row_id, packet, dialog_id=None, turn=None):
    """Add one immutable input and its rounds. Caller owns the preparation transaction."""
    if packet["split"] == "sft":
        if dialog_id is None:
            raise ValueError("SFT assignment requires a dialog_id")
        dialog_id = str(dialog_id)
        if turn is None:
            turn = len(packet["context"]["history"])
    else:
        dialog_id, turn = None, 0
    text = _json(packet)
    digest = _sha(text)
    old = db.execute("SELECT digest FROM packets WHERE row_id=?", (row_id,)).fetchone()
    if old:
        if old[0] != digest:
            raise ValueError(f"Changed packet for {row_id}")
        return
    db.execute("INSERT INTO packets VALUES(?,?,?)", (row_id, digest, zlib.compress(text.encode(), 1)))
    n = db.execute("SELECT rounds FROM settings").fetchone()[0]
    db.executemany("INSERT INTO jobs(row_id,round,dialog,turn) VALUES(?,?,?,?)",
                   ((row_id, i, dialog_id, turn) for i in range(1, n + 1)))


def packet(db, row_id):
    data = db.execute("SELECT digest,body FROM packets WHERE row_id=?", (row_id,)).fetchone()
    if not data:
        raise ValueError("Unknown packet")
    try:
        text = zlib.decompress(data["body"]).decode()
    except (zlib.error, UnicodeError) as exc:
        raise ValueError("Damaged packet") from exc
    if _sha(text) != data["digest"]:
        raise ValueError(f"Changed packet for {row_id}")
    return json.loads(text)


def register(db, worker_id, session_id):
    """Coordinator-only registration. Return the credential once, never persist it in cleartext."""
    if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in (worker_id, session_id)):
        raise ValueError("Expected worker and session identifiers")
    token = secrets.token_urlsafe(32)
    with db:
        try:
            db.execute("INSERT INTO workers VALUES(?,?,?)", (worker_id, session_id, _sha(token)))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Worker or session already registered") from exc
    return token


def _begin(db, token):
    db.execute("BEGIN IMMEDIATE")
    worker = db.execute("SELECT * FROM workers WHERE token_hash=?", (_sha(token or ""),)).fetchone()
    if not worker:
        raise ValueError("Invalid worker token")
    return worker, int(time.time())


def _event(db, now, action, job_id, worker, deadline):
    db.execute("INSERT INTO events(ts,event,job_id,worker_id,deadline) VALUES(?,?,?,?,?)",
               (now, action, job_id, worker, deadline))


def _deadline(db, now):
    return now + db.execute("SELECT lease_seconds FROM settings").fetchone()[0]


def _available(db, worker):
    # A small pool may leave many earlier rounds awaiting other workers. Seek
    # past a reviewer's completed prefix, wrapping once to catch released work.
    cursor = db.execute("""SELECT turn,row_id FROM jobs WHERE worker_id=? AND result IS NOT NULL
                           ORDER BY turn DESC,row_id DESC LIMIT 1""", (worker,)).fetchone()
    start = (-1, "")
    for position in ([tuple(cursor), start] if cursor else [start]):
        job = db.execute("""
            SELECT j.* FROM jobs j WHERE j.worker_id IS NULL AND (turn,row_id)>(?,?)
              AND NOT EXISTS (SELECT 1 FROM jobs old WHERE old.row_id=j.row_id AND old.worker_id=?)
              AND NOT EXISTS (SELECT 1 FROM seen s
                              WHERE s.worker_id=? AND s.dialog=j.dialog AND s.turn>j.turn)
            ORDER BY j.turn, j.row_id, j.round LIMIT 1
        """, (*position, worker, worker)).fetchone()
        if job:
            return job
    return None


def _claim(db, worker, now):
    # Expiry, assignment and visibility tracking share a single writer transaction.
    db.execute("""INSERT INTO events(ts,event,job_id,worker_id,deadline)
                  SELECT ?,'expire',job_id,worker_id,deadline FROM jobs WHERE deadline<=?""", (now, now))
    db.execute("UPDATE jobs SET worker_id=NULL,lease_id=NULL,deadline=NULL WHERE deadline<=?", (now,))
    job = db.execute("SELECT * FROM jobs WHERE worker_id=? AND result IS NULL", (worker,)).fetchone()
    if job:
        lease, deadline = job["lease_id"], job["deadline"]
    else:
        job = _available(db, worker)
        if not job:
            return None
        lease, deadline = secrets.token_hex(24), _deadline(db, now)
        db.execute("UPDATE jobs SET worker_id=?,lease_id=?,deadline=? WHERE job_id=?",
                   (worker, lease, deadline, job["job_id"]))
        if job["dialog"] is not None:
            # A released/expired lease still revealed that turn to this session.
            db.execute("INSERT OR REPLACE INTO seen VALUES(?,?,?)", (worker, job["dialog"], job["turn"]))
        _event(db, now, "claim", job["job_id"], worker, deadline)
    return dict(job_id=job["job_id"], row_id=job["row_id"], lease_id=lease, deadline=deadline,
                packet=packet(db, job["row_id"]))


def claim(db, token):
    with db:
        worker, now = _begin(db, token)
        return _claim(db, worker["worker_id"], now)


def _active(db, token, job_id, lease_id):
    worker, now = _begin(db, token)
    job = db.execute("""SELECT * FROM jobs WHERE job_id=? AND worker_id=? AND lease_id=?
                        AND result IS NULL AND deadline>?""",
                     (job_id, worker["worker_id"], lease_id, now)).fetchone()
    if not job:
        raise ValueError("Invalid, expired or completed lease")
    return job, worker, now


def heartbeat(db, token, job_id, lease_id):
    with db:
        job, worker, now = _active(db, token, job_id, lease_id)
        deadline = _deadline(db, now)
        db.execute("UPDATE jobs SET deadline=? WHERE job_id=?", (deadline, job_id))
        _event(db, now, "heartbeat", job_id, worker["worker_id"], deadline)
        return deadline


def release(db, token, job_id, lease_id):
    with db:
        job, worker, now = _active(db, token, job_id, lease_id)
        db.execute("UPDATE jobs SET worker_id=NULL,lease_id=NULL,deadline=NULL WHERE job_id=?", (job_id,))
        _event(db, now, "release", job_id, worker["worker_id"], job["deadline"])


def submit(db, token, job_id, lease_id, result, *, next_job=False):
    with db:
        job, worker, now = _active(db, token, job_id, lease_id)
        data = packet(db, job["row_id"])
        validate(job["row_id"], data, result)
        record = dict(result, job_id=job["job_id"], round=job["round"], worker_id=worker["worker_id"],
                      session_id=worker["session_id"], hashes=data["hashes"])
        text = _json(record)
        db.execute("UPDATE jobs SET result=?,checksum=?,lease_id=NULL,deadline=NULL WHERE job_id=?",
                   (text, _sha(text), job_id))
        _event(db, now, "save", job_id, worker["worker_id"], job["deadline"])
        if next_job:
            return _claim(db, worker["worker_id"], now)


def status(db):
    now = int(time.time())
    result = dict(db.execute("""
        SELECT count(*) total, count(result) done, count(DISTINCT row_id) packets,
               count(*) FILTER (WHERE worker_id IS NULL) pending,
               count(*) FILTER (WHERE deadline>?) running,
               count(*) FILTER (WHERE deadline<=?) expired,
               (SELECT count(*) FROM workers) workers
        FROM jobs""", (now, now)).fetchone())
    return result


def records(db):
    """Coordinator only. Return immutable accepted records, not worker tokens."""
    for job in db.execute("""SELECT j.*, w.session_id FROM jobs j JOIN workers w USING(worker_id)
                             WHERE result IS NOT NULL ORDER BY row_id, round"""):
        record = json.loads(job["result"])
        if (_sha(job["result"]) != job["checksum"] or
                any(job[k] != record[k] for k in ("row_id", "round", "job_id", "worker_id", "session_id"))):
            raise ValueError(f"Review evidence mismatch for job {job['job_id']}")
        yield record


def log(db):
    for row in db.execute("""SELECT e.*, w.session_id, j.row_id, j.round
                             FROM events e JOIN jobs j USING(job_id) JOIN workers w ON w.worker_id=e.worker_id
                             ORDER BY event_id"""):
        yield dict(row)
