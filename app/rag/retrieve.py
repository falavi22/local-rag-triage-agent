"""Step 4 – Retrieval: dense search and BM25, fused with Reciprocal Rank Fusion.

- Dense: cosine similarity between the query vector and every stored chunk
  vector (all vectors are normalised, so this is a dot product).
- BM25 (rank_bm25) over the same chunks. The tokenizer keeps IDs such as
  "E-404", "TL300-TG" and "3.6" whole and adds "s3" for "S3", "Sensor 3" and
  "sensor=3".
- Candidates: dense top N, BM25 top N, and every chunk whose metadata contains
  an error code named in the query. Candidates are ranked by RRF (k=60).
- Error codes in the query may be written "E404", "e-404" or "E 404"; they are
  normalised to "E-404" before embedding, tokenizing and matching.
- Sensor IDs only act through the shared BM25 token; there is no filter and no
  extra boost.
- If the query names an error code, chunks of sections whose title names that
  code come first (e.g. Troubleshooting "4.3 E-405 (...)").

Run as a script:
    python -m app.rag.retrieve "Error E-404 at sensor 3" [--top-k 5] [--dense-only]
"""

import argparse
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
from chromadb.api.models.Collection import Collection
from rank_bm25 import BM25Okapi

from app.rag.chunking import find_error_codes, find_sensor_ids
from app.rag.config import load_settings
from app.rag.index import Embedder, collection_name, embed, ollama_embedder, open_client

RRF_K = 60
POOL_SIZE = 20
DEFAULT_TOP_K = 5

# Letters and digits, optionally joined by "-" or "." ("e-404", "tl300-tg", "3.6").
TOKEN_PATTERN = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
# Error codes as users may type them: "E-404", "E404", "e-404", "E 404".
QUERY_CODE_PATTERN = re.compile(r"\b[Ee]\s?-?\s?(\d{3})\b")


@dataclass(frozen=True)
class RetrievedChunk:
    id: str
    text: str
    metadata: dict[str, str | int]
    score: float  # RRF score (hybrid) or cosine similarity (dense only)
    dense_rank: int  # 1-based, over all chunks
    bm25_rank: int | None  # 1-based; None when no query token occurs in the chunk


def tokenize(text: str) -> list[str]:
    """Lowercase tokens for BM25, plus "s<n>" for every sensor mention."""
    tokens = TOKEN_PATTERN.findall(text.lower())
    return tokens + [sensor.lower() for sensor in find_sensor_ids(text)]


def normalize_codes(query: str) -> str:
    """'E404', 'e-404' and 'E 404' -> 'E-404'."""
    return QUERY_CODE_PATTERN.sub(lambda match: f"E-{match.group(1)}", query)


def format_query(query: str, instruction: str) -> str:
    """Query text in the format qwen3-embedding expects; plain without instruction."""
    return f"Instruct: {instruction}\nQuery:{query}" if instruction else query


def ranks(scores: Sequence[float] | np.ndarray, ids: list[str]) -> list[int]:
    """1-based rank of every position; higher score first, ties broken by id."""
    order = sorted(range(len(ids)), key=lambda i: (-scores[i], ids[i]))
    result = [0] * len(ids)
    for rank, index in enumerate(order, start=1):
        result[index] = rank
    return result


def rrf_score(rank_lists: Iterable[int | None], k: int = RRF_K) -> float:
    """Sum of 1 / (k + rank) over the rankings in which the chunk appears."""
    return sum(1.0 / (k + rank) for rank in rank_lists if rank is not None)


def code_sections_first(order: list[int], metadatas: list[dict], codes: list[str]) -> list[int]:
    """Chunks of sections whose title names a queried code first; order kept otherwise.

    The procedures are headed by their code ("4.3 E-405 (...)"); without this,
    log-like queries rank example logs and table rows above the procedure.
    """
    if not codes:
        return order
    named = [i for i in order if any(code in metadatas[i]["section_title"] for code in codes)]
    named_set = set(named)
    return named + [i for i in order if i not in named_set]


class Retriever:
    """Loads all chunks of a collection once and answers queries."""

    def __init__(
        self,
        collection: Collection,
        embed_batch: Embedder,
        query_instruction: str = "",
        hybrid: bool = True,
        pool_size: int = POOL_SIZE,
    ) -> None:
        data = collection.get(include=["documents", "metadatas", "embeddings"])
        if not data["ids"]:
            raise ValueError(f"collection {collection.name} is empty")
        self.ids: list[str] = data["ids"]
        self.texts: list[str] = data["documents"]
        self.metadatas: list[dict] = data["metadatas"]
        self.vectors = np.asarray(data["embeddings"], dtype=float)
        # Every error code that occurs in the documents (for "not found" rules).
        self.known_codes: set[str] = {
            code for metadata in self.metadatas
            for code in metadata["error_codes"].split(",") if code
        }
        self.bm25 = BM25Okapi([tokenize(text) for text in self.texts])
        self.embed_batch = embed_batch
        self.query_instruction = query_instruction
        self.hybrid = hybrid
        self.pool_size = pool_size

    def retrieve(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
        exclude_types: Iterable[str] = (),
    ) -> list[RetrievedChunk]:
        query = normalize_codes(query)
        query_vector = embed([format_query(query, self.query_instruction)], self.embed_batch)[0]
        dense_scores = self.vectors @ np.asarray(query_vector)
        dense_ranks = ranks(dense_scores, self.ids)

        bm25_scores = self.bm25.get_scores(tokenize(query))
        all_bm25_ranks = ranks(bm25_scores, self.ids)
        bm25_ranks = [rank if score > 0 else None
                      for rank, score in zip(all_bm25_ranks, bm25_scores)]

        if self.hybrid:
            codes = set(find_error_codes(query))
            pool = [
                i for i in range(len(self.ids))
                if dense_ranks[i] <= self.pool_size
                or (bm25_ranks[i] is not None and bm25_ranks[i] <= self.pool_size)
                or codes & set(filter(None, self.metadatas[i]["error_codes"].split(",")))
            ]
            scores = {i: rrf_score([dense_ranks[i], bm25_ranks[i]]) for i in pool}
        else:
            scores = {i: float(dense_scores[i]) for i in range(len(self.ids))}

        excluded = set(exclude_types)
        order = sorted(scores, key=lambda i: (-scores[i], self.ids[i]))
        order = code_sections_first(order, self.metadatas, find_error_codes(query))
        order = [i for i in order if self.metadatas[i]["chunk_type"] not in excluded]
        return [
            RetrievedChunk(
                id=self.ids[i],
                text=self.texts[i],
                metadata=self.metadatas[i],
                score=scores[i],
                dense_rank=dense_ranks[i],
                bm25_rank=bm25_ranks[i],
            )
            for i in order[:top_k]
        ]


def open_retriever(hybrid: bool = True) -> Retriever:
    """Retriever for the collection of the configured embedding model."""
    settings = load_settings()
    client = open_client(settings)
    collection = client.get_collection(collection_name(settings.embedding_model))
    return Retriever(collection, ollama_embedder(settings), settings.query_instruction, hybrid)


def main() -> None:
    parser = argparse.ArgumentParser(description="Retrieve chunks for a query.")
    parser.add_argument("query")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    parser.add_argument("--dense-only", action="store_true")
    args = parser.parse_args()

    retriever = open_retriever(hybrid=not args.dense_only)
    for position, result in enumerate(retriever.retrieve(args.query, args.top_k), start=1):
        meta = result.metadata
        bm25 = result.bm25_rank if result.bm25_rank is not None else "-"
        print(f"{position}. score={result.score:.4f} dense={result.dense_rank} bm25={bm25} "
              f"{result.id} | {meta['doc_title']} > {meta['section_number']} "
              f"{meta['section_title']} | page {meta['page']}")


if __name__ == "__main__":
    main()
