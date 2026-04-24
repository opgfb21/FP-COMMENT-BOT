from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Storage:
    def __init__(self, database_path: str):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fan_pages (
                    page_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    access_token TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    subscribed INTEGER NOT NULL DEFAULT 0,
                    last_refreshed_at TEXT,
                    raw_json TEXT
                );

                CREATE TABLE IF NOT EXISTS fan_page_blocks (
                    page_id TEXT PRIMARY KEY,
                    blocked_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    page_id TEXT,
                    post_id TEXT,
                    comment_id TEXT,
                    verb TEXT,
                    field TEXT,
                    payload TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    processed_at TEXT,
                    status TEXT NOT NULL,
                    error TEXT
                );

                CREATE TABLE IF NOT EXISTS comments (
                    comment_id TEXT PRIMARY KEY,
                    page_id TEXT,
                    post_id TEXT,
                    message TEXT,
                    language TEXT,
                    author_id TEXT,
                    author_name TEXT,
                    permalink_url TEXT,
                    created_at TEXT,
                    raw_json TEXT
                );

                CREATE TABLE IF NOT EXISTS actions (
                    action_id TEXT PRIMARY KEY,
                    event_id TEXT,
                    action_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reversible INTEGER NOT NULL,
                    page_id TEXT,
                    post_id TEXT,
                    comment_id TEXT,
                    reply_comment_id TEXT,
                    language TEXT,
                    reason TEXT,
                    confidence REAL,
                    comment_text TEXT,
                    response_text TEXT,
                    raw_payload TEXT,
                    created_at TEXT NOT NULL,
                    undone_at TEXT,
                    undo_status TEXT,
                    undo_error TEXT
                );

                CREATE TABLE IF NOT EXISTS bot_sessions (
                    user_id TEXT PRIMARY KEY,
                    pending_action TEXT,
                    payload TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def seed_defaults(self, *, system_user_token: str, running: bool) -> None:
        if self.get_kv("system_user_access_token") is None:
            self.set_kv("system_user_access_token", system_user_token)
        if self.get_kv("agent_running") is None:
            self.set_kv("agent_running", "true" if running else "false")
        if self.get_kv("user_stopwords") is None:
            self.set_json("user_stopwords", [])
        if self.get_kv("user_allowed_words") is None:
            self.set_json("user_allowed_words", [])

    def get_kv(self, key: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
            return None if row is None else str(row["value"])

    def set_kv(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO kv (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, utc_now()),
            )

    def get_json(self, key: str, default: Any) -> Any:
        raw = self.get_kv(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    def set_json(self, key: str, value: Any) -> None:
        self.set_kv(key, json.dumps(value, ensure_ascii=False))

    def is_running(self) -> bool:
        return self.get_kv("agent_running") == "true"

    def set_running(self, running: bool) -> None:
        self.set_kv("agent_running", "true" if running else "false")

    def get_system_token(self) -> str:
        token = self.get_kv("system_user_access_token")
        if not token:
            raise RuntimeError("System User Access Token is not configured")
        return token

    def upsert_fan_page(self, page: dict[str, Any]) -> None:
        page_id = str(page["id"])
        if self.is_page_blocked(page_id):
            return
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO fan_pages (page_id, name, access_token, enabled, subscribed, last_refreshed_at, raw_json)
                VALUES (?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(page_id) DO UPDATE SET
                    name = excluded.name,
                    access_token = COALESCE(excluded.access_token, fan_pages.access_token),
                    enabled = 1,
                    last_refreshed_at = excluded.last_refreshed_at,
                    raw_json = excluded.raw_json
                """,
                (
                    page_id,
                    str(page.get("name") or page_id),
                    page.get("access_token"),
                    1 if page.get("is_webhooks_subscribed") else 0,
                    utc_now(),
                    json.dumps(page, ensure_ascii=False),
                ),
            )

    def list_fan_pages(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        query = "SELECT * FROM fan_pages"
        params: tuple[Any, ...] = ()
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY name COLLATE NOCASE"
        with self.connect() as conn:
            return list(conn.execute(query, params).fetchall())

    def get_fan_page(self, page_id: str) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM fan_pages WHERE page_id = ?", (page_id,)).fetchone()

    def mark_page_subscribed(self, page_id: str, subscribed: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE fan_pages SET subscribed = ? WHERE page_id = ?",
                (1 if subscribed else 0, page_id),
            )

    def block_fan_page(self, page_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM fan_pages WHERE page_id = ?", (page_id,))
            conn.execute(
                "INSERT OR REPLACE INTO fan_page_blocks (page_id, blocked_at) VALUES (?, ?)",
                (page_id, utc_now()),
            )

    def is_page_blocked(self, page_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM fan_page_blocks WHERE page_id = ?", (page_id,)).fetchone()
            return row is not None

    def create_event(self, *, page_id: str | None, post_id: str | None, comment_id: str | None, verb: str | None, field: str, payload: dict[str, Any]) -> str:
        event_id = uuid.uuid4().hex[:16]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO events (event_id, page_id, post_id, comment_id, verb, field, payload, received_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued')
                """,
                (event_id, page_id, post_id, comment_id, verb, field, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
        return event_id

    def update_event(self, event_id: str, *, status: str, error: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE events SET status = ?, error = ?, processed_at = ? WHERE event_id = ?",
                (status, error, utc_now(), event_id),
            )

    def save_comment(self, comment: dict[str, Any], *, page_id: str | None, post_id: str | None, language: str | None) -> None:
        author = comment.get("from") or {}
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO comments (comment_id, page_id, post_id, message, language, author_id, author_name, permalink_url, created_at, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(comment_id) DO UPDATE SET
                    message = excluded.message,
                    language = excluded.language,
                    raw_json = excluded.raw_json
                """,
                (
                    str(comment.get("id")),
                    page_id,
                    post_id,
                    comment.get("message"),
                    language,
                    author.get("id"),
                    author.get("name"),
                    comment.get("permalink_url"),
                    comment.get("created_time"),
                    json.dumps(comment, ensure_ascii=False),
                ),
            )

    def create_action(
        self,
        *,
        event_id: str | None,
        action_type: str,
        status: str,
        reversible: bool,
        page_id: str | None,
        post_id: str | None,
        comment_id: str | None,
        reply_comment_id: str | None = None,
        language: str | None = None,
        reason: str | None = None,
        confidence: float | None = None,
        comment_text: str | None = None,
        response_text: str | None = None,
        raw_payload: dict[str, Any] | None = None,
    ) -> str:
        action_id = uuid.uuid4().hex[:10]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO actions (
                    action_id, event_id, action_type, status, reversible, page_id, post_id,
                    comment_id, reply_comment_id, language, reason, confidence, comment_text,
                    response_text, raw_payload, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action_id,
                    event_id,
                    action_type,
                    status,
                    1 if reversible else 0,
                    page_id,
                    post_id,
                    comment_id,
                    reply_comment_id,
                    language,
                    reason,
                    confidence,
                    comment_text,
                    response_text,
                    json.dumps(raw_payload or {}, ensure_ascii=False),
                    utc_now(),
                ),
            )
        return action_id

    def list_actions(self, limit: int = 10) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return list(
                conn.execute(
                    "SELECT * FROM actions ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            )

    def get_action(self, action_id: str) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()

    def mark_action_undone(self, action_id: str, *, status: str, error: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE actions SET undone_at = ?, undo_status = ?, undo_error = ? WHERE action_id = ?",
                (utc_now(), status, error, action_id),
            )

    def set_session(self, user_id: int, pending_action: str | None, payload: dict[str, Any] | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_sessions (user_id, pending_action, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    pending_action = excluded.pending_action,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (str(user_id), pending_action, json.dumps(payload or {}, ensure_ascii=False), utc_now()),
            )

    def get_session(self, user_id: int) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM bot_sessions WHERE user_id = ?", (str(user_id),)).fetchone()

