# RAG rebuild plan

The RAG part is rebuilt from scratch in the package app/rag/, one step at a time.
Only the step marked "In progress" in status.md is worked on.

## The documents (documents/)
Three fictional technical PDFs about an industrial furnace "ThermoLine TL-300",
3 pages each:
- sensor_manual.pdf – Sensor Manual (NW-TL300-SM)
- error_codes.pdf – Error Code Reference (NW-TL300-EC)
- troubleshooting.pdf – Troubleshooting Guide (NW-TL300-TG)

The page header and most of the footer are already removed. Each page still has a
"Page X of 3" line. The documents cross-reference each other and contain exact
numbers, similar error codes (E-403 / E-404 / E-405), tables and example log lines.

What the PDFs look like (font size, from PyMuPDF):
- 15 bold: document title
- 12 bold: main section heading, e.g. "1 Introduction"
- 9.6, first span bold: subsection; the heading starts the paragraph,
  e.g. "1.1 Scope. This manual describes ..."
- 9.6 regular: body text
- 8.7: table content
- 8: the "Page X of 3" line

---

## Step 1 – Extraction (app/rag/extract.py)
Goal: turn each PDF into clean, structured page content. No chunking yet.

- For each page return:
  - page number (1-based PDF page index)
  - text lines outside tables, each with: text, font size, is_bold
    (bold = first span is bold)
  - tables, each as a list of rows (first row = column names), with multi-line
    cell text joined by spaces
- Remove the "Page X of 3" line.
- Lines inside a table area must not also appear as text lines (no duplicates).
- Use dataclasses with type hints for the return types.
- Tests (tests/test_extract.py), at minimum:
  - no line contains "Page 1 of 3", "Page 2 of 3" or "Page 3 of 3"
  - every document has pages 1, 2, 3
  - "1 Introduction" in sensor_manual.pdf is detected with size 12 and bold
  - table counts per page match the PDF. Known problem: find_tables() misses the
    E-101/E-102 table on page 2 of error_codes.pdf. Page 2 of error_codes.pdf must
    have 3 tables (E-101/E-102, E-301 to E-405, and the E-403/E-404/E-405
    comparison). Find a robust fix and explain it.
  - the comparison table on page 2 of error_codes.pdf has the header
    ["Aspect", "E-403", "E-404", "E-405"]
- Also add a small script that prints a summary per document: pages, lines, tables.

## Step 2 – Chunking (app/rag/chunking.py)
Do NOT use fixed-size character chunking.
1. Sections: one numbered section = one chunk ("5", "5.2", "4.2 E-404 (...)").
   Detect headings from font size / bold plus a regex like ^\d+(\.\d+)*\s.
   Numbered procedure steps ("1. Measure ...") are not headings.
   If a section exceeds ~400 tokens, split it at steps or paragraphs and repeat the
   heading in each part. No overlap needed.
2. Tables:
   - Default: the table stays inside its section chunk, as a Markdown table.
     Required for procedure tables (restart limits in Troubleshooting 4.2),
     comparison tables (Error Codes 5.3) and horizontal tables (Sensor Manual 5.6).
   - Entity tables (first column has IDs such as E-\d{3} or S\d, at least 3 rows):
     additionally one chunk per row, with column names, e.g.
     "Code: E-405 | Triggering condition: ... | Description: ... | Possible causes: ... | Priority: Critical"
3. Logs: each log line and each support message in "Example support logs" is its own chunk.
4. Context header before the text that gets embedded, e.g.
   "Error Code Reference > 5.2 Temperature and cooling errors".
5. Metadata (scalars only; lists as comma-separated strings): source file, document
   title, section number, section title, page (or page range), chunk type
   (section / table_row / log), error codes mentioned, sensor IDs mentioned.
6. Tests: restart-limit table is inside the chunk of Troubleshooting 4.2; the
   comparison table is complete in one chunk; the E-405 row chunk contains
   "Priority: Critical" and the column names; every chunk has a page.

## Step 3 – Indexing (app/rag/index.py)
- Embeddings with Ollama; model name and Ollama URL from environment variables
  (default qwen3-embedding:0.6b). Normalized vectors, cosine distance in ChromaDB.
- Collection name includes the model name.
- Embedded text: context header + chunk text.

## Step 4 – Retrieval (app/rag/retrieve.py)
- Dense search first. Then BM25 (rank_bm25) with a tokenizer that keeps "E-404" and
  "S3" as single tokens, fused with Reciprocal Rank Fusion (k=60).
- If the question names an error code, chunks containing that exact code must be
  among the candidates.
- Optional query instruction for qwen3-embedding (config on/off), questions only:
  "Instruct: Given a question, retrieve passages from technical manuals that answer the question\nQuery: {question}"

## Step 5 – Answer (app/rag/answer.py)
- The LLM (model from OLLAMA_MODEL) answers only from the retrieved chunks.
- Sources (file, page, section) are built by code from metadata.
- Clear "not found in the documents" answer when the context does not contain the
  information (e.g. "What are the warranty terms for the TL-300?").
- Small evaluation set (JSON, 15–20 questions with expected file and page) and a
  script that reports hit@5 and MRR.

## Step 6 – Triage
- Routine / Critical from the Error Code Reference (priority per error code),
  not from the LLM's opinion.
- Structured result: code, priority, proposed solution, sources, and for Critical
  errors the escalation (report to the shift supervisor within 15 minutes).

## Step 7 – Integration
- Connect app/rag/ to app/api.py. Keep the response format compatible with the
  n8n workflow. Remove the old RAG modules.

## Step 8 – Delivery
- Tests green, clean `docker compose up`, README (setup and reasons for chunking,
  vector database and model choice), demo rehearsal.
