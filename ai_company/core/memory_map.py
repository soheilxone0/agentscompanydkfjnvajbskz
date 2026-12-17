"""Shared, local-first semantic memory map with provenance and revision history.

The original messages/documents remain in their canonical stores. This map is
an append-only layer of short, linked facts used by every agent: project facts
may be proposed automatically, while company-wide facts require founder
curation. It stores no model weights and never treats a generated note as
source evidence.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..models import new_id, now_ts
from .episodic_memory import _cosine, _tokens, text_digest, vector_bytes


logger = logging.getLogger(__name__)
MemoryKind = Literal["preference", "goal", "decision", "policy", "entity", "project_status", "procedure", "risk", "metric"]


class MemoryPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_id: str = Field(default_factory=lambda: new_id("mem"))
    scope: str
    status: Literal["candidate", "active", "superseded", "rejected"] = "candidate"
    kind: MemoryKind
    entity: str = Field(default="", max_length=120)
    content: str = Field(min_length=8, max_length=700)
    source_refs: list[str] = Field(default_factory=list, max_length=12)
    confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    created_by: str = Field(min_length=1, max_length=100)
    origin_message_id: str = ""
    supersedes_id: str = ""
    version: int = Field(default=1, ge=1)
    created_at: int = Field(default_factory=now_ts)
    updated_at: int = Field(default_factory=now_ts)


class MemoryMapError(ValueError):
    """Safe memory-map validation/access error."""


class MemoryMap:
    def __init__(self, db):
        self.db = db
        self.vault_dir = db.settings.memory_vault_dir

    def _mirror(self, point: dict[str, Any]) -> None:
        """Atomically mirror a point as human-readable Markdown for Obsidian.

        SQLite remains canonical. This file mirror can live inside an Obsidian
        Sync folder by setting COMPANY_MEMORY_VAULT_DIR to that local path.
        """
        try:
            folder = "company" if point["scope"] == "company" else "projects"
            target_dir = self.vault_dir / "memory-map" / folder
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"{point['memory_id']}.md"
            fields = ["memory_id", "scope", "status", "kind", "entity", "confidence",
                      "source_refs", "created_by", "origin_message_id", "supersedes_id", "version",
                      "created_at", "updated_at"]
            lines = ["---"]
            for key in fields:
                value = point.get(key)
                if isinstance(value, list):
                    lines.append(f"{key}:")
                    lines.extend(f"  - {json.dumps(str(item), ensure_ascii=False)}" for item in value)
                else:
                    lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
            lines.extend(["---", "", f"# {point.get('entity') or point['kind']}", "", point["content"], ""])
            content = "\n".join(lines)
            fd, temporary = tempfile.mkstemp(prefix=".memory-", suffix=".tmp", dir=target_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        except OSError as exc:
            # The transactional SQLite map is canonical; a filesystem sync
            # problem is surfaced in logs but never rolls back a saved memory.
            logger.warning("Could not mirror memory point to the local vault (%s)", type(exc).__name__)

    @staticmethod
    def project_scope(project_id: str) -> str:
        if not isinstance(project_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", project_id):
            raise MemoryMapError("Invalid project memory scope")
        return f"project:{project_id}"

    def _project_access(self, project_id: str, agent_id: Optional[str]) -> dict:
        project = self.db.get_project(project_id)
        if not project:
            raise MemoryMapError("Project memory scope does not exist")
        if agent_id and agent_id not in (project.get("team") or []):
            agent = self.db.get_agent(agent_id)
            if not agent or not agent.get("is_ceo"):
                raise MemoryMapError("Agent is not a member of this project")
        return project

    def _source_is_valid(self, source_id: str, scope: str, agent_id: Optional[str]) -> bool:
        rows = self.db.query("SELECT project_id FROM messages WHERE message_id=?", (source_id,))
        if rows:
            return scope == "company" or rows[0]["project_id"] in (None, scope.split(":", 1)[1])
        rows = self.db.query("SELECT c.doc_id,d.scope,d.data FROM knowledge_chunks c "
                             "JOIN knowledge_docs d ON d.doc_id=c.doc_id WHERE c.chunk_id=?", (source_id,))
        if rows:
            doc = json.loads(rows[0]["data"])
            if scope == "company":
                return rows[0]["scope"] == "shared"
            allowed = {"shared", scope}
            if agent_id:
                allowed.add(f"agent:{agent_id}")
            return rows[0]["scope"] in allowed and (
                not doc.get("allowed_agents") or agent_id in doc.get("allowed_agents", []))
        rows = self.db.query("SELECT scope,status FROM memory_map_items WHERE memory_id=?", (source_id,))
        if rows:
            if rows[0]["status"] != "active":
                return False
            return rows[0]["scope"] == "company" if scope == "company" else rows[0]["scope"] in {"company", scope}
        return False

    def add(self, *, kind: str, content: str, scope: str = "company", entity: str = "",
            source_refs: Optional[list[str]] = None, confidence: float = 0.6, created_by: str = "founder",
            status: Optional[str] = None, agent_id: Optional[str] = None,
            origin_message_id: str = "", supersedes_id: str = "",
            _trusted_source_refs: Optional[set[str]] = None) -> dict[str, Any]:
        """Append an atomic memory claim after checking its scope and evidence."""
        if scope != "company" and not scope.startswith("project:"):
            raise MemoryMapError("Memory scope must be company or one project")
        project_id = scope.split(":", 1)[1] if scope.startswith("project:") else ""
        if project_id:
            self._project_access(project_id, agent_id)
        sources = list(dict.fromkeys(str(x) for x in (source_refs or []) if isinstance(x, str) and x))
        if len(sources) > 12:
            raise MemoryMapError("A memory point may cite at most 12 sources")
        # Model-generated candidates cannot become company policy. They must be
        # source-linked and remain reviewable until a founder promotes them.
        creator_is_agent = created_by not in {"founder", "system"}
        final_status = status or ("candidate" if creator_is_agent else "active")
        if scope == "company" and creator_is_agent:
            raise MemoryMapError("Agents may propose project memory, not write company-wide facts")
        if creator_is_agent and (not sources or final_status != "candidate"):
            raise MemoryMapError("Agent memory must cite evidence and remain a candidate")
        if final_status not in {"candidate", "active"}:
            raise MemoryMapError("New memory points must be candidate or active")
        trusted_refs = _trusted_source_refs or set()
        if any(ref not in trusted_refs and not self._source_is_valid(ref, scope, agent_id) for ref in sources):
            raise MemoryMapError("A memory source is missing or outside the allowed scope")
        try:
            point = MemoryPoint(scope=scope, status=final_status, kind=kind, entity=entity.strip(),
                                content=content.strip(), source_refs=sources, confidence=confidence,
                                created_by=created_by, origin_message_id=origin_message_id,
                                supersedes_id=supersedes_id)
        except Exception as exc:
            raise MemoryMapError("Memory point failed validation") from exc
        normalized = re.sub(r"\W+", " ", point.content.lower()).strip()
        duplicates = self.db.query("SELECT memory_id,data FROM memory_map_items WHERE scope=? AND status IN ('active','candidate') "
                                   "AND kind=? AND entity=?", (scope, point.kind, point.entity))
        for row in duplicates:
            existing = json.loads(row["data"])
            if re.sub(r"\W+", " ", existing.get("content", "").lower()).strip() == normalized:
                return existing
        point.updated_at = now_ts()
        packed, digest = vector_bytes(point.content), text_digest(point.content)
        payload = point.model_dump(mode="json")
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO memory_map_items(memory_id,scope,status,kind,entity,content,sources,embedding,content_sha256,data,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                         (point.memory_id, point.scope, point.status, point.kind, point.entity, point.content,
                          json.dumps(point.source_refs), packed, digest, json.dumps(payload, ensure_ascii=False),
                          point.created_at, point.updated_at))
            self._event(conn, point.memory_id, "proposed" if point.status == "candidate" else "created",
                        point.created_by, payload)
        self._mirror(payload)
        return payload

    @staticmethod
    def _event(conn, memory_id: str, action: str, actor_id: str, data: dict) -> None:
        event_id = new_id("mev")
        stamp = now_ts()
        conn.execute("INSERT INTO memory_map_events(event_id,memory_id,action,actor_id,data,created_at) VALUES(?,?,?,?,?,?)",
                     (event_id, memory_id, action, actor_id, json.dumps(data, ensure_ascii=False), stamp))

    def search(self, query: str, *, agent_id: Optional[str] = None, project_id: Optional[str] = None,
               top_k: int = 8, include_candidates: bool = True) -> list[dict[str, Any]]:
        query = str(query or "").strip()
        if len(query) < 2:
            return []
        scopes = ["company"]
        statuses = ["active"]
        if project_id:
            self._project_access(project_id, agent_id)
            scopes.append(self.project_scope(project_id))
            if include_candidates:
                statuses.append("candidate")
        scope_marks = ",".join("?" for _ in scopes)
        status_marks = ",".join("?" for _ in statuses)
        rows = self.db.query(f"SELECT data,embedding,content_sha256 FROM memory_map_items "
                             f"WHERE scope IN ({scope_marks}) AND status IN ({status_marks}) "
                             "ORDER BY updated_at DESC LIMIT 5000", (*scopes, *statuses))
        q_tokens = set(_tokens(query))
        q_vec = vector_bytes(query)
        ranked = []
        for row in rows:
            item = json.loads(row["data"])
            tokens = set(_tokens(item.get("content", ""))) | set(_tokens(item.get("entity", "")))
            overlap = q_tokens & tokens
            lexical = len(overlap) / max(1, len(q_tokens))
            cosine = _cosine(row["embedding"], q_vec)
            score = 0.72 * lexical + 0.28 * cosine
            if score >= 0.055:
                item["score"] = round(score, 4)
                item["matched_terms"] = sorted(overlap)[:8]
                ranked.append((score, int(item.get("updated_at", 0)), item))
        ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [item for _, _, item in ranked[:max(1, min(top_k, 25))]]

    def approve(self, memory_id: str, *, actor_id: str = "founder", target_scope: Optional[str] = None) -> dict:
        rows = self.db.query("SELECT data,status FROM memory_map_items WHERE memory_id=?", (memory_id,))
        if not rows:
            raise MemoryMapError("Memory point not found")
        point = json.loads(rows[0]["data"])
        if rows[0]["status"] != "candidate":
            raise MemoryMapError("Only proposed memory points can be approved")
        if target_scope and target_scope != point["scope"] and target_scope != "company":
            raise MemoryMapError("Approved memory may remain in its project or be promoted to company scope")
        if target_scope == "company" and not point.get("source_refs"):
            raise MemoryMapError("Company memory promotion requires evidence references")
        point.update(scope=target_scope or point["scope"], status="active", updated_at=now_ts(), version=int(point.get("version", 1)) + 1)
        with self.db.transaction() as conn:
            conn.execute("UPDATE memory_map_items SET scope=?,status='active',data=?,updated_at=? WHERE memory_id=? AND status='candidate'",
                         (point["scope"], json.dumps(point, ensure_ascii=False), point["updated_at"], memory_id))
            self._event(conn, memory_id, "approved", actor_id, point)
        self._mirror(point)
        return point

    def reject(self, memory_id: str, *, actor_id: str = "founder", reason: str = "") -> dict:
        rows = self.db.query("SELECT data,status FROM memory_map_items WHERE memory_id=?", (memory_id,))
        if not rows:
            raise MemoryMapError("Memory point not found")
        point = json.loads(rows[0]["data"])
        if rows[0]["status"] != "candidate":
            raise MemoryMapError("Only proposed memory points can be rejected")
        point.update(status="rejected", updated_at=now_ts(), rejection_reason=reason[:300])
        with self.db.transaction() as conn:
            conn.execute("UPDATE memory_map_items SET status='rejected',data=?,updated_at=? WHERE memory_id=? AND status='candidate'",
                         (json.dumps(point, ensure_ascii=False), point["updated_at"], memory_id))
            self._event(conn, memory_id, "rejected", actor_id, point)
        self._mirror(point)
        return point

    def revise(self, memory_id: str, *, content: str, actor_id: str = "founder",
               source_refs: Optional[list[str]] = None, confidence: float = 0.8) -> dict:
        rows = self.db.query("SELECT data,status FROM memory_map_items WHERE memory_id=?", (memory_id,))
        if not rows:
            raise MemoryMapError("Memory point not found")
        old = json.loads(rows[0]["data"])
        if rows[0]["status"] not in {"active", "candidate"}:
            raise MemoryMapError("Only current memory points can be revised")
        replacement = self.add(kind=old["kind"], content=content, scope=old["scope"], entity=old["entity"],
                               source_refs=source_refs if source_refs is not None else old.get("source_refs", []),
                               confidence=confidence, created_by=actor_id,
                               status="candidate" if old["status"] == "candidate" else "active",
                               supersedes_id=memory_id,
                               _trusted_source_refs=set(old.get("source_refs") or []) if actor_id == "founder" else None)
        old.update(status="superseded", updated_at=now_ts())
        with self.db.transaction() as conn:
            conn.execute("UPDATE memory_map_items SET status='superseded',data=?,updated_at=? WHERE memory_id=? AND status IN ('active','candidate')",
                         (json.dumps(old, ensure_ascii=False), old["updated_at"], memory_id))
            self._event(conn, memory_id, "superseded", actor_id, {"replacement_id": replacement["memory_id"]})
        self._mirror(old)
        self._mirror(replacement)
        return replacement

    def pending(self, project_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if project_id:
            scope = self.project_scope(project_id)
            rows = self.db.query("SELECT data FROM memory_map_items WHERE scope=? AND status='candidate' ORDER BY created_at DESC LIMIT ?",
                                 (scope, max(1, min(limit, 500))))
        else:
            rows = self.db.query("SELECT data FROM memory_map_items WHERE status='candidate' ORDER BY created_at DESC LIMIT ?",
                                 (max(1, min(limit, 500)),))
        return [json.loads(row["data"]) for row in rows]

    def history(self, memory_id: str) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT action,actor_id,data,created_at FROM memory_map_events WHERE memory_id=? ORDER BY created_at,rowid",
                             (memory_id,))
        return [{"action": row["action"], "actor_id": row["actor_id"],
                 "data": json.loads(row["data"]), "created_at": row["created_at"]} for row in rows]
