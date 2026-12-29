"""The API box of the diagram.

Run:  uvicorn backend.main:app --reload --port 8000
"""

import uuid

from fastapi import FastAPI, HTTPException

from backend import agent
from backend.config import settings
from backend.log import get_logger
from backend.schemas import AgentResponse, ChatRequest, ResumeRequest

log = get_logger("api")

app = FastAPI(title="Autonomous AI Agent", version="1.0")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": settings.model,
        "google_token": settings.token_path.exists(),
    }


# Sync endpoints: FastAPI runs them in a thread pool, so a slow LLM or Google call
# doesn't block other requests.
@app.post("/chat", response_model=AgentResponse)
def chat(req: ChatRequest) -> AgentResponse:
    thread_id = req.thread_id or uuid.uuid4().hex
    try:
        return agent.chat(thread_id, req.message)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("chat failed")
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc


@app.post("/resume", response_model=AgentResponse)
def resume(req: ResumeRequest) -> AgentResponse:
    """Send the human's approve / edit / reject decisions for the paused actions."""
    try:
        return agent.resume(req.thread_id, req.decisions)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("resume failed")
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc
