"""Read and fill the Pinecone knowledge-base index.

The index embeds chunk_text itself with llama-text-embed-v2. This file sends
article text and reads matches back. It does not build an OpenAI vector, and
importing it does not call Pinecone.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.documents import Document

import config


_ENV_PATH = Path(__file__).resolve().parent / ".env"
_BATCH_SIZE = 20


class PineconeStoreError(RuntimeError):
    """Raised when the Pinecone index cannot be opened or searched."""


def pinecone_host():
    """Return the host without a scheme. The key is not part of the host."""
    host = str(config.PINECONE_INDEX_HOST).strip()
    for prefix in ("https://", "http://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix):]
    return host.strip("/")


def _namespace():
    name = str(config.PINECONE_NAMESPACE).strip()
    if not name:
        raise PineconeStoreError("Set PINECONE_NAMESPACE before using Pinecone.")
    return name


def pinecone_index():
    """Open the hosted index. This does not create an index or add rows."""
    load_dotenv(_ENV_PATH, override=False)
    api_key = os.getenv("PINECONE_API_KEY")
    host = pinecone_host()
    if api_key is None or not str(api_key).strip():
        raise PineconeStoreError("Set PINECONE_API_KEY in the private settings before using Pinecone.")
    if not host:
        raise PineconeStoreError("Set PINECONE_INDEX_HOST before using Pinecone.")
    from pinecone import Pinecone

    return Pinecone(api_key=str(api_key).strip()).index(host=host)


def documents_from_chunks(chunks):
    """Turn indexed passages into Pinecone documents. chunk_text is the embedded field."""
    documents = []
    for chunk in chunks:
        document = chunk["document"]
        metadata = document.metadata or {}
        text = document.page_content
        title, _, _body = text.partition("\n")
        documents.append(
            {
                "_id": chunk["id"],
                "chunk_text": text,
                "title": title or chunk["id"],
                "source_id": metadata.get("source_id"),
                "team": metadata.get("team"),
                "approved": metadata.get("approved") is True,
                "version": metadata.get("version"),
            }
        )
    return documents


def record_count():
    """Count saved rows. A missing namespace counts as empty and is not created."""
    from pinecone.errors.exceptions import NotFoundError

    index = pinecone_index()
    try:
        described = index.describe_namespace(name=_namespace())
    except NotFoundError:
        return 0
    return int(described.record_count or 0)


def upsert_documents(chunks):
    """Upsert passages by id. Existing rows with the same id are replaced, not deleted."""
    index = pinecone_index()
    documents = documents_from_chunks(chunks)
    namespace = _namespace()
    accepted = 0
    for start in range(0, len(documents), _BATCH_SIZE):
        batch = documents[start:start + _BATCH_SIZE]
        response = index.documents.upsert(namespace=namespace, documents=batch)
        accepted += int(getattr(response, "upserted_count", len(batch)))
    return {"upserted": accepted, "count": record_count(), "stale": []}


def search_pairs(masked_text, team):
    """Search chunk_text by meaning and return distance pairs.

    Pinecone's score is similarity, so distance is 1 minus that score.
    This does not add documents.
    """
    from pinecone.errors.exceptions import NotFoundError

    index = pinecone_index()
    try:
        results = index.documents.search(
            namespace=_namespace(),
            top_k=100,
            score_by=[{"type": "embed", "fields": ["chunk_text"], "query": masked_text}],
            include_fields=["chunk_text", "source_id", "approved"],
            filter={"$and": [{"team": {"$eq": team}}, {"approved": {"$eq": True}}]},
        )
    except NotFoundError:
        raise PineconeStoreError(
            f"Namespace {_namespace()} in {pinecone_host()} is empty. "
            "Fill it from your computer with python ingest.py before calling the app."
        ) from None
    pairs = []
    for match in results.matches:
        score = 0.0 if match.score is None else float(match.score)
        text = getattr(match, "chunk_text", "") or ""
        approved = getattr(match, "approved", None)
        pairs.append(
            (
                Document(
                    page_content=text,
                    metadata={
                        "source_id": getattr(match, "source_id", None),
                        "approved": approved is True,
                    },
                ),
                1 - score,
            )
        )
    return pairs
