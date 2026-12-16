"""Document ingestion, real Chroma persistence, and the Hermes search boundary."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

pytest.importorskip("chromadb")
pymupdf = pytest.importorskip("pymupdf")
pytest.importorskip("sentence_transformers")

from hpc_pilot.rag import embeddings, ingestion, pipeline, retriever  # noqa: E402


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    documents = tmp_path / "data"
    documents.mkdir()
    (documents / "documents").mkdir()
    (documents / "configuration").mkdir()
    (documents / "documents/gpu.md").write_text("Inspect GPU cooling fans before maintenance.")
    (documents / "configuration/storage.txt").write_text("Check storage quotas when disks fill up.")
    (documents / "configuration/config.conf").write_text("GPU cluster monitoring is enabled.")
    monkeypatch.setattr(ingestion, "DATA_DIR", documents)
    monkeypatch.setattr(embeddings, "DB_PATH", tmp_path / "vector_db")

    def vectors(texts, model):
        return [[1.0, 0.0, 0.0] if "gpu" in text.lower() else [0.0, 1.0, 0.0]
                for text in texts]

    monkeypatch.setattr(embeddings, "load_embedding_model", lambda: None)
    monkeypatch.setattr(embeddings, "generate_embeddings", vectors)
    monkeypatch.setattr(retriever, "load_embedding_model", lambda: None)
    monkeypatch.setattr(retriever, "generate_embeddings", vectors)
    return documents


def build():
    return embeddings.build_vector_database()


def test_pdf_pages_and_text_formats_are_indexed(corpus):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "GPU maintenance instructions.")
        pdf.new_page().insert_text((72, 72), "Storage maintenance instructions.")
        pdf.save(corpus / "documents/manual.pdf")
    collection = build()
    assert collection.count() == 5
    rows = collection.get(where={"source": "documents/manual.pdf"})
    assert {m["page"] for m in rows["metadatas"]} == {1, 2}
    assert all(m["subject"] == "documents" for m in rows["metadatas"])
    assert "configuration/config.conf:page1:chunk1" in collection.get()["ids"]


def test_only_subject_folders_are_indexed(corpus):
    (corpus / "models").mkdir()
    (corpus / "models/model.txt").write_text("Model metadata, not a source.")
    (corpus / "outside.txt").write_text("Outside the source folders.")
    (corpus / "documents/slurm").mkdir()
    (corpus / "documents/slurm/example.conf").write_text("Configuration example in a manual.")
    rows = build().get()
    assert len(rows["ids"]) == 4
    metadata = {item["source"]: item for item in rows["metadatas"]}
    assert metadata["documents/slurm/example.conf"]["subject"] == "documents"
    assert metadata["configuration/config.conf"]["subject"] == "configuration"


def test_overlapping_chunks_and_normalization():
    assert ingestion.clean_text("one\n  two\tthree") == "one two three"
    assert ingestion.chunk_text("one two three four five six", 3, 1) == [
        "one two three", "three four five", "five six",
    ]
    for size, overlap in [(0, 0), (3, 3), (3, -1)]:
        with pytest.raises(ValueError):
            ingestion.chunk_text("text", size, overlap)


@pytest.mark.parametrize("change", ["modified", "new", "deleted"])
def test_rebuild_picks_up_source_changes(corpus, change):
    collection = build()
    original = collection.get()
    if change == "modified":
        (corpus / "documents/gpu.md").write_text("Changed GPU instructions.")
    elif change == "new":
        (corpus / "documents/new.txt").write_text("New document.")
    else:
        (corpus / "documents/gpu.md").unlink()
    # Source edits take effect only when ingestion runs.
    assert embeddings.get_collection().get() == original
    current = build().get()
    stored = dict(zip(current["ids"], current["documents"], strict=True))
    if change == "modified":
        assert stored["documents/gpu.md:page1:chunk1"] == "Changed GPU instructions."
    elif change == "new":
        assert stored["documents/new.txt:page1:chunk1"] == "New document."
    else:
        assert "documents/gpu.md:page1:chunk1" not in stored
        assert pipeline.search_documents("GPU", subject="documents") == []


def test_unreadable_document_keeps_previous_collection(corpus):
    original = build().get()
    (corpus / "documents/bad.txt").write_bytes(b"\xff\xfe")
    with pytest.raises(UnicodeDecodeError):
        build()
    assert embeddings.get_collection().get() == original


def test_embedding_failure_keeps_previous_collection(corpus, monkeypatch):
    collection = build()
    original = collection.get()

    def fail(*args):
        raise RuntimeError("Embedding failed")

    monkeypatch.setattr(embeddings, "generate_embeddings", fail)
    with pytest.raises(RuntimeError, match="Embedding failed"):
        embeddings.build_vector_database()
    assert embeddings.get_collection().get() == original


def test_persistent_search_filter_and_passage_metadata(corpus):
    build()
    assert embeddings.get_collection().count() == 3
    hits = pipeline.search_documents("GPU", limit=1, subject="documents")
    assert len(hits) == 1
    assert hits[0]["content"] == (corpus / "documents/gpu.md").read_text()
    assert hits[0]["score"] == pytest.approx(1.0)
    assert hits[0]["metadata"] == {
        "source": "documents/gpu.md", "subject": "documents", "page": 1, "chunk": 1,
    }
    configuration = pipeline.search_documents("storage", subject="configuration")
    assert len(configuration) == 2
    assert all(hit["metadata"]["subject"] == "configuration" for hit in configuration)
    assert len(pipeline.search_documents("GPU")) == 3


def test_subjects_reflect_index_without_loading_model(corpus, monkeypatch):
    assert pipeline.list_subjects() == []
    build()

    def fail():
        raise AssertionError("Subject discovery must not load an embedding model")

    monkeypatch.setattr(embeddings, "load_embedding_model", fail)
    assert pipeline.list_subjects() == ["configuration", "documents"]
    (corpus / "documents/new.txt").write_text("Not yet indexed.")
    assert pipeline.list_subjects() == ["configuration", "documents"]
    collection = embeddings.get_collection()
    collection.delete(where={"subject": "documents"})
    assert pipeline.list_subjects() == ["configuration"]
    collection.delete(where={"subject": "configuration"})
    assert collection.count() == 0
    assert pipeline.list_subjects() == []


def test_reingestion_replaces_legacy_metadata(corpus):
    collection = embeddings.get_collection()
    collection.add(
        ids=["legacy"], documents=["GPU instructions"], embeddings=[[1.0, 0.0, 0.0]],
        metadatas=[{"course": "documents", "source": "documents/gpu.md", "page": 1, "chunk": 1}],
    )
    current = build().get()
    assert "legacy" not in current["ids"]
    assert all("subject" in metadata and "course" not in metadata
               for metadata in current["metadatas"])
    assert pipeline.list_subjects() == ["configuration", "documents"]
    assert pipeline.search_documents("GPU", subject="documents")


@pytest.mark.parametrize("kwargs", [
    {"query": ""}, {"query": " "}, {"query": None}, {"query": "x" * 4001},
    {"query": "GPU", "limit": 0}, {"query": "GPU", "limit": 11},
    {"query": "GPU", "limit": True}, {"query": "GPU", "limit": "3"},
    {"query": "GPU", "subject": "missing"},
    {"query": "GPU", "subject": " "}, {"query": "GPU", "subject": 123},
])
def test_invalid_tool_inputs(kwargs):
    with pytest.raises(ValueError):
        pipeline.search_documents(**kwargs)


def test_empty_index_has_actionable_error(corpus):
    with pytest.raises(ValueError, match="python -m hpc_pilot.rag ingest"):
        pipeline.search_documents("GPU")


def test_cli_workflow_json_and_failure_status(corpus, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["rag", *args])
        assert pipeline.main() == 0
        return json.loads(capsys.readouterr().out)

    assert run("ingest")["chunks"] == 3
    assert run("subjects") == {"subjects": ["configuration", "documents"]}
    assert run("search", "GPU", "--subject", "documents")[0]["metadata"]["subject"] == "documents"
    (corpus / "configuration/config.conf").write_text("Updated configuration.")
    assert run("ingest")["chunks"] == 3
    stored = embeddings.get_collection().get(ids=["configuration/config.conf:page1:chunk1"])
    assert stored["documents"] == ["Updated configuration."]
    (corpus / "documents/bad.txt").write_bytes(b"\xff\xfe")
    monkeypatch.setattr(sys, "argv", ["rag", "ingest"])
    with pytest.raises(SystemExit) as error:
        pipeline.main()
    assert error.value.code == 1
    assert "RAG pipeline error" in capsys.readouterr().err


def test_hermes_registry_viewer_search_and_audit(corpus, monkeypatch, tmp_home, audit_records):
    from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest
    from tools.registry import ToolRegistry

    from hpc_pilot.audit import reset_sinks
    from hpc_pilot.dispatch import reset_rate_limiter
    from hpc_pilot.hermes_plugin import register

    build()
    monkeypatch.setenv("HPC_PILOT_ROLE", "viewer")
    monkeypatch.setenv("HPC_PILOT_ACTOR", "rag-test")
    reset_sinks()
    reset_rate_limiter()
    try:
        registry = ToolRegistry()
        monkeypatch.setattr("tools.registry.registry", registry)
        manager = PluginManager()
        register(PluginContext(PluginManifest(name="hpc-pilot"), manager))
        response = json.loads(registry.dispatch("hpc_rag_subjects", {}))
        assert response == {"subjects": ["configuration", "documents"]}
        assert audit_records()[-1]["tool"] == "hpc_rag_subjects"
        assert audit_records()[-1]["role"] == "viewer"
        response = json.loads(registry.dispatch(
            "hpc_rag_search", {"query": "GPU", "subject": "documents", "limit": 1},
        ))
        assert response["passages"][0]["metadata"]["source"] == "documents/gpu.md"
        assert audit_records()[-1]["tool"] == "hpc_rag_search"
        assert audit_records()[-1]["role"] == "viewer"

        def deny(*args):
            raise PermissionError("denied")

        monkeypatch.setattr("hpc_pilot.dispatch.check_permission", deny)
        response = json.loads(registry.dispatch("hpc_rag_search", {"query": "GPU"}))
        assert "Permission denied" in response["error"]
        response = json.loads(registry.dispatch("hpc_rag_subjects", {}))
        assert "Permission denied" in response["error"]
    finally:
        reset_sinks()
        reset_rate_limiter()


def test_chat_registration_without_rag_dependencies():
    code = """
import sys
class NoBackend:
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in {'chromadb', 'pymupdf', 'sentence_transformers', 'rag_memory'}:
            raise ImportError('optional backend unavailable')
sys.meta_path.insert(0, NoBackend())
from hpc_pilot.agent import TOOL_SCHEMAS
assert any(entry['name'] == 'hpc_rag_search' for entry in TOOL_SCHEMAS)
assert any(entry['name'] == 'hpc_rag_subjects' for entry in TOOL_SCHEMAS)
from hpc_pilot.rag.chat import document_context
assert document_context('GPU') is None
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
