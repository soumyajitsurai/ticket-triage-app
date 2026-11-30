from langchain_core.documents import Document

import config
import pinecone_store
from pinecone.errors.exceptions import NotFoundError


def _chunk():
    return {
        "id": "KB-101-0",
        "document": Document(
            page_content="Duplicate charge\nThe extra payment is reviewed by billing.",
            metadata={
                "source_id": "KB-101",
                "team": "billing",
                "approved": True,
                "version": 3,
            },
        ),
    }


def test_host_drops_the_scheme(monkeypatch):
    monkeypatch.setattr(
        config,
        "PINECONE_INDEX_HOST",
        "https://knowledge-base-y6t09no.svc.aped-4627-b74a.pinecone.io/",
    )

    assert pinecone_store.pinecone_host() == "knowledge-base-y6t09no.svc.aped-4627-b74a.pinecone.io"


def test_documents_send_text_for_pinecone_to_embed():
    document = pinecone_store.documents_from_chunks([_chunk()])[0]

    assert document["_id"] == "KB-101-0"
    assert document["chunk_text"].startswith("Duplicate charge")
    assert document["title"] == "Duplicate charge"
    assert document["team"] == "billing"
    assert document["approved"] is True
    assert "embedding" not in document


def test_a_missing_key_is_not_copied_into_the_error(monkeypatch):
    monkeypatch.setattr(pinecone_store, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("PINECONE_API_KEY", raising=False)
    monkeypatch.setenv("PINECONE_API_KEY", "")

    try:
        pinecone_store.pinecone_index()
    except pinecone_store.PineconeStoreError as exc:
        message = str(exc)
    else:
        raise AssertionError("a missing key should stop before Pinecone is called")

    assert "PINECONE_API_KEY" in message
    assert "sk-" not in message


def test_a_missing_namespace_counts_as_empty(monkeypatch):
    class Index:
        def describe_namespace(self, name):
            raise NotFoundError(message="missing")

    monkeypatch.setattr(pinecone_store, "pinecone_index", lambda: Index())

    assert pinecone_store.record_count() == 0


def test_search_sends_text_and_does_not_upsert(monkeypatch):
    seen = {}

    class Match:
        score = 0.82
        chunk_text = "Duplicate charge\nThe extra payment is reviewed by billing."
        source_id = "KB-101"
        approved = True

    class Results:
        matches = [Match()]

    class Documents:
        def search(self, **kwargs):
            seen.update(kwargs)
            return Results()

        def upsert(self, **kwargs):
            raise AssertionError("a search must not add rows")

    class Index:
        documents = Documents()

    monkeypatch.setattr(pinecone_store, "pinecone_index", lambda: Index())
    pairs = pinecone_store.search_pairs("charged twice", "billing")

    assert seen["score_by"] == [
        {"type": "embed", "fields": ["chunk_text"], "query": "charged twice"}
    ]
    assert seen["filter"] == {"$and": [{"team": {"$eq": "billing"}}, {"approved": {"$eq": True}}]}
    document, distance = pairs[0]
    assert document.metadata["source_id"] == "KB-101"
    assert distance == 1 - 0.82
