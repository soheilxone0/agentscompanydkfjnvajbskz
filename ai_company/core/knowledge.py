"""Knowledge base + RAG for every agent.

* Ingests PDF, DOCX, TXT, MD, CSV, JSON (and plain text from any file).
* Chunks, embeds and stores vectors in sqlite (no vector DB service required).
* Two embedding backends: deterministic offline hashing (default) and any
  OpenAI-compatible ``/embeddings`` endpoint.
* Retrieval is scope-aware: an agent only sees documents whose scope it owns
  plus the company-wide ``shared`` scope, so project data stays isolated.
* Answers always carry citations (doc_id, title, chunk) for verification.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import math
import re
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
    created_at: int = Field(default_factory=now_ts)
    version: int = 1


class Citation(BaseModel):
    doc_id: str
    title: str
    scope: str
    chunk_id: str
    score: float
    snippet: str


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

    def __init__(self, model: str, base_url: str, api_key: str, timeout: float = 60.0):
        self.model = model
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def embed(self, text: str) -> List[float]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/embeddings", headers=headers,
                               json={"model": self.model, "input": text[:8000]})
            resp.raise_for_status()
            data = resp.json()
        return list(data["data"][0]["embedding"])


def build_embedder(settings: Settings):
    if (settings.embedding_provider or "").lower() in {"openai", "openai-compatible"} and settings.llm_api_key:
        return OpenAIEmbedder(settings.embedding_model, settings.llm_base_url, settings.llm_api_key)
    return HashingEmbedder(settings.embedding_dim)


# ------------------------------------------------------------------- extraction
def _extract_text(path: Path, raw: bytes) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:
            raise KnowledgeError(f"Could not parse PDF {path.name}: {exc}") from exc
    if suffix in {".docx", ".doc"}:
        try:
            import docx

            document = docx.Document(io.BytesIO(raw))
            return "\n".join(p.text for p in document.paragraphs)
        except Exception as exc:
            raise KnowledgeError(f"Could not parse DOCX {path.name}: {exc}") from exc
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
        self.embedder = build_embedder(self.settings)

    # ------------------------------------------------------------------ ingest
    def add_document(
        self,
        *,
        title: str,
        text: str,
        scope: str = "shared",
        source: str = "",
        kind: str = "txt",
        tags: Optional[List[str]] = None,
        allowed_agents: Optional[List[str]] = None,
    ) -> KnowledgeDoc:
        if not text or not text.strip():
            raise KnowledgeError(f"Document '{title}' has no extractable text")
        doc_id = "doc_" + hashlib.sha1(f"{scope}:{title}:{text[:200]}".encode()).hexdigest()[:12]
        chunks = chunk_text(text)
        doc = KnowledgeDoc(
            doc_id=doc_id, title=title, scope=scope, source=source, kind=kind, size=len(text),
            chunks=len(chunks), tags=tags or [], allowed_agents=allowed_agents or [],
            preview=text[:280].replace("\n", " "),
        )
        self.db.save_knowledge_doc(doc)
        self.db.execute("DELETE FROM knowledge_chunks WHERE doc_id=?", (doc_id,))
        for idx, chunk in enumerate(chunks):
            embedding = self.embedder.embed(chunk)
            self.db.save_chunk(f"{doc_id}_{idx}", doc_id, scope, chunk, embedding)
        logger.info("Ingested %s (%s chunks, scope=%s)", title, len(chunks), scope)
        return doc

    def add_file(self, path: Path, scope: str = "shared", title: Optional[str] = None,
                 tags: Optional[List[str]] = None, allowed_agents: Optional[List[str]] = None) -> KnowledgeDoc:
        path = Path(path)
        raw = path.read_bytes()
        text = _extract_text(path, raw)
        return self.add_document(
            title=title or path.stem.replace("_", " ").replace("-", " ").title(),
            text=text, scope=scope, source=str(path), kind=path.suffix.lstrip(".").lower(),
            tags=tags, allowed_agents=allowed_agents,
        )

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
                logger.warning("Skipping %s: %s", path, exc)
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
        return {
            "documents": len(self.list_docs()),
            "chunks": len(self.db.list_chunks()),
            "scopes": self.scopes(),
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
    ) -> List[Citation]:
        if not query.strip():
            return []
        if scopes:
            search_scopes = list(scopes)
        elif agent_id:
            # an agent's own scopes + shared
            agent = get_db().get_agent(agent_id) or {}
            search_scopes = list(agent.get("knowledge_scopes") or []) + ["shared"]
        else:
            # admin / founder search without a scope sees the whole company
            search_scopes = [d.scope for d in self.list_docs()] or ["shared"]
        if agent_id and "shared" not in search_scopes:
            search_scopes.append("shared")
        search_scopes = sorted(set(search_scopes))
        rows = self.db.list_chunks(search_scopes)
        docs = {d.doc_id: d for d in self.list_docs()}
        if not rows:
            return []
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
                score=round(float(score), 4), snippet=row["content"][:420].replace("\n", " "),
            ))
        return citations

    def answer_context(self, query: str, scopes: Optional[List[str]] = None,
                       agent_id: Optional[str] = None, top_k: int = 4) -> Dict[str, Any]:
        citations = self.search(query, scopes=scopes, agent_id=agent_id, top_k=top_k)
        if not citations:
            return {"text": "", "citations": []}
        text = "\n\n".join(
            f"[{i+1}] {c.title} (scope={c.scope}, score={c.score})\n{c.snippet}"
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
