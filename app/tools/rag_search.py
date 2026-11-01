from __future__ import annotations
import os
from typing import Any, Dict, List, Optional
import chromadb
from pydantic import BaseModel, Field


class RagSearchArgs(BaseModel):
    query: str
    run_id: str
    persist_dir: str = "data/chroma"
    n_results: int = 4


class RagSearchResult(BaseModel):
    status: str  # ok, empty, tool_error
    chunks: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None


def _get_client(persist_dir: str) -> chromadb.ClientAPI:
    os.makedirs(persist_dir, exist_ok=True)
    return chromadb.PersistentClient(path=persist_dir)


def index_spec_chunks(
    run_id: str,
    chunks: List[Dict[str, Any]],
    persist_dir: str = "data/chroma",
) -> None:
    if not chunks:
        return
    client = _get_client(persist_dir)
    collection_name = f"run_{run_id}"
    collection = client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )

    ids = [c.get("id", f"c_{i}") for i, c in enumerate(chunks)]
    documents = [c.get("text", "") for c in chunks]
    metadatas = [c.get("metadata", {"source": "spec"}) for c in chunks]

    collection.add(
        ids=ids,
        documents=documents,
        metadatas=metadatas,
    )


def execute_rag_search(args: RagSearchArgs) -> RagSearchResult:
    try:
        client = _get_client(args.persist_dir)
        collection_name = f"run_{args.run_id}"

        try:
            collection = client.get_collection(name=collection_name)
        except Exception:
            return RagSearchResult(status="empty", chunks=[])

        if collection.count() == 0:
            return RagSearchResult(status="empty", chunks=[])

        query_res = collection.query(
            query_texts=[args.query],
            n_results=min(args.n_results, collection.count()),
        )

        documents = query_res.get("documents", [[]])[0]
        distances = query_res.get("distances", [[]])[0] if query_res.get("distances") else []
        ids = query_res.get("ids", [[]])[0]

        if not documents:
            return RagSearchResult(status="empty", chunks=[])

        # Distance threshold: best distance > 0.6 counts as empty
        if distances and distances[0] is not None:
            best_dist = float(distances[0])
            if best_dist > 0.6:
                return RagSearchResult(status="empty", chunks=[])

        results: List[Dict[str, Any]] = []
        for i, doc in enumerate(documents):
            dist = distances[i] if i < len(distances) else None
            chunk_id = ids[i] if i < len(ids) else f"chunk_{i}"
            results.append({
                "id": chunk_id,
                "text": doc,
                "distance": dist,
            })

        return RagSearchResult(status="ok", chunks=results)

    except Exception as e:
        return RagSearchResult(status="tool_error", error=f"RAG search failed: {str(e)}")
