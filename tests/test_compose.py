"""Static tests for Step 7 – compose.yaml (no Docker needed).

They check the wiring that `docker compose up` depends on: the new indexer and
API modules, the model names from the environment, the local-only mail
catcher, and that every published host port is configurable and bound to
127.0.0.1.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
PORT = re.compile(r"^127\.0\.0\.1:\$\{(?P<var>[A-Z][A-Z0-9_]*):-(?P<default>\d+)\}:\d+$")
RAG_VARIABLES = {"OLLAMA_MODEL", "OLLAMA_NUM_CTX", "EMBEDDING_MODEL", "EMBEDDING_QUERY_INSTRUCTION",
                 "OLLAMA_BASE_URL", "DOCUMENTS_DIR", "CHROMA_DIR"}


def published_ports() -> list[tuple[str, str]]:
    return [(name, port) for name, service in SERVICES.items() for port in service.get("ports", [])]


def test_indexer_and_api_use_the_new_modules() -> None:
    assert SERVICES["rag-index"]["command"] == ["python", "-m", "app.rag.index"]
    assert SERVICES["rag-api-v2"]["command"][:2] == ["uvicorn", "app.api:app"]


@pytest.mark.parametrize("service", ["rag-index", "rag-api-v2"])
def test_rag_services_get_every_setting(service: str) -> None:
    environment = SERVICES[service]["environment"]
    assert set(environment) == RAG_VARIABLES
    assert environment["OLLAMA_BASE_URL"] == "http://ollama:11434"  # inside the compose network


def test_model_names_come_from_the_environment() -> None:
    raw = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "${OLLAMA_MODEL:-" in raw and "${EMBEDDING_MODEL:-" in raw
    init = SERVICES["ollama-init"]
    assert set(init["environment"]) >= {"OLLAMA_MODEL", "EMBEDDING_MODEL"}
    command = " ".join(init["command"])
    assert '"$$EMBEDDING_MODEL"' in command and '"$$OLLAMA_MODEL"' in command
    assert "qwen3" not in command  # no fixed model name in the pull


def test_every_published_port_is_configurable_and_local() -> None:
    ports = published_ports()
    assert {name for name, _ in ports} == {"rag-api-v2", "n8n", "mailpit"}
    for name, port in ports:
        match = PORT.match(port)
        assert match, f"{name}: {port}"
        assert f"{match['var']}={match['default']}" in ENV_EXAMPLE  # documented with its default


def test_mailpit_is_pinned_and_n8n_waits_for_it() -> None:
    assert re.fullmatch(r"axllent/mailpit:v\d+\.\d+\.\d+", SERVICES["mailpit"]["image"])
    assert "mailpit" in SERVICES["n8n"]["depends_on"]


def test_images_are_pinned() -> None:
    for name, service in SERVICES.items():
        if "image" in service:
            tag = service["image"].rsplit(":", 1)
            assert len(tag) == 2 and tag[1] not in ("latest", "edge"), name


def test_no_service_refers_to_deleted_modules() -> None:
    raw = (ROOT / "compose.yaml").read_text(encoding="utf-8") + (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for old in ("app.index_documents", "app.rag_answer", "extract_pdf", "app.triage_agent"):
        assert old not in raw
