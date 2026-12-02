# Evaluation results

Question set: `eval/questions.json`, 23 frozen questions (19 answerable with
32 key facts, 4 not answerable: unknown code, price, firmware, zone C).

Run configuration: LLM qwen3:1.7b, embedding qwen3-embedding:0.6b, top_k 9,
num_ctx 8192, seed 42, CPU only.

Reproduce (needs a running Ollama and a local index; outputs are written to
`eval/runs/`, which git ignores):

```sh
python -m app.rag.evaluate retrieval
python -m app.rag.evaluate answers --review eval/runs/review.md
python -m app.rag.evaluate triage --review eval/runs/review_triage.md --metrics eval/runs/metrics_triage.md
```

## Retrieval (19 answerable questions)

| Configuration | Hit@5 | Recall@5 | Recall@10 | MRR |
|---|---|---|---|---|
| dense only | 0.79 | 0.71 | 0.71 | 0.587 |
| hybrid (dense + BM25) | 0.79 | 0.71 | 0.84 | 0.676 |
| hybrid, log chunks left out, code-named sections first (default) | 0.95 | 0.89 | 0.97 | 0.753 |

## Final run, automatic metrics

| Metric | `/query` answer only | Triage (what `/query` returns for messages) |
|---|---|---|
| Unanswerable questions answered "not found" | 4/4 | 4/4 |
| Answerable questions answered | 17/19 ("not found": q20, q23) | 18/19 ("not found": q23) |
| Key facts present | – | 30/32 |
| Answers with all key facts | 12/19 | 17/19 |
| Numbers with units not supported by the excerpts | 0 | 0 |
| LLM summaries replaced by the guard | – (no guard) | 1/18 (q21) |

- `/query` answers missing a key fact: q01 and q04 (priority not stated), q05,
  q14, q20, q22, q23.
- Triage answers missing a key fact: q14 (E-101), q23 (warranty, "not found").
- q20 ("Can I open the furnace door?") was answered in earlier runs and got
  "not found" from `/query` in this run; the triage answers it (E-405 from the
  quick reference, verbatim procedure).
- Steps: documentation questions without a procedure still got steps that are
  not in the documents (q07, q09, q11, q13, for example "Verify the port number
  specified in the documentation"). The prompt rule added in Step 8 did not stop
  this with qwen3:1.7b.

## Manual review (earlier runs)

Two independent LLM-assisted reviews rated every answer for correct, complete
and faithful against the cited excerpts; the stricter rating per cell was kept.
These ratings are of the last reviewed run before the Step 7 and Step 8 changes;
the final run was not reviewed again.

| Output | correct (yes/partial/no) | complete | faithful | all three yes |
|---|---|---|---|---|
| `/query` | 19 / 2 / 2 | 12 / 7 / 4 | 19 / 3 / 1 | 11 of 23 |
| Triage | 18 / 3 / 2 | 19 / 3 / 1 | 19 / 3 / 1 | 17 of 23 |

The two reviews agreed on 19 of 23 rows (`/query`) and 22 of 23 rows (triage).
