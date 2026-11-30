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
- Tokenizer keeps "E-404" and "S3" as single tokens.
- Sensor IDs may only boost results, never act as a hard filter: some codes apply
  to any or all sensors (E-101, E-102) and have no sensor IDs in their metadata.
- Chunks containing an error code named in the query are always among the candidates.
- Optional query instruction for qwen3-embedding (configurable).

## Step 5 – Answer generation and evaluation (app/rag/answer.py)
- The LLM (OLLAMA_MODEL) answers only from retrieved chunks.
- Sources (document, page, section) come from metadata.
- "Not found" answer when the context lacks the information.
- Evaluation set of 15–20 questions with expected document and page; hit@5 and MRR.

## Step 6 – Triage
- The error code is extracted from the incoming message (pattern E-\d{3}).
- Priority (routine / critical) is read from the Error Code Reference entry for
  that code, found through retrieval (no hard-coded table). The LLM does not
  decide the priority.
- The proposed solution is generated by the LLM from retrieved chunks
  (Troubleshooting Guide procedures), with sources.
- Unknown cases (no error code, or a code not found in the documentation):
  priority critical, reason "not documented – manual review required".
- Result: code, priority, reason, proposed solution, sources; for critical errors
  the escalation (report to the shift supervisor within 15 minutes).

## Step 7 – Integration
- app/rag/ connected to app/api.py; response format compatible with the n8n workflow.
- Old RAG modules removed.

## Step 8 – Delivery
- All tests pass, clean `docker compose up`, README with setup and design decisions.
