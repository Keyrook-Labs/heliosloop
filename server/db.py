"""SQLite (WAL) persistence: sessions, flight-loop transcript, interrupt events, wire frames, returning callers."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    caller_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    state_json TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS transcript (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    met TEXT NOT NULL,
    speaker TEXT NOT NULL,
    loop INTEGER NOT NULL,
    lang TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    rolled_back_tail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_transcript_session ON transcript(session_id, id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wire (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    met TEXT NOT NULL,
    dir TEXT NOT NULL,
    frame TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wire_session ON wire(session_id, id);
CREATE TABLE IF NOT EXISTS console_refs (
    session_id TEXT PRIMARY KEY,
    ref TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS callers (
    caller_id TEXT PRIMARY KEY,
    calls INTEGER NOT NULL DEFAULT 0,
    last_session TEXT NOT NULL DEFAULT '',
    last_outcome TEXT NOT NULL DEFAULT '',
    best_outcome TEXT NOT NULL DEFAULT '',
    debrief TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=3000")
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def journal_mode(self) -> str:
        with self._lock:
            return self._conn.execute("PRAGMA journal_mode").fetchone()[0]

    def probe_write(self) -> bool:
        """Verify SQLite write capability using a temporary table that leaves zero persistent rows."""
        try:
            with self._lock:
                self._conn.execute("CREATE TEMP TABLE IF NOT EXISTS _preflight_probe (v INTEGER)")
                self._conn.execute("INSERT INTO _preflight_probe (v) VALUES (1)")
                self._conn.execute("DELETE FROM _preflight_probe")
            return True
        except sqlite3.Error:
            return False

    # --------------------------------------------------------------- sessions
    def save_session(self, session_id: str, caller_id: str, mode: str, state: dict[str, Any], outcome: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """INSERT INTO sessions (id, caller_id, mode, created_at, updated_at, state_json, outcome)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at,
                     state_json=excluded.state_json, outcome=excluded.outcome""",
                (session_id, caller_id, mode, now, now, json.dumps(state), outcome),
            )

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "caller_id": row["caller_id"],
            "mode": row["mode"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "state": json.loads(row["state_json"]),
            "outcome": row["outcome"],
        }

    # ------------------------------------------------------------- transcript
    def add_transcript(self, session_id: str, met: str, speaker: str, loop: int, lang: str, kind: str, text: str) -> dict[str, Any]:
        ts = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO transcript (session_id, ts, met, speaker, loop, lang, kind, text) VALUES (?,?,?,?,?,?,?,?)",
                (session_id, ts, met, speaker, loop, lang, kind, text),
            )
            entry_id = cur.lastrowid
        return {
            "id": entry_id,
            "session_id": session_id,
            "ts": ts,
            "met": met,
            "speaker": speaker,
            "loop": loop,
            "lang": lang,
            "kind": kind,
            "text": text,
            "rolled_back_tail": "",
        }

    def rollback_transcript(self, entry_id: int, spoken: str, tail: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE transcript SET text=?, rolled_back_tail=? WHERE id=?",
                (spoken, tail, entry_id),
            )

    def transcript(self, session_id: str, limit: int = 300) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM transcript WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ----------------------------------------------------------------- events
    def add_event(self, session_id: str, type_: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (session_id, ts, type, payload) VALUES (?,?,?,?)",
                (session_id, time.time(), type_, json.dumps(payload)),
            )

    def events(self, session_id: str, type_: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM events WHERE session_id=?"
        args: list[Any] = [session_id]
        if type_:
            q += " AND type=?"
            args.append(type_)
        with self._lock:
            rows = self._conn.execute(q + " ORDER BY id", args).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    # ------------------------------------------------------------------- wire
    def add_wire(self, session_id: str, met: str, direction: str, frame: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO wire (session_id, ts, met, dir, frame) VALUES (?,?,?,?,?)",
                (session_id, time.time(), met, direction, json.dumps(frame)),
            )

    def wire_log(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM wire WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
        return [{**dict(r), "frame": json.loads(r["frame"])} for r in rows]

    def last_wire_id(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute("SELECT MAX(id) FROM wire WHERE session_id=?", (session_id,)).fetchone()
        return row[0] or 0

    # ----------------------------------------------------------- console refs
    def console_ref(self, session_id: str) -> str:
        """The opaque name the console knows a call by, so the CallSid never has to leave the server."""
        tail = "".join(c for c in session_id if c.isalnum())[-4:]
        # Letters only after the tail: no phone pattern can ever match a ref.
        ref = f"CALL-{tail}-" + "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz") for _ in range(12))
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO console_refs (session_id, ref) VALUES (?, ?)", (session_id, ref))
            return self._conn.execute("SELECT ref FROM console_refs WHERE session_id=?", (session_id,)).fetchone()[0]

    def session_for_ref(self, ref: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT session_id FROM console_refs WHERE ref=?", (ref,)).fetchone()
        return row[0] if row else None

    # ---------------------------------------------------------------- callers
    def get_caller(self, caller_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM callers WHERE caller_id=?", (caller_id,)).fetchone()
        return dict(row) if row else None

    def register_call(self, caller_id: str, session_id: str) -> dict[str, Any] | None:
        """Count a new call; returns the caller's record from *before* this call (None if first)."""
        prior = self.get_caller(caller_id)
        if prior and prior["last_session"] == session_id:
            return self._previous_view(prior)  # reconnect of the same call
        with self._lock:
            self._conn.execute(
                """INSERT INTO callers (caller_id, calls, last_session, updated_at) VALUES (?, 1, ?, ?)
                   ON CONFLICT(caller_id) DO UPDATE SET calls=calls+1, last_session=excluded.last_session,
                     updated_at=excluded.updated_at""",
                (caller_id, session_id, time.time()),
            )
        return prior

    @staticmethod
    def _previous_view(rec: dict[str, Any]) -> dict[str, Any] | None:
        return rec if rec.get("calls", 0) > 1 else None

    def record_outcome(self, caller_id: str, outcome: str, debrief: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT best_outcome FROM callers WHERE caller_id=?", (caller_id,)).fetchone()
            best = row["best_outcome"] if row else ""
            if outcome in ("splashdown", "recovered") or not best:
                best = outcome
            self._conn.execute(
                """INSERT INTO callers (caller_id, calls, last_outcome, best_outcome, debrief, updated_at)
                   VALUES (?, 1, ?, ?, ?, ?)
                   ON CONFLICT(caller_id) DO UPDATE SET last_outcome=excluded.last_outcome,
                     best_outcome=excluded.best_outcome, debrief=excluded.debrief, updated_at=excluded.updated_at""",
                (caller_id, outcome, best, debrief, time.time()),
            )
