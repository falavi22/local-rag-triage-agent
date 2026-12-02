"""Step 3 – Indexing: embed the chunks with Ollama and store them in ChromaDB.

- Embedding model and Ollama URL come from environment variables (config.py).
- Vectors are L2-normalised; the collection uses cosine distance.
- The collection name contains the model name, so indexes built with different
  models never mix.
- All embeddings are computed before the old collection is replaced; if Ollama
  fails, the previous index stays intact.

Run as a script to (re)build the index:
    python -m app.rag.index
"""

import json
import math
import re
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict

import chromadb
import chromadb.config
from chromadb.api.models.Collection import Collection

from app.rag.chunking import Chunk, chunk_documents
from app.rag.config import Settings, load_settings
from app.rag.extract import extract_documents

EMBED_BATCH_SIZE = 16
REQUEST_TIMEOUT_SECONDS = 300
COLLECTION_PREFIX = "chunks"

Embedder = Callable[[list[str]], list[list[float]]]


def collection_name(model: str) -> str:
    """'qwen3-embedding:0.6b' -> 'chunks_qwen3-embedding_0.6b'.

    ChromaDB allows letters, digits, ".", "_" and "-", and the name must
    start and end with a letter or digit.
    """
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", model).strip("._-")
    return f"{COLLECTION_PREFIX}_{cleaned}"


def normalize(vector: list[float]) -> list[float]:
    """Scale a vector to unit length (L2)."""
    length = math.sqrt(sum(value * value for value in vector))
    if length == 0:
        raise ValueError("cannot normalise a zero vector")
    return [value / length for value in vector]


def ollama_embedder(settings: Settings) -> Embedder:
    """Return a function that embeds one batch of texts via Ollama /api/embed."""
    url = f"{settings.ollama_base_url}/api/embed"

    def embed_batch(texts: list[str]) -> list[list[float]]:
        payload = json.dumps({"model": settings.embedding_model, "input": texts}).encode()
        request = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.load(response)["embeddings"]

    return embed_batch


def embed(texts: list[str], embed_batch: Embedder, batch_size: int = EMBED_BATCH_SIZE) -> list[list[float]]:
    """Embed texts in batches; check counts and dimensions; normalise."""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        result = embed_batch(batch)
        if len(result) != len(batch):
            raise RuntimeError(f"expected {len(batch)} embeddings, got {len(result)}")
        vectors.extend(normalize(vector) for vector in result)

    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) > 1:
        raise RuntimeError(f"embeddings have different dimensions: {sorted(dimensions)}")
    return vectors


def chunk_metadata(chunk: Chunk) -> dict[str, str | int]:
    """All chunk fields except id and text; every value is a scalar."""
    metadata = asdict(chunk)
    del metadata["id"], metadata["text"]
    return metadata


def build_index(
    chunks: list[Chunk],
    embed_batch: Embedder,
    client: chromadb.ClientAPI,
    model: str,
) -> Collection:
    """Embed all chunks, then replace the model's collection with a new one."""
    if not chunks:
        raise ValueError("no chunks to index")

    vectors = embed([chunk.text for chunk in chunks], embed_batch)

    name = collection_name(model)
    if name in [collection.name for collection in client.list_collections()]:
        client.delete_collection(name)

    collection = client.create_collection(
        name=name,
        configuration={"hnsw": {"space": "cosine"}},
        metadata={
            "embedding_model": model,
            "dimension": len(vectors[0]),
            "chunk_count": len(chunks),
        },
        embedding_function=None,
    )
    collection.add(
        ids=[chunk.id for chunk in chunks],
        documents=[chunk.text for chunk in chunks],
        embeddings=vectors,
        metadatas=[chunk_metadata(chunk) for chunk in chunks],
    )
    return collection


def open_client(settings: Settings) -> chromadb.ClientAPI:
    """Persistent ChromaDB client; telemetry off, so nothing leaves the machine."""
    return chromadb.PersistentClient(
        path=str(settings.chroma_dir),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )


def main() -> None:
    settings = load_settings()
    chunks = chunk_documents(extract_documents(settings.documents_dir))
    client = open_client(settings)
    collection = build_index(chunks, ollama_embedder(settings), client, settings.embedding_model)

    types = Counter(chunk.chunk_type for chunk in chunks)
    print(f"Collection: {collection.name} in {settings.chroma_dir}")
    print(f"Embedding model: {settings.embedding_model} ({settings.ollama_base_url})")
    print(f"Dimension: {collection.metadata['dimension']}")
    print(f"Chunks: {collection.count()} ({', '.join(f'{t}={n}' for t, n in sorted(types.items()))})")


if __name__ == "__main__":
    main()
