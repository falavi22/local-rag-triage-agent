# Reasoning

Engineering decisions: what, why, and alternatives considered.

## Chunking by document structure
One numbered section per chunk. The documents are well structured; fixed-size
chunks split procedures and tables (e.g. the E-404 procedure and its restart limits).
Rejected: fixed-size chunks with overlap.

## Tables
Tables stay inside their section chunk. Entity tables (one row per error code or
sensor) additionally get one chunk per row. Comparison tables (E-403 / E-404 / E-405)
and horizontal tables (signal current vs. temperature) are not split, because
single rows lose their meaning.

## Page header removed, page number kept
The repeated header adds noise to every chunk; the page number is needed for
citations and is stored in metadata.

## Embeddings via Ollama (qwen3-embedding:0.6b)
Already part of the stack, good quality for English, and no torch dependency in
the Docker image.
Rejected for now: sentence-transformers with BAAI/bge-base-en-v1.5.

## Hybrid retrieval (BM25 + dense, Reciprocal Rank Fusion)
Dense embeddings do not reliably distinguish exact codes such as E-403 and E-404;
BM25 matches them exactly.

## English only
Documents, queries and answers are in English, which keeps models and evaluation simple.
