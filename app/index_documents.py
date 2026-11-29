
from pathlib import Path
import json
import urllib.request

import pymupdf
import chromadb

from app.chunking import (
    split_text,
    CHUNK_SIZE,
    CHUNK_OVERLAP,
)


# 1. Project settings
BASE_DIR = Path(__file__).resolve().parent.parent

DOCUMENTS_DIR = BASE_DIR / "documents"
DB_DIR = BASE_DIR / "chroma_db"

OLLAMA_URL = "http://ollama:11434/api/embed"
EMBED_MODEL = "qwen3-embedding:0.6b"

COLLECTION_NAME = "technical_documents"

EMBED_BATCH_SIZE = 5
DB_BATCH_SIZE = 100


# 2. Generate embeddings using Ollama
def create_embeddings(texts):
    if not texts:
        return []

    embeddings = []

    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start:start + EMBED_BATCH_SIZE]

        payload = json.dumps({
            "model": EMBED_MODEL,
            "input": batch
        }).encode("utf-8")

        request = urllib.request.Request(
            OLLAMA_URL,
            data=payload,
            headers={
                "Content-Type": "application/json"
            }
        )

        with urllib.request.urlopen(
            request,
            timeout=300
        ) as response:
            result = json.load(response)

        batch_vectors = result["embeddings"]

        if len(batch_vectors) != len(batch):
            raise RuntimeError(
                "Embedding count mismatch"
            )

        embeddings.extend(batch_vectors)

        print(
            f"Embedded {len(embeddings)}/{len(texts)} chunks"
        )

    return embeddings


# 3. Extract and chunk all text PDFs
def load_documents():
    documents = []
    ids = []
    metadatas = []

    pdf_files = sorted(
        p for p in DOCUMENTS_DIR.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf"
    )

    for pdf_path in pdf_files:
        print(f"Reading: {pdf_path.name}")

        with pymupdf.open(pdf_path) as pdf:
            for page_number, page in enumerate(
                pdf, start=1
            ):
                text = page.get_text("text")

                if not text.strip():
                    print(
                        f"Skipping empty page: "
                        f"{pdf_path.name}, page {page_number}"
                    )
                    continue

                page_chunks = split_text(text)

                for chunk_number, chunk in enumerate(
                    page_chunks, start=1
                ):
                    documents.append(chunk)

                    ids.append(
                        f"{pdf_path.name}"
                        f"-p{page_number}"
                        f"-c{chunk_number}"
                    )

                    metadatas.append({
                        "source": pdf_path.name,
                        "page": page_number,
                        "chunk": chunk_number
                    })

    return documents, ids, metadatas


# 4. Build the persistent vector index
def main():
    documents, ids, metadatas = load_documents()

    if not documents:
        raise RuntimeError(
            "No readable PDF text found."
        )

    print(f"\nTotal chunks: {len(documents)}")

    # Generate all embeddings before replacing the index.
    embeddings = create_embeddings(documents)

    client = chromadb.PersistentClient(
        path=str(DB_DIR)
    )

    existing = [
        collection.name
        for collection in client.list_collections()
    ]

    # Replace only the document collection.
    if COLLECTION_NAME in existing:
        client.delete_collection(
            name=COLLECTION_NAME
        )

    collection = client.create_collection(
        name=COLLECTION_NAME,
        metadata={
            "embedding_model": EMBED_MODEL,
            "chunk_size": CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP
        }
    )

    # Store data in smaller batches.
    for start in range(0, len(documents), DB_BATCH_SIZE):
        end = start + DB_BATCH_SIZE

        collection.add(
            ids=ids[start:end],
            documents=documents[start:end],
            embeddings=embeddings[start:end],
            metadatas=metadatas[start:end]
        )

    print(
        f"\nSuccessfully indexed "
        f"{collection.count()} chunks."
    )


if __name__ == "__main__":
    main()

