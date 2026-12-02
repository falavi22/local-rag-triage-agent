# local-rag-triage-agent

A local support assistant for technical documentation. It reads error messages,
support requests and log excerpts, finds the matching parts of three manuals,
and proposes a solution with its sources. It decides from the documents whether
a problem is Routine or Critical, and an n8n workflow sends it to the right team
by email. Everything runs on your machine: Ollama, ChromaDB, FastAPI, n8n, Mailpit.

```
message ──> n8n webhook ──> POST /query (FastAPI)
                               │  triage in Python: error code, priority, procedure
                               │  RAG: ChromaDB + BM25 ──> Ollama LLM writes a short answer
                               v
            routing_priority: Routine ──> maintenance team   ┐
                              Critical ──> shift supervisor  ├─ email (Mailpit, local)
                              unknown  ──> manual review     ┘
```

## Setup

```sh
docker compose up -d
```

That is all: every setting has a default. The first start pulls the models
(about 2 GB) and builds the index; later starts are fast. A `.env` file is only
needed for overrides, such as a larger model or other ports (see
`.env.example`).

Then open:
- n8n: http://localhost:5678. On the first visit n8n asks you to create an owner
  account (local only, any email and password). The workflow "RAG Triage Agent"
  is already imported and active.
- Mailpit (the local inbox): http://localhost:8025
- API docs: http://localhost:8000/docs

Send a message through the workflow:

```sh
curl -s -X POST http://localhost:5678/webhook/triage \
  -H 'Content-Type: application/json' \
  -d '{"message": "Error E-404 at sensor 3: temperature exceeded"}'
```

Or ask the API directly:

```sh
curl -s -X POST http://localhost:8000/query \
  -H 'Content-Type: application/json' \
  -d '{"question": "What is the nominal airflow of the cooling fan?"}'
```

## Where each part of the task is done

| Task | Where |
|---|---|
| RAG pipeline in Python with 2–3 documents, chunking, ChromaDB, local LLM via Ollama | `documents/` (3 PDFs); `app/rag/extract.py`, `chunking.py`, `index.py`, `retrieve.py`, `answer.py` |
| Every answer cites its sources (document, page, section) | `app/rag/answer.py`, built from chunk metadata, never by the LLM |
| Clear "not found" answer | `app/rag/answer.py`: "Not found in the provided documentation." |
| FastAPI `POST /query` with solution and sources | `app/api.py` (Pydantic models `QueryRequest`, `QueryResponse`) |
| n8n workflow: message → `/query` → routine or critical → structured result | `n8n/triage-workflow.portable.json`, imported by `n8n/start-n8n.sh`; webhook response and emails |
| Critical problems are forwarded with priority | `app/rag/triage.py` (`routing_priority`); Critical route emails the shift supervisor |
| `docker compose up` starts everything | `compose.yaml`, `Dockerfile` |
| Model names from environment variables | `OLLAMA_MODEL`, `EMBEDDING_MODEL` (`app/rag/config.py`, `compose.yaml`) |
| Type hints, Pydantic, pytest | all of `app/`; `tests/` |
| Reasons for the main choices | this README and `REASONING.md` |

## How it works

### Routine or Critical
The LLM never decides the priority. Python reads the rules from the documents:
the priority of each error code, the required handling, the procedure, the
sensor limits and the triggering conditions.

1. **Error code.** A code in the message (E-404, e404, E 404) is used. Without a
   code, a measured value is compared with the sensor limits (for example
   "vibration 8 mm/s for 20 s" gives E-502). Without that, a symptom from the
   quick-reference table is used, but only if exactly one code matches.
2. **Value check.** If the message has a code and a value for that code's
   sensor, the value is checked against the code's documented condition. If it
   meets a Critical code's condition, that code is added and the message is
   Critical. If it contradicts a Routine code in any other way, the message goes
   to manual review.
3. **Routing priority.** The highest documented priority of the codes found.
   No documented code, or a contradicted Routine code, gives `unknown`, which
   means manual review. A message counts as Routine only when the documents say
   Routine.

The API returns `routing_priority` and a short `routing_reason` (for example
"documented priority of E-404" or "value contradicts E-403"), and n8n routes on
`routing_priority` only, never on the answer text. The answer shows the key
facts, a short LLM summary, and the procedure word for word.

### Sources
Each chunk stores its document, page and section as metadata; the sources of an
answer are built from the metadata of the excerpts the LLM used.

## Main choices

- **Chunks follow the document structure**: one numbered section per chunk,
  plus one chunk per row of entity tables (error codes, sensors), and no overlap.
  Sections are short (median about 106 tokens, largest 387), so a procedure is
  never cut in half. Fixed-size chunks split procedures and tables.
- **ChromaDB** runs inside the Python process with a persistent folder: no extra
  server, metadata stored next to each vector. Retrieval is hybrid: dense
  vectors plus BM25, fused with Reciprocal Rank Fusion. BM25 finds exact codes
  such as E-403 versus E-404, which embeddings mix up.
- **Models**: `qwen3:1.7b` (LLM) and `qwen3-embedding:0.6b` (embeddings) through
  Ollama. Both are small enough for a normal CPU, and need no torch. The LLM has
  a narrow job: write a short answer from the retrieved text. Priority,
  procedure and sources do not depend on it.

### Changing the model
```sh
OLLAMA_MODEL=qwen3:4b docker compose up -d
```
The model is pulled at start. A new `EMBEDDING_MODEL` works the same way; the
index is built again into a new collection for that model. Put the setting in
`.env` to keep it.

## Ports

All ports are bound to `127.0.0.1`.

| Service | Variable | Default |
|---|---|---|
| RAG API | `RAG_PORT` | 8000 |
| n8n editor and webhook | `N8N_PORT` | 5678 |
| Mailpit inbox | `MAILPIT_PORT` | 8025 |

If a port is in use: `N8N_PORT=5680 docker compose up -d` (the webhook is then
on port 5680). Inside the compose network nothing changes.

## Results

### Where to see them
- **Webhook response**: `route`, `workflow_status`, `notification_status`
  (`sent` or `failed`), `result` (the full API response) and `error` (if the
  API failed).
- **Mailpit**: every email the workflow sent. No email leaves the machine.
- **n8n**: workflow "RAG Triage Agent", tab *Executions*.

| routing_priority | Route | Email to |
|---|---|---|
| `Routine` | `routine` | maintenance team |
| `Critical` | `critical` | shift supervisor |
| anything else, or an API error | `manual_review` | support desk |

Documentation questions without an error code are answered by the API, but go
to manual review through the workflow: the system cannot reliably tell a
question from an undocumented incident.

### Evaluation
23 frozen questions (`eval/questions.json`), final run with the default
settings, details in `eval/results.md`:

| | `/query` answer only | Triage (what `/query` returns for messages) |
|---|---|---|
| Unanswerable questions answered "not found" | 4/4 | 4/4 |
| Answerable questions answered | 17/19 | 18/19 |
| Answers with all key facts | 12/19 | 17/19 |
| Numbers not supported by the documents | 0 | 0 |

Retrieval: Hit@5 0.95, Recall@10 0.97, MRR 0.753. Earlier runs were rated by
two independent LLM-assisted reviews: triage answers fully correct, complete
and faithful in 17 of 23 cases, plain `/query` answers in 11 of 23.

### Tests

```sh
pip install -r requirements-dev.txt
pytest -m "not integration"
```

Unit tests need no Ollama. The integration tests use a running Ollama and a
local index, and are skipped when Ollama is not reachable:

```sh
export OLLAMA_BASE_URL=http://127.0.0.1:11434 CHROMA_DIR=.chroma_local
python -m app.rag.index
pytest -m integration
```

## Known limitations

- **Small model**: the LLM summary sometimes retells procedure steps or bends a
  condition, and `/query` answers can repeat steps or call a Routine error
  urgent. The priority and the verbatim procedure do not depend on it; a
  stronger model can be set with `OLLAMA_MODEL`.
- **Invented steps**: for documentation questions without a procedure the
  small model still adds generic steps ("Verify the port number specified in
  the documentation"), although the prompt forbids it.
- **Answers vary between runs**, even at temperature 0 with a fixed seed.
- **Strict code detection**: a symptom must match the quick-reference table
  exactly; anything else goes to manual review (precision over recall).
- **Value check coverage**: E-405, E-101, E-102 and E-601 have no sensor-table
  limit, so their values are not checked; a value without a sensor ID whose unit
  several sensors share (°C) is not checked either.
- **Fixed unit list**: values are read only with known units (°C, mm/s, m³/h,
  mA, V, s, min, h …). A value with another unit is not compared with any limit.
- **Document conventions**: the rules expect codes like E-404, sensor IDs like
  S3, and the table headings of these manuals (listed in `REASONING.md`).
- **Gaps**: "checks before normal operation" (Troubleshooting 4.5) names no code
  and is not part of any procedure; the warranty question gets "not found".
- **Evaluation**: 23 questions written with knowledge of the documents, reviewed
  by two independent LLM-assisted reviews, not by domain experts.

## Future work

- **Verified LLM code suggestion** for messages without a code: the LLM suggests
  a code, RAG retrieves its definition, Python checks what it can (the code
  exists, numbers against limits), and an independent model checks that the
  evidence matches the message. Routine only if every check passes. The current
  design puts reliability before flexibility.
- A held-out question set written without looking at the tuning, and repeated
  runs to measure the variation.
- Rules read from more document layouts (other table headings, units, code
  formats).
