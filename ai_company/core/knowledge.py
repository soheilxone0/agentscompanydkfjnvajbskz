"""Knowledge base + RAG for every agent.

* Ingests PDF, DOCX, TXT, MD, CSV, JSON (and plain text from any file).
* Chunks, embeds and stores vectors in sqlite (no vector DB service required).
* Two embedding backends: deterministic offline hashing (default) and any
  OpenAI-compatible ``/embeddings`` endpoint.
* Retrieval applies agent, shared and project scope checks; this is not an
  end-to-end confidentiality guarantee for generated messages or remote models.
* Retrieval results carry citations (doc_id, title, chunk) for verification.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import math
import re
import shutil
import tempfile
import os
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .db import Database, get_db
from ..models import now_ts

logger = logging.getLogger(__name__)

SUPPORTED_TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".json", ".yaml", ".yml", ".log", ".html", ".rst"}


class KnowledgeError(ValueError):
    pass


class KnowledgeDoc(BaseModel):
    doc_id: str
    title: str
    scope: str
    source: str = ""
    kind: str = "txt"
    size: int = 0
    chunks: int = 0
    allowed_agents: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    preview: str = ""
    pages: Optional[int] = None
    pages_without_text: List[int] = Field(default_factory=list)
    created_at: int = Field(default_factory=now_ts)
    version: int = 1


class Citation(BaseModel):
    doc_id: str
    title: str
    scope: str
    chunk_id: str
    score: float
    snippet: str
    page: Optional[int] = None


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[\w\u0600-\u06FF]+", text.lower())


# ------------------------------------------------------------------ embeddings
class HashingEmbedder:
    """Deterministic bag-of-hashed-tokens embedding; fully offline.

    Not semantically deep, but stable, dependency-free and good enough for
    keyword/lexical retrieval with the vector+lexical hybrid below.
    """

    name = "hashing"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def embed(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        tokens = _tokenize(text)
        if not tokens:
            return vec
        for i, token in enumerate(tokens):
            h = int(hashlib.blake2b(token.encode(), digest_size=8).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 8) % 2 == 0 else -1.0
            weight = 1.0 + 0.5 * (token in {"risk", "evidence", "revenue", "customer", "price"})
            vec[idx] += sign * weight
            # bigram signal for a bit of order sensitivity
            if i + 1 < len(tokens):
                bigram = f"{token}_{tokens[i+1]}"
                hb = int(hashlib.blake2b(bigram.encode(), digest_size=8).hexdigest(), 16)
                vec[hb % self.dim] += 0.5 * (1.0 if (hb >> 8) % 2 == 0 else -1.0)
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, model: str, base_url: str, api_key: str, timeout: float = 60.0, db=None):
        self.model = model
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.db = db

    def embed(self, text: str) -> List[float]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        from .traffic import sync_hooks
        with httpx.Client(timeout=self.timeout, event_hooks=sync_hooks("embeddings", self.db)) as client:
            resp = client.post(f"{self.base_url}/embeddings", headers=headers,
                               json={"model": self.model, "input": text[:8000]})
            resp.raise_for_status()
            data = resp.json()
        return list(data["data"][0]["embedding"])


def build_embedder(settings: Settings, db=None):
    provider = (settings.embedding_provider or "").lower()
    if provider == "hashing":
        return HashingEmbedder(settings.embedding_dim)
    if provider not in {"openai", "openai-compatible"}:
        raise KnowledgeError("Unsupported embedding provider")
    # An explicitly configured embedding service must not silently fall back
    # to a different service (or to hashing). Reuse an environment model key
    # only when the endpoint is exactly the same and its protocol is compatible.
    from .llm import model_credential_audience, validate_base_url
    llm_provider = settings.llm_provider.lower()
    compatible = llm_provider not in {"mock", "offline", "deterministic", "anthropic", "claude"}
    url = settings.embedding_base_url or (settings.llm_base_url if compatible else "")
    if not url and provider == "openai" and llm_provider == "openai":
        url = "https://api.openai.com/v1"
    if not url:
        raise KnowledgeError("Set COMPANY_EMBEDDING_BASE_URL for the embedding provider")
    validate_base_url(url)
    key = settings.embedding_api_key
    llm_target = model_credential_audience(llm_provider, settings.llm_base_url)
    # Compare the URL with the model's effective target without claiming the
    # embedding provider name is the same model provider label.
    embedding_target = model_credential_audience(llm_provider, url)
    env_routable = bool(settings.llm_base_url) or llm_provider in {"openai", "ollama", "local"}
    if not key and compatible and env_routable and embedding_target == llm_target:
        key = settings.llm_api_key
    return OpenAIEmbedder(settings.embedding_model, url, key, db=db)


# ------------------------------------------------------------------- extraction
def _extract_pdf_pages(raw: bytes, max_chars: int = 20_000_000) -> List[str]:
    """Extract every page's text layer. Image-only pages require external OCR."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        pages, size = [], 0
        for page in reader.pages:
            text = page.extract_text() or ""
            size += len(text) + 1
            if size > max_chars:
                raise KnowledgeError(f"Extracted document exceeds the configured {max_chars} character limit")
            pages.append(text)
        return pages
    except KnowledgeError:
        raise
    except Exception:
        # Parser errors can include file contents or private filesystem paths.
        raise KnowledgeError("Could not parse PDF") from None


def _extract_text(path: Path, raw: bytes, max_chars: int = 20_000_000) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "\n".join(_extract_pdf_pages(raw, max_chars))
    if suffix in {".docx", ".doc"}:
        try:
            import docx

            # DOCX is a ZIP: reject extreme expansion before the parser loads it.
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > 2000 or sum(entry.file_size for entry in entries) > 50 * 1024 * 1024:
                    raise KnowledgeError("DOCX expanded size exceeds the limit")
            document = docx.Document(io.BytesIO(raw))
            # Preserve the order of ordinary paragraphs and table rows. Images,
            # scanned pages and more complex structures still require review.
            from docx.oxml.ns import qn
            from docx.table import Table
            from docx.text.paragraph import Paragraph
            blocks = []
            for child in document.element.body.iterchildren():
                if child.tag == qn("w:p"):
                    blocks.append(Paragraph(child, document).text)
                elif child.tag == qn("w:tbl"):
                    table = Table(child, document)
                    blocks.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            return "\n".join(blocks)
        except KnowledgeError:
            raise
        except Exception:
            raise KnowledgeError("Could not parse DOCX") from None
    if suffix in SUPPORTED_TEXT_EXT:
        return raw.decode("utf-8", errors="replace")
    # last resort: decode as text, reject obvious binaries
    text = raw.decode("utf-8", errors="replace")
    if text.count("\ufffd") > len(text) * 0.1:
        raise KnowledgeError(f"Unsupported binary file: {path.name}")
    return text


def chunk_text(text: str, size: int = 900, overlap: int = 120) -> List[str]:
    text = re.sub(r"\r\n?", "\n", text).strip()
    if not text:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: List[str] = []
    current = ""
    for para in paragraphs:
        if len(current) + len(para) + 2 <= size:
            current = f"{current}\n\n{para}".strip()
        else:
            if current:
                chunks.append(current)
            if len(para) <= size:
                current = para
            else:
                for start in range(0, len(para), size - overlap):
                    chunks.append(para[start:start + size])
                current = ""
    if current:
        chunks.append(current)
    return chunks


# ---------------------------------------------------------------------- service
class KnowledgeBase:
    def __init__(self, db: Optional[Database] = None, settings: Optional[Settings] = None):
        self.db = db or get_db()
        self.settings = settings or get_settings()
        self.embedder = build_embedder(self.settings, db=self.db)

    # ------------------------------------------------------------------ ingest
    def prepare_document(self, *, title: str, text: str, scope: str, source: str = "",
                         kind: str = "txt", tags: Optional[List[str]] = None,
                         allowed_agents: Optional[List[str]] = None,
                         pages: Optional[List[str]] = None
                         ) -> Tuple[KnowledgeDoc, List[Tuple[str, List[float], Optional[int]]]]:
        """Prepare complete text and embeddings before any database mutation.

        PDF chunks never cross page boundaries. Blank or image-only pages are
        reported explicitly, not represented as though OCR had taken place.
        """
        if not text or not text.strip():
            raise KnowledgeError(f"Document '{title}' has no extractable text; scanned pages need OCR")
        if len(text) > self.settings.max_document_chars:
            raise KnowledgeError(f"Document exceeds the configured {self.settings.max_document_chars} character limit")
        # Include pagination in PDF identity: otherwise identical joined text
        # with different page breaks could silently replace citation locations.
        identity = json.dumps(pages, ensure_ascii=False) if pages is not None else text
        doc_id = "doc_" + hashlib.sha256(f"{scope}:{title}:{identity}".encode()).hexdigest()[:20]
        segments = [(chunk, page_no) for page_no, page in enumerate(pages, 1)
                    for chunk in chunk_text(page)] if pages is not None else [(chunk, None) for chunk in chunk_text(text)]
        prepared = [(chunk, self.embedder.embed(chunk), page) for chunk, page in segments]
        doc = KnowledgeDoc(doc_id=doc_id, title=title, scope=scope, source=source, kind=kind,
                           size=len(text), chunks=len(prepared), tags=tags or [], allowed_agents=allowed_agents or [],
                           pages=len(pages) if pages is not None else None,
                           pages_without_text=[i for i, page in enumerate(pages or [], 1) if not page.strip()],
                           preview=text[:280].replace("\n", " "))
        return doc, prepared

    def add_document(
        self, *, title: str, text: str, scope: str = "shared", source: str = "", kind: str = "txt",
        tags: Optional[List[str]] = None, allowed_agents: Optional[List[str]] = None,
        pages: Optional[List[str]] = None,
    ) -> KnowledgeDoc:
        doc, chunks = self.prepare_document(title=title, text=text, scope=scope, source=source, kind=kind,
                                            tags=tags, allowed_agents=allowed_agents, pages=pages)
        self.db.save_prepared_document(doc, chunks)
        logger.info("Ingested %s (%s chunks, scope=%s)", title, len(chunks), scope)
        return doc

    def add_file(self, path: Path, scope: str = "shared", title: Optional[str] = None,
                 tags: Optional[List[str]] = None, allowed_agents: Optional[List[str]] = None) -> KnowledgeDoc:
        path = Path(path)
        raw = path.read_bytes()
        pages = _extract_pdf_pages(raw, self.settings.max_document_chars) if path.suffix.lower() == ".pdf" else None
        text = "\n".join(pages) if pages is not None else _extract_text(path, raw, self.settings.max_document_chars)
        doc = self.add_document(
            title=title or path.stem.replace("_", " ").replace("-", " ").title(),
            text=text, scope=scope, source=str(path), kind=path.suffix.lstrip(".").lower(),
            tags=tags, allowed_agents=allowed_agents, pages=pages,
        )
        # Keep the original file in the local Obsidian-compatible vault as well
        # as in the indexed database. Copy only after successful extraction and
        # indexing; a mirror failure never invalidates the source-of-truth doc.
        try:
            bucket = re.sub(r"[^A-Za-z0-9_-]", "_", scope)[:120] or "shared"
            folder = self.settings.memory_vault_dir / "documents" / bucket
            folder.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", path.name)[:160] or "source.bin"
            target = folder / f"{doc.doc_id}_{safe_name}"
            if path.resolve() != target.resolve():
                fd, temporary = tempfile.mkstemp(prefix=".source-", suffix=".tmp", dir=folder)
                os.close(fd)
                try:
                    shutil.copyfile(path, temporary)
                    os.replace(temporary, target)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
        except OSError as exc:
            logger.warning("Could not mirror source document to local vault (%s)", type(exc).__name__)
        return doc

    def ingest_directory(self, directory: Path, scope: str = "shared") -> List[KnowledgeDoc]:
        docs, seen = [], set()
        for path in sorted(Path(directory).rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            digest = hashlib.sha1(path.read_bytes()).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            try:
                docs.append(self.add_file(path, scope=scope))
            except KnowledgeError as exc:
                logger.warning("Skipping knowledge document (%s)", type(exc).__name__)
        return docs

    def seed_from_repo(self) -> int:
        """Load the shipped knowledge seeds (one sub-folder per scope)."""
        root = self.settings.seed_knowledge_dir
        if not root.exists():
            return 0
        count = 0
        for scope_dir in sorted(root.iterdir()):
            if not scope_dir.is_dir():
                continue
            for doc in self.ingest_directory(scope_dir, scope=scope_dir.name):
                count += 1
        return count

    # -------------------------------------------------------------------- read
    def list_docs(self, scope: Optional[str] = None) -> List[KnowledgeDoc]:
        docs = [KnowledgeDoc(**row) for row in self.db.list_knowledge_docs()]
        if scope:
            docs = [d for d in docs if d.scope == scope]
        return docs

    def delete(self, doc_id: str) -> None:
        if not self.db.get_knowledge_doc(doc_id):
            raise KnowledgeError(f"Unknown document {doc_id}")
        self.db.delete_knowledge_doc(doc_id)

    def scopes(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for doc in self.list_docs():
            out[doc.scope] = out.get(doc.scope, 0) + 1
        return dict(sorted(out.items()))

    def stats(self) -> Dict[str, Any]:
        counts = self.db.query("SELECT scope, COUNT(*) AS n FROM knowledge_docs GROUP BY scope")
        chunks = self.db.query("SELECT COUNT(*) AS n FROM knowledge_chunks")
        return {
            "documents": sum(int(row["n"]) for row in counts),
            "chunks": int(chunks[0]["n"]),
            "scopes": {row["scope"]: int(row["n"]) for row in counts},
            "embedder": getattr(self.embedder, "name", "unknown"),
        }

    # ------------------------------------------------------------------ search
    def search(
        self,
        query: str,
        scopes: Optional[List[str]] = None,
        agent_id: Optional[str] = None,
        top_k: int = 5,
        min_score: float = 0.05,
        project_id: Optional[str] = None,
        *,
        traffic_project_id: Optional[str] = None,
        traffic_kind: str = "knowledge_retrieval",
        doc_ids: Optional[List[str]] = None,
    ) -> List[Citation]:
        if not query.strip():
            return []
        if agent_id:
            # Reserved private namespaces are never granted merely by putting
            # their names in an agent's global scopes. Project documents are
            # available only to members of that exact persisted project.
            agent = self.db.get_agent(agent_id)
            if not agent:
                return []
            allowed = {s for s in (agent.get("knowledge_scopes") or [])
                       if isinstance(s, str) and not s.startswith(("agent:", "project:"))}
            allowed.update({"shared", f"agent:{agent_id}"})
            project = self.db.get_project(project_id) if project_id else None
            # The CEO can plan an intake before a team has been assigned.
            project_scope = (f"project:{project_id}" if project and
                             (agent_id in (project.get("team") or []) or agent.get("is_ceo")) else None)
            if project_scope:
                allowed.add(project_scope)
            requested = set(scopes or allowed) | {"shared", f"agent:{agent_id}"}
            if project_scope:
                requested.add(project_scope)
            search_scopes = sorted(allowed & requested)
        else:
            search_scopes = sorted(set(scopes or [d.scope for d in self.list_docs()] or ["shared"]))
        rows = self.db.list_chunks(search_scopes)
        if doc_ids is not None:
            requested_docs = {doc_id for doc_id in doc_ids if isinstance(doc_id, str)}
            if not requested_docs:
                return []
            rows = [row for row in rows if row["doc_id"] in requested_docs]
        docs = {d.doc_id: d for d in self.list_docs()}
        if not rows:
            return []
        from .traffic import traffic_scope
        # Meter attribution is independent of the project_id used above for
        # access control. Readiness deliberately searches only global/agent
        # sources, even when a project's budget pays for the retrieval.
        billed_project = traffic_project_id if traffic_project_id is not None else project_id
        with traffic_scope(agent_id=agent_id, project_id=billed_project, kind=traffic_kind):
            q_vec = self.embedder.embed(query)
        q_tokens = set(_tokenize(query))
        # inverse document frequency so a rare term ("break-even") outranks a common one
        doc_freq = {}
        chunk_tokens = [set(_tokenize(row["content"])) for row in rows]
        for tokens in chunk_tokens:
            for token in tokens:
                doc_freq[token] = doc_freq.get(token, 0) + 1
        total = max(1, len(rows))
        idf = {t: math.log(1 + total / (1 + doc_freq.get(t, 0))) for t in q_tokens}
        weights = {t: max(idf[t], 0.05) for t in q_tokens}
        weight_sum = sum(weights.values()) or 1.0
        results: List[Tuple[float, Dict[str, Any]]] = []
        for row, tokens in zip(rows, chunk_tokens):
            doc = docs.get(row["doc_id"])
            if doc is None:
                continue
            # per-document access control
            if doc.allowed_agents and agent_id and agent_id not in doc.allowed_agents:
                continue
            if doc.allowed_agents and not agent_id:
                continue
            vec = row["embedding"]
            if len(vec) != len(q_vec):
                continue
            cos = sum(a * b for a, b in zip(q_vec, vec))
            lexical = sum(weights[t] for t in q_tokens & tokens) / weight_sum
            score = 0.6 * max(0.0, cos) + 0.4 * lexical
            if score >= min_score:
                results.append((score, row))
        results.sort(key=lambda item: item[0], reverse=True)
        citations: List[Citation] = []
        for score, row in results[:top_k]:
            doc = docs[row["doc_id"]]
            citations.append(Citation(
                doc_id=doc.doc_id, title=doc.title, scope=doc.scope, chunk_id=row["chunk_id"],
                score=round(float(score), 4), snippet=row["content"][:420].replace("\n", " "), page=row.get("page"),
            ))
        return citations

    def answer_context(self, query: str, scopes: Optional[List[str]] = None,
                       agent_id: Optional[str] = None, top_k: int = 4,
                       project_id: Optional[str] = None, *,
                       traffic_project_id: Optional[str] = None,
                       traffic_kind: str = "knowledge_retrieval",
                       doc_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        citations = self.search(query, scopes=scopes, agent_id=agent_id, top_k=top_k, project_id=project_id,
                                traffic_project_id=traffic_project_id, traffic_kind=traffic_kind,
                                doc_ids=doc_ids)
        if not citations:
            return {"text": "", "citations": []}
        text = "\n\n".join(
            f"[{i+1}] {c.title} (doc_id={c.doc_id}, chunk_id={c.chunk_id}, scope={c.scope}, "
            f"page={c.page if c.page is not None else 'not recorded'}, score={c.score})\n{c.snippet}"
            for i, c in enumerate(citations)
        )
        return {"text": text, "citations": [c.model_dump() for c in citations]}


_kb: Optional[KnowledgeBase] = None


def get_knowledge() -> KnowledgeBase:
    global _kb
    if _kb is None:
        _kb = KnowledgeBase()
    return _kb


def reset_knowledge() -> None:
    global _kb
    _kb = None
