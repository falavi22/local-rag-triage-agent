# Requirements

The system matches incoming error messages, support requests and log excerpts
against technical documentation, proposes a solution with its sources, and
forwards critical problems with priority.

- **v1**: state of tag `v1`, verified from the code
- **Rebuild**: state of branch `rag-rebuild`, verified after each step

| Requirement | v1 | Rebuild |
|---|---|---|
| **Functionality** | | |
| RAG pipeline in Python: 2–3 sample documents, chunking, vector database (ChromaDB), local LLM via Ollama | ✅ 3 PDFs, fixed-size chunks (900/150), ChromaDB, Ollama chat | |
| Every answer cites its sources (document, page, section) | ⚠️ document and page only, no section (`Source` in app/api.py) | ✅ document, page and section from chunk metadata (app/rag/answer.py); `sources` of POST /query with filename, document, page and section (tests/test_api.py) |
| Clear "not found" answer when the documents do not contain the information | ✅ "Not found in the provided documentation." (`cited_answer`) | ✅ fixed rules plus the LLM (app/rag/answer.py); frozen set: 4/4 unanswerable questions "not found", 18/19 answerable answered (q23 known limitation); POST /query returns it with found=false (tests/test_api.py) |
| FastAPI service with `POST /query` returning the proposed solution and the sources | ✅ `answer` and `sources`; also `POST /triage` | ✅ app/api.py: answer, sources and the triage facts as separate fields (tests/test_api.py, unit and with Ollama); in compose from Step 7 (compose stage pending) |
| n8n workflow: a simulated incoming message (e.g. "Error E-404 at sensor 3: temperature exceeded") calls `/query`, is classified as routine or critical, and produces a structured result (webhook payload or email draft) | ⚠️ webhook calls `/triage`, not `/query`; classification happens in the API, n8n routes on `priority` and returns a webhook payload | ⚠️ webhook calls `POST /query`; routes on `documented_priority` (Routine, Critical, everything else and API errors to manual review); email per route via local Mailpit; webhook response with route, statuses and the API result (n8n/, tests/test_workflow.py, static); run end to end pending |
| Critical problems are forwarded with priority | ✅ `forward_payload` with priority "high", recipient and deadline; routing `urgent_escalation` | ⚠️ documented priority per code and required handling from the documents, highest priority as routing priority, threshold codes without a duration marked conditional, unknown cases "unknown" (app/rag/triage.py, tested); Critical route emails the shift supervisor with the required handling (n8n, static tests); run end to end pending |
| **Configuration and deployment** | | |
| `docker compose up` starts the complete system | | |
| LLM model name configurable via environment variable | ✅ `OLLAMA_MODEL` (app/rag_answer.py, compose.yaml) | ⚠️ `OLLAMA_MODEL` in app/rag/config.py; compose.yaml pulls and passes it (tests/test_compose.py, static); `docker compose up` pending |
| Embedding model name configurable via environment variable | ❌ hard-coded in app/index_documents.py and compose.yaml | ⚠️ `EMBEDDING_MODEL` in app/rag/config.py (verified with Ollama); compose.yaml pulls and passes it (tests/test_compose.py, static); `docker compose up` pending |
| **Documentation** | | |
| README: setup and reasons for the main choices (chunking, vector database, model) | ❌ title only | |
| **Code quality** | | |
| Pydantic validation for API input and output | ✅ request and response models in app/api.py | ✅ QueryRequest and QueryResponse in app/api.py; invalid input gives 422 (tests/test_api.py) |
| Type hints | ⚠️ only app/api.py and app/triage_agent.py | |
| pytest tests | ⚠️ triage and escalation only; no tests for extraction, chunking, retrieval | ⚠️ extraction, chunking, indexing, retrieval, answers, evaluation, documented rules, triage, API, compose and workflow (static) in tests/; end-to-end run pending |

Legend: ✅ verified · ⚠️ partly · ❌ missing · blank = not checked yet

## Constraints
- Fictitious or public documents only
- Local models only, no cloud APIs
