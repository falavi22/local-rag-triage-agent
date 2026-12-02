# Status

Last updated: 2026-12-02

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
| 6 | Triage | done |
| 7 | Integration (API, n8n), removal of old RAG modules | done |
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

### Step 6 – Triage
- app/rag/rules.py: documented rules parsed from the indexed chunks, each with its
  source: priority per code (Error Code Reference 3), required handling per
  priority (2.1), procedure per code (code-named Troubleshooting section),
  symptom table (Troubleshooting 2), sensor limits (Sensor Manual 5.1),
  triggering conditions with durations (Error Code Reference 5.x).
- app/rag/triage.py: code from the message, else threshold check in Python, else
  strict quick-reference match; no code -> documented priority "unknown".
  Separate fields (codes, code source, priority, reason, handling, threshold
  result, summary, procedures, sources); text output: key facts, LLM summary,
  procedure verbatim with source. Script `python -m app.rag.triage "message"`.
- app/rag/answer.py (/query answers): prompt asks for every safety precaution
  and "do not" step; citations add the first uncited excerpt that contains a
  number or code of the answer not covered by the cited ones.
- app/rag/units.py: number-with-unit parsing shared by review and triage;
  `values_with_relations` keeps a comparison word before a value ("below 15
  m³/h" -> "< 15").
- Evaluation: `python -m app.rag.evaluate triage` (eval/review_triage.md);
  `answers` and `summary` take `--review`; /query rerun in eval/review_step6.md
  (started from the Step 5 ratings; 12 changed answers marked for review).
- Code detection on the frozen set: q05, q20 -> E-405 and q22 -> E-601 (quick
  reference); q06 -> E-301 and q21 -> E-502 (threshold); questions without a
  code (q07, q10–q13, q17–q19, q23) -> unknown.
- Before/after (automated checks, 19 answerable / 4 unanswerable):

  | run | not found 4/4 | answered | key facts missing | numbers unsupported |
  |---|---|---|---|---|
  | Step 5 /query | 4/4 | 18/19 | 6 (q02, q05, q14, q21, q22, q23) | 0 |
  | Step 6 /query, run 1 | 4/4 | 18/19 | 6 (q01, q04, q05, q14, q22, q23) | 0 |
  | Step 6 /query, run 2 | 4/4 | 18/19 | 7 (run 1 plus q20) | 0 |
  | Step 6 triage, with guard | 4/4 | 18/19 | 3 (q12, q14, q23) | 0 |

  The two /query runs use the same code; q20 differs between them (run-to-run
  variation, Step 8 item).

- Summary guard (REASONING.md): in the first triage run the q22 summary said
  "Yes, this is urgent" for a Routine error. With the guard it is replaced by the
  template (logged); no other summary was replaced. q21 is correct in triage
  (E-502 from the threshold check, "You cannot keep running the belt").
- q01 "Critical" is checked through the triage; the /query integration test
  keeps q08, q13 and q15 (known limitation: /query answers may omit the
  priority).
- Review files: eval/review_triage.md (23 rows) and eval/review_step6.md (12
  changed rows marked), regenerated after the guard.
- Triage review 1 done (eval/review_triage.md, 23/23; merged from two
  independent LLM-assisted reviews, Claude and ChatGPT, stricter rating per
  cell; method, agreement and reasons in eval/review_triage_notes.md), summary
  in eval/results_triage.md (Step 5 /query results in eval/results.md
  unchanged):

  | column | yes | no | partial |
  |---|---|---|---|
  | correct | 15 | 2 (q14, q23) | 6 (q01, q02, q05, q06, q09, q15) |
  | complete | 19 | 1 (q23) | 3 (q12, q14, q15) |
  | faithful | 17 | 1 (q14) | 5 (q01, q02, q05, q06, q15) |

  Compared with Step 5 /query: q21 and q22 are now correct; q14 is wrong (the
  summary confirms that a low supply voltage causes E-405; the documents link it
  to E-101; per the user the claim is true per Error Code Reference 6, which the
  summary does not cite: Step 8 known limitation).
- Fixes after review 1:
  - Threshold parser (q06): "below 15 m³/h" stays "< 15" and the text shows
    "S4 < 15 m³/h"; a bound reaches a limit only if every value within it does.
    A threshold code without a reported duration is marked conditional ("not
    confirmed, handled as a precaution"; field code_conditional, priority shown
    as precautionary).
  - Narrow summary: the LLM answers only the question in one or two sentences
    and does not retell the procedure; guard and template kept.
  - Several codes (q09): priority per code (field code_priorities) and required
    handling per priority; the highest priority is only the routing priority
    (routing_priority).
  - Automatic metrics in eval/metrics_triage.md with the run configuration at
    the top (REASONING.md, "Step 6: automatic triage metrics").
- Already in place before these fixes (not added again): summary guard with
  template fallback and the summary_replaced field; routing on the highest
  priority; the E-999 unit test (documented priority "unknown", no LLM call);
  the Step 7 item for the manual-review route; LLM_SEED.
- eval/review_step6.md checked against the current code: /query code
  (answer.py, units.py, review.py) unchanged since the file was written; answer
  hashes, key facts and direction flags recomputed without a mismatch. Not
  regenerated, since a rerun would only add run-to-run variation. The fixes above
  do not touch /query.
- Triage run 2 (after the fixes; qwen3:1.7b, qwen3-embedding:0.6b, top_k 9,
  num_ctx 8192, seed 42), eval/metrics_triage.md:

  | metric | whole output | summary only |
  |---|---|---|
  | key facts present (answerable) | 29/32 | 18/32 |
  | answers with all key facts | 16/19 | 8/19 |
  | unsupported numbers | 0 | 0 |

  Guard fallbacks: 2/18 (q21: "Yes, you can continue operating the belt", a
  correct catch; q22, not replaced in a separate call with the same code).
  Automated checks unchanged (4/4 not found, 18/19 answered, key facts missing
  in q12, q14, q23). 12 rows changed and are marked for review in
  eval/review_triage.md (q01–q06, q09, q12, q14, q15, q20, q21).
  Seen in the changed summaries, for the review: q05 and q06 still retell
  procedure steps (q06: "if the airflow is still below 15 m³/h, report", a
  distorted condition); q15 cites "Section 4.3" (the procedure is 4.4); q20 says
  "the temperature at S3 is 60 °C or higher", which the documents do not state
  (the temperature is unknown under E-405).
- Review round 2 (two independent LLM-assisted reviews, Claude and ChatGPT,
  stricter rating per cell; eval/review_round2_notes.md,
  eval/review_round2_notes_chatgpt.md; REASONING.md "Step 6 review"):
  triage 18/3/2 correct, 19/3/1 complete, 19/3/1 faithful, 17 of 23 all yes
  (eval/results_triage.md); /query rerun 19/2/2, 12/7/4, 19/3/1, 11 of 23
  (eval/results_step6.md). Agreement 22 of 23 (triage) and 19 of 23 (/query).
  Not directly comparable (different outputs). Fixed by the Step 6 changes:
  q01, q02, q05, q09, q21 (guard). Remaining triage issues q06, q15, q20 are
  known limitations of the small model (REASONING.md); q12, q14, q23 as before.
  Round-1 counts are in git history (commit c38fd9e, eval/results_triage.md).
- Finding in the /query rerun: q03, q04, q22 ended with ":" and the announced
  steps were missing. Cause: the "answer" string of the complete JSON reply
  itself ended with ":". Fix: "steps" array in the JSON schema, rendered as a
  numbered list below the answer (REASONING.md, "Step 6: steps array").
  Rerun eval/review_step6_steps.md (automatic checks only, no manual review):
  q03, q04, q22 complete; 4/4 not found, 18/19 answered, key facts missing
  6/19, 0 unsupported numbers. Steps sometimes appear twice (q03, q22): known
  limitation. A triage check run after the change: no summary contains steps,
  guard fallback 1/18 (q21), key facts 30/32 (output) and 21/32 (summary).
- Tests: 326 passed with Ollama (306 fast, 20 integration).
- Mistake during implementation: tests/test_triage.py (v1 tests) was
  overwritten by the new tests and restored from git at once; the new tests
  are in tests/test_rag_triage.py.

### Step 7 – Integration (done)
Decisions (approved by the user):
- n8n calls only POST /query, as the task asks. /query returns the triage facts
  as separate fields next to the answer (error codes, routing_priority,
  required handling, procedures, sources). n8n routes on routing_priority
  only, never on the answer text: Routine only when the documents say Routine;
  everything else (Critical aside), including unknown codes and any API error,
  goes to manual review (Switch fallback).
- /query runs the Python code detection first. With a code: the triage output.
  Without a code (documentation question): the /query answer (Step 5 prompt)
  with routing_priority "unknown" and code_source "none"; through n8n such a
  question goes to manual review (stated in the README).
- /triage is removed. Old modules and v1 tests are deleted (app/rag_answer.py,
  app/rag_answer.py.bak, app/triage_agent.py, app/triage_evidence.py,
  app/recurrence.py, app/chunking.py, app/extract_pdf.py, app/hybrid_search.py,
  app/index_documents.py, app/search_documents.py, tests/test_triage.py,
  tests/test_repeat_escalation.py). The v1 recurrence rule ("three times within
  one day") is not in the new documents.
- Workflow: keep the v1 shape (Webhook, HTTP Request to /query, Switch with
  Routine, Critical and Fallback, per branch fields, email, result) in
  n8n/triage-workflow.portable.json; the data table is dropped. Each branch
  builds its fields, sends the email through Mailpit, records the email result
  as notification_status and ends in Respond to Webhook (route,
  workflow_status, notification_status, API result). An HTTP Request error goes
  to the manual-review branch. Descriptive node names; no external SMTP and no
  personal addresses.
- n8n/triage-workflow.json (editor export, untracked and gitignored; only on
  the local branch backup-before-cleanup) is moved out of the repository.
- Notifications are local only: Mailpit (pinned image) as SMTP catcher; its web
  UI port is configurable (MAILPIT_PORT, default 8025) like RAG_PORT and
  N8N_PORT. README: "Port conflicts" section and where results can be seen
  (webhook response, Mailpit inbox, n8n execution history).
- compose: ollama-init pulls EMBEDDING_MODEL; rag-index runs app.rag.index; the
  API gets the app.rag environment variables.
Order: API and its tests first, then compose, then the workflow, then the
end-to-end check by the user (Docker is not accessible to the agent).

Progress:
- API done: app/api.py rewritten on app.rag (POST /query, GET /health; /triage
  removed); Pydantic request and response models; pipeline built on the first
  request. app/rag/triage.py: procedures keyed by code; `found` and
  `answer_text()` shared by the API and the evaluation; messages without a code
  and without a threshold result use the /query prompt (REASONING.md, "Step 7:
  one endpoint").
- tests/test_api.py: 17 tests with a fake pipeline (critical, routine, several
  codes, conditional threshold code, documentation question, E-999, top_k,
  422, 503, 500, /triage removed) and 4 integration tests with Ollama (q01
  Critical, q22 Routine, q16 E-999 unknown, q07 unknown). Priorities are
  checked on routing_priority.
- Old modules and v1 tests deleted (list above). The Dockerfile default command
  starts the API (was app/extract_pdf.py); compose.yaml (rag-index) still
  refers to the old indexer until the compose stage.
- Compose done (not yet run; Docker is not accessible to the agent):
  ollama-init pulls EMBEDDING_MODEL and OLLAMA_MODEL; rag-index runs
  app.rag.index; rag-index and the API get the app.rag settings from one
  shared block (models from .env with defaults; Ollama URL and paths fixed for
  the container); new service mailpit (axllent/mailpit:v1.33.1, web UI on
  MAILPIT_PORT, default 8025; SMTP only inside the network); n8n waits for
  mailpit. .env.example has MAILPIT_PORT. README: "Port conflicts".
  Local only: compose.override.yaml publishes Ollama on OLLAMA_PORT (default
  11434).
- tests/test_compose.py: 8 static tests (new modules, settings per service, no
  fixed model in the pull, every published port configurable, local and in
  .env.example, Mailpit pinned, images pinned, no deleted module referenced).
- Tests: 336 passed (312 fast, 24 integration with Ollama).
- requirements.txt: langchain-text-splitters removed (only the deleted
  app/chunking.py used it); requirements-dev.txt: PyYAML (tests/test_compose.py).
- Workflow done (not yet run): n8n/triage-workflow.portable.json rebuilt in
  the v1 shape without the data table (16 nodes with descriptive names): HTTP
  request to /query (error output to manual review), Switch on
  routing_priority (fallback = manual review), per branch Prepare ->
  Email (Mailpit) -> Mark email sent / failed -> Respond with route and result.
  n8n/mailpit-smtp-credential.json; n8n/start-n8n.sh imports credential and
  workflow on every start. The editor export n8n/triage-workflow.json was moved
  out of the repository to /home/frz/n8n-exports/.
- tests/test_workflow.py: 12 static tests (URL and body, error output, Switch
  rules and fallback, each branch emails and records the result, every path
  ends in the response, no data table, descriptive names, local addresses and
  credential, start script, expressions valid JavaScript).
- README: sending a message, routing table (documentation questions go to
  manual review), where results can be seen (webhook response, Mailpit inbox,
  n8n execution history).
- Value check (wrong answer found in Step 7: "E-404 at sensor 3, temperature
  200 °C"): for a code from the message with a measurable condition and an
  exact value for its sensor, the threshold check runs on the value; a Critical
  code from the value is added and routes Critical (E-403 at 360 °C -> E-403
  and E-404), other mismatches send a Routine code to manual review, Critical
  stays Critical; "Value check" key fact, API field value_check, template
  summary (REASONING.md, "Step 7: value check"). documented_priority renamed
  routing_priority (API, workflow Switch, tests, docs); new routing_reason;
  priority_per_code stays documented. Tests: value check for five codes,
  routing reasons, unchanged priority per code, API fields.
- Audit of the triage rules in REASONING.md (38 items: general, document
  conventions, specific); follow-up: missing type hints added, neutral summary
  prompt, punctuation symptoms generalised (tests), fixed unit list recorded as
  a known limitation.
- End-to-end check by the user (2026-12-02), passed: fresh n8n and Chroma
  volumes, RAG_PORT=8003 and N8N_PORT=5680. The credential and the workflow
  were imported and published on start. Webhook results: E-404 -> critical;
  calibration symptom -> routine via E-601 (quick reference); E-999 -> manual
  review with "not found" and no LLM call; nominal airflow question -> manual
  review with a correct answer and its source; rag-api-v2 stopped -> manual
  review with workflow_status api_error. All five emails arrived in Mailpit.
- Step 7 done.
- Next: Step 8.

## Open questions
- Step 8, findings from the end-to-end check (2026-12-02), not fixed yet:
  1. Before the final evaluation: the /query answer to the nominal airflow
     question contained two invented steps that are not in the documents. The
     prompt (SYSTEM_PROMPT, app/rag/answer.py) must say to fill "steps" only
     when the excerpts contain a procedure and to leave it empty otherwise.
  2. Remove the n8n attribution footer from the emails.
  3. Omit the "Sources" heading in the emails when there are no sources.
  4. The first line of the manual-review email states only the actual reason:
     the routing reason, or the API error.
  5. The "Required handling" line and the procedure heading appear twice in
     the emails (email header and API answer); fix only if simple.
  6. README: n8n asks for an owner account on the first visit of the editor.
- Step 8: README known limitation: triage summaries of the small model (q05,
  q06 retell steps, q06 distorts a condition, q15 wrong section, q20 states a
  temperature the documents do not give); no further summary tuning
  (REASONING.md, "Known limitation: triage summaries of the small model").
- Step 8: q14 known limitation: the triage summary says a low supply voltage
  can cause E-405; true per Error Code Reference 6, but that section is not
  cited. README.
- Step 8: README known limitation: /query answers may repeat the steps in the
  answer text (q03, q22) and can contradict the priority (q22 "urgent" for a
  Routine error; /query has no guard).
- Step 8: README known limitation: values are read only with the units in
  UNITS (REASONING.md, "Known limitation: fixed unit list").
- Step 8 (question): SYSTEM_PROMPT in app/rag/answer.py (/query answers) still
  says "an industrial furnace"; changing it needs a /query evaluation rerun, so
  it was left as it is.
- Step 8: README known limitation: the value check does not cover E-405,
  E-101, E-102 and E-601, nor values without a sensor ID shared by several
  sensors (REASONING.md, "Known limitation: codes and messages the value check
  cannot cover").
- Step 8: tidy eval/ for delivery: keep the current files (questions, current
  results, metrics, current review files) at the top level; move older rounds
  (Step 5 review and notes, round-1 and round-2 notes) to eval/archive/; merge
  the review notes into one short evaluation summary; add eval/README.md with
  one line per file.
- Step 8: held-out evaluation set. A fresh agent session that reads only the
  three PDFs writes 8 to 10 questions for randomly selected sections (fixed
  seed), with required items in the same format as eval/questions.json. The
  system is evaluated on it without tuning, to check that the Step 5 choices
  were not fitted to the frozen set.
- Step 8: review CLAUDE.md before delivery. Remove outdated pitfalls (e.g. the
  old RAG modules after Step 7), merge duplicates, and keep it short.
- Step 8: top_k stays 9. The manual review found no error caused by 9 excerpts
  (q20 correct and complete at 9 in the reviewed run). Re-check with the
  held-out set.
- Step 8: answers are not fully reproducible. At temperature 0 the same
  question with the same excerpts gave different answers inside the evaluation
  run and in separate calls (q20: "reference measurement" present in one, missing
  in the other); three separate calls were identical. The output seems to
  depend on the requests Ollama processed before (cause not verified). A fixed
  seed is now set in the Ollama options (LLM_SEED in app/rag/answer.py); whether
  it removes the variation is not verified; the two Step 8 runs check it.
- Step 8: rerun the triage evaluation (`python -m app.rag.evaluate triage`)
  together with the final evaluation: since Step 7, messages without a code
  (q07, q10–q13, q17–q19, q23) get the /query answer, so the current
  eval/review_triage.md and eval/metrics_triage.md are outdated for these rows.
- Step 8: the final evaluation runs twice and both results are reported (answers
  vary between runs, see the item above).
- Step 8: small distortions of conditional instructions (Step 5 review pattern
  5: q05, q15) are not fixed in /query answers; in triage the procedure is shown
  verbatim. Measure on the held-out set.
- Step 8: the README states the review method honestly (REASONING.md, "Manual
  answer review"): LLM-assisted, by models of other families, spot-checked by
  the user.
- Step 8: the README lists Troubleshooting 4.5 (checks before normal operation)
  as a known gap (REASONING.md).
- Step 8: the README states that the strict symptom rule favours precision over
  recall (REASONING.md, "Step 6: code detection").
- Possible next step (out of scope for this rebuild): a general mechanism that
  extracts rules (thresholds, deadlines, required handling) from all documents.
- Step 8 (README, future work; not to implement now): verified LLM code
  suggestion for messages without a code. The LLM reads the message and suggests
  a likely error code; RAG retrieves the definition and conditions of that code;
  Python checks what it can check reliably (the code exists in the documents,
  numbers against documented limits); whether the evidence semantically matches
  the message needs an independent check, e.g. a cross-encoder or NLI model, not
  the same LLM confirming its own suggestion (exact method: open question). The
  Routine route is taken only when all checks pass; everything unverified goes
  to manual review. Example: "Sensor 2 has sent no values for 40 seconds" matches
  no quick-reference symptom today ("Sensor does not respond") and goes to
  "unknown". The LLM would suggest E-102; RAG retrieves its definition (Error
  Code Reference 5.1: "No valid Modbus TCP response from a sensor for more than
  30 seconds", Routine); Python confirms that E-102 exists and that 40 s is more
  than 30 s; the independent check decides whether "sent no values" means "no
  valid Modbus TCP response". Only then Routine; otherwise manual review. The
  README states that the current design deliberately puts reliability before
  flexibility (strict rules, unknown cases to manual review). Replaces the
  earlier item "LLM-based symptom matching" (REASONING.md, "Step 6: code
  detection", future work).
