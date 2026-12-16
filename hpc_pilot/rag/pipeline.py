"""Command-line workflow and chat adapter for the local document index."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import redirect_stdout
from typing import Any

from hpc_pilot.rag import SUBJECTS


def list_subjects() -> list[str]:
    """Return the nonempty subject names currently stored in the index."""
    try:
        from hpc_pilot.rag.embeddings import get_collection
    except ImportError as exc:
        raise RuntimeError(
            "Install RAG dependencies with python -m pip install -e '.[rag]'"
        ) from exc

    rows = get_collection().get(include=["metadatas"])
    return sorted({
        metadata["subject"] for metadata in rows["metadatas"] or []
        if metadata and metadata.get("subject")
    })


def search_documents(
    query: str, *, limit: int = 3, subject: str | None = None,
) -> list[dict[str, Any]]:
    """Return Chroma matches in the HPC chat tool's passage format."""
    if not isinstance(query, str) or not query.strip() or len(query) > 4000:
        raise ValueError("query must contain 1–4000 characters of nonblank text")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("limit must be an integer from 1 to 10")
    if subject is not None and subject not in SUBJECTS:
        raise ValueError("subject must be documents or configuration")

    try:
        from hpc_pilot.rag.retriever import retrieve_documents
    except ImportError as exc:
        raise RuntimeError(
            "Install RAG dependencies with python -m pip install -e '.[rag]'"
        ) from exc

    rows = retrieve_documents(query.strip(), top_k=limit, subject=subject)
    return [
        {
            "id": row["id"],
            "content": row["text"],
            "score": row["similarity"],
            "metadata": {
                "source": row["source"],
                "subject": row["subject"],
                "page": row["page"],
                "chunk": row["chunk"],
            },
        }
        for row in rows
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ingest", help="Rebuild the Chroma index from local documents")
    commands.add_parser("subjects", help="List available subject filters in the index")
    search = commands.add_parser("search", help="Search the indexed documents")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=3)
    search.add_argument("--subject", choices=SUBJECTS, help="Restrict matches to one subject")
    args = parser.parse_args()

    try:
        # Pipeline progress goes to stderr; stdout remains machine-readable JSON.
        with redirect_stdout(sys.stderr):
            if args.command == "ingest":
                from hpc_pilot.rag.embeddings import build_vector_database

                collection = build_vector_database()
                result = {"status": "indexed", "chunks": collection.count()}
            elif args.command == "subjects":
                result = {"subjects": list_subjects()}
            else:
                result = search_documents(args.query, limit=args.limit, subject=args.subject)
    except ImportError as exc:
        parser.exit(
            1, f"RAG dependency unavailable: {exc}. "
            "Install with python -m pip install -e '.[rag]'\n",
        )
    except Exception as exc:
        parser.exit(1, f"RAG pipeline error: {exc}\n")

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
