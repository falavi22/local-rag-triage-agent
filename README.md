# local-rag-triage-agent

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
