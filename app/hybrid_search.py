
import argparse
import re
from collections import defaultdict

import chromadb
from rank_bm25 import BM25Okapi

from app.index_documents import (
    create_embeddings,
    DB_DIR,
    COLLECTION_NAME,
)


# 1. Tokenize text for BM25
def tokenize(text):
    return re.findall(
        r"\b\w+(?:[-./]\w+)*\b",
        text.casefold()
    )


# 2. Combine rankings with Reciprocal Rank Fusion
def reciprocal_rank_fusion(rankings, k=60):
    scores = defaultdict(float)

    for ranking in rankings:
        for rank, document_id in enumerate(
            ranking, start=1
        ):
            scores[document_id] += 1 / (k + rank)

    return scores


# 3. Hybrid Search
def hybrid_search(question, top_k=5):
    if not question.strip():
        raise ValueError("Question cannot be empty")

    if top_k < 1:
        raise ValueError("top_k must be at least 1")

    client = chromadb.PersistentClient(
        path=str(DB_DIR)
    )

    collection = client.get_collection(
        name=COLLECTION_NAME
    )

    total = collection.count()

    if total == 0:
        return []

    candidate_count = min(
        max(top_k * 4, 10),
        total
    )

    # 4. Semantic Search
    question_embedding = create_embeddings(
        [question]
    )[0]

    semantic_results = collection.query(
        query_embeddings=[question_embedding],
        n_results=candidate_count,
        include=["documents", "metadatas"]
    )

    semantic_ranking = semantic_results["ids"][0]

    # 5. Load stored documents for BM25
    stored = collection.get(
        include=["documents", "metadatas"]
    )

    ids = stored["ids"]
    documents = stored["documents"]
    metadatas = stored["metadatas"]

    document_lookup = {
        document_id: {
            "text": document,
            "metadata": metadata
        }
        for document_id, document, metadata in zip(
            ids, documents, metadatas
        )
    }

    # 6. Keyword Search with BM25
    tokenized_documents = [
        tokenize(document)
        for document in documents
    ]

    tokenized_question = tokenize(question)

    bm25_ranking = []

    if tokenized_question and any(tokenized_documents):
        bm25 = BM25Okapi(tokenized_documents)

        bm25_scores = bm25.get_scores(
            tokenized_question
        )

        # Ignore documents with zero keyword relevance
        ranked_indices = sorted(
            range(len(ids)),
            key=lambda i: bm25_scores[i],
            reverse=True
        )

        bm25_ranking = [
            ids[i]
            for i in ranked_indices
            if bm25_scores[i] > 0
        ][:candidate_count]

    # 7. Merge Semantic and BM25 rankings
    combined_scores = reciprocal_rank_fusion([
        semantic_ranking,
        bm25_ranking
    ])

    ranked_ids = sorted(
        combined_scores,
        key=lambda doc_id: combined_scores[doc_id],
        reverse=True
    )[:top_k]

    # 8. Prepare results with citations
    results = []

    for document_id in ranked_ids:
        item = document_lookup[document_id]

        results.append({
            "id": document_id,
            "text": item["text"],
            "source": item["metadata"]["source"],
            "page": item["metadata"]["page"],
            "chunk": item["metadata"]["chunk"],
            "score": combined_scores[document_id]
        })

    return results


# 9. Command-line test
def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("question")

    parser.add_argument(
        "--top-k",
        type=int,
        default=5
    )

    args = parser.parse_args()

    results = hybrid_search(
        args.question,
        top_k=args.top_k
    )

    print(f"\nFound {len(results)} results")

    for i, result in enumerate(results, start=1):
        print(f"\n--- Result {i} ---")
        print(f"Source: {result['source']}")
        print(f"Page: {result['page']}")
        print(f"Chunk: {result['chunk']}")
        print(f"RRF Score: {result['score']:.5f}")
        print(f"Text:\n{result['text']}")


if __name__ == "__main__":
    main()

