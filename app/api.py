"""Step 7 – FastAPI service: POST /query for questions and incoming messages.

/query runs the triage (app/rag/triage.py): the error code, the documented
priority, the required handling and the procedure are decided in Python from
the documents; the LLM only writes the answer text. The facts are returned as
separate fields next to the answer, so a caller (the n8n workflow) can route on
routing_priority without reading the text.

- Message with an error code (from the message, a threshold check or the quick
  reference): answer = key facts, short summary and the verbatim procedure.
- Documentation question without a code: answer = the /query answer;
  routing_priority "unknown", code_source "none".
- Unknown code (e.g. E-999): "Not found in the provided documentation.",
  routing_priority "unknown".
- Code with a reported value that does not meet its documented condition:
  value_check names the mismatch; a Routine code is then routed as "unknown".

Errors: 422 invalid input, 503 Ollama not reachable, 500 anything else.
"""

import logging
import urllib.error
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.rag.answer import ANSWER_TOP_K, Llm, Source, ollama_llm
from app.rag.config import load_settings
from app.rag.retrieve import Retriever, open_retriever
from app.rag.rules import Rules
from app.rag.triage import TriageResult, rules_from_retriever, triage

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Local RAG Technical Support API",
    description="Answers questions and triages incoming messages from local technical documentation.",
    version="2.0.0",
)


# --- request and response models ------------------------------------------------

class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10000,
                          description="Question, error message or log excerpt.")
    top_k: int = Field(default=ANSWER_TOP_K, ge=1, le=20)


class SourceModel(BaseModel):
    filename: str
    document: str
    page: int
    section: str

    @classmethod
    def of(cls, source: Source) -> "SourceModel":
        return cls(filename=source.file, document=source.document, page=source.page,
                   section=source.section)


class Procedure(BaseModel):
    code: str
    text: str
    source: SourceModel


class QueryResponse(BaseModel):
    answer: str
    found: bool
    sources: list[SourceModel]
    error_codes: list[str]
    code_source: Literal["message", "threshold", "quick_reference", "none"]
    code_conditional: bool = Field(description="Threshold code without a reported duration: "
                                               "handled as a precaution, not confirmed.")
    routing_priority: Literal["Critical", "Routine", "unknown"] = Field(
        description="Decides the route: the highest documented priority of the codes; \"unknown\" "
                    "without a documented code or when a value contradicts a Routine code.")
    routing_reason: str = Field(description='Short reason, e.g. "documented priority of E-404", '
                                            '"value meets the condition of E-404", "value contradicts '
                                            'E-403", "no code found", "code not in the documents".')
    priority_per_code: dict[str, str] = Field(description="Documented priority of each code; "
                                                          "never changed by the value check.")
    required_handling: str | None
    threshold_check: str | None
    summary: str
    summary_replaced: bool = Field(description="The LLM summary was replaced by a template: it "
                                               "contradicted the priority, or a value check failed.")
    value_check: str | None = Field(description="A reported value that does not meet the documented "
                                                "condition of a code from the message; names the code "
                                                "whose condition it meets, if any.")
    procedures: list[Procedure]

    @classmethod
    def of(cls, result: TriageResult) -> "QueryResponse":
        return cls(
            answer=result.answer_text(),
            found=result.found,
            sources=[SourceModel.of(s) for s in result.sources] if result.found else [],
            error_codes=result.error_codes,
            code_source=result.code_source,
            code_conditional=result.code_conditional,
            routing_priority=result.routing_priority,
            routing_reason=result.routing_reason,
            priority_per_code=result.code_priorities,
            required_handling=result.required_handling,
            threshold_check=result.condition,
            summary=result.summary,
            summary_replaced=result.summary_replaced,
            value_check="\n".join(result.value_checks) or None,
            procedures=[Procedure(code=code, text=fact.value, source=SourceModel.of(fact.source))
                        for code, fact in result.procedures.items()],
        )


# --- pipeline -------------------------------------------------------------------

@dataclass(frozen=True)
class Pipeline:
    retriever: Retriever
    rules: Rules
    llm: Llm


@lru_cache(maxsize=1)
def get_pipeline() -> Pipeline:
    """Index, documented rules and LLM, built once on the first request."""
    retriever = open_retriever()
    return Pipeline(retriever, rules_from_retriever(retriever), ollama_llm(load_settings()))


# --- endpoints ------------------------------------------------------------------

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/query", response_model=QueryResponse)
def query(request: QueryRequest, pipeline: Annotated[Pipeline, Depends(get_pipeline)]) -> QueryResponse:
    try:
        result = triage(request.question.strip(), pipeline.retriever, pipeline.rules,
                        pipeline.llm, request.top_k)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        logger.exception("Ollama not reachable")
        raise HTTPException(status_code=503, detail="Local LLM (Ollama) not reachable.") from exc
    except Exception as exc:
        logger.exception("Query failed")
        raise HTTPException(status_code=500, detail="Query processing failed.") from exc
    return QueryResponse.of(result)
