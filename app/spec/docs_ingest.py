from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List

import docx
import pypdf


def ingest_document_chunks(doc_path: str) -> List[Dict[str, Any]]:
    path = Path(doc_path)
    if not path.exists():
        return []

    ext = path.suffix.lower()
    text = ""

    if ext in (".md", ".txt"):
        text = path.read_text(encoding="utf-8", errors="replace")
    elif ext == ".pdf":
        try:
            reader = pypdf.PdfReader(str(path))
            text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as exc:
            raise ValueError(f"Could not read the PDF file: {exc}") from exc
    elif ext == ".docx":
        try:
            doc = docx.Document(str(path))
            text = "\n\n".join(p.text for p in doc.paragraphs)
        except Exception as exc:
            raise ValueError(f"Could not read the DOCX file: {exc}") from exc
    else:
        text = path.read_text(encoding="utf-8", errors="ignore")

    # Split into coherent chunks by double newlines / headers
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()] if text.strip() else []

    chunks: List[Dict[str, Any]] = []
    for i, p in enumerate(paragraphs):
        chunks.append({
            "id": f"{path.stem}_chunk_{i:03d}",
            "text": p,
            "metadata": {
                "source": path.name,
                "chunk_index": i,
            }
        })

    return chunks
