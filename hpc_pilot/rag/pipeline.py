"""HPC-Pilot document ingestion, ingestion verification, and retrieval checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from hpc_pilot.rag.backend import RagBackend

DATA_DIR = Path(__file__).resolve().parent / "data"
CORPUS = "knowledge"


def split_document(content: str, encoder: Any) -> list[dict[str, Any]]:
    """Preserve every character while keeping each chunk within the model limit."""
    def token_count(text: str) -> int:
        return len(encoder.tokenizer.encode(text, truncation=False, verbose=False))

    chunks = []
    start = 0
    while start < len(content):
        end = len(content)
        count = token_count(content[start:end])
        if count > encoder.max_seq_length:
            low, high, fitted = start + 1, end, start
            while low <= high:
                middle = (low + high) // 2
                if token_count(content[start:middle]) <= encoder.max_seq_length:
                    fitted = middle
                    low = middle + 1
                else:
                    high = middle - 1
            if fitted == start:
                raise ValueError("Embedding model token limit is too small for this document")
            end = fitted
            # Prefer a natural boundary without dropping intervening whitespace.
            lower = start + (end - start) // 2
            boundary = content.rfind("\n", lower, end)
            if boundary < 0:
                boundary = content.rfind(" ", lower, end)
            if (
                boundary >= 0
                and content[start:boundary + 1].strip()
                and token_count(content[start:boundary + 1]) <= encoder.max_seq_length
            ):
                end = boundary + 1
            count = token_count(content[start:end])
        chunks.append({"text": content[start:end], "start": start, "end": end, "tokens": count})
        start = end
    return chunks


def source_files(documents: Path) -> list[Path]:
    if not documents.is_dir():
        raise ValueError(f"Document directory does not exist: {documents}")

    def scan_error(error: OSError) -> None:
        # An unreadable directory must not be mistaken for deleted documents.
        raise error

    files = []
    for directory, directories, filenames in os.walk(documents, onerror=scan_error):
        directories[:] = [name for name in directories if not name.startswith(".")]
        files.extend(
            Path(directory) / filename for filename in filenames
            if not filename.startswith(".")
        )
    return sorted(files)


def verify_index(index: Path) -> dict[str, Any]:
    """Compare the stored corpus and embeddings with its source manifest and files."""
    import numpy as np

    manifest = json.loads((index / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format_version") != 2:
        raise ValueError("Index format changed; run ingest to rebuild it")
    if manifest["cluster"] != CORPUS:
        raise ValueError("Index belongs to an old corpus; run ingest to rebuild it")
    actual_sources = {str(path.resolve()) for path in source_files(Path(manifest["documents"]))}
    expected_sources = {source["source"] for source in manifest["sources"]}
    if actual_sources != expected_sources:
        raise ValueError("Source file list changed; ingest again")
    db = index / "documents.db"
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        rows = conn.execute(
            "SELECT d.id, d.namespace, d.content, d.metadata, e.embedding, e.model "
            "FROM documents d LEFT JOIN doc_embeddings e ON e.doc_id=d.id"
        ).fetchall()
        embeddings = conn.execute("SELECT COUNT(*) FROM doc_embeddings").fetchone()[0]
    expected = {source["id"]: source for source in manifest["sources"]}
    if len(rows) != len(expected) or embeddings != len(expected):
        raise ValueError("Document/embedding counts do not match the ingestion manifest")
    if {row[0] for row in rows} != set(expected):
        raise ValueError("Stored document IDs do not match the ingestion manifest")
    for doc_id, namespace, content, raw_metadata, blob, model in rows:
        source = expected[doc_id]
        raw = Path(source["source"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError(f"Source changed; ingest again: {source['source']}")
        if content != raw.decode("utf-8")[source["start"]:source["end"]]:
            raise ValueError(f"Stored text differs from source: {source['source']}")
        if json.loads(raw_metadata) != {key: val for key, val in source.items() if key != "id"}:
            raise ValueError(f"Metadata mismatch: {doc_id}")
        if namespace != f"hpc:{CORPUS}:documents" or model != manifest["model"]:
            raise ValueError(f"Namespace or embedding-model mismatch: {doc_id}")
        if blob is None:
            raise ValueError(f"Missing embedding: {doc_id}")
        vector = np.frombuffer(blob, dtype=np.float32)
        if (
            vector.shape != (manifest["dimensions"],)
            or not np.isfinite(vector).all()
            or np.linalg.norm(vector) == 0
        ):
            raise ValueError(f"Invalid embedding: {doc_id}")
    for path in expected_sources:
        chunks = sorted(
            (source for source in expected.values() if source["source"] == path),
            key=lambda source: source["chunk"],
        )
        end = 0
        for number, chunk in enumerate(chunks, 1):
            if chunk["chunk"] != number or chunk["start"] != end or chunk["end"] <= end:
                raise ValueError(f"Incomplete chunk coverage: {path}")
            end = chunk["end"]
        if end != len(Path(path).read_bytes().decode("utf-8")):
            raise ValueError(f"Incomplete chunk coverage: {path}")
    return {
        "status": "verified", "files": len(expected_sources),
        "documents": len(rows),
        "embeddings": embeddings, "dimensions": manifest["dimensions"],
        "checks": ["sqlite", "source inventory", "source hashes", "stored text", "metadata",
                   "namespaces", "embedding model", "finite nonzero vectors"],
    }


def ingest(documents: Path, index: Path, model: Path) -> dict[str, Any]:
    """Build and verify a replacement index for one corpus before publishing it."""
    documents, index, model = documents.resolve(), index.resolve(), model.resolve()
    files = source_files(documents)
    index.mkdir(parents=True, exist_ok=True)
    sources = []
    with tempfile.TemporaryDirectory(prefix="ingestion-", dir=index) as temporary:
        staging = Path(temporary)
        with RagBackend(staging / "documents.db", model_path=model, mode="hybrid") as backend:
            # Chunk against the actual model's tokenizer and token limit.
            encoder = backend._core._model
            dimensions = backend._core._embedding_dim
            for path in files:
                raw = path.read_bytes()
                try:
                    content = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ValueError(f"Not a UTF-8 text document: {path}") from exc
                if "\x00" in content or raw.startswith(b"%PDF-"):
                    raise ValueError(f"Document needs text extraction before ingestion: {path}")
                if not content.strip():
                    raise ValueError(f"Empty document: {path}")
                relative = path.relative_to(documents).as_posix()
                for number, chunk in enumerate(split_document(content, encoder), 1):
                    metadata = {
                        "source": str(path.resolve()),
                        "title": content.splitlines()[0].lstrip("# "),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "chunk": number,
                        "tokens": chunk["tokens"],
                        "start": chunk["start"],
                        "end": chunk["end"],
                    }
                    result = backend.add_document(
                        chunk["text"], cluster=CORPUS,
                        document_id=json.dumps([relative, number]), metadata=metadata,
                    )
                    sources.append({"id": result["id"], **metadata})
        manifest = {
            "format_version": 2,
            "cluster": CORPUS, "documents": str(documents), "model": str(model),
            "dimensions": dimensions, "sources": sources,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8",
        )
        report = verify_index(staging)
        # This is an offline rebuild. Do not ingest while another process is
        # using the index: the database and manifest are separate replacements.
        os.replace(staging / "documents.db", index / "documents.db")
        os.replace(staging / "manifest.json", index / "manifest.json")
    (index / "ingestion-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    return report


def search_documents(query: str, *, limit: int = 3, mode: str = "neural") -> list[dict[str, Any]]:
    """Retrieve from the verified local corpus for both the CLI and chat."""
    if not isinstance(query, str) or not query.strip() or len(query) > 4000:
        raise ValueError("query must contain 1–4000 characters of nonblank text")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("limit must be an integer from 1 to 10")
    index = DATA_DIR / "index"
    try:
        verify_index(index)
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise RuntimeError(
            f"RAG index unavailable or stale: {exc}. "
            "Run /opt/hpc-pilot/venv/bin/python -m hpc_pilot.rag ingest from the checkout."
        ) from exc
    with RagBackend(
        index / "documents.db",
        model_path=DATA_DIR / "models/all-MiniLM-L6-v2", mode=mode,
    ) as backend:
        return backend.search(query.strip(), cluster=CORPUS, limit=limit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ingest", help="Synchronize the document index")
    commands.add_parser("verify", help="Check ingestion without loading an embedding model")
    search = commands.add_parser("search", help="Test retrieval after verifying ingestion")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=3)
    search.add_argument("--mode", choices=("neural", "hybrid"), default="neural")
    args = parser.parse_args()
    documents = DATA_DIR / "documents"
    index = DATA_DIR / "index"
    model = DATA_DIR / "models/all-MiniLM-L6-v2"
    try:
        if args.command == "ingest":
            result = ingest(documents, index, model)
        elif args.command == "verify":
            result = verify_index(index)
        else:
            result = search_documents(args.query, limit=args.limit, mode=args.mode)
    except (OSError, ValueError, RuntimeError, ImportError, sqlite3.Error) as exc:
        parser.exit(1, f"RAG pipeline error: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
