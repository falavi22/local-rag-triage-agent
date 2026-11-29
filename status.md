# Status

Last updated: 2026-11-29

## Current version (v1-submittable)
- Works end to end: FastAPI POST /query and /triage, n8n workflow, docker compose,
  Ollama (LLM name configurable via OLLAMA_MODEL)
- Weak point: the RAG part. Fixed-size chunks (900 characters), and a lot of
  post-processing (app/rag_answer.py, app/triage_evidence.py, app/recurrence.py)
  that tries to repair weak retrieval with regexes.

## Decision
Rebuild the RAG part from scratch, step by step, with the new documents in
documents/ (header removed, page numbers kept). Keep the shell: FastAPI (app/api.py), n8n workflow, Dockerfile,
compose.yaml. The API response format stays compatible, so n8n keeps working.

## Steps
1. Extraction: PDF → clean text per page (page number in metadata)
2. Chunking: one numbered section per chunk, tables, log lines, metadata
3. Indexing: embeddings with Ollama, ChromaDB
4. Retrieval: dense search, then hybrid (BM25 + RRF)
5. Answer: LLM answers only from retrieved chunks, sources from metadata,
   clear "not found"
6. Triage: Routine / Critical from the Error Code Reference
7. Connect to app/api.py and n8n, remove old RAG modules
8. Tests, README, clean `docker compose up`, demo rehearsal

## In progress
- Step 1

## Open questions
- (none)
