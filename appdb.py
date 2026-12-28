"""Local SQLite store for Process Mining AI (``db/app.db``).

Single-user, local-only persistence backed by the Python standard library
``sqlite3`` — no extra dependency. Holds the things that should survive a
restart:

* import history — metadata plus the cached analysis JSON per import, so
  recent uploads can be reopened (``?upload=<uuid>`` links keep working
  after an API restart);
* chat conversations + messages — the Chat view's per-analysis threads
  and their tool calls.

Runtime/secret data stays out of here: AI settings live in
``ai-settings.json``, provider keys in OpenCode's credential store, and
the sidecar's own DB in ``data/ai/``. Override the location with
``APP_DB_PATH`` (useful for tests).

One connection guarded by an RLock: the Robyn handlers and AI job threads
share it safely in this single-process app.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_HISTORY = 20

_SCHEMA = """
CREATE TABLE IF NOT EXISTS import_history (
    id TEXT PRIMARY KEY,
    cache_key TEXT UNIQUE,
    analysis_id TEXT,
    imported_at TEXT NOT NULL,
    last_accessed_at TEXT,
    filename TEXT,
    format TEXT,
    rows INTEGER,
    valid_events INTEGER,
    excluded_events INTEGER,
    cases INTEGER,
    events INTEGER,
    activities INTEGER,
    analysis_json TEXT NOT NULL,
    import_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_conversations (
    id TEXT PRIMARY KEY,
    analysis_id TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_conversations_analysis
    ON chat_conversations(analysis_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    tools_json TEXT,
    status TEXT,
    error TEXT,
    fallback_reason TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_conversation
    ON chat_messages(conversation_id, created_at);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_db_path() -> Path:
    override = os.environ.get("APP_DB_PATH")
    if override:
        return Path(override)
    return ROOT / "db" / "app.db"


class AppDB:
    """Thread-safe SQLite store. Construction creates ``db/`` + schema."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------------------------------------------------- import history
    def record_history(self, entry: dict) -> str:
        """Upsert one import-history entry (keyed by cache_key) and prune."""
        now = _now_iso()
        with self._lock:
            existing = None
            if entry.get("cache_key") is not None:
                row = self._conn.execute(
                    "SELECT id FROM import_history WHERE cache_key = ?",
                    (entry["cache_key"],),
                ).fetchone()
                existing = row["id"] if row else None
            history_id = existing or entry.get("id") or str(uuid.uuid4())
            self._conn.execute(
                """
                INSERT INTO import_history (
                    id, cache_key, analysis_id, imported_at, last_accessed_at,
                    filename, format, rows, valid_events, excluded_events,
                    cases, events, activities, analysis_json, import_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    cache_key = excluded.cache_key,
                    analysis_id = excluded.analysis_id,
                    imported_at = excluded.imported_at,
                    last_accessed_at = excluded.last_accessed_at,
                    filename = excluded.filename,
                    format = excluded.format,
                    rows = excluded.rows,
                    valid_events = excluded.valid_events,
                    excluded_events = excluded.excluded_events,
                    cases = excluded.cases,
                    events = excluded.events,
                    activities = excluded.activities,
                    analysis_json = excluded.analysis_json,
                    import_json = excluded.import_json
                """,
                (
                    history_id,
                    entry.get("cache_key"),
                    entry.get("analysis_id"),
                    entry.get("imported_at") or now,
                    now,
                    entry.get("filename", ""),
                    entry.get("format", ""),
                    entry.get("rows", 0),
                    entry.get("valid_events", 0),
                    entry.get("excluded_events", 0),
                    entry.get("cases", 0),
                    entry.get("events", 0),
                    entry.get("activities", 0),
                    json.dumps(entry.get("analysis") or {}, ensure_ascii=False),
                    json.dumps(entry.get("import") or {}, ensure_ascii=False),
                ),
            )
            self._conn.execute(
                """
                DELETE FROM import_history WHERE id NOT IN (
                    SELECT id FROM import_history
                    ORDER BY COALESCE(last_accessed_at, imported_at) DESC
                    LIMIT ?
                )
                """,
                (MAX_HISTORY,),
            )
            self._conn.commit()
        return history_id

    def find_history_id_by_cache_key(self, cache_key: str) -> str | None:
        if cache_key is None:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM import_history WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        return row["id"] if row else None

    def list_history(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, analysis_id, imported_at, filename, format, rows,
                       valid_events, excluded_events, cases, events, activities
                FROM import_history
                ORDER BY COALESCE(last_accessed_at, imported_at) DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_history(self, history_id: str) -> dict | None:
        if not history_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM import_history WHERE id = ?", (history_id,)
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE import_history SET last_accessed_at = ? WHERE id = ?",
                (_now_iso(), history_id),
            )
            self._conn.commit()
        entry = dict(row)
        entry["analysis"] = json.loads(entry.pop("analysis_json") or "{}")
        entry["import"] = json.loads(entry.pop("import_json") or "{}")
        return entry

    def clear_history(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM import_history")
            self._conn.commit()

    # ------------------------------------------------------------------- chat
    @staticmethod
    def _message_dict(row) -> dict:
        tools = []
        if row["tools_json"]:
            try:
                parsed = json.loads(row["tools_json"])
                tools = parsed if isinstance(parsed, list) else []
            except (TypeError, ValueError):
                tools = []
        return {
            "id": row["id"],
            "role": row["role"],
            "content": row["content"],
            "tools": tools,
            "status": row["status"] or "done",
            "error": row["error"],
            "fallbackReason": row["fallback_reason"],
            "createdAt": row["created_at"],
        }

    def create_conversation(self, analysis_id: str, title: str = "New conversation") -> dict:
        now = _now_iso()
        conversation_id = str(uuid.uuid4())
        clean_title = (title or "").strip() or "New conversation"
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_conversations (id, analysis_id, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (conversation_id, analysis_id, clean_title, now, now),
            )
            self._conn.commit()
        return {
            "id": conversation_id,
            "analysisId": analysis_id,
            "title": clean_title,
            "createdAt": now,
            "updatedAt": now,
            "messages": [],
        }

    def list_conversations(self, analysis_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT c.id, c.analysis_id, c.title, c.created_at, c.updated_at,
                       (SELECT content FROM chat_messages m
                         WHERE m.conversation_id = c.id AND m.content <> ''
                         ORDER BY m.created_at DESC, m.rowid DESC LIMIT 1) AS last_message
                FROM chat_conversations c
                WHERE c.analysis_id = ?
                ORDER BY c.updated_at DESC
                """,
                (analysis_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "analysisId": row["analysis_id"],
                "title": row["title"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "lastMessage": row["last_message"] or "",
            }
            for row in rows
        ]

    def get_conversation(self, conversation_id: str) -> dict | None:
        if not conversation_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM chat_conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if row is None:
                return None
            messages = self._conn.execute(
                "SELECT * FROM chat_messages WHERE conversation_id = ? "
                "ORDER BY created_at ASC, rowid ASC",
                (conversation_id,),
            ).fetchall()
        return {
            "id": row["id"],
            "analysisId": row["analysis_id"],
            "title": row["title"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "messages": [self._message_dict(m) for m in messages],
        }

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            self._conn.execute(
                "DELETE FROM chat_messages WHERE conversation_id = ?", (conversation_id,)
            )
            cursor = self._conn.execute(
                "DELETE FROM chat_conversations WHERE id = ?", (conversation_id,)
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def append_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        tools=None,
        status: str = "done",
        error: str | None = None,
        fallback_reason: str | None = None,
        message_id: str | None = None,
    ) -> dict:
        now = _now_iso()
        message_id = message_id or str(uuid.uuid4())
        tools_json = None
        if tools is not None:
            try:
                tools_json = json.dumps(tools, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                tools_json = None
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_messages (id, conversation_id, role, content, tools_json, "
                "status, error, fallback_reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (message_id, conversation_id, role, content, tools_json, status, error, fallback_reason, now),
            )
            self._conn.execute(
                "UPDATE chat_conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            # First user message titles a still-untitled conversation.
            if role == "user":
                self._conn.execute(
                    "UPDATE chat_conversations SET title = substr(?, 1, 42) "
                    "WHERE id = ? AND title = 'New conversation'",
                    (content, conversation_id),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM chat_messages WHERE id = ?", (message_id,)
            ).fetchone()
        return self._message_dict(row)

    def history_for_chat(self, conversation_id: str, limit: int = 20) -> list[dict]:
        """Recent completed messages as [{role, content}] for the chat prompt."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, status FROM chat_messages "
                "WHERE conversation_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        messages = [
            {"role": row["role"], "content": row["content"]}
            for row in reversed(rows)
            if row["role"] == "user" or (row["role"] == "assistant" and row["status"] == "done")
        ]
        return messages


_dbs: dict[str, AppDB] = {}
_db_lock = threading.Lock()


def close_db(path: str | Path | None = None) -> None:
    """Close and forget the cached AppDB for ``path`` (default: resolved path).

    Needed on Windows before deleting a temp database file (tests), and
    harmless in production shutdown paths.
    """
    resolved = str(Path(path)) if path is not None else str(default_db_path())
    with _db_lock:
        db = _dbs.pop(resolved, None)
    if db is not None:
        db.close()


def get_db() -> AppDB:
    """Process-wide AppDB for the resolved path (``APP_DB_PATH`` or
    ``db/app.db``), cached per resolved path so tests that point
    ``APP_DB_PATH`` at a temp file get an isolated store."""
    path = str(default_db_path())
    existing = _dbs.get(path)
    if existing is not None:
        return existing
    with _db_lock:
        if path not in _dbs:
            _dbs[path] = AppDB(path)
        return _dbs[path]
