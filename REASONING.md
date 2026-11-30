# Reasoning

Engineering decisions: what, why, and alternatives considered.

## Chunking by document structure
One numbered section per chunk. The documents are well structured; fixed-size
chunks split procedures and tables (e.g. the E-404 procedure and its restart limits).
Rejected: fixed-size chunks with overlap.

## Tables
Tables stay inside their section chunk. Entity tables (one row per error code or
sensor) additionally get one chunk per row. Comparison tables (E-403 / E-404 / E-405)
and horizontal tables (signal current vs. temperature) are not split, because
single rows lose their meaning.

## Page header removed, page number kept
The repeated header adds noise to every chunk; the page number is needed for
citations and is stored in metadata.

## Embeddings via Ollama (qwen3-embedding:0.6b)
Already part of the stack, good quality for English, and no torch dependency in
the Docker image.
Rejected for now: sentence-transformers with BAAI/bge-base-en-v1.5.

## Hybrid retrieval (BM25 + dense, Reciprocal Rank Fusion)
Dense embeddings do not reliably distinguish exact codes such as E-403 and E-404;
BM25 matches them exactly.

## English only
Documents, queries and answers are in English, which keeps models and evaluation simple.

## Triage priority from the documentation, not from the LLM
The priority of each error code is defined in the Error Code Reference and is read
from the retrieved entry. An LLM could misclassify a safety-relevant error.

## Unknown error codes are treated as critical
A message without a code, or with a code that is not documented, cannot be
classified safely. Escalating it for manual review is the safe default; the task
defines two priorities (routine / critical), so no third class is introduced.

## Heading detection by numbering, confirmed by typography
Numbering patterns are document-independent; font sizes differ between documents.
Typography is only compared relative to the body text of the same document.

## Extraction: tables with page.find_tables(), default settings
With PyMuPDF 1.26.4 the default ("lines") strategy finds every table in the
documents; the counts were checked against the rendered pages. The "text" strategy
was tried and rejected: it treats the whole page as one table. Lines whose centre
lies inside a table area are dropped, so table text appears only once.
Multi-line cells are joined with a space.

## Extraction: font size from the dominant span, bold flag from the first span
In numbered steps and bullet lists the marker ("1.", "•") is set in 10.0 pt and
the text in 9.4 pt. The first span would make every step look larger than body
text, which Step 2 would read as heading typography. The span with the most
characters gives the size of the text itself. The bold flag stays on the first
span, because subsection headings ("1.1 Scope.") are bold only at the start.

## Extraction: y0 for lines and tables
The PDF stream order is not the reading order (the footer comes first). Lines and
tables carry their top position, are sorted by it, and Step 2 uses it to assign
each table to the section it belongs to.

## Footer detection independent of the page count
"Page <n> of <m>" is matched for any numbers, so documents of other lengths work.

## Chunking: measured chunk sizes
Estimated tokens = characters / 4 (no tokenizer dependency), context header
included. Section chunks: median 106, largest 387 (Error Code Reference 5.2, a
table with four long rows). Table-row chunks: median 58, largest 161. Log chunks:
median 29, largest 71. No section reaches the 400-token safety limit, so no
section is split with the current documents; the split is covered by a unit test.

## Chunking: section titles cut at the first ". "
Subsection headings start a paragraph ("1.1 Scope. This reference ..."). Cutting
at the first ". " gives the title without changing Step 1. All detected titles
are printed by the chunking script for review; all 76 are correct.

## Chunking: context header with parent section
"Error Code Reference > 5 Error definitions > 5.2 ..." gives the embedding the
topic of the parent section; subsection titles alone ("5.1 Sensor overview") are
often too short to be distinctive.

## Chunking: sensor IDs from all notations
The documents write S3, the logs "sensor=3" and the support messages "Sensor 3".
All are stored as S3, so a message such as "Error E-404 at sensor 3" can be
matched to the documentation. Ranges ("S1 to S3") are not expanded.

## Chunking: log chunks
Each log line and support message is its own chunk with chunk type "log". They
are examples, not instructions; the type allows Steps 4 and 5 to down-rank them
for solution queries.

## Revision metadata for the system only
Revision and revision date are parsed from the front matter of each document and
stored on every chunk. They allow checking which document version an index was
built from. Citations shown to the user stay file, page and section. A document
without a revision line gets empty fields instead of failing.

## No overlap between chunks
Splits happen only at natural boundaries: sections, paragraphs and steps,
sentences, table rows. No sentence or row is cut, and every part carries the full
context header and the section heading, so a part is understandable on its own.
Overlap would only duplicate text in the index and in the LLM context.

## Oversized units
A paragraph that does not fit is split at sentence boundaries; a table that does
not fit is split by rows, with the header row repeated so every value keeps its
column name. A single sentence or row that is still larger than the limit stays
whole: cutting it would separate a condition from its value or an action from its
limit. Such chunks are listed by the chunking script and logged as a warning; they
do not fail the tests. The current documents have none.

## Token estimate: characters / 4
The 400-token limit serves retrieval precision (one topic per chunk); it is not a
model limit. A real tokenizer would add a dependency and tie chunking to one
embedding model, while the model name is configurable. Technical text (numbers,
units, codes) may have somewhat more tokens than estimated, which is acceptable
for a soft limit.

## Model choice
Both models run locally through Ollama: no cloud API, no torch in the Docker image.
Both names are environment variables.
- Embeddings: qwen3-embedding:0.6b. Small, runs on normal hardware, good retrieval
  quality for its size, and a long context, so chunks are never truncated.
  Rejected: sentence-transformers (adds torch, several GB).
- LLM: qwen3:1.7b. Its job is narrow: write the answer from the retrieved text.
  Sources, priority and the "not found" decision do not depend on the LLM, which
  compensates for the weaker instruction following of a small model.

## Configuration in one module
app/rag/config.py reads EMBEDDING_MODEL, OLLAMA_BASE_URL, DOCUMENTS_DIR and
CHROMA_DIR at call time. It is the only place with defaults; they match
.env.example and the Compose service names, so other modules contain no model
names, URLs or paths.

## Collection per embedding model
The collection name contains the model name (chunks_qwen3-embedding_0.6b).
Vectors of different models are not comparable; a model change therefore builds
a new collection instead of mixing vectors. It also keeps the v1 collection
(technical_documents) untouched until Step 7.

## Normalised vectors and cosine distance
Vectors are L2-normalised before storage and the collection uses cosine distance,
so scores do not depend on vector length and stay comparable between queries.

## Rebuild: embed first, then replace
All embeddings are computed before the old collection is deleted. If Ollama is
unreachable or fails halfway, the previous index stays usable. The full rebuild
takes under a minute for 102 chunks, so incremental updates are not needed.

## No embedding function in ChromaDB
Vectors always come from Ollama; the collection has no embedding function, so
ChromaDB never downloads or runs its own default model. ChromaDB telemetry is
switched off, so nothing leaves the machine.

## Retrieval: dense and BM25 fused with RRF
Dense search finds paraphrases ("sensor not responding" for a timeout); BM25
finds exact IDs (E-404, S3, TL300-TG) that embeddings blur. RRF (k=60) combines
the two by rank, so their different score scales need no calibration. Each
result keeps its dense and BM25 rank, so a ranking can be explained.

## Dense scores in memory
BM25 needs all chunk texts in memory anyway, so the retriever also loads all
vectors once and computes cosine similarity for every chunk (a dot product of
normalised vectors). Every chunk then has an exact dense rank, including forced
candidates outside the dense top 20. ChromaDB stores the index; at 102 chunks a
nearest-neighbour query would give the same result. Assumption: the corpus stays
small (hundreds to a few thousand chunks).

## Error codes are always candidates
A chunk that names the code from the query must not be lost because neither list
ranks it in its top 20. Such chunks join the pool and compete with their real
ranks; they are not appended at the end. Every code occurs in 10–19 chunks, so
this adds little to the pool.

## Error codes in queries are normalised
The documents always write "E-" and three digits, but users may type "E404",
"e-404" or "E 404". The query is normalised to "E-404" before embedding, BM25 and
candidate matching. One pattern, applied to the query only.

## Tokenizer
Lowercase; letters and digits joined by "-" or "." stay one token ("e-404",
"tl300-tg", "3.6"); "=" splits, so log lines ("code=E-404", "sensor=3") give the
same tokens as the prose. "S3", "Sensor 3" and "sensor=3" all add "s3". No stop
words: BM25's IDF already gives common words little weight. Units glued to
numbers in logs ("358C") do not match "350 °C" in the manuals; dense search
covers that.

## Sensor IDs: no boost
S3 occurs in 35 of the 102 chunks. A boost would push a third of the corpus up and
push down chunks for codes that apply to any sensor (E-101, E-102, no sensor IDs).
Sensor IDs therefore act only through the shared BM25 token. Revisit in Step 5 if
the evaluation shows a need.

## Query instruction
qwen3-embedding is trained with an instruction on the query side ("Instruct:
...\nQuery:..."); documents are embedded without one. The instruction is an
environment variable (EMBEDDING_QUERY_INSTRUCTION); empty turns it off. Whether
the default stays on is decided by the Step 5 evaluation.

