"""The User Interface box of the diagram, including the Human Approval Gate.

Run:  streamlit run frontend/app.py
(start the API first: uvicorn backend.main:app --port 8000)
"""

import json
import os
from pathlib import Path

import requests
import streamlit as st


def _api_url() -> str:
    # Read API_URL from the environment or the project's .env, without importing the backend.
    if os.getenv("API_URL"):
        return os.environ["API_URL"]
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("API_URL="):
                return line.split("=", 1)[1].split("#", 1)[0].strip()
    return "http://localhost:8000"


API_URL = _api_url().rstrip("/")
TIMEOUT = 180

LABELS = {
    "create_calendar_event": "📅 Create calendar event",
    "send_email": "✉️ Send email",
}

st.set_page_config(page_title="AI Agent: Calendar + Gmail", page_icon="🤖")

ss = st.session_state
ss.setdefault("thread_id", None)
ss.setdefault("history", [])  # list of (role, text)
ss.setdefault("pending", [])


def call_api(path: str, payload: dict) -> dict | None:
    try:
        r = requests.post(f"{API_URL}{path}", json=payload, timeout=TIMEOUT)
    except requests.ConnectionError:
        st.error(f"Can't reach the API at {API_URL}. Is `uvicorn backend.main:app` running?")
        return None
    if not r.ok:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        st.error(f"API error {r.status_code}: {detail}")
        return None
    return r.json()


def handle(data: dict | None) -> None:
    if not data:
        return
    ss.thread_id = data["thread_id"]
    if data.get("reply"):
        ss.history.append(("assistant", data["reply"]))
    ss.pending = data.get("pending", [])


# ---------------------------------------------------------------- sidebar

with st.sidebar:
    st.header("Agent")
    try:
        h = requests.get(f"{API_URL}/health", timeout=5).json()
        st.success(f"API online · {h['llm_provider']} / {h['model']}")
        if not h["google_token"]:
            st.warning("No Google token yet. Run `python -m scripts.google_auth`.")
    except Exception:
        st.error(f"API offline at {API_URL}")
    st.caption(f"Thread: `{ss.thread_id or 'new'}`")
    if st.button("New conversation", use_container_width=True):
        ss.thread_id, ss.history, ss.pending = None, [], []
        st.rerun()
    st.divider()
    st.markdown(
        "**Try:**\n"
        "- What's free on my calendar tomorrow afternoon?\n"
        "- Book 30 min with alex@example.com on Friday at 3pm about the demo\n"
        "- Draft an email to alex@example.com thanking them for today\n"
        "- Send that draft"
    )

st.title("🤖 Calendar & Gmail Agent")

for role, text in ss.history:
    with st.chat_message(role):
        st.markdown(text)

# ---------------------------------------------------------------- Human Approval Gate

if ss.pending:
    st.subheader("🛑 Approval needed")
    st.caption("The agent wants to take these actions. Nothing happens until you decide.")

    with st.form("approval"):
        choices = []
        for i, action in enumerate(ss.pending):
            with st.container(border=True):
                st.markdown(f"**{LABELS.get(action['name'], action['name'])}**")
                if action.get("description"):
                    st.caption(action["description"])
                args = action["args"]
                if action["name"] == "send_email":
                    st.markdown(f"**To:** {', '.join(args.get('to') or [])}")
                    if args.get("cc"):
                        st.markdown(f"**Cc:** {', '.join(args['cc'])}")
                    st.markdown(f"**Subject:** {args.get('subject', '')}")
                    st.text(args.get("body", ""))
                elif action["name"] == "create_calendar_event":
                    st.markdown(f"**{args.get('summary', '')}**")
                    st.markdown(f"{args.get('start')} → {args.get('end')}")
                    if args.get("attendees"):
                        st.markdown(f"**Attendees:** {', '.join(args['attendees'])}")
                    if args.get("description"):
                        st.text(args["description"])
                else:
                    st.json(args)

                decision = st.radio(
                    "Decision",
                    action.get("allowed_decisions", ["approve", "edit", "reject"]),
                    key=f"decision_{i}",
                    horizontal=True,
                    format_func=str.capitalize,
                )
                edited = st.text_area(
                    "Edited arguments (JSON, used when Decision = Edit)",
                    json.dumps(args, indent=2),
                    key=f"edit_{i}",
                    height=180,
                )
                reason = st.text_input(
                    "Reason (used when Decision = Reject)", key=f"reason_{i}"
                )
                choices.append((action, decision, edited, reason))

        submitted = st.form_submit_button("Submit decisions", type="primary")

    if submitted:
        decisions, ok = [], True
        for action, decision, edited, reason in choices:
            if decision == "edit":
                try:
                    decisions.append({"type": "edit", "args": json.loads(edited)})
                except json.JSONDecodeError as exc:
                    st.error(f"{action['name']}: edited arguments are not valid JSON ({exc}).")
                    ok = False
            elif decision == "reject":
                decisions.append({"type": "reject", "message": reason or None})
            else:
                decisions.append({"type": "approve"})
        if ok:
            summary = ", ".join(f"{a['name']}: {d}" for a, d, _, _ in choices)
            ss.history.append(("user", f"_Decisions: {summary}_"))
            with st.spinner("Carrying out your decisions..."):
                handle(call_api("/resume", {"thread_id": ss.thread_id, "decisions": decisions}))
            st.rerun()

# ---------------------------------------------------------------- chat input

prompt = st.chat_input(
    "Waiting for your approval above..." if ss.pending else "Ask me to check, book or email...",
    disabled=bool(ss.pending),
)
if prompt:
    ss.history.append(("user", prompt))
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"), st.spinner("Thinking..."):
        handle(call_api("/chat", {"message": prompt, "thread_id": ss.thread_id}))
    st.rerun()
