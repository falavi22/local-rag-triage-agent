# Task – acceptance checklist

Source: emails from Serkan (NeuroVexon). Technical contact: Adrian.
Deadline: Friday, 4 December 2026 – Git repository or zip.
Afterwards: short live demo meeting, where we explain our decisions.
They may start the system on their own hardware with a larger model.

The agent verifies each item against the repo and ticks it only when it really works.

## Required
- [ ] RAG pipeline in Python: 2–3 fictitious documents, chunking, vector database
      (ChromaDB), local model via Ollama; every answer cites its source
- [ ] FastAPI service with POST /query that returns the proposed solution and the sources
- [ ] Workflow (n8n): a simulated incoming message, e.g.
      "Error E-404 at sensor 3: temperature exceeded" → calls /query → decides
      "routine or critical" → structured output (webhook payload or email draft)
- [ ] `docker compose up` starts everything
- [ ] README: setup, and reasons for the choices (chunk size, vector database, model)
- [ ] LLM model name configurable with an environment variable; the README explains
      in a few lines why this model was chosen

## Optional (planned)
- [ ] Pydantic for validation
- [ ] Clear "not found" answer when the documents do not contain the information
- [ ] Type hints
- [ ] pytest tests

## Constraints
- Only fictitious or public documents
- Local models only, no cloud API
