# Status

Last updated: 2026-11-30

## v1 (tag `v1`)
- End to end: FastAPI `POST /query` and `/triage`, n8n workflow
  (n8n/triage-workflow.portable.json, imported by n8n/start-n8n.sh), docker compose,
  Ollama (LLM configurable via OLLAMA_MODEL)
- Limitation: retrieval quality. Fixed-size chunks (900 characters) split sections
  and tables; layout-specific post-processing compensates for it.

## Current work
Rebuild of the RAG part with the documents in documents/. FastAPI, n8n workflow,
Dockerfile and compose.yaml are kept; the API response format stays compatible.

| Step | Content | State |
|---|---|---|
| 1 | Extraction | done |
| 2 | Chunking | done |
| 3 | Indexing | done |
| 4 | Retrieval | done |
| 5 | Answer generation and evaluation | open |
| 6 | Triage | open |
| 7 | Integration (API, n8n), removal of old RAG modules | open |
| 8 | Tests, README, `docker compose up` | open |

### Step 1 – Extraction
- app/rag/extract.py: `Line`, `Table`, `Page`, `Document`; `extract_document`,
  `extract_documents`; script `python -m app.rag.extract [documents_dir]`.
- tests/test_extract.py: 23 tests, all pass. Full suite: 45 passed (old tests
  included).
- Table counts per page (sensor_manual 1/2/4, error_codes 3/3/3,
  troubleshooting 1/1/1) counted from the rendered pages; they match the user's
  count and the output of page.find_tables().
- Dev setup: .venv with requirements-dev.txt (requirements.txt + pytest).

### Step 2 – Chunking
- app/rag/chunking.py: `Chunk`; `chunk_document`, `chunk_documents`,
  `section_titles`; script `python -m app.rag.chunking [documents_dir]`.
- 102 chunks: 60 section, 30 table_row, 12 log (9 log lines, 3 support messages).
- Oversized paragraphs are split at sentence boundaries, oversized tables by rows
  (header row repeated); a single sentence or row is never cut, only reported.
  None is oversized in the current documents.
- tests/test_chunking.py: 42 tests, all pass. Full suite: 87 passed.

### Step 3 – Indexing
- app/rag/config.py: settings from EMBEDDING_MODEL, OLLAMA_BASE_URL,
  DOCUMENTS_DIR, CHROMA_DIR (defaults only here; listed in .env.example).
- app/rag/index.py: Ollama /api/embed in batches of 16, L2-normalised vectors,
  ChromaDB collection `chunks_qwen3-embedding_0.6b` with cosine distance; script
  `python -m app.rag.index`.
- Real index built locally (OLLAMA_BASE_URL=http://127.0.0.1:11434,
  CHROMA_DIR=.chroma_local): 102 chunks (60 section, 30 table_row, 12 log),
  dimension 1024, about 47 s.
- tests/test_index.py: 18 unit tests (fake embedder) and 1 integration test with
  Ollama (skipped when unreachable). Full suite with Ollama: 106 passed.
- Local only: compose.override.yaml (untracked) exposes Ollama on
  127.0.0.1:11434; compose.yaml unchanged. The rag-index service still runs the
  old indexer until Step 7.

### Step 4 – Retrieval
- app/rag/retrieve.py: `Retriever` (dense + BM25, RRF k=60, pool of dense top 20,
  BM25 top 20 and all chunks with a query error code), `RetrievedChunk` with
  score, dense rank and BM25 rank; `tokenize`, `normalize_codes`, `format_query`;
  script `python -m app.rag.retrieve "query" [--top-k 5] [--dense-only]`.
- app/rag/config.py: EMBEDDING_QUERY_INSTRUCTION (default task description, empty
  turns it off); added to .env.example.
- Data check before design: every error code occurs in 10–19 chunks; S3 in 35 of
  102 chunks (so no sensor boost); log lines use "key=value"; document IDs such
  as TL300-TG are hyphenated.
- tests/test_retrieve.py: 27 unit tests (fake embedder) and 9 integration tests
  with Ollama (expected chunk in the top 5). tests/conftest.py registers the
  marker "integration"; the Step 3 Ollama test carries it too.
- Full suite with Ollama: 142 passed. Fast suite (`-m "not integration"`): 132
  passed.
- Finding: for the bare query "E-102" the dedicated Troubleshooting section 3.2
  ranks only 8th (dense rank 26); the E-102 overview row is in the top 5. With a
  realistic message ("Sensor not responding, E-102 timeout ...") 3.2 ranks 2nd.

## Open questions
- Step 7: REQUIREMENTS.md says the n8n workflow calls `/query` and makes the
  routine/critical decision itself. In v1 it calls `/triage` and the API decides.
  To be resolved in Step 7.
- Step 7: ollama-init in compose.yaml pulls a fixed embedding model
  (qwen3-embedding:0.6b). It must pull the model from EMBEDDING_MODEL, so the
  embedding model is configurable end to end.
- Step 7: the rag-index service in compose.yaml still runs the old indexer
  (app.index_documents). It must run app.rag.index with the new environment
  variables (EMBEDDING_MODEL, OLLAMA_BASE_URL, DOCUMENTS_DIR, CHROMA_DIR).
- Step 5: check the context window Ollama uses for the LLM (num_ctx). Retrieved
  chunks plus prompt (about 2,500 tokens for 5 chunks) must fit, otherwise the
  context is silently truncated.
- Step 5: qwen3:1.7b has a thinking mode; check whether to disable it for faster
  answers.
- Step 8: review CLAUDE.md before delivery. Remove outdated pitfalls (e.g. the
  old RAG modules after Step 7), merge duplicates, and keep it short.
- Step 5: log chunks contain error codes (12 log chunks), so they are forced
  candidates for code queries. Decide with the evaluation whether to pass
  `exclude_types=["log"]` or down-rank them for solution queries.
- Step 5: bare-code queries ("E-102") rank the dedicated troubleshooting section
  low in dense search (rank 26). Include such queries in the evaluation set.
- Step 5: hybrid search is switched with the `hybrid` parameter of `Retriever`
  (script: --dense-only), not an environment variable. If the evaluation keeps it
  configurable, decide whether it needs an environment variable.
- Step 6: read the priority for a code directly from the Error Code Reference row
  via metadata (error_codes, source, chunk_type table_row) instead of relying on
  its retrieval rank.
