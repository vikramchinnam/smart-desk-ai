"""Embedding ports and adapters.

:class:`Embedder` is the seam the rest of the system depends on. Two adapters implement
it: :class:`OpenAIEmbedder` (the production path, ``text-embedding-3-small``) and
:class:`HashingEmbedder`, a deterministic, dependency-free embedder used by the tests
and by offline runs. The hashing embedder maps a bag of word tokens into a fixed-width,
L2-normalized vector, so token overlap shows up as cosine similarity — enough signal to
exercise retrieval and the grounding gate without a network call. It uses a stable hash
so a vector is identical across processes (ingest then query must agree).
"""

import hashlib
import math
import re
from typing import Protocol, runtime_checkable

from smartdesk.resilience import OPENAI_TIMEOUT_SECONDS, call_openai, openai_client

_TOKEN = re.compile(r"[a-z0-9]+")

# A small stop-word list. The hashing embedder is pure lexical overlap, so without this
# ubiquitous function words dominate the vector and every document looks similar to every
# query — defeating the score threshold the grounding gate relies on. Dropping them lets
# content words carry the signal, which is closer to how a real embedding model behaves.
_STOP_WORDS = frozenset(
    "a an and are as at be by do does for from how i in is it my of on or that the to "
    "was what when where which who will with you your can could should would my me".split()
)


@runtime_checkable
class Embedder(Protocol):
    """Turns text into dense vectors. Documents and queries share a vector space."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Deterministic bag-of-words embedder for offline tests and runs."""

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _TOKEN.findall(text.lower()):
            if token in _STOP_WORDS:
                continue
            digest = hashlib.md5(token.encode("utf-8")).digest()
            vec[int.from_bytes(digest[:4], "big") % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            return vec
        return [x / norm for x in vec]


class OpenAIEmbedder:
    """Production embedder backed by the OpenAI embeddings API."""

    def __init__(
        self,
        api_key: str,
        model: str = "text-embedding-3-small",
        *,
        timeout: float = OPENAI_TIMEOUT_SECONDS,
    ) -> None:
        self._client = openai_client(api_key, timeout=timeout)
        self._model = model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        response = call_openai(
            lambda: self._client.embeddings.create(model=self._model, input=texts),
            part="embedder",
        )
        return [item.embedding for item in response.data]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]
