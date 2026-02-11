"""RAG memory over previously completed tasks.

SQLite for storage, numpy cosine for ranking, OpenAI embeddings for the
vectors. Search returns an empty list if no API key is configured so the
crew degrades gracefully instead of crashing.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..config import settings

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS task_memory (
    task_id    TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    summary    TEXT NOT NULL,
    embedding  BLOB NOT NULL
);
"""


@dataclass
class SimilarTask:
    task_id: str
    title: str
    kind: str
    summary: str
    score: float


class TaskMemory:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------- ingest ----------

    def upsert(self, task_id: str, title: str, kind: str, summary: str) -> None:
        vec = _embed(_compose(title, kind, summary))
        if vec is None:
            return
        with self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO task_memory "
                "(task_id, title, kind, summary, embedding) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, title, kind, summary, vec.tobytes()),
            )

    def load_jsonl(self, path: Path) -> int:
        if not path.exists():
            return 0
        count = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            self.upsert(row["task_id"], row["title"], row["kind"], row["summary"])
            count += 1
        return count

    # ---------- query ----------

    def search(self, query: str, k: int = 3) -> list[SimilarTask]:
        q = _embed(query)
        if q is None:
            return []
        with self._conn() as c:
            rows = c.execute(
                "SELECT task_id, title, kind, summary, embedding FROM task_memory"
            ).fetchall()
        if not rows:
            return []

        mat = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        scores = mat @ q / (np.linalg.norm(mat, axis=1) * np.linalg.norm(q) + 1e-9)
        order = np.argsort(-scores)[:k]
        return [
            SimilarTask(
                task_id=rows[i]["task_id"],
                title=rows[i]["title"],
                kind=rows[i]["kind"],
                summary=rows[i]["summary"],
                score=float(scores[i]),
            )
            for i in order
        ]

    def count(self) -> int:
        with self._conn() as c:
            return int(c.execute("SELECT COUNT(*) FROM task_memory").fetchone()[0])


def _compose(title: str, kind: str, summary: str) -> str:
    return f"Title: {title}\nKind: {kind}\n\n{summary}"


def _embed(text: str) -> np.ndarray | None:
    """Returns a float32 vector, or None if embeddings aren't available."""
    cfg = settings()
    if not cfg.openai_api_key:
        log.debug("embedding skipped: OPENAI_API_KEY is not configured")
        return None
    try:
        from openai import OpenAI

        client = OpenAI(api_key=cfg.openai_api_key)
        resp = client.embeddings.create(model=cfg.embedding_model, input=text)
        return np.asarray(resp.data[0].embedding, dtype=np.float32)
    except Exception as exc:
        log.warning("embedding failed: %s", exc)
        return None
