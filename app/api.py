
import logging
import urllib.error
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.rag_answer import run_rag, run_triage


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Local RAG Technical Support API",
    description="Local RAG and technical support triage",
    version="1.1.0"
)


class QueryRequest(BaseModel):
    question: str = Field(
        min_length=1,
        max_length=10000
    )
    top_k: int = Field(default=8, ge=1, le=20)


class TriageRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=10000
    )


class Source(BaseModel):
    filename: str
    page: int


class QueryResponse(BaseModel):
    answer: str
    sources: list[Source]


class ForwardPayload(BaseModel):
    type: str
    priority: str
    recipient: str | None
    deadline_minutes: int | None
    message: str
    proposed_solution: str
    sources: list[Source]
    status: str


class TriageResponse(BaseModel):
    incoming_message: str
    error_code: str | None
    priority: Literal["Critical", "Routine", "Unknown"]
    answer: str
    sources: list[Source]
    escalation_required: bool
    routing: Literal[
        "urgent_escalation",
        "routine_queue",
        "manual_review"
    ]
    forward_payload: ForwardPayload | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


# Original RAG endpoint: unchanged output format.
@app.post("/query", response_model=QueryResponse)
def query_rag(request: QueryRequest, purpose: Literal["question", "solution", "priority"] = "question"):
    try:
        return run_rag(
            request.question.strip(),
            request.top_k,
            purpose=purpose
        )

    except (urllib.error.URLError, TimeoutError) as exc:
        logger.exception("Local LLM connection failed")
        raise HTTPException(
            status_code=503,
            detail="Local LLM unavailable."
        ) from exc

    except Exception as exc:
        logger.exception("RAG query failed")
        raise HTTPException(
            status_code=500,
            detail="RAG processing failed."
        ) from exc


# New endpoint for n8n and other applications.
@app.post(
    "/triage",
    response_model=TriageResponse,
    response_model_exclude_none=True
)
def triage_api(request: TriageRequest):
    try:
        return run_triage(request.message)

    except (urllib.error.URLError, TimeoutError) as exc:
        logger.exception("Local LLM connection failed")
        raise HTTPException(
            status_code=503,
            detail="Local LLM unavailable."
        ) from exc

    except Exception as exc:
        logger.exception("Triage processing failed")
        raise HTTPException(
            status_code=500,
            detail="Triage processing failed."
        ) from exc

