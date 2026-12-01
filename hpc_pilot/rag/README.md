# HPC-Pilot RAG Pipeline

The pipeline ingests local documents, verifies stored text and embeddings, and
retrieves relevant passages for `hpc-pilot chat` through `hpc_rag_search`.

Commands assume the project's virtual environment is activated and the working
directory is the repository root.

## Package and integration

HPC-Pilot uses [rag-memory-plugin](https://pypi.org/project/rag-memory-plugin/)
version 1.0.0 as its retrieval library. Its `RAGCore` provides document storage
in SQLite and keyword/neural search. HPC-Pilot integrates it through these layers:

- [`backend.py`](backend.py) wraps `RAGCore` with compatible API calls, local CPU
  embeddings using Sentence Transformers, and normalized search metadata.
- [`pipeline.py`](pipeline.py) handles document chunking, index rebuilding, source
  metadata, and verification. It stores text and embeddings under `data/index/`.
- [`tools/rag.py`](../tools/rag.py) exposes retrieval as `hpc_rag_search` through
  HPC-Pilot's permissions and audit logging.
- [`chat.py`](chat.py) supplies retrieved passages, source paths, and chunk numbers
  before each chat turn through HPC-Pilot's own Hermes `pre_llm_call` hook.
  The configured chat model uses these passages to generate its answer.

The upstream native Hermes memory plugin passes unsupported arguments to
`RAGCore`. Our reproducible wheel build, `1.0.0+hpcpilot.1`, removes its automatic
plugin discovery entry point while preserving the upstream Python library.
HPC-Pilot uses that library for document retrieval; conversation capture is disabled.

[`COMPATIBILITY.md`](COMPATIBILITY.md) is the maintenance reference for the
audited API, adapter decisions, exact wheel patch, and verification results.

## Layout

```text
hpc_pilot/rag/
  pipeline.py
  backend.py
  COMPATIBILITY.md
  data/                             # Gitignored
    documents/                      # Source documents
    models/all-MiniLM-L6-v2/          # Local embedding model
    index/
      documents.db                  # Text, metadata, keyword terms, and vectors
      manifest.json                 # Source hashes and model information
      ingestion-report.json
    archive/
  tests/                            # Gitignored local tests
```

Install the pinned backend and embedding dependencies using the
[environment guide](../README.environments.md#rag-dependencies).
Model setup is described in [COMPATIBILITY.md](COMPATIBILITY.md#local-embedding-model).
Keep model weights immutable after indexing;
rebuild the index when replacing them.

## Ingestion

```bash
python -m hpc_pilot.rag ingest
```

Input currently requires UTF-8 text. PDFs and other binary formats need text
extraction first. Long documents are split to fit the embedding model's token
limit, preserving source positions and text. Empty documents are rejected.

The replacement index is verified before publication. Run ingestion while the
index is idle; the database and manifest are published as separate file replacements.
A staging failure preserves the previous index. Reingest if publication is interrupted.

## Ingestion verification

```bash
python -m hpc_pilot.rag verify
```

Checks cover SQLite integrity, source hashes, exact stored text and metadata,
document and embedding counts, model identity, and finite nonzero vectors of the
expected dimension. Verification does not load the embedding model.

## Retrieval testing

```bash
python -m hpc_pilot.rag search \
  'How should I investigate an overheating graphics card?'
```

Retrieval verifies ingestion first and returns JSON containing passages, scores,
and source metadata. Neural retrieval is the default; `--mode hybrid` selects
combined keyword/neural ranking. `--limit` controls the result count.

Use representative documents and expected-source queries to assess retrieval
quality. No generation model is called here.

## Chat

HPC-Pilot retrieves relevant passages before each chat turn and supplies them to
the model with source paths and chunk numbers. No filename or explicit search
request is needed: **Explain the monitoring configuration.** The model can call
`hpc_rag_search` for additional searches.

Install this checkout into the environment that runs Hermes, then start a new
chat. An editable install keeps code and local data paths attached to the checkout:

```bash
python -m pip install -e .
hpc-pilot chat
```

The HPC-Pilot Hermes plugin must be enabled (`hpc-pilot setup-hermes` sets it up).
Setting `PYTHONPATH` alone does not replace an older installation: Hermes puts
its own installed package directory first during startup.
Search uses the existing viewer permission and audit path. The corpus is shared
across clusters. Embeddings stay local; retrieved passages become context for the
configured chat model, including a remote provider if one is selected.
Missing or stale indexes return an ingestion instruction. Chat does not ingest files.
The retrieval hook runs only in chats launched by HPC-Pilot. Start a new chat
after code changes so Hermes loads the updated plugin.

