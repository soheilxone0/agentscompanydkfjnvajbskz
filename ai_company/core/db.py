"""SQLite persistence for the company (single file, zero external services).

The whole company state - agents, projects, tasks, messages, decisions,
artifacts, knowledge, usage, events and evolution history - lives in one
database so it can be copied, backed up and inspected with any sqlite tool.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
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
CREATE TABLE IF NOT EXISTS episodic_memory_vectors (
    message_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    vector BLOB NOT NULL,
    text_sha256 TEXT NOT NULL,
    FOREIGN KEY(message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_episodic_memory_room ON episodic_memory_vectors(room_id);
CREATE TABLE IF NOT EXISTS memory_map_items (
    memory_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    kind TEXT NOT NULL,
    entity TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    embedding BLOB NOT NULL,
    content_sha256 TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_map_scope_status ON memory_map_items(scope,status,updated_at);
CREATE TABLE IF NOT EXISTS memory_map_events (
    event_id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_map_events ON memory_map_events(memory_id,created_at);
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
-- Measured HTTP body bytes only. No URLs, headers, credentials or payloads.
-- Older traffic and transports outside the instrumented clients are unknown.
CREATE TABLE IF NOT EXISTS network_transfers (
    transfer_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    agent_id TEXT,
    project_id TEXT,
    kind TEXT NOT NULL DEFAULT '',
    sent_bytes INTEGER,
    received_bytes INTEGER NOT NULL,
    complete INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_network_agent ON network_transfers(agent_id,created_at);
CREATE INDEX IF NOT EXISTS idx_network_time ON network_transfers(created_at);
-- Founder-selected resource guardrails, local to this company database.
CREATE TABLE IF NOT EXISTS resource_limits (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    data TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
-- Journal original delegated-cgroup values before changing them so a restart
-- or an interrupted readback can restore, rather than loosen, operator limits.
CREATE TABLE IF NOT EXISTS resource_hard_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    data TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS download_quarantine (
    download_id TEXT PRIMARY KEY,
    url TEXT,
    path TEXT,
    sha256 TEXT,
    bytes INTEGER,
    state TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_download_state ON download_quarantine(state, created_at);
CREATE TABLE IF NOT EXISTS knowledge_docs (
    doc_id TEXT PRIMARY KEY,
    title TEXT,
    scope TEXT,
    data TEXT NOT NULL,
    created_at INTEGER,
    index_generation TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT,
    scope TEXT,
    content TEXT,
    embedding TEXT,
    created_at INTEGER,
    page INTEGER
);
CREATE INDEX IF NOT EXISTS idx_chunks_scope ON knowledge_chunks(scope);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON knowledge_chunks(doc_id);
-- Resumable, explicit model study of already indexed text. Batch outputs and
-- the cursor commit together; a restart never silently replays model calls.
CREATE TABLE IF NOT EXISTS document_studies (
    study_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    index_generation TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(doc_id, agent_id, project_id, index_generation)
);
CREATE TABLE IF NOT EXISTS document_study_batches (
    study_id TEXT NOT NULL,
    batch_index INTEGER NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (study_id, batch_index)
);
-- Bounded, resumable map/reduce of the saved batch notes for project planning.
-- Inputs are hashed and verified on reuse; no project may silently skip one.
CREATE TABLE IF NOT EXISTS document_study_reductions (
    study_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    group_index INTEGER NOT NULL,
    input_hash TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (study_id, level, group_index)
);
CREATE TABLE IF NOT EXISTS evolutions (
    evolution_id TEXT PRIMARY KEY,
    agent_id TEXT,
    data TEXT NOT NULL,
    created_at INTEGER
);
-- At most one reflection attempt per participant and project, even across
-- processes. A running row after a crash is deliberately not replayed.
CREATE TABLE IF NOT EXISTS evolution_attempts (
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    data TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (project_id, agent_id)
);
-- Assessments are durable and a single agent cannot run concurrent tests.
-- A stranded running attempt never grants readiness and must be explicitly
-- recovered after its timeout; it is not silently replayed after a crash.
CREATE TABLE IF NOT EXISTS readiness_assessments (
    assessment_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    project_id TEXT,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readiness_agent ON readiness_assessments(agent_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_readiness_running ON readiness_assessments(agent_id) WHERE status='running';
CREATE TABLE IF NOT EXISTS management_attempts (
    project_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL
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
-- Native applications are separate from read-only HTTP integrations. Native
-- jobs are founder-approved and are not replayed after an interruption.
CREATE TABLE IF NOT EXISTS native_apps (
    app_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS native_jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    app_id TEXT NOT NULL,
    agent_id TEXT,
    project_id TEXT,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_native_jobs_project ON native_jobs(project_id, created_at);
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


class DatabaseUnavailable(RuntimeError):
    """The store is no longer the file this service prepared; refuse to serve."""


class Database:
    """Tiny thread-safe sqlite wrapper (JSON documents + a few indexed columns)."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.path: Path = self.settings.db_path
        self._lock = threading.RLock()
        self._local = threading.local()
        # Remember the exact file we prepared. If the file is deleted, replaced
        # or rolled back underneath a running service, a fresh connection would
        # otherwise open an empty schema-less database and quietly serve 500s.
        self._identity = self._file_identity()
        self._init_schema()
        # A brand-new database file is created by schema initialisation; adopt
        # that file so later threads compare against the real file, not "absent".
        self._identity = self._file_identity()

    # ------------------------------------------------------------------ helpers
    def _file_identity(self):
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return (stat.st_dev, stat.st_ino)

    def _check_identity(self) -> None:
        """Refuse to keep serving once the database file is gone or replaced.

        Pooled worker threads keep an open handle, so a deleted or restored file
        would otherwise look healthy while every read returns empty data. One
        cheap stat per operation makes that failure explicit.
        """
        if self._file_identity() != self._identity:
            raise DatabaseUnavailable(
                "The company database file was deleted, replaced or restored while "
                "the service was running. Stop the service and restart it before "
                "continuing; refusing to serve a silent empty database.")

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            self._check_identity()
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
            # FTS5 narrows episodic RAG to relevant archived messages instead
            # of rescanning a whole room on every turn. Keep a safe vector-scan
            # fallback for SQLite builds without FTS5.
            try:
                conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS episodic_memory_fts "
                             "USING fts5(message_id UNINDEXED,room_id UNINDEXED,content,tokenize='unicode61')")
                self.fts_memory_enabled = True
            except sqlite3.OperationalError:
                self.fts_memory_enabled = False
            # Early bridge previews did not store the private thread owner.
            # Do not silently reuse those mappings: the blank value fails the
            # ownership check until an operator explicitly resolves the mapping.
            columns = {r[1] for r in conn.execute("PRAGMA table_info(workspace_channels)")}
            if "owner_email" not in columns:
                conn.execute("ALTER TABLE workspace_channels ADD COLUMN owner_email TEXT NOT NULL DEFAULT ''")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(knowledge_chunks)")}
            if "page" not in columns:
                conn.execute("ALTER TABLE knowledge_chunks ADD COLUMN page INTEGER")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(knowledge_docs)")}
            if "index_generation" not in columns:
                conn.execute("ALTER TABLE knowledge_docs ADD COLUMN index_generation TEXT NOT NULL DEFAULT ''")
            # A random generation changes on every source or metadata write,
            # including same-count replacements. It is not a content hash. A
            # study must never combine batches from different generations.
            conn.execute("UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) "
                         "WHERE index_generation=''")
            conn.commit()
            columns = {r[1] for r in conn.execute("PRAGMA table_info(document_studies)")}
            if "index_generation" not in columns:
                # Preserve old results, but never resume an unversioned study:
                # its earlier batches cannot be tied to the present index.
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("ALTER TABLE document_studies RENAME TO document_studies_unversioned")
                    conn.execute("CREATE TABLE document_studies (study_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, "
                                 "agent_id TEXT NOT NULL, project_id TEXT NOT NULL DEFAULT '', "
                                 "index_generation TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, "
                                 "cursor INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL, updated_at INTEGER NOT NULL, "
                                 "UNIQUE(doc_id,agent_id,project_id,index_generation))")
                    for row in conn.execute("SELECT * FROM document_studies_unversioned").fetchall():
                        data = json.loads(row["data"])
                        data.update(status="invalidated", run_id="", index_generation="",
                                    last_error="This older study has no index version; start a new study.")
                        conn.execute("INSERT INTO document_studies VALUES (?,?,?,?,?,?,?,?,?)",
                                     (row["study_id"], row["doc_id"], row["agent_id"], row["project_id"], "",
                                      "invalidated", row["cursor"], json.dumps(data, ensure_ascii=False), row["updated_at"]))
                    conn.execute("DROP TABLE document_studies_unversioned")
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
            conn.executescript("""
                CREATE TRIGGER IF NOT EXISTS knowledge_docs_insert_generation AFTER INSERT ON knowledge_docs
                BEGIN
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) WHERE doc_id=NEW.doc_id;
                END;
                CREATE TRIGGER IF NOT EXISTS knowledge_docs_update_generation
                AFTER UPDATE OF title,scope,data ON knowledge_docs
                BEGIN
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) WHERE doc_id=NEW.doc_id;
                END;
                CREATE TRIGGER IF NOT EXISTS knowledge_chunks_insert_generation AFTER INSERT ON knowledge_chunks
                BEGIN
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) WHERE doc_id=NEW.doc_id;
                END;
                CREATE TRIGGER IF NOT EXISTS knowledge_chunks_update_generation
                AFTER UPDATE OF chunk_id,doc_id,scope,content,page ON knowledge_chunks
                BEGIN
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) WHERE doc_id=OLD.doc_id;
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16)))
                        WHERE doc_id=NEW.doc_id AND NEW.doc_id != OLD.doc_id;
                END;
                CREATE TRIGGER IF NOT EXISTS knowledge_chunks_delete_generation AFTER DELETE ON knowledge_chunks
                BEGIN
                    UPDATE knowledge_docs SET index_generation=lower(hex(randomblob(16))) WHERE doc_id=OLD.doc_id;
                END;
            """)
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
        # An explicit founder restore is an intended replacement, so re-adopt
        # the file's identity before re-checking the schema.
        self._identity = self._file_identity()
        self._init_schema()
        # A brand-new database file is created by schema initialisation; adopt
        # that file so later threads compare against the real file, not "absent".
        self._identity = self._file_identity()

    # ---------------------------------------------------------- generic helpers
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            self._check_identity()
            conn = self._conn()
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            self._check_identity()
            return list(self._conn().execute(sql, tuple(params)).fetchall())

    @contextmanager
    def transaction(self):
        """Serialize a short, synchronous read-modify-write across connections.

        Do not call the auto-committing execute() method or await inside this
        context. External model, filesystem and Workspace operations are not
        part of the SQLite transaction.
        """
        with self._lock:
            self._check_identity()
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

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
    def create_document_project(self, project, doc, chunks, artifact) -> None:
        """Create a founder intake, its project-scoped knowledge and copy atomically."""
        if doc.scope != f"project:{project.project_id}" or artifact.project_id != project.project_id:
            raise ValueError("Document scope does not match the project")
        if len(chunks) != doc.chunks:
            raise ValueError("Prepared document is incomplete")
        with self.transaction() as conn:
            conn.execute("INSERT INTO projects (project_id,data,status,updated_at) VALUES (?,?,?,?)",
                         (project.project_id, self.dump(project), project.status.value, project.updated_at))
            conn.execute("INSERT INTO knowledge_docs (doc_id,title,scope,data,created_at) VALUES (?,?,?,?,?)",
                         (doc.doc_id, doc.title, doc.scope, self.dump(doc), doc.created_at))
            self._insert_prepared_chunks(conn, doc, chunks)
            conn.execute("INSERT INTO artifacts (artifact_id,project_id,key,data,updated_at) VALUES (?,?,?,?,?)",
                         (artifact.artifact_id, artifact.project_id, artifact.key, self.dump(artifact), artifact.updated_at))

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
            "ON CONFLICT(project_id) DO UPDATE SET "
            "data=CASE WHEN projects.status='paused' THEN json_set(excluded.data, '$.status', 'paused', "
            "'$.metadata.pause_resume_status', json_extract(projects.data, '$.metadata.pause_resume_status')) "
            "ELSE excluded.data END, "
            "status=CASE WHEN projects.status='paused' THEN 'paused' ELSE excluded.status END, "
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
            "UPDATE projects SET "
            "data=CASE WHEN status='paused' THEN json_set(?, '$.status', 'paused', "
            "'$.metadata.pause_resume_status', json_extract(data, '$.metadata.pause_resume_status')) ELSE ? END, "
            "status=CASE WHEN status='paused' THEN 'paused' ELSE ? END, updated_at=? "
            "WHERE project_id=? AND status != 'cancelled' "
            "AND EXISTS (SELECT 1 FROM workspace_agent_runs r WHERE r.project_id=projects.project_id "
            "AND r.run_id=? AND r.state='running')",
            (self.dump(project), self.dump(project), status, project.updated_at, project.project_id, run_id),
        )
        return cursor.rowcount == 1

    def pause_project(self, project_id: str, timestamp: int) -> Dict[str, Any]:
        """Record a reversible pause without invalidating the active run."""
        with self._lock:
            self._check_identity()
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT data,status FROM projects WHERE project_id=?", (project_id,)).fetchone()
                if not row:
                    raise KeyError(f"Unknown project {project_id}")
                if row["status"] not in {"planning", "running"}:
                    raise ValueError("Only a planning or running project can be paused")
                data = json.loads(row["data"])
                data.setdefault("metadata", {})["pause_resume_status"] = row["status"]
                data["status"] = "paused"
                data["updated_at"] = timestamp
                data["stop_reason"] = "Paused by founder"
                conn.execute("UPDATE projects SET data=?,status='paused',updated_at=? WHERE project_id=?",
                             (json.dumps(data, ensure_ascii=False), timestamp, project_id))
                conn.commit()
                return data
            except Exception:
                conn.rollback()
                raise

    def finish_paused_project(self, project) -> bool:
        """Do not leave a completed run marked paused if it finished at the boundary."""
        data = json.loads(self.dump(project))
        data.setdefault("metadata", {}).pop("pause_resume_status", None)
        status = str(project.status.value if hasattr(project.status, "value") else project.status)
        cursor = self.execute(
            "UPDATE projects SET data=?,status=?,updated_at=? WHERE project_id=? AND status='paused'",
            (json.dumps(data, ensure_ascii=False), status, project.updated_at, project.project_id),
        )
        return cursor.rowcount == 1

    def resume_project(self, project_id: str, timestamp: int) -> Dict[str, Any]:
        """Restore the status saved by a reversible project pause."""
        with self._lock:
            self._check_identity()
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT data,status FROM projects WHERE project_id=?", (project_id,)).fetchone()
                if not row:
                    raise KeyError(f"Unknown project {project_id}")
                if row["status"] != "paused":
                    raise ValueError("Project is not paused")
                data = json.loads(row["data"])
                resume_status = data.get("metadata", {}).pop("pause_resume_status", None)
                if resume_status not in {"planning", "running"}:
                    raise ValueError("Saved pause state is invalid; refresh the project")
                data["status"] = resume_status
                data["updated_at"] = timestamp
                data["stop_reason"] = ""
                conn.execute("UPDATE projects SET data=?,status=?,updated_at=? WHERE project_id=? AND status='paused'",
                             (json.dumps(data, ensure_ascii=False), resume_status, timestamp, project_id))
                conn.commit()
                return data
            except Exception:
                conn.rollback()
                raise

    def cancel_project(self, project_id: str, timestamp: int, reason: str = "cancelled by founder",
                       *, active_only: bool = False) -> Dict[str, Any]:
        """Atomically cancel a project and its Workspace claim, retaining latest data.

        A UI acting on an old active-state snapshot can request active_only to
        avoid changing a project that completed or failed in the meantime.
        """
        with self._lock:
            self._check_identity()
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cursor = conn.execute(
                    "UPDATE projects SET data=json_set(data, '$.status', 'cancelled', '$.stop_reason', ?, "
                    "'$.updated_at', ?), status='cancelled', updated_at=? WHERE project_id=? "
                    "AND (?=0 OR status IN ('draft','planning','running','paused','review','awaiting_approval','cancelled'))",
                    (reason, timestamp, timestamp, project_id, int(active_only)),
                )
                if cursor.rowcount != 1:
                    if not conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project_id,)).fetchone():
                        raise KeyError(f"Unknown project {project_id}")
                    raise ValueError("Project has already completed or failed; refresh its status")
                conn.execute("UPDATE workspace_agent_runs SET state='cancelled', finished_at=? "
                             "WHERE project_id=? AND state='running'", (timestamp, project_id))
                # Pending requests must not remain actionable after stopping the
                # project. Previously decided approvals remain historical.
                conn.execute("UPDATE approvals SET status='cancelled', data=json_set(data, '$.status', 'cancelled') "
                             "WHERE project_id=? AND status='pending'", (project_id,))
                conn.execute("UPDATE evolution_attempts SET status='cancelled', "
                             "data=json_set(data, '$.status', 'cancelled', '$.reason', 'project cancelled', '$.updated_at', ?) "
                             "WHERE project_id=? AND status='running'", (timestamp, project_id))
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
        from .episodic_memory import text_digest, vector_bytes
        text = str(message.text or "")
        packed, digest = vector_bytes(text), text_digest(text)
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO messages (message_id, room_id, project_id, sender_id, data, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET data=excluded.data",
                (message.message_id, message.room_id, project_id, message.sender_id,
                 self.dump(message), message.created_at),
            )
            conn.execute("INSERT INTO episodic_memory_vectors(message_id,room_id,vector,text_sha256) VALUES(?,?,?,?) "
                         "ON CONFLICT(message_id) DO UPDATE SET room_id=excluded.room_id,vector=excluded.vector,"
                         "text_sha256=excluded.text_sha256",
                         (message.message_id, message.room_id, packed, digest))
            if getattr(self, "fts_memory_enabled", False):
                conn.execute("DELETE FROM episodic_memory_fts WHERE message_id=?", (message.message_id,))
                conn.execute("INSERT INTO episodic_memory_fts(message_id,room_id,content) VALUES(?,?,?)",
                             (message.message_id, message.room_id, text))

    def save_message_if_project_active(self, message, project_id: str) -> bool:
        """Insert a model response and its RAG point only while the project is active.

        The project-state predicate and both durable writes share one SQLite
        transaction; cancellation committed before the insert wins.
        """
        from .episodic_memory import text_digest, vector_bytes
        text = str(message.text or "")
        packed, digest = vector_bytes(text), text_digest(text)
        with self.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO messages (message_id, room_id, project_id, sender_id, data, created_at) "
                "SELECT ?,?,?,?,?,? WHERE EXISTS "
                "(SELECT 1 FROM projects WHERE project_id=? AND status IS NOT 'cancelled')",
                (message.message_id, message.room_id, project_id, message.sender_id,
                 self.dump(message), message.created_at, project_id),
            )
            if cursor.rowcount == 1:
                conn.execute("INSERT INTO episodic_memory_vectors(message_id,room_id,vector,text_sha256) VALUES(?,?,?,?) "
                             "ON CONFLICT(message_id) DO UPDATE SET room_id=excluded.room_id,vector=excluded.vector,"
                             "text_sha256=excluded.text_sha256",
                             (message.message_id, message.room_id, packed, digest))
                if getattr(self, "fts_memory_enabled", False):
                    conn.execute("DELETE FROM episodic_memory_fts WHERE message_id=?", (message.message_id,))
                    conn.execute("INSERT INTO episodic_memory_fts(message_id,room_id,content) VALUES(?,?,?)",
                                 (message.message_id, message.room_id, text))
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

    def list_project_agent_messages(self, project_id: str, agent_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """Recent actual agent messages from this project, never lifetime counts."""
        rows = self.query(
            "SELECT data FROM messages WHERE project_id=? AND sender_id=? "
            "AND json_extract(data, '$.sender_kind')='agent' ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (project_id, agent_id, limit),
        )
        return [json.loads(row["data"]) for row in reversed(rows)]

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
            " THEN 1 ELSE 0 END) AS incomplete_calls,"
            " SUM(CASE WHEN COALESCE(json_extract(data,'$.estimated'),1) != 0 THEN 1 ELSE 0 END) AS estimated_calls"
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
                "incomplete_calls": int(row["incomplete_calls"] or 0),
                "estimated_calls": int(row["estimated_calls"] or 0)}

    def agent_usage_totals(self, agent_id: Optional[str] = None, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Aggregate every call, not just the most recent page of usage records."""
        sql = ("SELECT agent_id, COALESCE(SUM(json_extract(data,'$.tokens_in')),0) AS tin,"
               " COALESCE(SUM(json_extract(data,'$.tokens_out')),0) AS tout,"
               " COALESCE(SUM(json_extract(data,'$.cost_usd')),0) AS cost, COUNT(*) AS calls,"
               " SUM(CASE WHEN json_extract(data,'$.cost_usd') IS NULL THEN 1 ELSE 0 END) AS unknown_cost_calls,"
               " SUM(CASE WHEN COALESCE(json_extract(data,'$.status'),'unknown') != 'completed'"
               " THEN 1 ELSE 0 END) AS incomplete_calls,"
               " SUM(CASE WHEN COALESCE(json_extract(data,'$.estimated'),1) != 0 THEN 1 ELSE 0 END) AS estimated_calls,"
               " SUM(CASE WHEN lower(trim(COALESCE(json_extract(data,'$.provider'),''))) IN ('mock','offline','deterministic')"
               " THEN 1 ELSE 0 END) AS simulated_calls"
               " FROM usage")
        conditions, params = [], []
        if agent_id is not None:
            conditions.append("agent_id=?")
            params.append(agent_id)
        if project_id is not None:
            conditions.append("project_id=?")
            params.append(project_id)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " GROUP BY agent_id"
        return {r["agent_id"]: {"tokens_in": int(r["tin"]), "tokens_out": int(r["tout"]),
                                "cost_usd": round(float(r["cost"]), 6), "calls": int(r["calls"]),
                                "unknown_cost_calls": int(r["unknown_cost_calls"] or 0),
                                "incomplete_calls": int(r["incomplete_calls"] or 0),
                                "estimated_calls": int(r["estimated_calls"] or 0),
                                "simulated_calls": int(r["simulated_calls"] or 0)}
                for r in self.query(sql, params) if r["agent_id"]}

    def network_totals(self, project_id: Optional[str] = None) -> Dict[str, Any]:
        """Sum measured HTTP body bytes; missing/uninstrumented traffic is unknown."""
        where, params = (" WHERE project_id=?", (project_id,)) if project_id is not None else ("", ())
        fields = ("COALESCE(SUM(sent_bytes),0) AS sent, COALESCE(SUM(received_bytes),0) AS received, "
                  "COUNT(*) AS transfers, COALESCE(SUM(CASE WHEN complete=0 THEN 1 ELSE 0 END),0) AS partial, "
                  "MIN(created_at) AS first_recorded")
        def convert(row):
            return {"sent_bytes": int(row["sent"]), "received_bytes": int(row["received"]),
                    "transfers": int(row["transfers"]), "partial_transfers": int(row["partial"]),
                    "first_recorded_at": row["first_recorded"]}
        total = convert(self.query("SELECT " + fields + " FROM network_transfers" + where, params)[0])
        total["by_category"] = {r["category"]: convert(r) for r in self.query(
            "SELECT category," + fields + " FROM network_transfers" + where + " GROUP BY category", params)}
        total["by_agent"] = {r["agent_id"]: convert(r) for r in self.query(
            "SELECT agent_id," + fields + " FROM network_transfers" + where + " GROUP BY agent_id", params) if r["agent_id"]}
        return total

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
    @staticmethod
    def _insert_prepared_chunks(conn, doc, chunks) -> None:
        for idx, (content, embedding, page) in enumerate(chunks):
            conn.execute("INSERT INTO knowledge_chunks (chunk_id,doc_id,scope,content,embedding,created_at,page) "
                         "VALUES (?,?,?,?,?,?,?)", (f"{doc.doc_id}_{idx}", doc.doc_id, doc.scope,
                                                       content, json.dumps(embedding), doc.created_at, page))

    def save_prepared_document(self, doc, chunks) -> None:
        """Replace a document and all its chunks together or not at all."""
        if len(chunks) != doc.chunks:
            raise ValueError("Prepared document is incomplete")
        with self.transaction() as conn:
            conn.execute("INSERT INTO knowledge_docs (doc_id,title,scope,data,created_at) VALUES (?,?,?,?,?) "
                         "ON CONFLICT(doc_id) DO UPDATE SET data=excluded.data,title=excluded.title,scope=excluded.scope",
                         (doc.doc_id, doc.title, doc.scope, self.dump(doc), doc.created_at))
            conn.execute("DELETE FROM knowledge_chunks WHERE doc_id=?", (doc.doc_id,))
            self._insert_prepared_chunks(conn, doc, chunks)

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
        # Study notes may contain the source. Delete them together with the
        # index, so an in-flight study cannot commit new notes after deletion.
        # Other project artifacts, backups or remote providers may still retain
        # copies and are not covered by this operation.
        with self.transaction() as conn:
            conn.execute("DELETE FROM document_study_reductions WHERE study_id IN "
                         "(SELECT study_id FROM document_studies WHERE doc_id=?)", (doc_id,))
            conn.execute("DELETE FROM document_study_batches WHERE study_id IN "
                         "(SELECT study_id FROM document_studies WHERE doc_id=?)", (doc_id,))
            conn.execute("DELETE FROM document_studies WHERE doc_id=?", (doc_id,))
            conn.execute("DELETE FROM knowledge_chunks WHERE doc_id=?", (doc_id,))
            conn.execute("DELETE FROM knowledge_docs WHERE doc_id=?", (doc_id,))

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
             "content": r["content"], "embedding": json.loads(r["embedding"]), "page": r["page"]}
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
            rows = self.query("SELECT data FROM evolutions WHERE agent_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                              (agent_id, limit))
        else:
            rows = self.query("SELECT data FROM evolutions ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [json.loads(r["data"]) for r in rows]

    def list_evolution_attempts(self, project_id: Optional[str] = None,
                                agent_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        conditions, params = [], []
        if project_id:
            conditions.append("project_id=?")
            params.append(project_id)
        if agent_id:
            conditions.append("agent_id=?")
            params.append(agent_id)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = self.query("SELECT data FROM evolution_attempts" + where +
                          " ORDER BY created_at DESC, rowid DESC LIMIT ?", [*params, limit])
        return [json.loads(row["data"]) for row in rows]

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
