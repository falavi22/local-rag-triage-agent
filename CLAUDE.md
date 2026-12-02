# Agent instructions

## Project
Local RAG triage agent for technical support. Incoming error messages, support
requests and log excerpts are matched against technical documentation; the system
proposes a solution with its sources and forwards critical problems with priority.
Every component should be easy to read, explain and review.

## Context files
Read at the start of every session:
1. REQUIREMENTS.md – what the system must do
2. STATUS.md – current state and next step
3. REASONING.md – engineering decisions
4. PLAN.md – specification of each step

## Rules
- Everything runs locally. No cloud or paid AI APIs.
- Language: English (documents, queries and answers).
- Citations (document, page, section) are built from chunk metadata, never by the LLM.
- Model names (LLM and embeddings) come from environment variables.
- No new ML dependencies (e.g. torch, sentence-transformers) without approval.

## Branches
- Tag `v1`: last fully working version. Never move or delete it.
- Branch `rag-rebuild`: current work. Merged into main only when all tests pass
  and `docker compose up` works.

## Permissions
- Without asking: app/, tests/, STATUS.md, REASONING.md, the v1 and Rebuild
  columns in REQUIREMENTS.md
- Ask first: requirements.txt, compose.yaml, .env.example, README.md, n8n/, documents/
- Never: rewrite git history, push, delete files (except deletions listed in an
  approved step plan)

## Scope
Work only on the current step. No unrequested features or refactoring.
Suggestions go under "Open questions" in STATUS.md.

## Code
- New RAG code: package app/rag/. Old modules stay unchanged until Step 7.
- Python with type hints; Pydantic models for API input and output.
- pytest tests in tests/ for every function that matters.
- Configuration via .env; no hard-coded paths, model names or URLs.

## Known pitfalls
- Docker commands may require permissions the agent does not have; ask the user.
- Ollama runs inside the compose stack (exposed on 127.0.0.1:11434 when needed).
- ChromaDB metadata accepts scalar values only; store lists as comma-separated strings.
- app/rag_answer.py, app/triage_evidence.py and app/recurrence.py depend on the
  previous documents and will fail with the new ones; they are replaced in Step 7.
- Table detection depends on the PyMuPDF version: newer versions miss the
  E-101/E-102 table on page 2 of error_codes.pdf. Keep the pinned version;
  tests/test_extract.py checks the table counts.

## When unsure
Ask instead of guessing.

## Design principles
1. Before designing a step, inspect the actual data and report patterns,
   exceptions and likely problems.
2. Prefer general rules over rules tailored to the current documents when the
   cost is small; when a rule depends on the current documents, state that
   assumption in REASONING.md.
3. Do not build for hypothetical cases that do not occur in the data; keep the
   solution as simple as the data allows.
4. Every exception found in the data gets a test.
5. From Step 7 on, only fix wrong or unsafe answers, anything that breaks the
   demo or the docker compose setup, anything that prevents the system from
   running on other hardware or with a different model, and gaps in the
   requirements listed in REQUIREMENTS.md; record every other weakness as a
   known limitation in REASONING.md instead of adding new logic.

## Workflow
1. Read the context files.
2. Propose a short plan for the current step and wait for approval.
3. Implement and run the tests. Failures of old RAG modules caused by the new
   documents are reported, not fixed.
4. Summarise what was done and why.
5. Update STATUS.md and REASONING.md; mark verified items in the Rebuild column
   of REQUIREMENTS.md.
6. After approval, commit the step.

Whenever something is deferred to a later step, record it immediately as an
explicit item under "Open questions" in STATUS.md, with the step number it
belongs to.
