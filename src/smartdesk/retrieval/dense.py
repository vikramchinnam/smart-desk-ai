"""Dense top-k retrieval: the baseline retriever (docs/spec.md §6.2).

:class:`DenseRetriever` embeds the question with the same :class:`Embedder` used at
ingestion time, queries the :class:`ChromaIndex`, and returns ranked
:class:`RetrievedChunk` values whose scores are cosine similarities in ``[0, 1]`` (so a
higher score means more relevant, and the grounding gate can threshold on it).
"""

from smartdesk.ingestion.embed import Embedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import RetrievedChunk


class DenseRetriever:
    """Embed a question and return the nearest knowledge-base chunks, ranked."""

    mode = "dense"

    def __init__(self, embedder: Embedder, index: ChromaIndex) -> None:
        self._embedder = embedder
        self._index = index

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        """Return up to ``k`` chunks ordered by descending cosine similarity."""
        embedding = self._embedder.embed_query(question)
        hits = self._index.query(embedding, k=k)
        return [
            RetrievedChunk(text=text, metadata=metadata, score=score, rank=rank)
            for rank, (text, metadata, score) in enumerate(hits, start=1)
        ]
