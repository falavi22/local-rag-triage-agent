# Project instructions for the coding agent

## Goal
Take-home task: a local RAG triage agent for technical support (see TASK.md).
Deadline: Friday, 4 December 2026 (Git repo + short live demo).
The owner (Farzaneh) must be able to explain every part in the demo, so clarity
beats cleverness.

## Read first, every session
1. TASK.md – what must be delivered (acceptance checklist)
2. status.md – where we are, what is next
3. reasoning.md – why things are the way they are
4. docs/rag_rebuild_plan.md – the detailed plan for each step

## Hard rules
- Everything runs locally. No cloud or paid AI APIs.
- English only (documents, questions, answers).
- Citations (file, page, section) come from chunk metadata, never from the LLM.
- Model names (LLM and embeddings) come from environment variables, never hard-coded.
- No new ML dependencies (torch, sentence-transformers, ...) without approval.

## Safety of the submission
- The tag `v1-submittable` marks the last version that fully works. Never move or delete it.
- New work happens on the branch `rag-rebuild`. Merge into main only when all tests
  pass and `docker compose up` works.

## Permissions
- May change without asking: app/, tests/, status.md, reasoning.md, TASK.md checkboxes
- Ask before changing: requirements.txt, compose.yaml, .env.example, README.md,
  n8n workflows, anything in documents/
- Never: delete files, rewrite git history, push

## Scope
Work only on the task of the current step. Do not add features, refactor
unrelated code or "improve" things that were not asked for. If you see something
worth changing, write it under "Open questions" in status.md instead.

## Where new code goes
The new RAG code lives in the package app/rag/. Old modules stay untouched until
Step 7, where they are replaced.

## Conventions
- Python with type hints; Pydantic models for API input and output
- Tests with pytest in tests/; every new function that matters gets a test
- Configuration via .env (never hard-code paths, model names or URLs)
- Small, readable functions; short comments only where the "why" is not obvious

## Known pitfalls
- Long pasted messages get cut off: the task description lives in files, not in chat.
- Docker needs permission the agent may not have: ask the owner to run docker commands.
- Ollama runs inside the compose stack (exposed only on 127.0.0.1:11434 when needed).
- ChromaDB metadata accepts only scalar values: store lists as comma-separated strings.
- The old RAG modules (app/rag_answer.py, app/triage_evidence.py, app/recurrence.py)
  were built for the old documents and will break. Do not fix them; they are
  replaced in Step 7.
- page.find_tables() does not detect every table (e.g. the E-101/E-102 table on
  page 2 of error_codes.pdf). Always check table counts against the PDF.

## When unsure
Ask. Do not guess, and do not work around a blocker silently.

## Workflow (one step at a time)
1. Read TASK.md, status.md and reasoning.md.
2. Propose a short plan for the next step only. Wait for approval.
3. Implement and run the tests. New tests must pass. Old tests that fail only
   because the documents changed (old RAG modules) are reported, not fixed.
4. Explain in simple words what you did and why.
5. Update status.md (done / next), tick TASK.md items that now really work,
   and add new decisions to reasoning.md.
6. Wait for approval, then make one small git commit for this step.
