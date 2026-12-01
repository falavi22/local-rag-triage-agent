# Triage review notes (Step 6, top_k 9, seed 42)

## Method
Two independent LLM-assisted reviews of all 23 triage answers, by models from
families other than the answering model (qwen3:1.7b): Claude and ChatGPT.
Both rated the full output (computed key facts, LLM summary, verbatim procedure)
against the cited excerpts. eval/review_triage.md holds the merged ratings: for every
cell, the stricter of the two ratings. This is LLM-assisted review, not human verification.

## Agreement
Identical ratings on 17 of 23 rows. Both reviews flag the same summary problems
(q02, q05, q15) and the same gaps (q12, q14, q23). ChatGPT additionally found two real
problems that the Claude review missed (q01 summary, q06 threshold text).

| | correct (yes/partial/no) | complete | faithful | fully correct |
|---|---|---|---|---|
| Claude | 19 / 4 / 0 | 19 / 3 / 1 | 19 / 4 / 0 | 16 of 23 |
| ChatGPT | 16 / 5 / 2 | 20 / 2 / 1 | 17 / 5 / 1 | 15 of 23 |
| Merged (stricter) | 15 / 6 / 2 | 19 / 3 / 1 | 17 / 5 / 1 | 14 of 23 |
| Step 5 /query (for comparison) | 19 / 2 / 2 | 15 / 6 / 2 | 15 / 7 / 1 | 12 of 23 |

## Rows not rated yes/yes/yes (merged)

| id | correct | complete | faithful | reason |
|---|---|---|---|---|
| q01 | partial | yes | partial | Summary says the heater relay is "compared with the process recipe"; the source compares the zone setpoint with the recipe. Verbatim procedure is correct (incl. lockout/tagout). |
| q02 | partial | yes | partial | Summary: "ensure the sensor is calibrated if defective"; source: replace a defective sensor and calibrate the new one. |
| q05 | partial | yes | partial | Summary: "If outside the range, replace the sensor"; source: an out-of-range current confirms an invalid signal (could be a wire break); replace only if defective after comparison with a reference thermometer. |
| q06 | partial | yes | partial | Threshold text says "S4 15 m³/h reaches the critical limit" although the message says "below 15 m³/h": the parser loses the inequality. This is a Python bug, not an LLM error. |
| q09 | partial | yes | yes | One combined priority "Critical" is shown for E-403 and E-405, although E-403 is Routine. |
| q12 | yes | partial | yes | Misses "by telephone to the supervisor desk (extension 2100)". |
| q14 | no | partial | no | "Yes, low supply voltage can cause E-405" is stated in EC 6, but EC 6 is not cited; the cited excerpts do not support the claim, and E-101 is not named. |
| q15 | partial | partial | partial | Summary makes reporting within 15 minutes a condition for restoring power. TG 4.5 checks missing (known gap). |
| q23 | no | no | yes | "Not found" instead of the expected answer (no warranty period; service administration). Known limitation; no invented information. |

## Actions
1. Threshold parser must keep the inequality ("below 15" means < 15) and show it in the
   text (q06). Distinguish a confirmed code from a conditional, precautionary one
   (threshold value without duration).
2. Narrow the LLM summary to answering the user's question; it must not paraphrase
   procedure steps (q01, q02, q05, q15).
3. Several codes: show the priority per code; the highest is only the routing priority (q09).
4. Step 7: verify that q16 (E-999) produces documented_priority "unknown" and the
   manual-review route in the structured output, not only the text "Not found".
5. Step 7: incident messages go to the triage, documentation questions to /query
   (q07, q10, q11, q12, q13 would otherwise create manual-review tasks).
