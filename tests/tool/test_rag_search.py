import pytest
from app.tools.rag_search import execute_rag_search, index_spec_chunks, RagSearchArgs


@pytest.mark.tool
def test_rag_search_and_distance_threshold(tmp_path):
    run_id_1 = "run_test_001"
    run_id_2 = "run_test_002"

    chunks = [
        {"id": "doc_radius", "text": "The radius parameter accepts positive integers between 1 and 50000 meters."},
        {"id": "doc_lat", "text": "Latitude must be between -90 and +90 degrees."},
    ]

    # Index into run_1 collection
    index_spec_chunks(run_id=run_id_1, chunks=chunks, persist_dir=str(tmp_path))

    # Search in run_1
    args = RagSearchArgs(query="radius constraints meters", run_id=run_id_1, persist_dir=str(tmp_path))
    result = execute_rag_search(args)

    assert result.status == "ok"
    assert len(result.chunks) > 0
    assert "radius" in result.chunks[0]["text"]

    # Collection isolation: run_2 has no chunks
    args_run2 = RagSearchArgs(query="radius", run_id=run_id_2, persist_dir=str(tmp_path))
    res_run2 = execute_rag_search(args_run2)
    assert res_run2.status == "empty"

    # Distant query yielding distance above 0.6 threshold -> empty
    args_distant = RagSearchArgs(query="quantum mechanics black hole thermodynamics", run_id=run_id_1, persist_dir=str(tmp_path))
    res_distant = execute_rag_search(args_distant)
    assert res_distant.status == "empty"


@pytest.mark.tool
def test_rag_search_empty_and_error(tmp_path, monkeypatch):
    # Empty index chunks call
    index_spec_chunks(run_id="run_empty", chunks=[], persist_dir=str(tmp_path))

    # Empty collection
    client = from_chroma = None
    import chromadb
    client = chromadb.PersistentClient(path=str(tmp_path))
    client.get_or_create_collection(name="run_zero_count")

    args = RagSearchArgs(query="test", run_id="zero_count", persist_dir=str(tmp_path))
    res = execute_rag_search(args)
    assert res.status == "empty"

    # Exception path
    def mock_get_client(*a, **kw):
        raise RuntimeError("Chroma exploded")
    from app.tools import rag_search
    monkeypatch.setattr(rag_search, "_get_client", mock_get_client)
    res_err = execute_rag_search(args)
    assert res_err.status == "tool_error"
    assert "Chroma exploded" in res_err.error

