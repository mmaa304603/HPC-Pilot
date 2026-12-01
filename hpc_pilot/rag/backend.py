"""Standalone, local retrieval using the pinned RAGCore 1.0.0 implementation."""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import entry_points, version
from pathlib import Path
from typing import Any

from hpc_pilot.paths import get_home

BACKEND_VERSION = "1.0.0+hpcpilot.1"
MODES = ("tfidf", "neural", "hybrid")


def check_distribution() -> None:
    """Refuse a distribution that can register the native conversational plugin."""
    if version("rag-memory-plugin") != BACKEND_VERSION:
        raise RuntimeError(f"Install the library-only rag-memory-plugin=={BACKEND_VERSION} wheel")
    for entry in entry_points(group="hermes_agent.plugins"):
        if entry.name == "rag-memory" or entry.value.startswith("rag_memory"):
            raise RuntimeError("Native RAG Memory plugin discovery is still enabled")


def _local_core_type() -> type:
    # Importing upstream defines its register function, but does not invoke it.
    # Keeping this import lazy leaves HPC-Pilot usable without the optional backend.
    from rag_memory.core.rag_core import RAGCore

    class LocalCore(RAGCore):
        """Two narrow overrides: offline model loading and explicit embedding failure."""

        keyword_only = False

        def _load_model(self) -> None:
            if self._neural_enabled is not None:
                return
            if self.keyword_only:
                self._neural_enabled = False
                return
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(
                self.model_path, device="cpu", local_files_only=True, trust_remote_code=False,
            )
            self._embedding_dim = self._model.get_embedding_dimension()            
            self._neural_enabled = True

        def _generate_embedding(self, text: str) -> list[float]:
            embedding = super()._generate_embedding(text)
            if embedding is None:
                raise RuntimeError("Local embedding generation failed; no keyword fallback")
            return embedding

    return LocalCore


class RagBackend:
    """One thread-owned backend per database. Methods operate on document chunks.

    Neural/hybrid modes require a pre-downloaded SentenceTransformer directory.
    Runtime retrieval never downloads models or calls an embedding service.
    """

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        model_path: str | Path | None = None,
        mode: str = "hybrid",
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        check_distribution()
        model = Path(model_path).expanduser().resolve() if model_path is not None else None
        if mode != "tfidf" and (model is None or not model.is_dir()):
            raise ValueError("neural/hybrid mode requires an existing local model directory")
        self.mode = mode
        self.db_path = (
            Path(db_path) if db_path is not None else Path(get_home()) / "rag" / "documents.db"
        ).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        core_type = _local_core_type()
        self._core = core_type(
            db_path=str(self.db_path), model_path=str(model) if model else "",
            enable_model_cache=True,
        )
        self._core.keyword_only = mode == "tfidf"
        try:
            self._core._load_model()
            # The upstream update path cannot backfill missing embeddings. Also
            # avoid silently comparing vectors produced by different models.
            if mode != "tfidf":
                with self._core._get_connection() as conn:
                    incompatible = conn.execute(
                        "SELECT COUNT(*) FROM documents d LEFT JOIN doc_embeddings e "
                        "ON d.id=e.doc_id WHERE e.doc_id IS NULL OR e.model != ?",
                        (str(model),),
                    ).fetchone()[0]
                    if incompatible:
                        raise ValueError(
                            "Database needs reindexing into a new database for this model"
                        )
            else:
                with self._core._get_connection() as conn:
                    if conn.execute("SELECT COUNT(*) FROM doc_embeddings").fetchone()[0]:
                        raise ValueError("Use a separate database for keyword-only ingestion")
        except Exception:
            self._core.close()
            raise

    @staticmethod
    def _namespace(cluster: str) -> str:
        if not isinstance(cluster, str) or not cluster.strip():
            raise ValueError("cluster must be a nonempty string")
        return f"hpc:{cluster}:documents"

    def add_document(
        self,
        content: str,
        *,
        cluster: str,
        metadata: dict[str, Any] | None = None,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be nonempty text")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("metadata must be a JSON object")
        namespace = self._namespace(cluster)
        # Upstream IDs are database-global; scope caller IDs to their cluster.
        key = json.dumps([namespace, document_id if document_id is not None else content])
        scoped_id = hashlib.sha256(key.encode()).hexdigest()
        try:
            result = self._core.add_document(
                content, namespace=namespace, metadata=metadata, document_id=scoped_id,
            )
        except Exception:
            with self._core._get_connection() as conn:
                conn.rollback()
            raise
        self._core.clear_cache()
        return result

    def search(
        self, query: str, *, cluster: str, limit: int = 5, tokens: int = 500,
    ) -> list[dict[str, Any]]:
        namespace = self._namespace(cluster)
        if limit < 1 or tokens < 1:
            raise ValueError("limit and tokens must be positive")
        if not query.strip():
            return []
        results = self._core.search(
            query, namespace=namespace, mode=self.mode, limit=limit, tokens=tokens,
            # Upstream cache omits limit/tokens and is not invalidated by writes.
            use_cache=False,
        )
        normalized = []
        for result in results:
            metadata = result.get("metadata") or {}
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            normalized.append({**result, "metadata": metadata})
        return normalized

    def stats(self) -> dict[str, Any]:
        return self._core.get_stats()

    def close(self) -> None:
        self._core.close()

    def __enter__(self) -> RagBackend:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
