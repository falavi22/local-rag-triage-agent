# Status

Last updated: 2026-11-29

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
| 2 | Chunking | open |
| 3 | Indexing | open |
| 4 | Retrieval | open |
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

## Open questions
- Step 7: REQUIREMENTS.md says the n8n workflow calls `/query` and makes the
  routine/critical decision itself. In v1 it calls `/triage` and the API decides.
  To be resolved in Step 7.
- CLAUDE.md, "Known pitfalls": with PyMuPDF 1.26.4 and the current documents,
  page.find_tables() finds all tables, including E-101/E-102 on page 2 of
  error_codes.pdf (counts verified against the rendered pages). Update or keep
  the note as a general warning?
