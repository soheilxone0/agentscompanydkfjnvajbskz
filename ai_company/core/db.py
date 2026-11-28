"""SQLite persistence for the company (single file, zero external services).

The whole company state - agents, projects, tasks, messages, decisions,
artifacts, knowledge, usage, events and evolution history - lives in one
database so it can be copied, backed up and inspected with any sqlite tool.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Type, TypeVar

from pydantic import BaseModel

from .config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    status TEXT,
    is_ceo INTEGER DEFAULT 0,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS company (
    key TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    status TEXT,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    project_id TEXT,
    data TEXT NOT NULL,
    status TEXT,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS decisions (
    decision_id TEXT PRIMARY KEY,
    project_id TEXT,
    data TEXT NOT NULL,
    status TEXT,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS rooms (
    room_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    kind TEXT,
    project_id TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    room_id TEXT,
    project_id TEXT,
    sender_id TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id, created_at);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    project_id TEXT,
    key TEXT,
    data TEXT NOT NULL,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    type TEXT,
    project_id TEXT,
    agent_id TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, created_at);
CREATE TABLE IF NOT EXISTS usage (
    usage_id TEXT PRIMARY KEY,
    agent_id TEXT,
    project_id TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS knowledge_docs (
    doc_id TEXT PRIMARY KEY,
    title TEXT,
    scope TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT,
    scope TEXT,
    content TEXT,
    embedding TEXT,
    created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_chunks_scope ON knowledge_chunks(scope);
CREATE TABLE IF NOT EXISTS evolutions (
    evolution_id TEXT PRIMARY KEY,
    agent_id TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    project_id TEXT,
    data TEXT NOT NULL,
    status TEXT,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS credentials (
    credential_id TEXT PRIMARY KEY,
    ciphertext BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS integrations (
    app_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS evaluations (
    evaluation_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_evaluations_project ON evaluations(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_agent ON usage(agent_id, created_at);
CREATE TABLE IF NOT EXISTS workspace_channels (
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    owner_email TEXT NOT NULL,
    cursor TEXT,
    PRIMARY KEY (workspace_id, project_id)
);
CREATE TABLE IF NOT EXISTS workspace_exports (
    workspace_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    PRIMARY KEY (workspace_id, message_id)
);
CREATE TABLE IF NOT EXISTS workspace_artifacts (
    workspace_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    file_id TEXT NOT NULL,
    PRIMARY KEY (workspace_id, artifact_id, version)
);
-- A persisted claim prevents two processes from starting the same experimental
-- project. An orphaned 'running' claim must be explicitly cancelled; we never
-- silently reset its budget or replay external events after a crash.
CREATE TABLE IF NOT EXISTS workspace_agent_runs (
    project_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    finished_at INTEGER
);
"""


class Database:
    """Tiny thread-safe sqlite wrapper (JSON documents + a few indexed columns)."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.path: Path = self.settings.db_path
        self._lock = threading.RLock()
        self._local = threading.local()
        self._init_schema()

    # ------------------------------------------------------------------ helpers
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._conn()
            conn.executescript(SCHEMA)
            # Early bridge previews did not store the private thread owner.
            # Do not silently reuse those mappings: the blank value fails the
            # ownership check until an operator explicitly resolves the mapping.
            columns = {r[1] for r in conn.execute("PRAGMA table_info(workspace_channels)")}
            if "owner_email" not in columns:
                conn.execute("ALTER TABLE workspace_channels ADD COLUMN owner_email TEXT NOT NULL DEFAULT ''")
            conn.commit()

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ------------------------------------------------------------- backup/restore
    def backup_to(self, target: Path) -> Path:
        """Consistent snapshot (sqlite backup API - WAL safe, unlike a file copy)."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(target)
            try:
                self._conn().backup(dest)
                dest.commit()
            finally:
                dest.close()
        return target

    def restore_from(self, source: Path) -> None:
        """Restore a snapshot into the live database without restarting the process."""
        source = Path(source)
        if not source.exists():
            raise FileNotFoundError(source)
        with self._lock:
            src = sqlite3.connect(source)
            try:
                src.backup(self._conn())
                self._conn().commit()
            finally:
                src.close()
        self._init_schema()

    # ---------------------------------------------------------- generic helpers
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            conn = self._conn()
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            return list(self._conn().execute(sql, tuple(params)).fetchall())

    @staticmethod
    def dump(model: BaseModel) -> str:
        return model.model_dump_json()

    def _upsert_model(self, table: str, pk: str, model: BaseModel, columns: Dict[str, Any]) -> None:
        cols = ["data", *columns.keys()]
        values = [self.dump(model), *columns.values()]
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols)
        sql = (
            f"INSERT INTO {table} ({pk}, {', '.join(cols)}) VALUES (?, {placeholders}) "
            f"ON CONFLICT({pk}) DO UPDATE SET {updates}"
        )
        self.execute(sql, [getattr(model, pk), *values])

    # ------------------------------------------------------------------- agents
    def save_agent(self, agent) -> None:
        self._upsert_model(
            "agents",
            "agent_id",
            agent,
            {"status": str(agent.status.value if hasattr(agent.status, "value") else agent.status),
             "is_ceo": int(agent.is_ceo), "updated_at": agent.updated_at},
        )

    def get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM agents WHERE agent_id=?", (agent_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_agents(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT data FROM agents ORDER BY is_ceo DESC, agent_id")
        return [json.loads(r["data"]) for r in rows]

    def delete_agent(self, agent_id: str) -> None:
        self.execute("DELETE FROM agents WHERE agent_id=?", (agent_id,))

    # ------------------------------------------------------------------ company
    def save_company(self, company: BaseModel, key: str = "profile") -> None:
        self.execute(
            "INSERT INTO company (key, data) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data",
            (key, self.dump(company)),
        )

    def get_company(self, key: str = "profile") -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM company WHERE key=?", (key,))
        return json.loads(rows[0]["data"]) if rows else None

    # ----------------------------------------------------------------- projects
    def save_project(self, project) -> bool:
        """Upsert a project unless a cancellation has already committed.

        A worker may hold an older snapshot while another connection cancels
        the project. The conflict predicate makes cancellation terminal for
        ordinary saves; callers that execute work must check the return value.
        To start work again, create a new project instead of resurrecting one.
        """
        status = str(project.status.value if hasattr(project.status, "value") else project.status)
        cursor = self.execute(
            "INSERT INTO projects (project_id, data, status, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(project_id) DO UPDATE SET data=excluded.data, status=excluded.status, "
            "updated_at=excluded.updated_at WHERE projects.status IS NOT 'cancelled'",
            (project.project_id, self.dump(project), status, project.updated_at),
        )
        return cursor.rowcount == 1

    def save_claimed_project(self, project, run_id: str) -> bool:
        """Checkpoint only while this run still owns a non-cancelled project.

        The predicate and update are one SQLite statement, so a founder's
        cancellation from another process cannot be overwritten by a stale
        worker object between a separate check and save.
        """
        status = str(project.status.value if hasattr(project.status, "value") else project.status)
        cursor = self.execute(
            "UPDATE projects SET data=?, status=?, updated_at=? WHERE project_id=? AND status != 'cancelled' "
            "AND EXISTS (SELECT 1 FROM workspace_agent_runs r WHERE r.project_id=projects.project_id "
            "AND r.run_id=? AND r.state='running')",
            (self.dump(project), status, project.updated_at, project.project_id, run_id),
        )
        return cursor.rowcount == 1

    def cancel_project(self, project_id: str, timestamp: int, reason: str = "cancelled by founder") -> Dict[str, Any]:
        """Atomically cancel a project and its Workspace claim, retaining latest data."""
        with self._lock:
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cursor = conn.execute(
                    "UPDATE projects SET data=json_set(data, '$.status', 'cancelled', '$.stop_reason', ?, "
                    "'$.updated_at', ?), status='cancelled', updated_at=? WHERE project_id=?",
                    (reason, timestamp, timestamp, project_id),
                )
                if cursor.rowcount != 1:
                    raise KeyError(f"Unknown project {project_id}")
                conn.execute("UPDATE workspace_agent_runs SET state='cancelled', finished_at=? "
                             "WHERE project_id=? AND state='running'", (timestamp, project_id))
                # Pending requests must not remain actionable after stopping the
                # project. Previously decided approvals remain historical.
                conn.execute("UPDATE approvals SET status='cancelled', data=json_set(data, '$.status', 'cancelled') "
                             "WHERE project_id=? AND status='pending'", (project_id,))
                row = conn.execute("SELECT data FROM projects WHERE project_id=?", (project_id,)).fetchone()
                conn.commit()
                return json.loads(row["data"])
            except Exception:
                conn.rollback()
                raise

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM projects WHERE project_id=?", (project_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_projects(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT data FROM projects ORDER BY updated_at DESC")
        return [json.loads(r["data"]) for r in rows]

    # -------------------------------------------------------------------- tasks
    def save_task(self, task) -> None:
        self._upsert_model(
            "tasks", "task_id", task,
            {"project_id": task.project_id,
             "status": str(task.status.value if hasattr(task.status, "value") else task.status),
             "updated_at": task.updated_at},
        )

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM tasks WHERE task_id=?", (task_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_tasks(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query("SELECT data FROM tasks WHERE project_id=? ORDER BY data", (project_id,))
        else:
            rows = self.query("SELECT data FROM tasks ORDER BY updated_at DESC")
        return [json.loads(r["data"]) for r in rows]

    # ---------------------------------------------------------------- decisions
    def save_decision(self, decision) -> None:
        self._upsert_model(
            "decisions", "decision_id", decision,
            {"project_id": decision.project_id,
             "status": str(decision.status.value if hasattr(decision.status, "value") else decision.status),
             "updated_at": decision.updated_at},
        )

    def get_decision(self, decision_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM decisions WHERE decision_id=?", (decision_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_decisions(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query("SELECT data FROM decisions WHERE project_id=? ORDER BY updated_at", (project_id,))
        else:
            rows = self.query("SELECT data FROM decisions ORDER BY updated_at DESC")
        return [json.loads(r["data"]) for r in rows]

    # -------------------------------------------------------------------- rooms
    def save_room(self, room) -> None:
        self._upsert_model("rooms", "room_id", room,
                           {"kind": room.kind, "project_id": room.project_id})

    def get_room(self, room_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM rooms WHERE room_id=?", (room_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_rooms(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query("SELECT data FROM rooms WHERE project_id=?", (project_id,))
        else:
            rows = self.query("SELECT data FROM rooms ORDER BY room_id")
        return [json.loads(r["data"]) for r in rows]

    # ----------------------------------------------------------------- messages
    def save_message(self, message, project_id: Optional[str] = None) -> None:
        self.execute(
            "INSERT INTO messages (message_id, room_id, project_id, sender_id, data, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET data=excluded.data",
            (message.message_id, message.room_id, project_id, message.sender_id,
             self.dump(message), message.created_at),
        )

    def save_message_if_project_active(self, message, project_id: str) -> bool:
        """Insert a new model response only if its project is not cancelled.

        The predicate and insert are a single SQLite statement; a cancellation
        committed before the insert wins even on another database connection.
        """
        cursor = self.execute(
            "INSERT INTO messages (message_id, room_id, project_id, sender_id, data, created_at) "
            "SELECT ?,?,?,?,?,? WHERE EXISTS "
            "(SELECT 1 FROM projects WHERE project_id=? AND status IS NOT 'cancelled')",
            (message.message_id, message.room_id, project_id, message.sender_id,
             self.dump(message), message.created_at, project_id),
        )
        return cursor.rowcount == 1

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM messages WHERE message_id=?", (message_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_messages(self, room_id: str, limit: int = 200, after: int = 0) -> List[Dict[str, Any]]:
        rows = self.query(
            "SELECT data FROM messages WHERE room_id=? AND created_at>=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (room_id, after, limit),
        )
        # Fetch the latest messages, then restore chronological order for the room and model context.
        return [json.loads(r["data"]) for r in reversed(rows)]

    def list_messages_by_sender(self, sender_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.query(
            "SELECT data FROM messages WHERE sender_id=? ORDER BY created_at DESC LIMIT ?",
            (sender_id, limit),
        )
        return [json.loads(r["data"]) for r in rows]

    def count_messages(self, project_id: str) -> int:
        rows = self.query("SELECT COUNT(*) AS c FROM messages WHERE project_id=?", (project_id,))
        return int(rows[0]["c"]) if rows else 0

    # ---------------------------------------------------------------- artifacts
    def save_artifact(self, artifact) -> None:
        self._upsert_model("artifacts", "artifact_id", artifact,
                           {"project_id": artifact.project_id, "key": artifact.key,
                            "updated_at": artifact.updated_at})

    def save_artifact_if_project_active(self, artifact) -> bool:
        """Insert a new local-run artifact only while its project is not cancelled."""
        cursor = self.execute(
            "INSERT INTO artifacts (artifact_id, data, project_id, key, updated_at) "
            "SELECT ?,?,?,?,? WHERE EXISTS "
            "(SELECT 1 FROM projects WHERE project_id=? AND status IS NOT 'cancelled')",
            (artifact.artifact_id, self.dump(artifact), artifact.project_id, artifact.key, artifact.updated_at,
             artifact.project_id),
        )
        return cursor.rowcount == 1

    def save_claimed_artifact(self, artifact, run_id: str) -> bool:
        """Insert a new Workspace artifact only while its run is still active.

        The insert and claim check share one SQLite write statement, so a
        cancellation that commits first wins even across separate processes.
        """
        cursor = self.execute(
            "INSERT INTO artifacts (artifact_id, data, project_id, key, updated_at) "
            "SELECT ?,?,?,?,? WHERE EXISTS ("
            "SELECT 1 FROM workspace_agent_runs r JOIN projects p ON p.project_id=r.project_id "
            "WHERE r.project_id=? AND r.run_id=? AND r.state='running' AND p.status != 'cancelled')",
            (artifact.artifact_id, self.dump(artifact), artifact.project_id, artifact.key, artifact.updated_at,
             artifact.project_id, run_id),
        )
        return cursor.rowcount == 1

    def get_artifact(self, artifact_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM artifacts WHERE artifact_id=?", (artifact_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def find_artifact(self, project_id: str, key: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM artifacts WHERE project_id=? AND key=? "
                          "ORDER BY CAST(json_extract(data,'$.version') AS INTEGER) DESC, updated_at DESC, rowid DESC LIMIT 1",
                          (project_id, key))
        return json.loads(rows[0]["data"]) if rows else None

    def list_artifacts(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query("SELECT data FROM artifacts WHERE project_id=? ORDER BY updated_at DESC, rowid DESC", (project_id,))
        else:
            rows = self.query("SELECT data FROM artifacts ORDER BY updated_at DESC, rowid DESC")
        return [json.loads(r["data"]) for r in rows]

    # ------------------------------------------------------------------- events
    def save_event(self, event, project_id: Optional[str] = None) -> None:
        self.execute(
            "INSERT OR REPLACE INTO events (event_id, type, project_id, agent_id, data, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (event.event_id, event.type, project_id or event.project_id, event.agent_id,
             self.dump(event), event.created_at),
        )

    def list_events(self, project_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query(
                "SELECT data FROM events WHERE project_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (project_id, limit),
            )
        else:
            rows = self.query("SELECT data FROM events ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [json.loads(r["data"]) for r in rows]

    # -------------------------------------------------------------------- usage
    def save_usage(self, usage) -> None:
        self.execute(
            "INSERT OR REPLACE INTO usage (usage_id, agent_id, project_id, data, created_at) VALUES (?, ?, ?, ?, ?)",
            (usage.usage_id, usage.agent_id, usage.project_id, self.dump(usage), usage.created_at),
        )

    def list_usage(self, project_id: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        if project_id:
            rows = self.query("SELECT data FROM usage WHERE project_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                              (project_id, limit))
        else:
            rows = self.query("SELECT data FROM usage ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [json.loads(r["data"]) for r in rows]

    def usage_totals(self, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Aggregate all matching calls, not just the recent records page."""
        sql = (
            "SELECT COALESCE(SUM(json_extract(data,'$.tokens_in')),0) AS tin,"
            " COALESCE(SUM(json_extract(data,'$.tokens_out')),0) AS tout,"
            " COALESCE(SUM(json_extract(data,'$.cost_usd')),0) AS cost, COUNT(*) AS calls,"
            " SUM(CASE WHEN json_extract(data,'$.cost_usd') IS NULL THEN 1 ELSE 0 END) AS unknown_cost_calls,"
            " SUM(CASE WHEN lower(trim(COALESCE(json_extract(data,'$.provider'),''))) IN ('mock','offline','deterministic')"
            " THEN 1 ELSE 0 END) AS simulated_calls,"
            " SUM(CASE WHEN trim(COALESCE(json_extract(data,'$.provider'),''))='' THEN 1 ELSE 0 END) AS unknown_provider_calls,"
            " SUM(CASE WHEN COALESCE(json_extract(data,'$.status'),'unknown') != 'completed'"
            " THEN 1 ELSE 0 END) AS incomplete_calls"
            " FROM usage"
        )
        params: tuple = ()
        if project_id is not None:
            sql += " WHERE project_id=?"
            params = (project_id,)
        row = self.query(sql, params)[0]
        return {"tokens_in": int(row["tin"]), "tokens_out": int(row["tout"]),
                "cost_usd": round(float(row["cost"]), 6), "calls": int(row["calls"]),
                "unknown_cost_calls": int(row["unknown_cost_calls"] or 0),
                "simulated_calls": int(row["simulated_calls"] or 0),
                "unknown_provider_calls": int(row["unknown_provider_calls"] or 0),
                "incomplete_calls": int(row["incomplete_calls"] or 0)}

    def agent_usage_totals(self, agent_id: Optional[str] = None) -> Dict[str, Any]:
        """Aggregate every call, not just the most recent page of usage records."""
        sql = ("SELECT agent_id, COALESCE(SUM(json_extract(data,'$.tokens_in')),0) AS tin,"
               " COALESCE(SUM(json_extract(data,'$.tokens_out')),0) AS tout,"
               " COALESCE(SUM(json_extract(data,'$.cost_usd')),0) AS cost, COUNT(*) AS calls,"
               " SUM(CASE WHEN json_extract(data,'$.cost_usd') IS NULL THEN 1 ELSE 0 END) AS unknown_cost_calls,"
               " SUM(CASE WHEN COALESCE(json_extract(data,'$.status'),'unknown') != 'completed'"
               " THEN 1 ELSE 0 END) AS incomplete_calls"
               " FROM usage")
        params: tuple = ()
        if agent_id is not None:
            sql += " WHERE agent_id=?"
            params = (agent_id,)
        sql += " GROUP BY agent_id"
        return {r["agent_id"]: {"tokens_in": int(r["tin"]), "tokens_out": int(r["tout"]),
                                "cost_usd": round(float(r["cost"]), 6), "calls": int(r["calls"]),
                                "unknown_cost_calls": int(r["unknown_cost_calls"] or 0),
                                "incomplete_calls": int(r["incomplete_calls"] or 0)}
                for r in self.query(sql, params) if r["agent_id"]}

    # --------------------------------------------------------- integrations / QA
    def save_integration(self, app) -> None:
        self._upsert_model("integrations", "app_id", app, {"created_at": app.created_at})

    def get_integration(self, app_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM integrations WHERE app_id=?", (app_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_integrations(self) -> List[Dict[str, Any]]:
        return [json.loads(r["data"]) for r in self.query("SELECT data FROM integrations ORDER BY created_at, rowid")]

    def delete_integration(self, app_id: str) -> None:
        self.execute("DELETE FROM integrations WHERE app_id=?", (app_id,))

    def save_evaluation(self, evaluation) -> None:
        self._upsert_model("evaluations", "evaluation_id", evaluation,
                           {"project_id": evaluation.project_id, "agent_id": evaluation.agent_id,
                            "created_at": evaluation.created_at})

    def list_evaluations(self, project_id: Optional[str] = None,
                         agent_id: Optional[str] = None) -> List[Dict[str, Any]]:
        conditions, params = [], []
        if project_id:
            conditions.append("project_id=?")
            params.append(project_id)
        if agent_id:
            conditions.append("agent_id=?")
            params.append(agent_id)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = self.query("SELECT data FROM evaluations" + where + " ORDER BY created_at DESC, rowid DESC", params)
        return [json.loads(r["data"]) for r in rows]

    # ---------------------------------------------------------------- knowledge
    def save_knowledge_doc(self, doc) -> None:
        self.execute(
            "INSERT INTO knowledge_docs (doc_id, title, scope, data, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(doc_id) DO UPDATE SET data=excluded.data, title=excluded.title, scope=excluded.scope",
            (doc.doc_id, doc.title, doc.scope, self.dump(doc), doc.created_at),
        )

    def get_knowledge_doc(self, doc_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM knowledge_docs WHERE doc_id=?", (doc_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_knowledge_docs(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT data FROM knowledge_docs ORDER BY created_at DESC")
        return [json.loads(r["data"]) for r in rows]

    def delete_knowledge_doc(self, doc_id: str) -> None:
        self.execute("DELETE FROM knowledge_docs WHERE doc_id=?", (doc_id,))
        self.execute("DELETE FROM knowledge_chunks WHERE doc_id=?", (doc_id,))

    def save_chunk(self, chunk_id: str, doc_id: str, scope: str, content: str, embedding: List[float]) -> None:
        self.execute(
            "INSERT OR REPLACE INTO knowledge_chunks (chunk_id, doc_id, scope, content, embedding, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (chunk_id, doc_id, scope, content, json.dumps(embedding), 0),
        )

    def list_chunks(self, scopes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        if scopes:
            marks = ", ".join("?" for _ in scopes)
            rows = self.query(f"SELECT * FROM knowledge_chunks WHERE scope IN ({marks})", scopes)
        else:
            rows = self.query("SELECT * FROM knowledge_chunks")
        return [
            {"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "scope": r["scope"],
             "content": r["content"], "embedding": json.loads(r["embedding"])}
            for r in rows
        ]

    # --------------------------------------------------------------- evolutions
    def save_evolution(self, evo) -> None:
        self.execute(
            "INSERT OR REPLACE INTO evolutions (evolution_id, agent_id, data, created_at) VALUES (?, ?, ?, ?)",
            (evo.evolution_id, evo.agent_id, self.dump(evo), evo.created_at),
        )

    def list_evolutions(self, agent_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        if agent_id:
            rows = self.query("SELECT data FROM evolutions WHERE agent_id=? ORDER BY created_at DESC LIMIT ?",
                              (agent_id, limit))
        else:
            rows = self.query("SELECT data FROM evolutions ORDER BY created_at DESC LIMIT ?", (limit,))
        return [json.loads(r["data"]) for r in rows]

    # ---------------------------------------------------------------- approvals
    def save_approval(self, approval) -> bool:
        """Create or decide an approval only while its project is not cancelled."""
        cursor = self.execute(
            "INSERT INTO approvals (approval_id, project_id, data, status, created_at) "
            "SELECT ?,?,?,?,? WHERE EXISTS "
            "(SELECT 1 FROM projects WHERE project_id=? AND status IS NOT 'cancelled') "
            "ON CONFLICT(approval_id) DO UPDATE SET data=excluded.data, status=excluded.status "
            "WHERE approvals.project_id=excluded.project_id AND EXISTS "
            "(SELECT 1 FROM projects WHERE project_id=excluded.project_id AND status IS NOT 'cancelled')",
            (approval.approval_id, approval.project_id, self.dump(approval), approval.status,
             approval.created_at, approval.project_id),
        )
        return cursor.rowcount == 1

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT data FROM approvals WHERE approval_id=?", (approval_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def list_approvals(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if status:
            rows = self.query("SELECT data FROM approvals WHERE status=? ORDER BY created_at DESC", (status,))
        else:
            rows = self.query("SELECT data FROM approvals ORDER BY created_at DESC")
        return [json.loads(r["data"]) for r in rows]

    # --------------------------------------------------------------- maintenance
    def stats(self) -> Dict[str, int]:
        tables = ["agents", "projects", "tasks", "decisions", "rooms", "messages",
                  "artifacts", "events", "usage", "knowledge_docs", "knowledge_chunks", "evolutions"]
        out = {}
        for table in tables:
            rows = self.query(f"SELECT COUNT(*) AS c FROM {table}")
            out[table] = int(rows[0]["c"])
        return out


_db: Optional[Database] = None


def get_db(refresh: bool = False) -> Database:
    global _db
    if _db is None or refresh:
        _db = Database()
    return _db
