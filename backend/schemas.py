"""Request and response models shared by the API and the UI."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    # Leave empty to start a new conversation; the response returns the id to reuse.
    thread_id: str | None = None


class PendingAction(BaseModel):
    """A tool call paused at the Human Approval Gate."""

    name: str
    args: dict[str, Any]
    description: str = ""
    allowed_decisions: list[str] = ["approve", "edit", "reject"]


class Decision(BaseModel):
    """The human's answer for one pending action, in the same order as `pending`."""

    type: Literal["approve", "edit", "reject"]
    # For "edit": the full, corrected tool arguments.
    args: dict[str, Any] | None = None
    # For "reject": optional reason passed back to the agent.
    message: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    decisions: list[Decision]


class AgentResponse(BaseModel):
    thread_id: str
    status: Literal["done", "needs_approval"]
    # The agent's latest reply (empty while waiting for approval, unless it said something).
    reply: str = ""
    pending: list[PendingAction] = []
