"""SQLite persistence for spike 3: threads bound to a scope, messages, runs, projects and pins."""

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    context TEXT NOT NULL,          -- bound at creation; never changes
    namespace TEXT NOT NULL,        -- bound at creation; never changes
    rerun_of TEXT REFERENCES threads(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS messages (
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    body TEXT NOT NULL,             -- one AG-UI message as JSON
    PRIMARY KEY (thread_id, seq)
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    status TEXT NOT NULL,           -- running | complete | partial | error
    started_at REAL NOT NULL,
    observed_at REAL,
    context TEXT NOT NULL,
    namespace TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pins (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # Threads ---------------------------------------------------------------------------------

    def create_thread(self, title: str, context: str, namespace: str) -> dict[str, Any]:
        thread = {
            "id": str(uuid.uuid4()),
            "title": title,
            "created_at": time.time() * 1000,
            "context": context,
            "namespace": namespace,
        }
        with self.connect() as db:
            db.execute(
                "INSERT INTO threads (id, title, created_at, context, namespace) "
                "VALUES (:id, :title, :created_at, :context, :namespace)",
                thread,
            )
        return thread

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
        return dict(row) if row else None

    def list_threads(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM threads ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def rename_thread(self, thread_id: str, title: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE threads SET title = ? WHERE id = ?", (title, thread_id))

    def move_thread(self, thread_id: str, project_id: str | None) -> None:
        with self.connect() as db:
            db.execute("UPDATE threads SET project_id = ? WHERE id = ?", (project_id, thread_id))

    def mark_rerun(self, thread_id: str, original_id: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE threads SET rerun_of = ? WHERE id = ?", (original_id, thread_id))

    def delete_thread(self, thread_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM threads WHERE id = ?", (thread_id,))

    # Messages and runs -----------------------------------------------------------------------

    def replace_messages(self, thread_id: str, messages: list[dict[str, Any]]) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
            db.executemany(
                "INSERT INTO messages (thread_id, seq, body) VALUES (?, ?, ?)",
                [(thread_id, i, json.dumps(m)) for i, m in enumerate(messages)],
            )

    def get_messages(self, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM messages WHERE thread_id = ? ORDER BY seq", (thread_id,)
            ).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def start_run(self, run_id: str, thread: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO runs (id, thread_id, status, started_at, context, namespace) "
                "VALUES (?, ?, 'running', ?, ?, ?)",
                (run_id, thread["id"], time.time(), thread["context"], thread["namespace"]),
            )

    def finish_run(self, run_id: str, status: str, observed_at: float | None) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE runs SET status = ?, observed_at = ? WHERE id = ?",
                (status, observed_at, run_id),
            )

    def runs_for(self, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM runs WHERE thread_id = ? ORDER BY started_at", (thread_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # Projects and pins -----------------------------------------------------------------------

    def create_project(self, name: str) -> dict[str, Any]:
        project = {"id": str(uuid.uuid4()), "name": name, "created_at": time.time() * 1000}
        with self.connect() as db:
            db.execute("INSERT INTO projects VALUES (:id, :name, :created_at)", project)
        return project

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM projects ORDER BY created_at")]

    def create_pin(self, title: str, prompt: str, project_id: str | None) -> dict[str, Any]:
        pin = {
            "id": str(uuid.uuid4()),
            "title": title,
            "prompt": prompt,
            "project_id": project_id,
            "created_at": time.time() * 1000,
        }
        with self.connect() as db:
            db.execute(
                "INSERT INTO pins VALUES (:id, :title, :prompt, :project_id, :created_at)", pin
            )
        return pin

    def list_pins(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM pins ORDER BY created_at")]
