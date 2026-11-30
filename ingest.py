"""Index approved help articles in the Pinecone knowledge-base index.

Run this from the project root when you want to build or refresh the index:

    .venv/bin/python ingest.py

That command sends article text to Pinecone, which embeds chunk_text.
Importing this file does not. Existing rows with the same id are replaced.
Rows that are no longer in the source list are left in place.
"""

import json
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

import config


# The article file sits in kb, next to this file's project root.
_ARTICLES_PATH = Path(__file__).resolve().parent / "kb" / "articles.json"

# Split long articles into passages of this many characters, keeping this many
# characters of overlap so a sentence on the cut is still in the next passage.
_CHUNK_SIZE = 1600
_CHUNK_OVERLAP = 200

_REQUIRED_FIELDS = ("source_id", "team", "approved", "version", "title", "text")
_TEAMS = {"billing", "technical", "sales"}


class ArticleFileError(ValueError):
    """Raised when kb/articles.json cannot be indexed."""


def load_articles(path=None):
    """Read kb/articles.json and check that every article has the required fields."""
    article_path = Path(path) if path is not None else _ARTICLES_PATH
    if not article_path.is_file():
        raise ArticleFileError(f"Article file not found: {article_path}")
    try:
        payload = json.loads(article_path.read_text())
    except json.JSONDecodeError as exc:
        raise ArticleFileError(
            f"Article file is not valid JSON: line {exc.lineno}, column {exc.colno}."
        ) from None
    if not isinstance(payload, list) or not payload:
        raise ArticleFileError("Article file must contain a non-empty list.")

    seen = set()
    for index, article in enumerate(payload):
        if not isinstance(article, dict):
            raise ArticleFileError(f"Article {index} must be an object.")
        missing = [field for field in _REQUIRED_FIELDS if field not in article]
        if missing:
            raise ArticleFileError(
                f"Article {index} is missing {', '.join(missing)}."
            )
        source_id = article["source_id"]
        if not isinstance(source_id, str) or not source_id.strip():
            raise ArticleFileError(f"Article {index} needs a source id.")
        if source_id in seen:
            raise ArticleFileError(f"Duplicate article id: {source_id}.")
        seen.add(source_id)
        if article["team"] not in _TEAMS:
            raise ArticleFileError(f"{source_id} has an unknown team.")
        if not isinstance(article["approved"], bool):
            raise ArticleFileError(f"{source_id} needs an approved true or false value.")
        if isinstance(article["version"], bool) or not isinstance(article["version"], int):
            raise ArticleFileError(f"{source_id} needs a whole-number version.")
        if not isinstance(article["title"], str) or not article["title"].strip():
            raise ArticleFileError(f"{source_id} needs a title.")
        if not isinstance(article["text"], str) or not article["text"].strip():
            raise ArticleFileError(f"{source_id} needs article text.")
    return payload


def approved_articles(articles):
    """Keep the articles that are allowed into the index."""
    return [article for article in articles if article["approved"] is True]


def build_chunks(articles):
    """Turn approved articles into titled passages with stable ids such as KB-101-0."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=_CHUNK_SIZE,
        chunk_overlap=_CHUNK_OVERLAP,
    )
    chunks = []
    for article in articles:
        passages = splitter.split_text(article["text"])
        if not passages:
            raise ArticleFileError(f"{article['source_id']} produced no passages.")
        for index, passage in enumerate(passages):
            chunks.append(
                {
                    "id": f"{article['source_id']}-{index}",
                    "document": Document(
                        page_content=f"{article['title']}\n{passage}",
                        metadata={
                            "source_id": article["source_id"],
                            "team": article["team"],
                            "approved": article["approved"],
                            "version": article["version"],
                        },
                    ),
                }
            )
    ids = [chunk["id"] for chunk in chunks]
    if len(ids) != len(set(ids)):
        raise ArticleFileError("Chunk ids are not unique.")
    return chunks


def main():
    """Validate the article file, then upsert approved chunks into Pinecone."""
    import os

    if not config.LANGSMITH_TRACING:
        os.environ["LANGSMITH_TRACING"] = "false"

    articles = load_articles()
    approved = approved_articles(articles)
    chunks = build_chunks(approved)
    if not chunks:
        raise ArticleFileError("No approved articles to index.")

    from pinecone_store import upsert_documents

    result = upsert_documents(chunks)
    print(f"Approved articles: {len(approved)}")
    print(f"Chunks upserted: {result['upserted']}")
    print(f"Collection count: {result['count']}")
    print(f"Stale entries: {len(result['stale'])}")
    for chunk_id in result["stale"]:
        print(chunk_id)


if __name__ == "__main__":
    main()
