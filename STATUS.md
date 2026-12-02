# Status

## Final state
The rebuild (branch `rag-rebuild`) is complete and merged into main
(`--no-ff`). Tag `v1` keeps the earlier version.

| Step | Content | Status |
|---|---|---|
| 1 | Extraction from the PDFs (text, headings, tables) | done |
| 2 | Chunking by document structure | done |
| 3 | Indexing in ChromaDB with Ollama embeddings | done |
| 4 | Hybrid retrieval (dense + BM25, RRF) | done |
| 5 | Answers with sources and "not found"; evaluation | done |
| 6 | Triage: code, priority, procedure from the documents | done |
| 7 | Integration: FastAPI `/query`, docker compose, n8n with Mailpit | done |
| 8 | Fixes from the end-to-end check, final evaluation, documentation | done (one finding open, below) |

## What works
- `docker compose up -d` starts Ollama (models pulled on first start), the
  indexer, the API, Mailpit and n8n; the workflow and its SMTP credential are
  imported on every start. Every setting has a default; ports are configurable.
- `POST /query` answers questions and triages messages: error codes, routing
  priority and reason, priority per code, required handling, value check,
  verbatim procedures, and sources from chunk metadata.
- The n8n workflow routes on `routing_priority`: Routine to the maintenance
  team, Critical to the shift supervisor, everything else and API errors to
  manual review; each route sends an email to Mailpit and answers the webhook.

## How it was verified
- Tests: 374 unit tests and 24 integration tests with Ollama, all passing.
  The workflow is checked statically, and its email texts are rendered with
  Node.js.
- End-to-end check with Docker on fresh volumes and non-default ports: E-404 to
  critical; the calibration symptom to routine (E-601); E-999 to manual review
  with "not found" and no LLM call; a documentation question to manual review
  with a correct, sourced answer; API stopped to manual review with
  workflow_status `api_error`. All five emails arrived in Mailpit.
- Evaluation on 23 frozen questions (`eval/results.md`): automatic metrics from
  the final run, and the manual ratings of two independent LLM-assisted reviews
  from earlier runs.

## Open points
- Done: the Docker check after the Step 8 changes passed (the emails, and the
  evaluation command inside Docker); `rag-rebuild` was merged into main with
  `--no-ff`.
- Step 8: the prompt rule did not stop invented steps in `/query` answers to
  documentation questions (q07, q09, q11, q13 in the final run). Not fixed;
  recorded as a known limitation.
- Known limitations and future work: README.md.
