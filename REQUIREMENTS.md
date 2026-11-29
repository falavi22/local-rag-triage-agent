# Requirements

The system matches incoming error messages, support requests and log excerpts
against technical documentation, proposes a solution with its sources, and
forwards critical problems with priority.

- **v1**: state of tag `v1`, verified from the code
- **Rebuild**: state of branch `rag-rebuild`, verified after each step

| Requirement | v1 | Rebuild |
|---|---|---|
| **Functionality** | | |
| RAG pipeline in Python: 2–3 sample documents, chunking, vector database (ChromaDB), local LLM via Ollama | | |
| Every answer cites its sources (document, page, section) | | |
| Clear "not found" answer when the documents do not contain the information | | |
| FastAPI service with `POST /query` returning the proposed solution and the sources | | |
| n8n workflow: a simulated incoming message (e.g. "Error E-404 at sensor 3: temperature exceeded") calls `/query`, is classified as routine or critical, and produces a structured result (webhook payload or email draft) | | |
| Critical problems are forwarded with priority | | |
| **Configuration and deployment** | | |
| `docker compose up` starts the complete system | | |
| LLM model name configurable via environment variable | | |
| Embedding model name configurable via environment variable | | |
| **Documentation** | | |
| README: setup and reasons for the main choices (chunking, vector database, model) | | |
| **Code quality** | | |
| Pydantic validation for API input and output | | |
| Type hints | | |
| pytest tests | | |

Legend: ✅ verified · ⚠️ partly · ❌ missing · blank = not checked yet

## Constraints
- Fictitious or public documents only
- Local models only, no cloud APIs
