
import argparse
import chromadb

from app.index_documents import (
    create_embeddings,
    DB_DIR,
    COLLECTION_NAME
)


def search_documents(question, top_k=3):
    # 1. Connect to ChromaDB
    client = chromadb.PersistentClient(path=str(DB_DIR))
    collection = client.get_collection(name=COLLECTION_NAME)

    if collection.count() == 0:
        print("Database is empty.")
        return

    # 2. Create the question embedding
    question_embedding = create_embeddings([question])[0]

    # 3. Find the most relevant chunks
    results = collection.query(
        query_embeddings=[question_embedding],
        n_results=min(top_k, collection.count()),
        include=["documents", "metadatas", "distances"]
    )

    seen_ids = set()
    selected_chunks = []

    # 4. Add semantic search results
    for chunk_id, document, metadata, distance in zip(
        results["ids"][0],
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0]
    ):
        if chunk_id not in seen_ids:
            selected_chunks.append(
                (chunk_id, document, metadata, f"Semantic: {distance:.4f}")
            )
            seen_ids.add(chunk_id)

    # 5. Add the next chunk from the same PDF page
    for chunk_id, document, metadata, distance in list(selected_chunks):
        next_id = (
            f"{metadata['source']}"
            f"-p{metadata['page']}"
            f"-c{metadata['chunk'] + 1}"
        )

        if next_id in seen_ids:
            continue

        neighbor = collection.get(
            ids=[next_id],
            include=["documents", "metadatas"]
        )

        if neighbor["ids"]:
            selected_chunks.append(
                (
                    neighbor["ids"][0],
                    neighbor["documents"][0],
                    neighbor["metadatas"][0],
                    "Next chunk"
                )
            )
            seen_ids.add(next_id)

    # 6. Display results
    for i, (chunk_id, document, metadata, match_type) in enumerate(
        selected_chunks, start=1
    ):
        print(f"\n--- Result {i} ---")
        print(f"Source: {metadata['source']}")
        print(f"Page: {metadata['page']}")
        print(f"Chunk: {metadata['chunk']}")
        print(f"Match: {match_type}")
        print(f"Text:\n{document}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--top-k", type=int, default=3)

    args = parser.parse_args()
    search_documents(args.question, args.top_k)

