"""SQLite persistence: threads bound to a scope, messages, runs, projects and pins.

Two records of a conversation are kept. `messages` holds AG-UI messages, which is what the
browser replays. `threads.model_history` holds the Pydantic AI history, which is what a follow-up
question continues from (it includes reasoning that the browser must not see).
"""

import json
import sqlite3
import time
import uuid
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, TypeAdapter

from kubescryer.inference import Inference
from kubescryer.sharing import LABELS, Shared, Sharing

type Message = dict[str, Any]
"""One AG-UI message as JSON."""

RunStatus = Literal["running", "complete", "partial", "error"]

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
    rerun_of TEXT REFERENCES threads(id) ON DELETE SET NULL,
    model_history TEXT,
    field_selection INTEGER NOT NULL DEFAULT 0, -- bound at creation; never changes
    shared TEXT                     -- what its questions could read, as JSON; NULL means anything
);
CREATE TABLE IF NOT EXISTS messages (
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (thread_id, seq)
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL,
    model TEXT NOT NULL,
    usage TEXT,                     -- token counts and cost as JSON
    warnings TEXT NOT NULL DEFAULT '[]',
    question_id TEXT                -- the user message it answers
);
CREATE TABLE IF NOT EXISTS pins (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acknowledgements (
    context TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (context, model)
);
CREATE TABLE IF NOT EXISTS preferences (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS inference (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    body TEXT NOT NULL              -- the chosen provider and model as JSON, without any token
);
"""


class Thread(BaseModel):
    id: str
    title: str
    created_at: float
    project_id: str | None = None
    context: str
    namespace: str
    rerun_of: str | None = None
    field_selection: bool = False
    shared: list[Shared] = list(LABELS)


class Usage(BaseModel):
    requests: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None


class Run(BaseModel):
    id: str
    thread_id: str
    question_id: str | None = None
    status: RunStatus
    started_at: float
    finished_at: float | None = None
    model: str
    usage: Usage | None = None
    warnings: list[str] = []


class Project(BaseModel):
    id: str
    name: str
    created_at: float


class Pin(BaseModel):
    id: str
    title: str
    prompt: str
    project_id: str | None = None
    created_at: float


class Preferences(Sharing):
    """What the user chose on the Settings page."""

    # Experimental (spikes/06-field-selection): the model names the fields it needs.
    field_selection: bool = False
    # Experimental (spikes/07-inference-inspector): show what was sent to the model.
    inspector: bool = False


_message = TypeAdapter[Message](dict[str, Any])


def _run(row: sqlite3.Row) -> Run:
    values: dict[str, Any] = dict(row)
    values["usage"] = json.loads(values["usage"]) if values["usage"] else None
    values["warnings"] = json.loads(values["warnings"])
    return Run.model_validate(values)


def _thread(row: sqlite3.Row) -> Thread:
    values: dict[str, Any] = dict(row)
    shared = values.pop("shared")
    return Thread.model_validate(values | ({"shared": json.loads(shared)} if shared else {}))


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
            # A run still marked running belongs to a process that died mid-stream.
            db.execute("UPDATE runs SET status = 'partial' WHERE status = 'running'")
            if "question_id" not in {r["name"] for r in db.execute("PRAGMA table_info(runs)")}:
                self._add_question_ids(db)
            threads = {r["name"] for r in db.execute("PRAGMA table_info(threads)")}
            if "field_selection" not in threads:
                db.execute(
                    "ALTER TABLE threads ADD COLUMN field_selection INTEGER NOT NULL DEFAULT 0"
                )
            if "shared" not in threads:
                db.execute("ALTER TABLE threads ADD COLUMN shared TEXT")

    @staticmethod
    def _add_question_ids(db: sqlite3.Connection) -> None:
        """Upgrade an older database. Every finished run stored exactly one question, in order."""
        db.execute("ALTER TABLE runs ADD COLUMN question_id TEXT")
        db.execute(
            """
            WITH asked AS (
                SELECT thread_id, json_extract(body, '$.id') AS question,
                    row_number() OVER (PARTITION BY thread_id ORDER BY seq) AS n
                FROM messages WHERE json_extract(body, '$.role') = 'user'
            ), finished AS (
                SELECT id, thread_id,
                    row_number() OVER (PARTITION BY thread_id ORDER BY started_at) AS n
                FROM runs WHERE finished_at IS NOT NULL
            )
            UPDATE runs SET question_id = (
                SELECT question FROM asked JOIN finished USING (thread_id, n)
                WHERE finished.id = runs.id
            )
            """
        )

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _execute(self, sql: str, args: Sequence[object] = ()) -> None:
        with self._connect() as db:
            db.execute(sql, args)

    def _rows(self, sql: str, args: Sequence[object] = ()) -> list[sqlite3.Row]:
        with self._connect() as db:
            return db.execute(sql, args).fetchall()

    # Threads -----------------------------------------------------------------------------

    def create_thread(
        self,
        title: str,
        context: str,
        namespace: str,
        rerun_of: str | None = None,
        *,
        field_selection: bool = False,
    ) -> Thread:
        thread = Thread(
            id=str(uuid.uuid4()),
            title=title,
            created_at=time.time() * 1000,
            context=context,
            namespace=namespace,
            rerun_of=rerun_of,
            field_selection=field_selection,
            shared=[],
        )
        self._execute(
            "INSERT INTO threads "
            "(id, title, created_at, context, namespace, rerun_of, field_selection, shared) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, '[]')",
            (
                thread.id,
                title,
                thread.created_at,
                context,
                namespace,
                rerun_of,
                field_selection,
            ),
        )
        return thread

    def get_thread(self, thread_id: str) -> Thread | None:
        rows = self._rows("SELECT * FROM threads WHERE id = ?", (thread_id,))
        return _thread(rows[0]) if rows else None

    def list_threads(self) -> list[Thread]:
        return [_thread(r) for r in self._rows("SELECT * FROM threads ORDER BY created_at DESC")]

    def rename_thread(self, thread_id: str, title: str) -> None:
        self._execute("UPDATE threads SET title = ? WHERE id = ?", (title, thread_id))

    def move_thread(self, thread_id: str, project_id: str | None) -> None:
        self._execute("UPDATE threads SET project_id = ? WHERE id = ?", (project_id, thread_id))

    def add_shared(self, thread: Thread, shared: set[Shared]) -> None:
        """Remember what a run may put into the conversation, which every follow-up sends again."""
        everything = json.dumps(sorted(shared.union(thread.shared)))
        self._execute("UPDATE threads SET shared = ? WHERE id = ?", (everything, thread.id))

    def delete_thread(self, thread_id: str) -> None:
        self._execute("DELETE FROM threads WHERE id = ?", (thread_id,))

    # Messages ----------------------------------------------------------------------------

    def get_messages(self, thread_id: str) -> list[Message]:
        rows = self._rows(
            "SELECT body FROM messages WHERE thread_id = ? ORDER BY seq", (thread_id,)
        )
        return [_message.validate_json(r["body"]) for r in rows]

    def get_model_history(self, thread_id: str) -> str | None:
        rows = self._rows("SELECT model_history FROM threads WHERE id = ?", (thread_id,))
        return rows[0]["model_history"] if rows else None

    def save_turn(self, run: Run, messages: Sequence[Message], model_history: str | None) -> None:
        """Store the outcome of a run: its status, the whole conversation and the model history."""
        with self._connect() as db:
            db.execute("DELETE FROM messages WHERE thread_id = ?", (run.thread_id,))
            db.executemany(
                # SELECT guards against a thread deleted while its run was still streaming.
                "INSERT INTO messages SELECT ?, ?, ? WHERE EXISTS "
                "(SELECT 1 FROM threads WHERE id = ?)",
                [(run.thread_id, i, json.dumps(m), run.thread_id) for i, m in enumerate(messages)],
            )
            db.execute(
                "UPDATE threads SET model_history = ? WHERE id = ?", (model_history, run.thread_id)
            )
            db.execute(
                "UPDATE runs SET status = ?, finished_at = ?, usage = ?, warnings = ? WHERE id = ?",
                (
                    run.status,
                    run.finished_at,
                    run.usage.model_dump_json() if run.usage else None,
                    json.dumps(run.warnings),
                    run.id,
                ),
            )

    # Runs --------------------------------------------------------------------------------

    def start_run(self, thread_id: str, model: str, question_id: str | None = None) -> Run:
        run = Run(
            id=str(uuid.uuid4()),
            thread_id=thread_id,
            question_id=question_id,
            status="running",
            started_at=time.time(),
            model=model,
        )
        self._execute(
            "INSERT INTO runs (id, thread_id, question_id, status, started_at, model) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run.id, thread_id, question_id, run.status, run.started_at, model),
        )
        return run

    def list_runs(self) -> list[Run]:
        return [_run(r) for r in self._rows("SELECT * FROM runs ORDER BY started_at")]

    # Projects and pins -------------------------------------------------------------------

    def create_project(self, name: str) -> Project:
        project = Project(id=str(uuid.uuid4()), name=name, created_at=time.time() * 1000)
        self._execute(
            "INSERT INTO projects VALUES (?, ?, ?)", (project.id, name, project.created_at)
        )
        return project

    def list_projects(self) -> list[Project]:
        rows = self._rows("SELECT * FROM projects ORDER BY created_at")
        return [Project.model_validate(dict(r)) for r in rows]

    def rename_project(self, project_id: str, name: str) -> None:
        self._execute("UPDATE projects SET name = ? WHERE id = ?", (name, project_id))

    def delete_project(self, project_id: str) -> None:
        self._execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def create_pin(self, title: str, prompt: str, project_id: str | None) -> Pin:
        pin = Pin(
            id=str(uuid.uuid4()),
            title=title,
            prompt=prompt,
            project_id=project_id,
            created_at=time.time() * 1000,
        )
        self._execute(
            "INSERT INTO pins VALUES (?, ?, ?, ?, ?)",
            (pin.id, title, prompt, project_id, pin.created_at),
        )
        return pin

    def list_pins(self) -> list[Pin]:
        rows = self._rows("SELECT * FROM pins ORDER BY created_at")
        return [Pin.model_validate(dict(r)) for r in rows]

    def delete_pin(self, pin_id: str) -> None:
        self._execute("DELETE FROM pins WHERE id = ?", (pin_id,))

    # Preferences -------------------------------------------------------------------------

    def preferences(self, *, field_selection: bool = False) -> Preferences:
        """What the user chose, and the defaults for what they never touched."""
        chosen = {r["name"]: r["value"] for r in self._rows("SELECT * FROM preferences")}
        return Preferences.model_validate({"field_selection": field_selection, **chosen})

    def set_preference(self, name: str, value: bool) -> None:
        self._execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (name, value))

    def inference(self) -> Inference | None:
        """The provider and model the user chose, if they ever did."""
        rows = self._rows("SELECT body FROM inference")
        return Inference.model_validate_json(rows[0]["body"]) if rows else None

    def set_inference(self, chosen: Inference) -> None:
        self._execute("INSERT OR REPLACE INTO inference VALUES (1, ?)", (chosen.model_dump_json(),))

    # Data-sharing acknowledgements ---------------------------------------------------------

    # What people agreed to. Change it whenever the consent text covers more, so that everyone is
    # asked again.
    CONSENT = "v2: ConfigMaps and Secret names"

    def acknowledge(self, context: str, model: str) -> None:
        self._execute(
            "INSERT OR REPLACE INTO acknowledgements VALUES (?, ?, ?)",
            (context, f"{model} {self.CONSENT}", time.time()),
        )

    def acknowledged(self, model: str) -> set[str]:
        agreed = f"{model} {self.CONSENT}"
        rows = self._rows("SELECT context FROM acknowledgements WHERE model = ?", (agreed,))
        return {r["context"] for r in rows}
