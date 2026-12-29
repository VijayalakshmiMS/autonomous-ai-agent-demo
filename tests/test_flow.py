"""End-to-end check of the agent loop with a scripted fake LLM and mocked Google APIs.

Needs no API key and no Google account.  Run:  python -m tests.test_flow
"""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from backend import agent, tools
from backend.schemas import Decision


class FakeToolModel(GenericFakeChatModel):
    """Replays scripted AI messages; ignores bound tools."""

    def bind_tools(self, tools, **kwargs):
        return self


def call(name, args, id_):
    return {"name": name, "args": args, "id": id_, "type": "tool_call"}


SCRIPT = [
    # Turn 1: check the calendar (no approval), then book (approval).
    AIMessage("", tool_calls=[call("get_available_slots",
              {"start": "2026-12-18T09:00:00", "end": "2026-12-18T18:00:00"}, "c1")]),
    AIMessage("", tool_calls=[call("create_calendar_event",
              {"summary": "Demo", "start": "2026-12-18T15:00:00", "end": "2026-12-18T15:30:00",
               "attendees": ["alex@example.com"]}, "c2")]),
    AIMessage("Booked the demo for Friday 15:00."),
    # Turn 2: draft (no approval).
    AIMessage("", tool_calls=[call("create_email_draft",
              {"to": ["alex@example.com"], "subject": "Thanks", "body": "Thanks!"}, "c3")]),
    AIMessage("Draft saved."),
    # Turn 3: send (approval) -> rejected.
    AIMessage("", tool_calls=[call("send_email",
              {"to": ["alex@example.com"], "subject": "Thanks", "body": "Thanks!",
               "draft_id": "d-1"}, "c4")]),
    AIMessage("OK, I did not send it."),
    # Turn 4: a Google error becomes a message, not a crash.
    AIMessage("", tool_calls=[call("get_available_slots",
              {"start": "2026-12-19T09:00:00", "end": "2026-12-19T18:00:00"}, "c5")]),
    AIMessage("Sorry, I could not read your calendar."),
]


def main():
    cal, gmail = MagicMock(), MagicMock()
    cal.freebusy().query().execute.side_effect = [
        {"calendars": {"primary": {"busy": [
            {"start": "2026-12-18T04:30:00Z", "end": "2026-12-18T06:30:00Z"}]}}},  # 10:00-12:00 IST
        RuntimeError("token.json not found"),
    ]
    cal.events().insert().execute.return_value = {"id": "e-1", "htmlLink": "https://cal/e-1"}
    gmail.users().drafts().create().execute.return_value = {"id": "d-1"}
    # Configuring the mocks above "called" them; start the checks from zero.
    cal.events().insert.reset_mock()
    gmail.users().drafts().create.reset_mock()

    db = Path(tempfile.mkdtemp()) / "checkpoints.db"
    with patch.object(agent, "_build_llm", lambda: FakeToolModel(messages=iter(SCRIPT))), \
         patch.object(agent, "CHECKPOINT_DB", db), \
         patch.object(tools, "calendar_service", lambda: cal), \
         patch.object(tools, "gmail_service", lambda: gmail):
        agent.get_agent.cache_clear()

        # 1) Check Calendar runs freely, Create Calendar Event stops at the gate.
        r = agent.chat("t1", "Book 30 min with alex@example.com on Friday at 3pm about the demo")
        assert r.status == "needs_approval", r
        assert [p.name for p in r.pending] == ["create_calendar_event"], r
        assert not cal.events().insert.called, "event created before approval!"
        print("1. paused at gate:", r.pending[0].args)

        # Can't chat while paused.
        try:
            agent.chat("t1", "hello")
            raise AssertionError("chat should be blocked while paused")
        except ValueError:
            pass

        # 2) Edit the event, then it is created with the edited args.
        edited = dict(r.pending[0].args, summary="Product demo")
        r = agent.resume("t1", [Decision(type="edit", args=edited)])
        assert r.status == "done", r
        body = cal.events().insert.call_args.kwargs["body"]
        assert body["summary"] == "Product demo", body
        assert body["attendees"] == [{"email": "alex@example.com"}]
        print("2. edited + created:", body["summary"], "|", r.reply)

        # 3) Draft runs without approval.
        assert not gmail.users().drafts().create.called
        r = agent.chat("t1", "Draft a thank-you to alex@example.com")
        assert r.status == "done" and gmail.users().drafts().create.called
        print("3. draft saved without approval |", r.reply)

        # 4) Send Email stops at the gate; reject means nothing is sent.
        r = agent.chat("t1", "Send it")
        assert [p.name for p in r.pending] == ["send_email"], r
        r = agent.resume("t1", [Decision(type="reject", message="Not yet")])
        assert r.status == "done"
        assert not gmail.users().drafts().send.called
        print("4. send rejected, nothing sent |", r.reply)

        # 5) Tool error is reported back to the model.
        r = agent.chat("t1", "What's free on the 19th?")
        assert r.status == "done", r
        msgs = agent.get_agent().get_state({"configurable": {"thread_id": "t1"}}).values["messages"]
        tool_msgs = [m for m in msgs if m.type == "tool"]
        assert "token.json not found" in tool_msgs[-1].content, tool_msgs[-1]
        free = [m for m in tool_msgs if m.tool_call_id == "c1"][0].content
        assert "09:00 to 10:00" in free and "12:00 to 18:00" in free, free
        print("5. tool error handled |", r.reply)
        print("\nFree-slot output from step 1:\n" + free)

        agent.get_agent.cache_clear()
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
