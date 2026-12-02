# Reasoning

The main engineering decisions, with the evidence behind them. The full history
of each decision is in git.

## Decisions

| Decision | Reason | Evidence |
|---|---|---|
| Chunks by document structure: one section per chunk, one chunk per entity-table row, no overlap | Fixed-size chunks split procedures and tables | Section chunks median 106 tokens, largest 387; nothing needs splitting |
| Embeddings `qwen3-embedding:0.6b` via Ollama; LLM `qwen3:1.7b` | Local, CPU-friendly, no torch; both names are environment variables | All tests and the evaluation run on CPU |
| ChromaDB, one collection per embedding model, cosine distance | Embedded, persistent, metadata next to the vector; a model change never mixes vectors | Index of 102 chunks built at start |
| Hybrid retrieval: dense + BM25 with RRF; error codes always candidates; code-named sections first; log chunks left out of answers | Embeddings mix up E-403 and E-404; log examples pushed out procedures | Hit@5 0.79 → 0.95, Recall@10 0.84 → 0.97, MRR 0.676 → 0.753 (hybrid, both fixes) |
| Query instruction off | It made dense and hybrid retrieval slightly worse | MRR 0.676 without, 0.630 with |
| Answer top_k 9 | q01 (the task example) is correct only with 9 excerpts | Key facts missing 9/19 at top_k 6, 6–7/19 at 9 |
| Citations from chunk metadata of the excerpts the LLM cites | The LLM never writes a source | Every answer lists document, page and section |
| "Not found" by fixed rules (nothing retrieved, unknown code), else the LLM's found=false | Retrieval scores of answerable and unanswerable questions overlap | 4/4 unanswerable questions "not found" |
| JSON reply with a `steps` array; steps only from a procedure in the excerpts | Answers were cut at ":" before a list; one answer invented steps | Cut-off answers fixed; the prompt rule did not stop invented steps for qwen3:1.7b (q07, q09, q11, q13 in the final run) |
| Priority, required handling and procedure decided in Python from the documents; LLM writes only a short summary | A small model's safety statements change between runs | q21: "keep running the belt" in one run, "stop" in another |
| Threshold check from the sensor table; a value equal to the limit reaches it; no duration means a precautionary code | Safe side; durations are part of the documented conditions | Unit tests per sensor and code |
| Value check for a code in the message | "E-404 at S3, 200 °C" kept Critical but the LLM claimed 200 °C is above 350 °C | A Critical code met by the value is added; other mismatches on Routine go to manual review |
| Summary guard: escalating wording for Routine or downplaying for Critical is replaced by a template | The LLM called a Routine error "urgent" and a Critical one safe to continue | Caught q21 and q22 |
| `routing_priority` is the highest priority of the codes; `unknown` goes to manual review | Routine only when the documents say so | E-999 and documentation questions go to manual review |
| n8n calls only `/query` and routes on `routing_priority`; Mailpit for email | The task asks for `/query`; routing never parses text; nothing leaves the machine | End-to-end check: all five routes and emails |
| Workflow and credential imported on every n8n start | A fresh machine needs no manual setup | Checked on fresh volumes |

## Assumptions about the documents
The rules read the documents through their conventions (audit of 38 rules:
19 general, 16 based on conventions, 3 specific):
- error codes "E-" plus three digits; sensor IDs "S" plus one digit;
- table headings "Code", "Priority", "Name", "Triggering condition", "ID",
  "Warning threshold", "Critical limit", "Required handling", "Symptom …";
- one Troubleshooting section per code, titled with the code;
- durations as "for more than N seconds"; lower limits as "minimum …";
- the critical limit belongs to Critical codes, the warning threshold to
  Routine codes;
- the specific items: the priority names and their order (Critical before
  Routine), and the list of units.

No rule is keyed to a particular code, value or evaluation question.

## Key numbers
- Tests: 374 unit, 24 integration (with Ollama).
- Evaluation: see `eval/results.md` (automatic metrics of the final run; manual
  ratings from earlier runs).

## Limitations
- Small model: summaries sometimes retell steps or bend a condition (q05, q06,
  q15, q20); `/query` answers can repeat steps or contradict the priority (it
  has no guard).
- Invented steps in `/query` answers to documentation questions without a
  procedure, despite the prompt rule.
- Answers vary between runs at temperature 0, even with a fixed seed.
- Strict symptom matching: precision over recall; other messages go to manual
  review.
- The value check does not cover E-405, E-101, E-102, E-601, nor a value without
  a sensor ID whose unit several sensors share.
- Fixed unit list for values in messages.
- Troubleshooting 4.5 (checks before normal operation) names no code and is in
  no procedure; the warranty question (q23) gets "not found".
- The question set was written with knowledge of the documents; ratings come
  from two independent LLM-assisted reviews, not domain experts.
