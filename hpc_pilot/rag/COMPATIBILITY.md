# RAG backend compatibility

This document records the API audit, compatibility decisions, reproducible
packaging patch, and verification evidence needed to maintain or upgrade the
backend. For the pipeline overview and how the components connect, see the
[RAG README](README.md#package-and-integration).

HPC-Pilot integrates `rag_memory.core.rag_core.RAGCore` from
[rag-memory-plugin](https://pypi.org/project/rag-memory-plugin/) version 1.0.0 as its
document retrieval backend. It does not register the upstream Hermes memory
plugin, capture conversations, or schedule file indexing. HPC-Pilot's own
`pre_llm_call` hook supplies retrieved document context for each chat turn.
The entry points are `python -m hpc_pilot.rag` and the `hpc_rag_search` tool
in `hpc-pilot chat`.

For the ingestion and retrieval workflow, see [HPC-Pilot RAG Pipeline](README.md).
For the tested project `.venv` installation, including neural dependencies, see
the [environment guide](../README.environments.md#rag-dependencies).

## Audited API

Inspected the installed `rag-memory-plugin==1.0.0` source and verified these
signatures with `inspect.signature`:

```python
RAGCore(db_path=None,
        model_path="sentence-transformers/all-MiniLM-L6-v2",
        enable_model_cache=True, pool_size=5)
RAGCore.add_document(self, content, namespace="default", metadata=None, document_id=None)
RAGCore.search(self, query, namespace=None, mode="hybrid", limit=10,
               tokens=500, use_cache=True)
```

The constructor initializes SQLite immediately; there is no separate
`initialize()` step. `mode` belongs to `search()`. Constructor options
`mode`, `cache_enabled`, and `cache_ttl` raise `TypeError`. The native
`rag_memory.plugin.register()` incorrectly supplies them.

The package's `__init__.py` imports the registration module, but merely importing
it does not invoke registration. Standalone use succeeds independently.

## Small compatibility adapter

`backend.py` provides `RagBackend` and keeps the original retrieval implementation:

- Pass only supported constructor arguments and select the mode per search.
- Require the pinned library-only distribution and reject native plugin entry points.
- Load an existing local SentenceTransformer directory on CPU with
  `local_files_only=True` and `trust_remote_code=False`. No model downloads or
  remote embedding API calls occur during retrieval.
- Override `_load_model` and `_generate_embedding` narrowly: neural/hybrid
  failures raise instead of silently falling back to keyword retrieval.
  Keyword-only mode never loads a model. These private hooks are version-pinned.
- Decode the JSON metadata strings returned by search into dictionaries.
- Disable upstream query-result caching: its key omits `limit` and `tokens`,
  and writes do not invalidate it. The separate embedding cache remains enabled.
- Scope namespaces and document IDs by cluster. Namespaces are data separation,
  not authorization; callers must enforce access permissions before selecting a cluster.
- Roll back pending document writes when embedding generation raises.
- Reject populated keyword-only databases in neural mode and databases containing
  vectors from a different model path. Upstream's update branch cannot backfill
  missing vectors, so use a new database when changing the indexing model.

Use one backend instance per owning thread and close it when finished. The current
backend interface accepts individual document chunks. `pipeline.py` handles
recursive ingestion and chunking, and reflects source deletions by rebuilding the
index. `tools/rag.py` and `rag/chat.py` connect retrieval to HPC-Pilot chat;
conversational memory capture is outside this pipeline's scope.
Upstream neural search scans vectors in SQLite and computes cosine similarity
in Python; this is not an approximate-nearest-neighbor index.

## Reproducible packaging patch

The only upstream modification is **distribution metadata**, implemented in
[`patches/build_backend_wheel.py`](patches/build_backend_wheel.py): remove the
`hermes_agent.plugins` entry-point group and assign the local distribution version
`1.0.0+hpcpilot.1`. All upstream Python files remain byte-identical, including
their upstream `__version__` constant. The standalone console entry point remains,
but use HPC-Pilot's CLI below because upstream CLI assumptions were not validated.
No constructor or conversational-hook fixes are needed for this architecture.

Hermes 0.19.0 scans this entry-point group using `importlib.metadata`.
Removing the entry prevents discovery itself; setting a plugin `enabled` flag
would only prevent loading after discovery. Hermes core is not modified.

Pinned upstream wheel:

- URL: <https://files.pythonhosted.org/packages/ab/ca/98b87b4f11402c5589b3b9a672ffc71b7c3cbe5c581c8235f56fcb73786c/rag_memory_plugin-1.0.0-py3-none-any.whl>
- SHA256: `6ebbbce054892eca8155c75f911b1b7538d319e7ca417f093e236e13d14eb37f`
- Built wheel SHA256 in the tested Python 3.14 environment:
  `e71369554283662fa81eedbafa1db075be22a489f5a4fd1926183cc4615a3a92`

From the repository root, with the project's virtual environment activated:

```bash
mkdir -p hpc_pilot/rag/tests/artifacts
curl --fail --location \
  https://files.pythonhosted.org/packages/ab/ca/98b87b4f11402c5589b3b9a672ffc71b7c3cbe5c581c8235f56fcb73786c/rag_memory_plugin-1.0.0-py3-none-any.whl \
  --output hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0-py3-none-any.whl

python hpc_pilot/rag/patches/build_backend_wheel.py \
  hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0-py3-none-any.whl \
  hpc_pilot/rag/tests/artifacts

python -m pip install \
  --no-index --no-deps --force-reinstall \
  -c hpc_pilot/rag/constraints.txt \
  'hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0+hpcpilot.1-py3-none-any.whl'
```

The builder verifies the input SHA256, removes only the native plugin entry point,
updates distribution version metadata, and regenerates wheel RECORD hashes.
It uses fixed ZIP timestamps and ordering. Installation is a normal pip wheel
replacement; never edit files directly in site-packages. Existing dependencies
from the user's `[neural]` installation are reused by `--no-deps`.

Apply `-c hpc_pilot/rag/constraints.txt` to subsequent dependency installs to
prevent replacing this build with the stock distribution. Keep the generated
wheel available for fresh deployments. Restart running Hermes processes after
installation so already-loaded registrations cannot persist.

To verify the deployment without loading models or registering plugins:

```bash
python -c \
  'from hpc_pilot.rag.backend import check_distribution; check_distribution(); print("Library-only distribution OK")'
```

## Local embedding model

Compatibility tests use
[`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2),
pinned to revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`.
Its embeddings have 384 dimensions. Download once explicitly:

```bash
python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download(
    "sentence-transformers/all-MiniLM-L6-v2",
    revision="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
    local_dir="hpc_pilot/rag/data/models/all-MiniLM-L6-v2",
    allow_patterns=["*.json", "*.txt", "model.safetensors", "1_Pooling/*"],
    token=False,
)
PY
```

The pipeline uses the model directory above. Keep its contents immutable;
changing weights in place requires a fresh index. The pipeline splits long
documents into chunks that fit the model's token limit.

## Usage

For ingestion, verification, and search commands, see the
[pipeline workflow](README.md). The CLI uses the corpus under `rag/data/`.
Direct `RagBackend` callers can still choose their database, model, and namespace.

Python integration:

```python
from hpc_pilot.rag.backend import RagBackend

with RagBackend(model_path="/path/to/local/model", mode="neural") as rag:
    rag.add_document(
        "Drain the compute node before replacing a cooling fan.",
        cluster="alpha",
        document_id="cooling:chunk-1",
        metadata={"source": "runbooks/cooling.md", "line": 12},
    )
    hits = rag.search("cooling fan replacement", cluster="alpha", limit=3)
```

## Compatibility verification

Local regressions live in `tests/`, intentionally ignored by Git as requested.
That includes test code, downloaded models/wheels, temporary virtual environments,
and generated reports. These experimental tests will not be present in a fresh
clone until deliberately promoted to the maintained test suite.

The isolated test environment shares installed dependencies but installs the
patched distribution ahead of them. Recreate it from the repository root:

```bash
python -m venv --without-pip hpc_pilot/rag/tests/.venv
python - <<'PY'
import sysconfig
from pathlib import Path
site = next(Path("hpc_pilot/rag/tests/.venv/lib").glob("python*/site-packages"))
(site / "shared_dependencies.pth").write_text(sysconfig.get_path("purelib") + "\n")
PY
hpc_pilot/rag/tests/.venv/bin/python -m pip install --no-deps \
  'hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0+hpcpilot.1-py3-none-any.whl'

HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 OMP_NUM_THREADS=2 \
  hpc_pilot/rag/tests/.venv/bin/python -m unittest discover \
  -s hpc_pilot/rag/tests -p 'test_*.py' -v
PYTHONPATH=. hpc_pilot/rag/tests/.venv/bin/python hpc_pilot/rag/tests/smoke.py
```

Verified in isolation and in `/opt/hpc-pilot/venv`: Python 3.14.10,
Hermes 0.19.0, sentence-transformers 6.3.0,
torch 2.15.0, and the pinned MiniLM revision above. Thirty-one regression tests cover
actual signatures, unsupported constructor options, reproducible wheel contents,
Hermes discovery, document ingestion and updates, nested/Unicode metadata,
cluster isolation, limits and truncation, cache freshness, persistence, CLI use,
real neural vectors, hybrid retrieval, and explicit model/embedding failure.
Pipeline tests also cover chunk coverage, source changes and deletions, and failed
rebuilds. Chat tests exercise the installed Hermes registry, viewer access and
auditing, citation metadata, unchanged index files after retrieval, stale/missing
indexes, input validation, and registration without embedding dependencies.
Automatic-context tests verify retrieval without a filename or model tool call,
scope the hook to HPC-Pilot chat, and surface stale-index errors to the model.
Neural operations run with socket connections blocked. The separate smoke script
loads the actual model with sockets blocked as well, without mocking the loader.
The smoke check produced three persisted 384-dimensional vectors on CPU and
ranked `synthetic://gpu` first for an overheating graphics-card question
(cosine similarity approximately 0.288). Hermes entry-point discovery returned
no native RAG Memory plugin in that environment.

Deployment verified on November 30, 2026: `/opt/hpc-pilot/venv` contains
`rag-memory-plugin==1.0.0+hpcpilot.1`. Both package entry-point enumeration and
Hermes's entry-point scanner return no native RAG Memory plugin. All thirty-one
regression tests and the real offline smoke check also pass using that
environment's Python directly. Restart any Hermes process that was running
before the replacement; this verification does not restart existing sessions.

The chat tool also retrieved a passage from the current local index through the
installed Hermes registry with socket connections blocked and the actual model
loader. Seven existing chat/schema tests pass.

Full CLI testing exposed an installation issue that direct registry tests missed:
Hermes prepends its installed package directory to `sys.path`, ahead of
`PYTHONPATH`. An old installed `hpc_pilot` therefore shadows this checkout and
cannot load its RAG module. Replace that installation using the editable-install
command in the pipeline README, then restart chat. The local `tests/smoke_chat.py`
checks actual Hermes startup, audited automatic retrieval, and a Qwen-generated
answer to a monitoring question without a filename, using an isolated profile.

The editable installation was subsequently verified from outside the checkout,
including after importing `hermes_cli.main`. The full `hpc-pilot chat` smoke run
with `qwen3.5:9b` retrieved the monitoring section automatically as a viewer and
returned its configured values with the source filename and chunk 2. The query
did not contain a filename. No Hermes core or installed Python source was patched.
