# Status

Last updated: 2026-11-29

## v1 (tag `v1`)
- End to end: FastAPI `POST /query` and `/triage`, n8n workflow, docker compose,
  Ollama (LLM configurable via OLLAMA_MODEL)
- Limitation: retrieval quality. Fixed-size chunks (900 characters) split sections
  and tables; layout-specific post-processing compensates for it.

## Current work
Rebuild of the RAG part with the documents in documents/. FastAPI, n8n workflow,
Dockerfile and compose.yaml are kept; the API response format stays compatible.

| Step | Content | State |
|---|---|---|
| 1 | Extraction | in progress |
| 2 | Chunking | open |
| 3 | Indexing | open |
| 4 | Retrieval | open |
| 5 | Answer generation and evaluation | open |
| 6 | Triage | open |
| 7 | Integration (API, n8n), removal of old RAG modules | open |
| 8 | Tests, README, `docker compose up` | open |

## Open questions
- none
