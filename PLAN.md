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

Layout (font size, PyMuPDF):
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
- text lines outside tables: text, font size, bold flag (first span)
- tables as lists of rows (first row = column names), multi-line cells joined

"Page X of 3" lines are removed. Text inside tables is not repeated as lines.
A script prints pages, lines and tables per document.

Acceptance (tests/test_extract.py):
- no line contains "Page X of 3"
- every document has pages 1–3
- "1 Introduction" (sensor_manual.pdf) has size 12 and is bold
- table counts per page match the PDF; page 2 of error_codes.pdf has 3 tables
  (E-101/E-102, E-301 to E-405, comparison E-403/E-404/E-405)
- the comparison table header is ["Aspect", "E-403", "E-404", "E-405"]

## Step 2 – Chunking (app/rag/chunking.py)
- One numbered section per chunk ("5", "5.2", "4.2 ..."), detected from font size,
  bold flag and the pattern ^\d+(\.\d+)*\s. Numbered procedure steps are not headings.
- Sections above ~400 tokens are split at steps or paragraphs; the heading is repeated.
- Tables are rendered as Markdown inside their section chunk. Entity tables (first
  column with IDs such as E-\d{3} or S\d, at least 3 rows) additionally get one chunk
  per row with column names, e.g.
  "Code: E-405 | Triggering condition: ... | Priority: Critical".
- Each log line and support message in "Example support logs" is a separate chunk.
- Embedded text starts with a context header, e.g.
  "Error Code Reference > 5.2 Temperature and cooling errors".
- Metadata: source file, document title, section number, section title, page,
  chunk type (section / table_row / log), error codes, sensor IDs.

Acceptance: the restart-limit table is in the chunk of Troubleshooting 4.2; the
comparison table is complete in one chunk; the E-405 row chunk contains
"Priority: Critical" and the column names; every chunk has a page.

## Step 3 – Indexing (app/rag/index.py)
- Ollama embeddings; model name and URL from environment variables
  (default qwen3-embedding:0.6b).
- Normalised vectors, cosine distance, collection name includes the model name.

## Step 4 – Retrieval (app/rag/retrieve.py)
- Dense search, then BM25 (rank_bm25) fused with Reciprocal Rank Fusion (k=60).
- Tokenizer keeps "E-404" and "S3" as single tokens.
- Chunks containing an error code named in the query are always among the candidates.
- Optional query instruction for qwen3-embedding (configurable).

## Step 5 – Answer generation and evaluation (app/rag/answer.py)
- The LLM (OLLAMA_MODEL) answers only from retrieved chunks.
- Sources (document, page, section) come from metadata.
- "Not found" answer when the context lacks the information.
- Evaluation set of 15–20 questions with expected document and page; hit@5 and MRR.

## Step 6 – Triage
- Priority (routine / critical) from the Error Code Reference.
- Result: code, priority, proposed solution, sources; for critical errors the
  escalation (report to the shift supervisor within 15 minutes).

## Step 7 – Integration
- app/rag/ connected to app/api.py; response format compatible with the n8n workflow.
- Old RAG modules removed.

## Step 8 – Delivery
- All tests pass, clean `docker compose up`, README with setup and design decisions.
