"""Find approved article passages for one support team.

Run the built-in check from the project root:

    .venv/bin/python retrieve.py

That command embeds one synthetic billing question and prints source ids and
scores. Importing this file does not.
"""

import config
from ingest import approved_articles, load_articles


# The same three teams used when the articles were indexed.
_TEAMS = {"billing", "technical", "sales"}

# Synthetic billing question used by the command-line check.
_DUPLICATE_CHARGE_QUERY = "charged twice for my subscription"


class RetrievalError(RuntimeError):
    """Raised when the index cannot be searched."""


def _active_source_ids(team):
    # Read the article file again so a revoked or outdated article cannot be drafted.
    return {
        article["source_id"]
        for article in approved_articles(load_articles())
        if article["team"] == team
    }


def select_hits(pairs, allowed_ids, top_k, min_similarity):
    """Keep the closest current passages and turn cosine distance into similarity.

    Similarity is 1 minus the cosine distance. A passage below the cutoff, or
    one whose source id is no longer approved for this team, is left out.
    """
    hits = []
    for document, distance in pairs:
        metadata = document.metadata or {}
        source_id = metadata.get("source_id")
        if source_id not in allowed_ids or metadata.get("approved") is not True:
            continue
        score = 1 - distance
        if score < min_similarity:
            continue
        hits.append(
            {
                "source_id": source_id,
                "text": document.page_content,
                "score": score,
            }
        )
    hits.sort(key=lambda hit: hit["score"], reverse=True)
    return hits[:top_k]


def retrieve(masked_text, team):
    """Return up to TOP_K approved passages for this team, with source id and score."""
    if not isinstance(masked_text, str) or not masked_text.strip():
        raise RetrievalError("Pass the masked ticket text before searching the index.")
    if team not in _TEAMS:
        raise RetrievalError(
            "Pass a team of billing, technical, or sales before searching the index."
        )
    if isinstance(config.TOP_K, bool) or not isinstance(config.TOP_K, int) or config.TOP_K <= 0:
        raise RetrievalError("Set TOP_K to a positive whole number before searching.")

    allowed_ids = _active_source_ids(team)
    if not allowed_ids:
        raise RetrievalError(
            f"No approved {team} articles are in kb/articles.json. "
            "Approve a source before searching."
        )

    from pinecone_store import PineconeStoreError, search_pairs

    try:
        pairs = search_pairs(masked_text, team)
    except PineconeStoreError as exc:
        raise RetrievalError(str(exc)) from exc
    return select_hits(pairs, allowed_ids, config.TOP_K, config.MIN_SIMILARITY)


def main():
    """Search with the synthetic duplicate-charge question and print ids and scores."""
    import os

    if not config.LANGSMITH_TRACING:
        os.environ["LANGSMITH_TRACING"] = "false"
    for hit in retrieve(_DUPLICATE_CHARGE_QUERY, "billing"):
        print(hit["source_id"], round(hit["score"], 3))


if __name__ == "__main__":
    main()
