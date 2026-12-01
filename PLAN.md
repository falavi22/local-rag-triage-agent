# Plan

New RAG code lives in app/rag/. Steps are implemented one at a time
(current step: see STATUS.md).

## Documents (documents/)
Fictional technical documentation of the industrial furnace "ThermoLine TL-300",
three pages each:
- sensor_manual.pdf – Sensor Manual (NW-TL300-SM)
- error_codes.pdf – Error Code Reference (NW-TL300-EC)
- troubleshooting.pdf – Troubleshooting Guide (NW-TL300-TG)

Page headers are removed; each page ends with "Page X of 3".

Observed layout (font size, PyMuPDF). The code must not rely on these fixed values;
see Step 2.
| Size | Meaning |
|---|---|
| 15 bold | document title |
| 12 bold | section heading, e.g. "1 Introduction" |
| 9.6, first span bold | subsection; heading starts the paragraph, e.g. "1.1 Scope. ..." |
| 9.6 regular | body text |
| 8.7 | table content |
| 8 | "Page X of 3" |

## Step 1 – Extraction (app/rag/extract.py)
Output per page (dataclasses with type hints):
- page number (1-based)
- text lines outside tables: text, font size (span with the most characters;
  list markers "•" and "1." have a different size), bold flag (first span),
  y0 (top of the line)
- tables as lists of rows (first row = column names), multi-line cells joined,
  y0 (top of the table)
- lines and tables sorted by y0 (reading order); y0 lets Step 2 place each table
  in its section

Footer lines ("Page <n> of <m>", any numbers) are removed. Text inside tables is
not repeated as lines. A script prints pages, lines and tables per document:
`python -m app.rag.extract [documents_dir]` (default "documents").

Acceptance (tests/test_extract.py):
- no line contains "Page X of 3"
- every document has pages 1–3
- "1 Introduction" (sensor_manual.pdf) has size 12 and is bold
- table counts per page match the PDF; page 2 of error_codes.pdf has 3 tables
  (E-101/E-102, E-301 to E-405, comparison E-403/E-404/E-405)
- the comparison table header is ["Aspect", "E-403", "E-404", "E-405"]

## Step 2 – Chunking (app/rag/chunking.py)
- One numbered section per chunk ("5", "5.2", "4.2 ..."). Headings are detected by
  the numbering pattern ^\d+(\.\d+)*\s at the start of a line, confirmed by
  typography relative to the body text of the document (larger or bold), not by
  fixed font sizes. Numbered procedure steps ("1. ...") are not headings.
  The section title ends at the first ". " ("1.1 Scope. This ..." -> "Scope").
  A heading that only introduces its subsections gets no chunk of its own.
- Front matter (title block, revision line, "Synthetic documentation" box) is not
  chunked; the document title is stored as metadata.
- Sections above ~400 tokens (context header included) are split at steps or
  paragraphs; the heading is repeated. A paragraph that is too long on its own is
  split at sentence boundaries; a table that is too long is split by rows, with the
  header row repeated in every part. A single sentence or row is never cut; if it
  exceeds the limit on its own, it stays whole and is reported (script output and
  a logging warning). No overlap between chunks. This is a safety limit; the actual chunk size distribution (largest
  chunk, median) is measured and recorded in REASONING.md.
- Tables are rendered as Markdown inside their section chunk. Entity tables (first
  column contains IDs such as E-\d{3} or S\d, any number of rows) additionally get
  one chunk per row with column names, e.g.
  "Code: E-405 | Triggering condition: ... | Priority: Critical".
- Each log line and support message in "Example support logs" is a separate chunk
  (chunk type log); the section gets no additional section chunk.
- Embedded text starts with a context header including the parent section, e.g.
  "Error Code Reference > 5 Error definitions > 5.2 Temperature and cooling errors".
- Metadata: source file, document title, section number, section title, page,
  chunk type (section / table_row / log), error codes, sensor IDs ("S3",
  "sensor=3" and "Sensor 3" all give S3), revision and revision date (parsed from
  the front matter line "Revision 3.2, 2026-10-12"; empty if missing; system use
  only, citations stay file, page and section).
- Chunk IDs are deterministic: "<source>:<section number>:<chunk type>:<index>".
- The script `python -m app.rag.chunking [documents_dir]` prints all chunks, all
  detected section titles per document and the chunk size distribution.

Acceptance: the restart-limit table is in the chunk of Troubleshooting 4.2; the
comparison table is complete in one chunk; the E-405 row chunk contains
"Priority: Critical" and the column names; every chunk has a page.

## Step 3 – Indexing (app/rag/index.py)
- Ollama embeddings; model name and URL from environment variables
  (default qwen3-embedding:0.6b).
- Documents directory from the environment variable DOCUMENTS_DIR (indexing runs
  in Docker); Step 1 takes it as a command-line argument.
- Normalised vectors, cosine distance, collection name includes the model name.

## Step 4 – Retrieval (app/rag/retrieve.py)
- Dense search, then BM25 (rank_bm25) fused with Reciprocal Rank Fusion (k=60).
  Candidates: dense top 20, BM25 top 20 and the chunks below; default top_k = 5.
- Tokenizer keeps "E-404" and "S3" as single tokens (generally: letters and digits
  joined by "-" or "." stay one token, e.g. "TL300-TG", "3.6"); it splits at "=",
  so "code=E-404" in log lines gives "e-404".
- Sensor IDs may only boost results, never act as a hard filter: some codes apply
  to any or all sensors (E-101, E-102) and have no sensor IDs in their metadata.
  Implemented as a shared BM25 token only ("S3", "Sensor 3", "sensor=3" -> "s3"),
  no extra boost.
- Chunks containing an error code named in the query are always among the candidates.
- Error codes in queries are normalised ("E404", "e-404", "E 404" -> "E-404") for
  embedding, BM25 tokens and the forced candidates.
- Optional query instruction for qwen3-embedding (EMBEDDING_QUERY_INSTRUCTION;
  empty turns it off). Hybrid search can be switched off (dense only).
- `exclude_types` lets later steps leave out chunk types (e.g. log).
- Ollama integration tests carry the pytest marker "integration"; the fast suite
  runs with `pytest -m "not integration"`.

## Step 5 – Answer generation and evaluation (app/rag/answer.py)
- The LLM (OLLAMA_MODEL) answers only from retrieved chunks.
- Sources (document, page, section) come from metadata.
- "Not found" answer when the context lacks the information.
- Evaluation set of 15–20 questions with expected document and page; hit@5 and MRR.
- The evaluation compares four configurations on the same question set: dense
  only, dense with query instruction, hybrid without instruction, hybrid with
  instruction. The defaults for EMBEDDING_QUERY_INSTRUCTION and for hybrid search
  are chosen from these results, and the numbers are recorded in REASONING.md.
  Features that do not improve the results are switched off by default but stay
  configurable.
- Each question lists all required items as (document, section), not chunk IDs,
  so the set stays valid if chunking changes. A required item may have an
  optional must_contain field with one or two short exact strings (e.g. "E-404"),
  used only where a section covers several entities (error-code or sensor
  tables). The item counts as found only if a retrieved chunk from that section
  contains them (case-insensitive substring check; no semantic matching, no LLM
  judge).
- Report Hit@1/3/5/10, Recall@1/3/5/10 and MRR from the same rankings.
- Choose the default top_k mainly from Recall@K and the LLM context budget,
  keeping in mind that some questions need two items (e.g. the E-404 row and
  Troubleshooting 4.2). Record the numbers and the choice in REASONING.md.

## Step 6 – Triage
- The error code is extracted from the incoming message (pattern E-\d{3}).
- Priority (routine / critical) is read from the Error Code Reference entry for
  that code, found through retrieval (no hard-coded table). The LLM does not
  decide the priority.
- The proposed solution is generated by the LLM from retrieved chunks
  (Troubleshooting Guide procedures), with sources.
- Unknown cases (no documented code from the message, a quick-reference row or a
  threshold check): documented_priority "unknown", reason "not documented –
  manual review required". In Step 7 the n8n workflow routes them to a separate
  manual-review branch ("unclassified") that notifies a person immediately.
- Result: code, priority, reason, proposed solution, sources; for critical errors
  the escalation (report to the shift supervisor within 15 minutes).

## Step 7 – Integration
- app/rag/ connected to app/api.py; response format compatible with the n8n workflow.
- Old RAG modules removed.

## Step 8 – Delivery
- All tests pass, clean `docker compose up`, README with setup and design decisions.
