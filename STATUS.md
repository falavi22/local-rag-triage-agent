# Status

Last updated: 2026-12-01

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
| 5 | Answer generation and evaluation | done |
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

### Step 5 – Answer generation and evaluation
- app/rag/answer.py: `answer_question` (Ollama /api/chat, JSON schema, think off,
  temperature 0, num_ctx 8192); citations from the metadata of the excerpts the
  LLM cites; "not found" by fixed rules (nothing retrieved, unknown error code)
  or the LLM's found=false; log chunks excluded. Script `python -m app.rag.answer`.
- app/rag/evaluate.py, app/rag/review.py: retrieval metrics (Hit/Recall@1/3/5/10,
  MRR) for four configurations; answer run with key facts, number check,
  direction flag and eval/review.md for the manual review; `summary` writes
  eval/results.md.
- eval/questions.json: frozen set of 23 questions (19 answerable, 4 not
  answerable) with required items and key facts.
- Defaults from the evaluation: hybrid on, query instruction off, log chunks
  excluded, code-named sections first, top_k 9 (REASONING.md).
- First answer run (top_k 6, comparison 9): key facts missing in 9/19 at 6 and
  7/19 at 9; q01 correct only at 9.
- Answer run at top_k 9 (5 min), in eval/review.md: not found 4/4 correct;
  answerable answered 18/19 (q23 "not found", known limitation); key facts
  missing in 6/19 (q02, q05, q14, q21, q22, q23); numbers with units: 33
  supported by the cited excerpts, 3 taken from the question, 0 unsupported.
- Manual review of eval/review.md (method in REASONING.md, notes in
  eval/review_notes.md), summary in eval/results.md: correct 19 yes / 2 partial /
  2 no, complete 15 / 6 / 2, faithful 15 / 7 / 1 (of 23). Wrong: q21 (dangerous
  comparison) and q22 (Routine error called urgent). Five error patterns are
  recorded under "Open questions".
- Tests: 228 passed with Ollama (212 fast, 16 integration).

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
- Step 8: held-out evaluation set. A fresh agent session that reads only the
  three PDFs writes 8 to 10 questions for randomly selected sections (fixed
  seed), with required items in the same format as eval/questions.json. The
  system is evaluated on it without tuning, to check that the Step 5 choices
  were not fitted to the frozen set.
- Step 8: review CLAUDE.md before delivery. Remove outdated pitfalls (e.g. the
  old RAG modules after Step 7), merge duplicates, and keep it short.
- Step 6: read the priority for a code directly from the Error Code Reference row
  via metadata (error_codes, source, chunk_type table_row) instead of relying on
  its retrieval rank.
- Step 8: top_k stays 9. The manual review found no error caused by 9 excerpts
  (q20 correct and complete at 9 in the reviewed run); the open problems are the
  patterns below. Re-check with the held-out set.
- Step 6: threshold checks are done in Python, never by the LLM: compare value,
  unit and duration from the message against the sensor table (warning
  threshold, critical limit, duration). If the message gives no duration, the
  answer states the condition (e.g. "critical if it lasts more than 10 s") and
  recommends the safe action. Found in Step 5: for "8 mm/s for about 20 seconds"
  (q21) the LLM said 8 mm/s is below 7.1 mm/s and that the belt may keep running.
- Step 8: answers are not fully reproducible. At temperature 0 the same
  question with the same excerpts gave different answers inside the evaluation
  run and in separate calls (q20: "reference measurement" present in one, missing
  in the other); three separate calls were identical. The output seems to
  depend on the requests Ollama processed before (cause not verified). A fixed
  seed is now set in the Ollama options (LLM_SEED in app/rag/answer.py); whether
  it removes the variation is not verified; the two Step 8 runs check it.
- Step 8: the final evaluation runs twice and both results are reported (answers
  vary between runs, see the Step 5 item above).
- Step 6: the required handling for a priority (e.g. "within 24 hours" for
  Routine, "within 15 minutes" for Critical) is read at index time from the
  Error Code Reference priority table (columns Priority / Required handling)
  and stored with its source (document, page, section). The triage uses this
  stored value, never a hard-coded number, so a changed document changes the
  answer after re-indexing.
- Possible next step (out of scope for this rebuild): a general mechanism that
  extracts rules (thresholds, deadlines, required handling) from all documents.
- Error patterns from the Step 5 manual review (eval/review_notes.md):
  1. Step 6: number comparison by the LLM is unreliable (q21). Fix: threshold
     checks in Python (item above).
  2. Step 6: priority handling is stated inconsistently (q22: a Routine error
     called urgent). Fix: handling time read from the priority table by code
     (item above).
  3. Step 6: citations are incomplete; answers use excerpts they do not cite
     (q14, q15, q20). Candidates: cite every excerpt that supports a sentence,
     or cite all passed excerpts. Decide before the API response in Step 7.
  4. Step 6: safety steps at the start of procedures are often dropped (q01
     lockout/tagout before checking relays, q02, q05). Candidate: a prompt
     instruction to always include safety precautions and "do not" steps from
     the procedure.
  5. Step 6: small distortions of conditional instructions (q05: sensor replaced
     when the current is out of range; q15: reporting presented as a condition
     for restoring power). No fix yet; check whether the changes for 3 and 4
     reduce them, and measure on the held-out set in Step 8.
- Step 8: the README states the review method honestly (REASONING.md, "Manual
  answer review"): LLM-assisted, by models of other families, spot-checked by
  the user.
- Review analysis (Step 5): most failures are in generation, not retrieval
  (q01, q02, q05, q15: the right section was retrieved, but the LLM dropped or
  distorted steps). A larger model is not available on this server. For Step 6:
  1. Step 6: when the error code is known, the answer includes the full
     procedure steps of the code-named section verbatim, with source; the LLM
     only writes a short summary.
  2. Step 6: the code comes from the message; if there is none, from a retrieved
     quick-reference row (symptom to code) or from a Python threshold check
     against the sensor table.
  3. Step 6: if no code is found, documented_priority is "unknown", not
     "critical" (REASONING.md, "Unknown error codes"). Step 7: the n8n workflow
     routes "unknown" to a separate manual-review branch, labelled
     "unclassified", that notifies a person immediately. This third route is a
     deliberate addition to the task's routine/critical decision.
  4. Step 6: after Step 6, rerun the same 23-question evaluation and report the
     results before and after.
