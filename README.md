# local-rag-triage-agent

## Sending a message through the workflow

```sh
curl -s -X POST http://localhost:5678/webhook/triage \
  -H 'Content-Type: application/json' \
  -d '{"message": "Error E-404 at sensor 3: temperature exceeded"}'
```

The n8n workflow sends the message to `POST /query` of the RAG API and routes it
on the field `documented_priority` only, never on the answer text:

| documented_priority | Route | Email (local, Mailpit) |
|---|---|---|
| `Routine` | `routine` | maintenance team |
| `Critical` | `critical` | shift supervisor |
| anything else (`unknown`, unknown code such as E-999, no code) or an API error | `manual_review` | support desk |

A message counts as Routine only when the documents say Routine. Documentation
questions without an error code (e.g. "What is the nominal airflow of the
cooling fan?") are answered by the API, but through the workflow they go to
manual review: the system cannot reliably tell a question from an undocumented
incident. Ask such questions directly at `POST /query` (port 8000).

### Where to see the results
- **Webhook response**: `route`, `workflow_status`, `notification_status`
  (`sent` or `failed`), `result` (the full API response: answer, sources, error
  codes, documented priority, required handling, procedures) and `error` (API
  error message, if any).
- **Mailpit inbox**: http://localhost:8025 shows every email the workflow sent.
  No email leaves the machine.
- **n8n execution history**: http://localhost:5678, workflow "RAG Triage
  Agent", tab *Executions*, shows each run node by node.

The workflow and its SMTP credential are imported from `n8n/` on every start of
the n8n container; changes made in the n8n editor are overwritten on restart
unless exported to `n8n/triage-workflow.portable.json`.

## Port conflicts

`docker compose up` publishes three ports, all bound to `127.0.0.1`:

| Service | Variable | Default |
|---|---|---|
| RAG API (`POST /query`) | `RAG_PORT` | 8000 |
| n8n editor and webhook | `N8N_PORT` | 5678 |
| Mailpit web UI (local inbox) | `MAILPIT_PORT` | 8025 |

If a port is already in use, override it for one run:

```sh
N8N_PORT=5680 docker compose up -d
```

or set it permanently in `.env` (copy `.env.example`). The webhook URL then uses
the new port, e.g. `http://localhost:5680/webhook/triage`. Inside the compose
network the services keep their internal ports, so nothing else changes.
