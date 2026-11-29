# Reasoning – engineering decisions

Format: decision – why – alternatives considered.

## 2026-11-29

**Structure-aware chunking (one numbered section = one chunk)**
Why: the documents are well structured; fixed-size chunks would cut procedures
and tables in half (e.g. E-404 steps separated from their restart limits).
Alternative: fixed-size chunks with overlap – rejected.

**Tables: kept with their section; extra row chunks only for entity tables**
Why: a row is only meaningful alone when it describes one entity (one error code,
one sensor). Comparison tables (E-403 vs E-404 vs E-405) and horizontal tables
(signal current vs temperature) lose their meaning when split.

**Page header removed, page number kept**
Why: the repeated header adds noise to every chunk; the page number is needed for
citations and is stored in metadata.

**Embeddings stay on Ollama (qwen3-embedding:0.6b)**
Why: already part of the stack, good quality for English, and avoids adding
torch to the Docker image (several GB).
Alternative: sentence-transformers with BAAI/bge-base-en-v1.5 – rejected for now.

**Hybrid retrieval: BM25 + dense, fused with RRF**
Why: embeddings are weak at exact codes (E-403 vs E-404); BM25 matches them exactly.

**English only**
Why: scope of the task; keeps models and evaluation simple.
