# Local document search

HPC-Pilot indexes local documents in ChromaDB and exposes semantic search to
Hermes through `hpc_rag_search`. Hermes continues to generate chat answers.
Search runs only when the tool is called; the chat hook supplies tool guidance.

## Setup

Activate the project environment and install the optional dependencies:

```bash
python -m pip install -e '.[rag]'
python -m pip check
```

When upgrading an environment that used the old backend, remove its distribution:

```bash
python -m pip uninstall rag-memory-plugin
```

The embedding model is `sentence-transformers/all-MiniLM-L6-v2`, run on CPU and
cached once per process. An existing model at
`data/models/all-MiniLM-L6-v2/` is reused. Otherwise the loader uses the Hugging
Face cache and downloads the model if it is missing. Provision the model before
using a disconnected machine. Embedding and search do not call the chat model.

## Documents and indexing

Place manuals and runbooks under `hpc_pilot/rag/data/documents/`, and saved cluster
configuration under `hpc_pilot/rag/data/configuration/`. Supported extensions are
`.pdf`, `.txt`, `.md`, and `.conf`. PDFs must contain extractable text; image-only
pages need OCR first. Text files must be UTF-8.

These two folders determine the `subject`: `documents` or `configuration`.
For example, `documents/slurm/runbook.pdf` belongs to `documents`, while
`configuration/slurm.conf` belongs to `configuration`. Nested folders and file
extensions do not change the subject. Only these two source folders are indexed.

Build the index directly from the source files:

```bash
python -m hpc_pilot.rag ingest
```

Run the same ingestion command after adding, editing, or deleting documents.
Successful ingestion reports the number of indexed chunks.
When upgrading an existing index, move saved configuration files into
`data/configuration/` and run ingestion once to apply the two-subject layout.

Ingestion extracts PDF pages or text, normalizes whitespace, and makes 500-word chunks with 50-word
overlap. Each chunk records its source path, subject, page, and chunk number.
Embeddings are normalized 384-dimensional vectors. The model uses its default
sequence limit, so long chunks can be truncated during embedding.

A rebuild generates all embeddings before replacing the Chroma collection.
Run ingestion while searches are idle: collection replacement is not atomic.
An extraction or embedding failure leaves the existing collection intact; a
failure during collection replacement requires another ingestion run.

Search reads the last built index. Changed sources take effect after ingestion;
search does not rebuild the index. Use a test search to check retrieval.

## Search

```bash
python -m hpc_pilot.rag search 'How are GPU resources configured?' --limit 3
python -m hpc_pilot.rag subjects
python -m hpc_pilot.rag search 'How are GPU resources configured?' --subject documents
python -m hpc_pilot.rag search 'What configuration is saved for this cluster?' --subject configuration
hpc-pilot chat
```

Hermes can discover indexed subjects through `hpc_rag_subjects` and choose an optional
filter when the question clearly matches one. Broad or ambiguous questions search
all documents. If a filtered search provides insufficient evidence, Hermes is
instructed to retry without the filter. Subject discovery reads indexed metadata
without loading the embedding model.

The CLI and chat tool return passages with `id`, `content`, `score`, and
`metadata` containing `source`, `subject`, `page`, and `chunk`. Scores are cosine
similarities. Queries accept 1–4,000 characters and limits from 1 to 10.
Search is semantic; there is no hybrid search mode. The model is instructed to
cite the source, page, and chunk, ignore irrelevant passages, and use cluster
tools for live state. A subject filter selects documents; it is not an access
control boundary. Both subjects currently use the existing viewer permission
and audit path; subject-specific role restrictions are not implemented yet.
The direct CLI relies on filesystem permissions.

## Files

- `ingestion.py`: source discovery, PDF/text extraction, and overlapping chunks.
- `embeddings.py`: CPU model loading, Chroma collection, and index rebuilding.
- `retriever.py`: semantic search, subject filtering, and optional title-page expansion.
- `pipeline.py`: CLI and passage-format adapter for the chat tool.
- `chat.py`: guidance for HPC-Pilot chat sessions.

Local state stays under the gitignored `data/` directory:

```text
data/
  documents/                # Manuals and runbooks
  configuration/            # Saved cluster configuration
  models/all-MiniLM-L6-v2/
  vector_db/                 # Chroma persistence
```

Restart existing chat processes after upgrading.

## Tests

```bash
python -m pytest tests/test_rag.py -q
```

Tests use temporary document collections, real Chroma persistence, PDF extraction,
and deterministic test embeddings. To check the installed model and real corpus,
run the CLI ingestion and search commands above.
