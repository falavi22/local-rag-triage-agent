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

## Unknown error codes: priority "unknown", routed to manual review
A message for which no documented code is found (none in the message, none from a
quick-reference row, none from a threshold check) cannot be classified safely.
Its routing_priority is "unknown", not "critical": calling it critical would
claim something the documentation does not say and mix real critical errors with
unclassified messages. In Step 7 the n8n workflow routes "unknown" to a separate
manual-review branch, labelled "unclassified", that notifies a person
immediately, so nothing is delayed compared with the critical route.

This third route is a deliberate addition to the task's routine/critical
decision. (Earlier decision, replaced after the Step 5 review: treat unknown
cases as critical so that no third class is introduced.)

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
  Citations and priority do not depend on the LLM, which compensates for the
  weaker instruction following of a small model. Correction (Step 5): the
  "not found" decision is only partly independent of the LLM. Clear cases are
  fixed rules (nothing retrieved, error code not in the documents); for the rest
  the LLM's found=false decides, because retrieval scores of answerable and
  unanswerable questions overlap (see "Not found"). Both directions are measured
  on the frozen set.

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


## Frozen evaluation set
The 23 questions in eval/questions.json (19 answerable, 4 not answerable) were
approved on 2026-11-30 and are frozen. After seeing results we fix the system,
not the questions; otherwise the set would gradually adapt to the system and the
numbers would no longer measure anything. Required items are (document, section)
pairs, not chunk IDs, so the set stays valid if chunking changes. must_contain
(case-insensitive substring) is used only where a section covers several
entities; "any of" lists alternative sections for facts stated in several places.
One-time extension (2026-11-30, before any answer was generated): every
answerable question got a key_facts field with one to three exact values from
the approved source texts (e.g. "30 %", "230 °C", "502"). Questions
and required items are unchanged. The set is frozen again.

## Step 5 retrieval evaluation and defaults
19 answerable questions of the frozen set, top 10 per question.

Four configurations (before the two fixes below):

| Configuration | Hit@1 | Hit@5 | Hit@10 | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR |
|---|---|---|---|---|---|---|---|---|
| dense | 0.47 | 0.79 | 0.79 | 0.42 | 0.58 | 0.71 | 0.71 | 0.587 |
| dense + instruction | 0.53 | 0.74 | 0.79 | 0.47 | 0.55 | 0.66 | 0.71 | 0.609 |
| hybrid | 0.58 | 0.79 | 0.89 | 0.50 | 0.63 | 0.71 | 0.84 | 0.676 |
| hybrid + instruction | 0.53 | 0.74 | 0.84 | 0.47 | 0.63 | 0.66 | 0.82 | 0.630 |

- Hybrid search is better than dense on every metric: on by default, no
  environment variable (only the `hybrid` parameter of `Retriever`).
- The query instruction did not help (slightly worse with dense and hybrid). It
  is off by default (EMBEDDING_QUERY_INSTRUCTION empty) and stays configurable;
  the tested text is kept in config.py.

Weak point: error messages and log lines (q01–q04) ranked the troubleshooting
procedure low or outside the top 10. Log-line queries match the 12 example log
chunks (same form: timestamp, key=value), and these push out the procedure
sections. Two fixes, measured with hybrid search without instruction:

| Variant | Hit@5 | Recall@5 | Recall@10 | MRR |
|---|---|---|---|---|
| unchanged | 0.79 | 0.71 | 0.84 | 0.676 |
| log chunks left out | 0.84 | 0.76 | 0.92 | 0.727 |
| code-named sections first | 0.89 | 0.84 | 0.97 | 0.709 |
| both (default) | 0.95 | 0.89 | 0.97 | 0.753 |

- Log chunks are left out of answer retrieval (`ANSWER_EXCLUDE_TYPES`). They are
  examples, not procedures; they stay in the index.
- Code-named sections first: if the query names an error code, chunks of
  sections whose title names that code come first. Assumption about the
  documents: each procedure is a section headed by its code ("4.3 E-405 (...)").
  The rule uses only the title metadata, no section numbers or file names.
- Still missed in the top 5: q22 ("calibration date expired, urgent?"; the
  routine-handling section is not in the top 10 because the question names no
  code) and q23 (warranty, rank 9). q01 needs two items (ranks 4 and 6).

## Context window and thinking mode
Ollama loads qwen3:1.7b with a context of 4096 tokens unless num_ctx is set.
Measured prompt sizes (Ollama's own token count): 573 tokens with 5 chunks, 1165
with 10; the characters ÷ 4 estimate is about 1.35 times too low for this text.
num_ctx is set explicitly to 8192 (OLLAMA_NUM_CTX), so the limit does not depend
on Ollama's default and leaves room for prompt and answer. Thinking mode
produced 4–6 times more output tokens (about 29 s instead of 11 s for 10 chunks)
and is switched off (`think: false`), as in v1.
Sampling uses temperature 0 and a fixed seed (42). Answers still varied between
runs in Step 5 (STATUS.md); the final evaluation therefore runs twice.

## Not found
Retrieval scores do not separate answerable from unanswerable questions: the
best cosine similarity was 0.53 for "E-102" (answerable) but 0.68 for
"Error E-999 at sensor 3" (not answerable). Therefore:
- Fixed rules: nothing retrieved, or the query names error codes and none of
  them occurs in the documents (E-999). No LLM call.
- Otherwise the LLM decides (found=false, or found without an answer text). An
  unusable LLM reply also gives "not found", with a logged warning.
Both directions are measured on the frozen set: unanswerable questions must
give "not found", answerable ones must not.

## Citations
The LLM returns only excerpt numbers. The code drops invalid numbers and builds
document, page and section from the metadata of the cited excerpts, without
duplicates. If the LLM says found but cites no valid number, all excerpts are
cited. There is no exact-quote verification (v1 had one): it is complex, and the
citation text never comes from the LLM.

## Answer evaluation without an LLM judge
Automated semantic evaluation is out of scope: a small local model is not a
reliable judge of its own kind of output. Automated checks are limited to exact
rules: not found in both directions, key facts (exact values from the approved
source texts) and numbers with units that are not in the cited excerpts.
Spaces between number and unit, trailing zeros and unit spellings are
normalised ("30%" = "30 %", "22 V" = "22.0 V", "15 minutes" = "15 min");
comparison words and symbols are ignored, so answers containing them are
flagged for a manual direction check. The manual review in eval/review.md
(correct, complete, faithful: yes, no or partial) covers what the checks cannot.

## Answer top_k = 9
With the defaults above, Recall@6 is 0.92 and Recall@9 0.97; 9 chunks are about
1,500 real tokens, far below num_ctx 8192. In the answer run, the task's example
question (q01, "Error E-404 at sensor 3: temperature exceeded") was correct only
with 9 excerpts: with 6, the procedure step (power to 30 %, zone B) was missing
and the answer took the E-405 reaction from a neighbouring excerpt. Key facts
were missing in 9 of 19 answers with 6 excerpts and in 7 of 19 with 9; in the
following run at 9, in 6 of 19. One question (q20) lost a key fact with 9 in
the first run but not in the second, so part of the difference is run-to-run
variation (STATUS.md, open question). The choice is revisited after the manual
review.

The two Step 4 integration checks for the E-404 overview row now look at the
answer's top 9 instead of the top 5. Code-named sections first puts the four
chunks of Troubleshooting 4.2 and Error Code Reference 5.3 at ranks 1–5, so the
row is at rank 6; the answer sees 9 chunks. The alternative of pinning only the
best chunk of each code-named section was measured and is worse: Recall@9 0.95
instead of 0.97, and q01 loses the procedure chunk.

## Row chunks only for tables with IDs in the first column (measured)
Making row chunks for every table with an ID in any column would add 9 row
chunks (the Troubleshooting quick reference). Measured on the frozen set:
Recall@5 0.84 instead of 0.89, Recall@9 unchanged (0.97), and no help for q22,
whose missing item is the routine handling (Troubleshooting 6.2), not the
symptom-to-code mapping. The rule from Step 2 stays.

## Known limitation: warranty question (q23)
"What is the warranty period of the furnace?" gives "not found" with 6 and 9
excerpts. The expected answer is that the documents give no period and refer
warranty questions to the service administration. "Not found" is incomplete
but safe: it states nothing false.

## Manual answer review: method
The review of eval/review.md (top_k 9, seed 42) is LLM-assisted, not a fully
manual review. The ratings (correct, complete, faithful) were made with a
stronger model from a different model family (Claude), not the answering model
(qwen3:1.7b). The user checked q01, q20, q21 and q22 personally and found an
additional missing safety step in q01 (lockout/tagout before checking relays).
A second, independent LLM review (ChatGPT) flagged the same problem questions
(q01, q02, q05, q20, q21, q22, q23) with slightly stricter ratings: fully
correct in all three columns for 10 of 23 answers instead of 12 of 23. Both
reviews lead to the same conclusions. The ratings of the first review are in
eval/review.md, the reasons and patterns in eval/review_notes.md, the counts in
eval/results.md. The README states this method (Step 8).

## Step 5 review results
Of 23 answers: correct 19 yes, 2 partial, 2 no; complete 15 / 6 / 2; faithful
15 / 7 / 1. The two wrong answers need deterministic logic, not a better
prompt: q21 compares 8 mm/s with 7.1 mm/s the wrong way and allows the belt to
keep running (dangerous); q22 calls a Routine error urgent. Both are assigned
to Step 6 (thresholds in Python, handling time from the priority table). The
other findings (uncited excerpts, dropped safety steps, distorted conditional
instructions) are listed in STATUS.md. top_k stays 9: no reviewed error is
caused by the number of excerpts.

## Step 6: safety decisions in Python
Error code, priority, threshold comparison and deadlines are decided in Python
from documented rules; the LLM only writes a short summary. This is an
engineering decision, not only a workaround for the small model: these values
must be exact, reproducible and testable, and a wrong one is dangerous (q21:
the LLM said 8 mm/s is below 7.1 mm/s). It stays this way with a stronger model.

## Step 6: rules read from the index
Priorities, required handling, procedures, the symptom table, sensor limits and
triggering conditions are parsed from the indexed chunks when the triage loads
(app/rag/rules.py), each with the chunk it came from. Nothing is hard-coded, so a
changed document changes the triage after re-indexing, and no second store is
needed. Assumptions about the current documents, by field and column name:
"Code" and "Priority" fields in table rows; a table with "Priority" and
"Required handling"; procedure sections titled with the code; a table with a
"Symptom ..." and a "Code" column; sensor rows with "ID", "Warning threshold" and
"Critical limit" ("minimum" marks a lower limit); triggering conditions with
"for more than N seconds". The priority comes from the first row in document
order (Error Code Reference 3); a test checks that all four places that state a
priority agree. The procedure is chosen by section title, not by the
error_codes metadata, because 4.1 (E-403) also mentions E-404.

## Step 6: code detection
Order: code in the message; threshold check; quick-reference symptom.
- Threshold check: a value with a unit is compared with the sensor table. The
  sensor comes from its ID in the message or, without an ID, from the only
  sensor that uses the unit (mm/s: S5, m³/h: S4; °C needs an ID). The code is the
  triggering condition for that sensor with the matching priority that names the
  limit (its value, or "critical limit" / "warning threshold"); exactly one must
  match. A value equal to the limit counts as reaching it (safe side). A
  comparison word directly before the value keeps it a bound: "below 15 m³/h" is
  "< 15" (shown as such), which reaches the minimum 15; "below 20 m³/h" does not,
  because the value may be above 15. A bound reaches a limit only if every value
  within it does. The words are English comparison words (below, under, less
  than, above, over, more than, < and >); only q06 uses one in the current set,
  and durations are read without them. Duration: long enough, the code applies;
  too short, no code ("unknown"); none given, the code is conditional: it is
  marked "not confirmed, handled as a precaution", the priority is shown as
  precautionary, and the condition is stated. Codes from the message, from a
  threshold with a reported duration and from the quick reference are not
  marked.
- Quick reference: a symptom row matches only if all its content words occur in
  the message (a message word may extend a symptom word); text in parentheses
  ("(---)") is a symptom of its own; exactly one code must match. Word overlap
  was tested first and is not usable: q07 "nominal airflow of the cooling fan"
  would match E-301, and q21 matched E-501 and E-502 equally.
- The strict symptom rule favours precision over recall: a symptom phrased
  differently gets no code and goes to "unknown", i.e. immediate manual review.
- Future work: verified LLM code suggestion for messages without a code (LLM
  suggests, Python and an independent semantic check verify, everything
  unverified goes to manual review); see the Step 8 future-work item in
  STATUS.md, "Open questions".

## Step 6: triage output
Separate fields: codes, code source, documented priority, reason, required
handling, threshold result, summary, procedures, sources. The text output has
the key facts first (code, priority, required handling, threshold result), then
the short LLM summary, then the full procedure verbatim with its source. The
summary prompt gets the computed facts as correct facts it must not contradict;
the procedure is never rewritten by the LLM, so safety steps (q01 lockout/tagout,
q02/q05 "do not" steps) cannot be dropped.
- Narrow summary: the LLM answers only the message's question (or, for a bare
  error report, says what the error means) in one or two sentences and does not
  repeat or paraphrase the procedure, the priority or the required handling,
  unless the question asks for exactly that. In the first triage review the
  partial ratings came from summaries that retold the procedure inexactly
  (q01, q02, q05, q15); the verbatim procedure already covers the steps. The
  rule is a prompt instruction only; the guard and template stay.
- Several codes: each code keeps its documented priority ("Priority per code"),
  with the required handling for each priority. The highest priority is only the
  routing priority (routing_priority, used for forwarding); before, q09 showed
  "Priority: Critical" for E-403 (Routine) and E-405 together.

## Step 6: citations of /query answers
The LLM still selects excerpt numbers. In addition, for each number with a unit
or error code of the answer that no cited excerpt contains, the first uncited
excerpt containing it is cited (review pattern 3: q14, q15, q20). Citing all
excerpts would be complete but imprecise (up to about 6 sources).

## Known gap: Troubleshooting 4.5
"Checks before normal operation" applies "after a Critical temperature or
cooling error" but names no code, so it is not part of any code's procedure
(q15 misses it). Adding it would be a rule tailored to this document; it is left
out and listed as a known gap for the README.

## Step 6: summary guard
Passing the computed priority to the LLM as a fact was not enough: in the first
triage run the q22 summary said "Yes, this is urgent" for a Routine error, right
under the correct priority line. A negation-aware phrase guard in Python checks
every triage summary. Escalating wording (urgent, immediate, emergency, without a
negation up to three words before it) fails for a Routine code; downplaying
wording ("not urgent", "no immediate danger", "can continue", "no action
needed") fails for a Critical code; "not urgent" for Routine passes. A failed
summary is replaced by a template built only from the computed facts (code,
name, priority, required handling) and the replacement is logged. A phrase rule
cannot catch every wording; the template fallback keeps a caught case safe, and
the key facts and the verbatim procedure stand above the summary in any case.

## Step 6: automatic triage metrics
`python -m app.rag.evaluate triage` also writes eval/metrics_triage.md, with the
run configuration (LLM, embedding model, top_k, num_ctx, seed) at the top:
summaries replaced by the template, and key facts and unsupported numbers twice,
for the whole triage output and for the LLM summary alone (the text the LLM
wrote, before the guard). The verbatim procedure contains most key facts, so the
whole-output figures can hide a weak summary.
- The summary is the only model-dependent part of the triage: code, priority,
  required handling, threshold check and procedure are computed in Python.
  Comparing LLMs via OLLAMA_MODEL with all other settings fixed therefore
  measures the model alone.
- A lower guard-fallback rate is a positive sign, not proof that all
  contradictions are gone: the phrase guard sees only the wordings it knows.
- Summary-only key-fact coverage is low by design after narrowing the summary
  (key facts of a log line, e.g. q02 "safe state", are in the procedure, not in
  a one-sentence answer). It is meant for comparing models, not as a quality
  target.
- Answers vary between runs (Step 8 item), so a comparison needs more than one
  run per model: q22 was replaced by the template in the evaluation run and not
  in a separate call with the same code.

## Step 6 review: method and results
Both Step 6 review rounds use two independent LLM-assisted reviews, by models
of other families than the answering model: Claude and ChatGPT. The review files
hold the merged ratings, the stricter rating per cell. Round 1 (triage, first
run): eval/review_triage_notes.md. Round 2 (after the fixes; triage run 2 and the
/query rerun): eval/review_round2_notes.md and eval/review_round2_notes_chatgpt.md;
the reviews agree on 22 of 23 triage rows (only q14 differs) and on 19 of 23
/query rows (q02, q21, q22, q23; ChatGPT stricter on completeness).

| run | correct (yes/partial/no) | complete | faithful | all yes |
|---|---|---|---|---|
| Step 5 /query | 19 / 2 / 2 | 15 / 6 / 2 | 15 / 7 / 1 | 12 of 23 |
| Step 6 /query rerun | 19 / 2 / 2 | 12 / 7 / 4 | 19 / 3 / 1 | 11 of 23 |
| Step 6 triage, first run | 15 / 6 / 2 | 19 / 3 / 1 | 17 / 5 / 1 | 14 of 23 |
| Step 6 triage, after fixes | 18 / 3 / 2 | 19 / 3 / 1 | 19 / 3 / 1 | 17 of 23 |

Triage and /query numbers are not directly comparable: the outputs differ (the
triage shows computed key facts and the verbatim procedure next to a one- or
two-sentence summary; /query is a free LLM answer), so the ratings measure two
different output contracts, not the same model on the same task.

## q21: run-to-run variation shows why safety must not depend on the LLM
The same /query code gave the dangerous answer to q21 in Step 5 (keep running
the belt) and a correct one in the Step 6 rerun (stop the conveyor, E-502). In
triage run 2 the LLM summary again said "Yes, you can continue operating the
belt" and the guard replaced it. The small model's safety statements are not
stable between runs; therefore priority, threshold check and procedure are
decided in Python, and the LLM summary is only an addition.

## Step 6: steps array in the /query answer
In the /query rerun q03, q04 and q22 ended with ":" and the steps were missing.
The raw Ollama reply was complete, valid JSON; the "answer" string itself ended
with ":", where the model would start a list. The JSON schema now has a "steps"
array (one step per entry); the steps are rendered as a numbered list below the
answer text. No retry and no completeness check. The triage summary prompt asks
for an empty "steps" (the procedure is shown verbatim); in a triage check run no
summary contained steps.
- Rerun (eval/review_step6_steps.md, automatic checks only, no manual review):
  q03, q04 and q22 are complete. 4/4 not found, 18/19 answered, key facts
  missing in 6/19 (q01, q04, q05, q14, q22, q23; 9/19 in the reviewed rerun),
  0 unsupported numbers. The reviewed /query ratings (eval/review_step6.md) stay
  those of the run before this change.
- Known limitation: the model sometimes writes the steps in "answer" as well, so
  they appear twice (q03 as a list, q22 inline). No extra logic for this.
- q22 still calls the Routine error "urgent" / "requires immediate action"
  (/query has no guard; the triage computes the priority).

## Known limitation: triage summaries of the small model
After narrowing the summary prompt, qwen3:1.7b still produced in triage run 2:
q05 and q06 retell procedure steps; q06 distorts a condition ("if the airflow is
still below 15 m³/h, report"; the procedure reports in any case); q15 cites
"Section 4.3" (the procedure is 4.4); q20 states "the temperature at S3 is 60 °C
or higher", which the documents do not give (under E-405 the temperature is
unknown). Confirmed by review round 2 (partial ratings): q06 makes the required reporting
conditional; q15 also adds "after the cause has been resolved"; q20 asserts a
temperature that is unknown. There is no further summary tuning: the safety-relevant parts
(priority, threshold check, verbatim procedure, guard) are computed in Python and
do not depend on the summary, and the guard caught the dangerous q21 summary
("Yes, you can continue operating the belt"). A larger model can be compared
with the automatic metrics (OLLAMA_MODEL). Listed as a known limitation in the
README (Step 8).

## Known limitation: /query answers may omit the priority
/query answers come from the LLM alone and do not compute a priority; in the
Step 6 run the q01 answer had the full procedure (including lockout/tagout) but
did not say "Critical". The priority is computed by the triage. The q01 check
("Critical") therefore runs through the triage; the /query integration test
keeps q08, q13 and q15.

## Step 7: one endpoint, /query, with the triage facts as fields
The task asks for an n8n workflow that calls `/query`, so `/query` is the only
endpoint besides `/health`; `/triage` from v1 is removed. Every request runs the
triage: the Python code detection decides whether a message is an incident.
The facts are separate response fields (error_codes, code_source,
code_conditional, routing_priority, priority_per_code, required_handling,
threshold_check, procedures with their source, sources with file, document,
page and section), so n8n routes on routing_priority and never parses the
answer text. routing_priority is the routing priority (the highest of the
codes); priority_per_code keeps each code's own priority.
- No code and no threshold result: the message is answered like a
  documentation question, with the /query prompt evaluated in Steps 5 and 6,
  not the narrow triage summary prompt, and without the triage facts in the
  prompt; `answer` is that answer alone. routing_priority stays "unknown"
  and code_source is "none". Python cannot tell a documentation question from
  an undocumented incident reliably, so through n8n such a message goes to
  manual review (README).
- The text of a message with a code is unchanged (key facts, summary, verbatim
  procedure). An unknown code gives "not found" without an LLM call.
- Errors: 422 for invalid input, 503 when Ollama is not reachable, 500
  otherwise. The n8n workflow sends every API error to manual review.
- The pipeline (index, rules, LLM) is built once, on the first request, and is
  replaced by fakes in the tests (FastAPI dependency override).
- The triage evaluation files (eval/review_triage.md, eval/metrics_triage.md)
  were made before the no-code change; the questions without a code (q07,
  q10–q13, q17–q19, q23) would now get the /query answer.

## Step 7: compose wiring
- One shared environment block for rag-index and the API, so both always use
  the same embedding model (the collection name depends on it). Model names and
  the context window come from .env with the defaults of app/rag/config.py.
  OLLAMA_BASE_URL and the paths are fixed in compose.yaml: they are the wiring
  inside the compose network and the container (http://ollama:11434,
  /project/documents, /project/chroma_db), and a local .env written for running
  outside Docker (e.g. OLLAMA_BASE_URL=http://127.0.0.1:11434) must not break
  the containers.
- ollama-init pulls EMBEDDING_MODEL and OLLAMA_MODEL, so both models are
  configurable end to end.
- Mailpit (pinned version) is a local SMTP catcher: notifications are visible
  in its web UI and never leave the machine. Only its web UI is published; SMTP
  stays inside the compose network.
- Every published host port has a variable with a default (RAG_PORT,
  N8N_PORT, MAILPIT_PORT) and is bound to 127.0.0.1; README "Port conflicts".

## Step 7: value check for a code in the message
Found in Step 7: "E-404 at sensor 3, temperature 200 °C" kept E-404 as
Critical without any check, and the LLM summary claimed "200 °C is above the
critical limit of 350 °C" (a wrong answer, so in scope). Fix, reusing the
threshold check:
- A code is checkable when its triggering condition names a sensor-table limit
  of one of its sensors (the same rule the threshold check uses to pick a code):
  E-301, E-403, E-404, E-501, E-502, read from the documents.
- With such a code and an exact value for one of its sensors, the threshold
  check runs on the value as if the message had no code.
  - It gives the reported code: no mismatch.
  - It gives a Critical code, confirmed or precautionary (no duration): that
    code is added next to the reported one (both codes, priority per code,
    both procedures) and the message is routed Critical. A message without a
    code would already be Critical, and Error Code Reference 6 says E-403 is
    replaced by E-404 above the critical limit. Examples: "E-403 at S3, 360 °C
    for 40 s" gives E-403 and E-404; "E-501, 8 mm/s for 2 minutes" gives E-501
    and E-502.
  - Any other mismatch (no limit reached, or the duration too short for the
    code the value would meet): a Routine routing priority becomes "unknown"
    (manual review); a Critical code stays Critical (safe side).
- On a mismatch a "Value check" key fact (API field value_check) names the
  code's condition and what the value meets, and the template summary replaces
  the LLM summary, because the LLM compared the numbers wrongly.
- Only exact values count: a bound such as "below 400 °C" cannot contradict the
  code for sure. Threshold codes (no code in the message) are not checked; they
  come from the value itself.

Routing fields: documented_priority was renamed routing_priority, because the
route can now differ from the documented priority of the reported code (E-403
with a value above the critical limit routes Critical; a contradicted Routine
code routes "unknown"). priority_per_code keeps each code's documented priority
and is never changed by the value check. routing_reason is a short reason:
"documented priority of E-404", "value meets the condition of E-404" (threshold
code or a Critical code added by the value check), "symptom in the quick
reference matches E-601", "value contradicts E-403", "no code found", "code not
in the documents". The n8n Switch routes on routing_priority and the emails show
routing_reason.

## Known limitation: codes and messages the value check cannot cover
- E-405 (signal current outside 3.6 to 21.0 mA, or a step change of more than
  80 °C within 1 second), E-101 (supply voltage below 22.0 V; the limit is only
  in the condition text, there is no sensor row), E-102 (no response for more
  than 30 seconds) and E-601 (calibration older than 6 months) have no
  sensor-table limit, so a reported value is not checked against them. Reading
  limits from the condition text would misread E-405's "more than 80 °C within
  1 second" as a temperature limit.
- A value without a sensor ID whose unit several sensors share (°C: S1, S2,
  S3) is not checked: "E-404, temperature 200 °C" stays E-404, Critical,
  with the LLM summary. The same rule already applies to the threshold check.
- README known limitation (Step 8).

## Step 7: n8n workflow
The v1 shape is kept (webhook, HTTP request, Switch with Routine, Critical and
fallback, one branch per route with fields, email and result), the data table
is dropped (user decision): it needed a table created by hand in the n8n UI and
an instance-specific ID, so it could not work on a fresh machine.
- The HTTP request calls `/query` with the message as `question` and a timeout
  of 600 s (CPU-only hardware). Its error output goes to the manual-review
  branch (workflow_status "api_error", the message in `error`), so an API
  failure never stops the workflow or yields a Routine route.
- The Switch compares routing_priority with "Routine" and "Critical"
  (case-sensitive, strict); everything else uses the fallback output, which
  is the manual-review route.
- Each branch prepares route, workflow_status, the API result and the email,
  sends the email through Mailpit (error output enabled) and records
  notification_status "sent" or "failed"; every branch ends in the webhook
  response with route, workflow_status, notification_status, result and error.
- The SMTP credential (host mailpit, port 1025, no login) and the workflow
  are imported by n8n/start-n8n.sh on every start with fixed IDs; the repository
  version is the source, so a fresh machine needs no manual setup.
- Recipients are placeholder addresses under triage.local.
- The workflow JSON is checked statically (tests/test_workflow.py); its n8n
  expressions are syntax-checked with Node.js when available. Running it needs
  Docker (user check).
- End-to-end check by the user (2026-12-02), passed, on fresh n8n and Chroma
  volumes with non-default ports (RAG_PORT=8003, N8N_PORT=5680): the import on
  start works on a fresh machine without manual setup, and the configurable
  ports do not affect the services inside the compose network. All five routes
  behaved as designed: E-404 critical; the calibration symptom routine via the
  quick reference (E-601); E-999 manual review with "not found" and no LLM call;
  a documentation question (nominal airflow) manual review with a correct,
  sourced answer; API stopped -> manual review with workflow_status api_error,
  so an API failure never stops the workflow or yields a Routine route. All
  five emails arrived in Mailpit.

## Step 7: audit of the triage rules (app/rag/rules.py, app/rag/triage.py)
Every rule, pattern, word list and constant the triage decides with, including
the helpers it imports (units.py, chunking.py, retrieve.py). Classes:
(a) general mechanism; (b) depends on the layout or conventions of these
documents (assumption named); (c) specific to particular codes, values, symptoms
or evaluation questions (with whether it could be read from the documents).
A search of both files for code IDs, sensor IDs, values with units and question
IDs finds them only in docstrings and comments: no decision is keyed to a
particular code, sensor, value or evaluation question.

### rules.py (reading the documents)
| # | Item | Class | Assumption / note |
|---|---|---|---|
| 1 | `CODE_PATTERN` `^E-\d{3}$` | b | Error codes are "E-" plus three digits. |
| 2 | `TITLE_CODE_PATTERN`: procedure = section whose title starts with the code; all chunks of that section joined | b | Troubleshooting Guide names one section per code, code first in the title. |
| 3 | `DURATION_PATTERN` "for more than N seconds" | b | Durations in triggering conditions are written this way and in seconds. Other wording ("longer than 2 minutes") gives no duration, so the code is treated as having none. |
| 4 | `TABLE_LINE`, `markdown_tables` | a | Format of our own extractor output. |
| 5 | `body`: context header = first line plus blank line | a | Format of our own chunker. |
| 6 | `row_fields`: "Name: value \| Name: value" | a | Format of our own chunker. |
| 7 | Priority: row with "Code" and "Priority"; the first in document order wins (`section_key`) | b | Column names; the first statement (Error Code Reference 3) is authoritative and later ones agree (checked by the Step 6 consistency test on `all_priorities`). |
| 8 | Name: row with "Code" and "Name" | b | Column names. |
| 9 | Trigger: row with "Code" and "Triggering condition"; priority from the same row; sensors = sensor IDs written in the row (chunk metadata `sensor_ids`) | b | Column names; the condition row carries the priority and names its sensors as S-IDs. |
| 10 | Sensor: row with "ID", "Warning threshold", "Critical limit" (and "Measured quantity") | b | Column names of Sensor Manual 5.1. |
| 11 | `parse_limit`: the first number with a unit; "minimum" prefix = lower limit, otherwise upper | b | Lower limits are written "minimum …"; one value per cell. |
| 12 | Required handling: table with "Priority" and "Required handling"; first row per priority | b | Column names of Error Code Reference 2.1. |
| 13 | Symptom: a column starting with "Symptom" plus a "Code" column | b | Column names of the quick reference. |

### triage.py (deciding)
| # | Item | Class | Assumption / note |
|---|---|---|---|
| 14 | `PRIORITY_ORDER` {"Critical": 0, "Routine": 1} | c | Specific priority names. The names could be read from the handling table (2.1); which one is more severe is not stated as data, so the order stays a fixed policy. |
| 15 | Safety rules that name a priority: Routine only when documented and the value fits; a mismatch turns Routine into "unknown", Critical stays; the value check adds only Critical codes; the guard checks escalating wording for Routine and downplaying wording for Critical | c | Same priority names; the policy (Critical is the safe side) cannot be read from the documents. |
| 16 | Level mapping: "critical limit" belongs to Critical codes, "warning threshold" to Routine codes (`threshold_findings`, `trigger_limits`) | b | The sensor-table columns line up with the two priorities. |
| 17 | `names_limit`: a condition names a limit by its value or by the words "critical limit" / "warning threshold" | b | Conditions use the sensor-table column names or the limit value. |
| 18 | `trigger_limits` (a code is measurable) | b | Built from 9, 16 and 17. |
| 19 | Threshold check: critical limit before warning; exactly one candidate trigger, otherwise no code; most severe finding wins | a | |
| 20 | `reached`: a value equal to the limit reaches it; a bound reaches it only if every value inside does | a | Safe side. |
| 21 | Duration: the longest reported duration; equal to the required duration counts as "more than"; no duration means a conditional (precautionary) code | a | Safe side. |
| 22 | `message_sensors`: sensor named in the message with that unit; without a name, the only sensor using the unit | a | |
| 23 | Value check: exact values only; the threshold check runs as if there were no code; mismatch → key fact and template summary | a | |
| 24 | Code order: message codes, then threshold check, then quick reference; codes not in the documents ignored | a | |
| 25 | `STOPWORDS` | a | Small general English list. |
| 26 | `PUNCTUATION`: a symptom without words (e.g. "(---)", what a display shows) is matched by its runs of punctuation; otherwise punctuation is ignored | a | Generalised after the audit (was a fixed `---` token). |
| 27 | `PARENTHESES`: text in parentheses is an alternative symptom | b | Quick-reference rows put an alternative display text in parentheses. |
| 28 | `symptom_matches`: every content word occurs (prefix match); `quick_reference_code`: exactly one code | a | |
| 29 | `ESCALATING`, `DOWNPLAYING` phrase lists | a | General English urgency wording, independent of the documents. |
| 30 | `NEGATION` up to three words before | a | |
| 31 | `SUMMARY_PROMPT` | a | Neutral since the audit ("the equipment described in the documentation"; was "an industrial furnace"). |
| 32 | `UNKNOWN`, `CODE_FROM_*`, `RELATION_TEXT`, reason and routing-reason texts, key-fact and template wording | a | |
| 33 | `answer_text`: no code and no threshold result → the /query answer alone | a | |

### Imported helpers the triage depends on
| # | Item | Class | Assumption / note |
|---|---|---|---|
| 34 | `ERROR_CODE_PATTERN` and `QUERY_CODE_PATTERN` (E404, e-404, E 404 → E-404) | b | Code format "E-" plus three digits. |
| 35 | `SENSOR_ID_PATTERN` `S\d`, `SENSOR_NUMBER_PATTERN` "sensor 3" | b | Sensor IDs are "S" plus one digit; S10 would not be found. |
| 36 | `UNITS` table | c | The units that occur in these documents (°C, mm/s, m³/h, mA, V …). The units of the sensor table could be read from the documents; the spelling variants in messages (m3/h, seconds) could not. Known limitation (below). |
| 37 | `RELATION_WORDS` | a | General English comparison words. |
| 38 | `SECONDS_PER_UNIT`, `TIME_UNITS` | a | |

### Counts
After the follow-up changes (items 26 and 31 made general):
- (a) general mechanism: 19 (items 4–6, 19–26, 28–33, 37, 38)
- (b) documents' layout or conventions: 16 (items 1–3, 7–13, 16–18, 27, 34, 35)
- (c) specific: 3 (items 14, 15, 36). None is a particular code, sensor value
  or evaluation question. Partly readable from the documents: the priority
  names (14, 15, but not their order or the safety policy) and the sensor-table
  units (36).
- At the audit itself: (a) 17, (b) 16, (c) 5 (26 and 31 were (c)).

### Validation and type hints
- Request and response validation uses Pydantic. `QueryRequest` checks the
  question length (1–10000) and top_k (1–20). `/query` declares
  `response_model=QueryResponse`, with `Literal` types for code_source and
  routing_priority and the nested `SourceModel` and `Procedure` models. Invalid
  input returns 422 (tests/test_api.py, `test_invalid_input_is_422`). Internal
  results (TriageResult, Rules) are frozen dataclasses; they never cross the
  API boundary without going through QueryResponse.
- Functions in app/ without full type hints (AST check of every function), at
  the audit: `open_collection()` in evaluate.py (no return type),
  `duration_finding` in triage.py (`trigger` untyped) and a tuple default for
  `key_fact_lines(value_checks: list[str])`. All three fixed in the follow-up
  commit (`tuple[Settings, chromadb.Collection]`, `Trigger`,
  `list[str] | None = None`); the AST check now finds none.

## Known limitation: fixed unit list
Values in messages are read only with the units in `UNITS` (app/rag/units.py):
the units of these documents and their spellings (°C, mm/s, m³/h or m3/h, mA,
V, s/min/h …). A sensor added in a new unit (e.g. bar) would get its limits read
from the documents only if the unit is in the list, and a value in a message
with an unlisted unit or spelling is not compared with any limit (no threshold
code, no value check; the message falls through to the quick reference or
manual review, which is the safe side). The sensor-table units could be read
from the documents, but not the spellings operators type. README known
limitation (Step 8).
