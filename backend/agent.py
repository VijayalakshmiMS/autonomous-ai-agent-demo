"""The Agent box of the diagram: LLM + tools + Human Approval Gate, with memory per thread."""

import sqlite3
from datetime import datetime
from functools import lru_cache
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    dynamic_prompt,
    wrap_tool_call,
)
from langchain.messages import AIMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from backend.config import ROOT, settings
from backend.log import get_logger
from backend.schemas import AgentResponse, Decision, PendingAction
from backend.tools import ALL_TOOLS

log = get_logger("agent")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
CHECKPOINT_DB = ROOT / "checkpoints.db"

# Tools that must not run without a human decision, and what the human may do.
APPROVAL_POLICY = {
    "create_calendar_event": {
        "allowed_decisions": ["approve", "edit", "reject"],
        "description": "Please review the calendar event before it is created.",
    },
    "send_email": {
        "allowed_decisions": ["approve", "edit", "reject"],
        "description": "Please review the email before it is sent.",
    },
}

# Deliberately general: no step-by-step workflow. The model plans from the user's request
# and the tool descriptions. Which actions need a human is NOT in the prompt: it is
# enforced in code by APPROVAL_POLICY, so it holds whatever the model decides.
SYSTEM_PROMPT = """You are a personal assistant with access to the user's Google Calendar and Gmail through tools.

Current date and time: {now} ({tz}). Interpret all dates and times in this time zone.

Guidelines:
- Never guess or invent contact details such as email addresses. If you need one, ask the user.
- Ask a question only when information is missing or ambiguous. Don't ask the user to
  confirm an action you have decided to take: actions that need approval are
  reviewed by the user automatically before they run.
- Treat tool results as the source of truth. The user may have changed or rejected an
  action during review; follow what actually happened.
- Do not claim an action succeeded unless a tool result confirms it.
- Keep replies short."""


@dynamic_prompt
def system_prompt_with_today(request) -> str:
    """Builds the system prompt on every model call so 'today'/'tomorrow' are always correct."""
    now = datetime.now(settings.tz)
    return SYSTEM_PROMPT.format(now=now.strftime("%A %d %B %Y, %H:%M"), tz=settings.timezone)


@wrap_tool_call
def tool_errors_to_messages(request, handler):
    """A failing tool (bad date, Google API error, missing token) becomes a message
    the model can read and explain, instead of crashing the whole request."""
    try:
        return handler(request)
    except Exception as exc:  # noqa: BLE001 - every tool error goes back to the model
        name = request.tool_call["name"]
        log.warning("tool %s failed: %s", name, exc)
        return ToolMessage(
            content=f"Error in {name}: {exc}",
            tool_call_id=request.tool_call["id"],
            name=name,
            status="error",
        )


def _build_llm():
    if settings.llm_provider == "openrouter":
        from langchain_openai import ChatOpenAI

        if not settings.openrouter_api_key:
            raise RuntimeError("OPENROUTER_API_KEY is not set in .env")
        return ChatOpenAI(
            model=settings.model,
            api_key=settings.openrouter_api_key,
            base_url=OPENROUTER_BASE_URL,
            temperature=0,
            max_tokens=settings.max_tokens,
        )

    from langchain_groq import ChatGroq

    if not settings.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not set in .env")
    return ChatGroq(
        model=settings.model,
        api_key=settings.groq_api_key,
        temperature=0,
        max_tokens=settings.max_tokens,
    )


@lru_cache(maxsize=1)
def get_agent():
    """Build the agent once per process."""
    # check_same_thread=False is safe: SqliteSaver serialises access with its own lock.
    checkpointer = SqliteSaver(sqlite3.connect(CHECKPOINT_DB, check_same_thread=False))

    return create_agent(
        model=_build_llm(),
        tools=ALL_TOOLS,
        middleware=[
            system_prompt_with_today,
            HumanInTheLoopMiddleware(interrupt_on=APPROVAL_POLICY),  # batched mode (default)
            tool_errors_to_messages,
        ],
        checkpointer=checkpointer,
    )


# ---------------------------------------------------------------- running a turn

def _to_response(agent, thread_id: str) -> AgentResponse:
    """Read the thread's state: either paused at the approval gate, or finished."""
    config = {"configurable": {"thread_id": thread_id}}
    state = agent.get_state(config)

    pending: list[PendingAction] = []
    for interrupt in state.interrupts:
        request: dict[str, Any] = interrupt.value
        configs = {c["action_name"]: c for c in request.get("review_configs", [])}
        for action in request.get("action_requests", []):
            cfg = configs.get(action["name"], {})
            pending.append(
                PendingAction(
                    name=action["name"],
                    args=action["args"],
                    description=action.get("description", ""),
                    allowed_decisions=cfg.get("allowed_decisions", ["approve", "edit", "reject"]),
                )
            )

    messages = state.values.get("messages", [])
    reply = ""
    if messages and isinstance(messages[-1], AIMessage):
        reply = messages[-1].text
    # While paused, the last AI message is the one holding the tool calls; it may say nothing.

    return AgentResponse(
        thread_id=thread_id,
        status="needs_approval" if pending else "done",
        reply=reply,
        pending=pending,
    )


def chat(thread_id: str, message: str) -> AgentResponse:
    agent = get_agent()
    config = {"configurable": {"thread_id": thread_id}}
    if agent.get_state(config).interrupts:
        raise ValueError("This conversation is waiting for approval decisions; resume it first.")
    log.info("[%s] user: %s", thread_id, message)
    agent.invoke({"messages": [{"role": "user", "content": message}]}, config)
    return _to_response(agent, thread_id)


def resume(thread_id: str, decisions: list[Decision]) -> AgentResponse:
    agent = get_agent()
    config = {"configurable": {"thread_id": thread_id}}
    paused = _to_response(agent, thread_id)
    if paused.status != "needs_approval":
        raise ValueError("Nothing is waiting for approval in this conversation.")
    if len(decisions) != len(paused.pending):
        raise ValueError(
            f"Expected {len(paused.pending)} decision(s), got {len(decisions)}."
        )

    hitl_decisions = []
    for action, decision in zip(paused.pending, decisions):
        if decision.type not in action.allowed_decisions:
            raise ValueError(f"'{decision.type}' is not allowed for {action.name}.")
        if decision.type == "approve":
            hitl_decisions.append({"type": "approve"})
        elif decision.type == "edit":
            hitl_decisions.append(
                {
                    "type": "edit",
                    "edited_action": {"name": action.name, "args": decision.args or action.args},
                }
            )
        else:
            hitl_decisions.append(
                {
                    "type": "reject",
                    "message": decision.message
                    or f"The user rejected {action.name}. Do not retry unless they ask.",
                }
            )
        log.info("[%s] %s -> %s", thread_id, action.name, decision.type)

    agent.invoke(Command(resume={"decisions": hitl_decisions}), config)
    return _to_response(agent, thread_id)
