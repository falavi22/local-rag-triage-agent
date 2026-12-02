# Review round 2 (after the Step 6 fixes)

Method: two independent LLM-assisted reviews (Claude: the 12 changed rows per file;
ChatGPT: all 23 rows per file, see review_round2_notes_chatgpt.md). The review files hold
the merged ratings, stricter rating per cell.

Agreement: triage 22 of 23 rows identical (only q14 differs), /query 19 of 23 identical
(q02, q21, q22, q23 differ; ChatGPT stricter on completeness).

Merged result: triage 18/3/2 correct, 19/3/1 complete, 19/3/1 faithful, 17 of 23 fully
correct; /query 19/2/2, 12/7/4, 19/3/1, 11 of 23.

## Triage (eval/review_triage.md)

| | correct (yes/partial/no) | complete | faithful | fully correct |
|---|---|---|---|---|
| Step 6, first run (merged review) | 15 / 6 / 2 | 19 / 3 / 1 | 17 / 5 / 1 | 14 of 23 |
| Step 6, after fixes | 18 / 3 / 2 | 19 / 3 / 1 | 19 / 3 / 1 | 17 of 23 |

Fixed: q01, q02, q05 (summary no longer distorts the procedure), q09 (priority per code),
q21 (dangerous LLM summary "you can continue" caught by the guard, template shown).

Remaining:

| id | correct | complete | faithful | reason |
|---|---|---|---|---|
| q06 | partial | yes | partial | Threshold text now keeps "< 15" and marks the code as conditional. Summary makes reporting conditional ("if the airflow is still below 15 m³/h, report"); reporting is always required for a Critical error. |
| q12 | yes | partial | yes | Misses telephone / extension 2100. |
| q14 | no | partial | no | Claim stated in EC 6, but EC 6 is not cited; E-101 not named (known limitation). |
| q15 | partial | partial | partial | Cites "Section 4.3" instead of 4.4; adds "after the cause has been resolved"; TG 4.5 gap. |
| q20 | partial | yes | partial | Conclusion correct and the reference measurement is mentioned, but the summary states "the temperature at S3 is 60 °C or higher", which is unknown because the reading is invalid. |
| q23 | no | no | yes | "Not found" (known limitation). |

## /query (eval/review_step6.md)

| | correct (yes/partial/no) | complete | faithful | fully correct |
|---|---|---|---|---|
| Step 5 | 19 / 2 / 2 | 15 / 6 / 2 | 15 / 7 / 1 | 12 of 23 |
| Step 6 (safety instruction, citation rule b) | 20 / 2 / 1 | 14 / 5 / 4 | 19 / 4 / 0 | 13 of 23 |

New finding: three answers are cut off after an introduction ending with ":" (q03 "The
following steps should be taken:", q04 "Follow these steps to resolve E-102:", q22 "The
steps to resolve this are:"). The steps are missing. Likely cause: the model starts a list
that does not end up in the "answer" field of the JSON output. To be investigated.

Other notes:
- q21 is now correct in /query too (stop the conveyor, E-502), with unchanged /query code.
  The same code gave the dangerous answer in Step 5: run-to-run variation of the small
  model, which is why the safety decision must not depend on the LLM.
- q22 still says "Routine ... requires immediate action" (contradiction; /query has no guard).
- q01 /query lists all steps including lockout/tagout but does not state the priority.
- q05 /query omits "do not override the safe state" and does not name E-405.
