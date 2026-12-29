# Autonomous AI Agent: Google Calendar, Gmail and Human Approval

```
User ─► User Interface (Streamlit) ─► API (FastAPI) ─► Agent (LangChain) ─► LLM (Groq / OpenRouter)
                ▲                                         │
                │                                         ├─► Google OAuth (token.json)
        Human Approval Gate ◄─── create_calendar_event ◄──┤
                ▲                                         ├─► get_available_slots   (Check Calendar)
                └──────────────── send_email ◄────────────┤
                                                          └─► create_email_draft    (Draft New Email)
```

| Diagram box | Code |
|---|---|
| User Interface + Human Approval Gate | `frontend/app.py` |
| API | `backend/main.py` (`/chat`, `/resume`, `/health`) |
| Agent | `backend/agent.py` (`create_agent` + `HumanInTheLoopMiddleware`, SQLite memory per thread) |
| LLM | `LLM_PROVIDER` + `MODEL` in `.env` (Groq by default; OpenRouter for DeepSeek) |
| Google OAuth | `scripts/google_auth.py`, `backend/google_clients.py` |
| Tools | `backend/tools.py` |

The approval rule is enforced **in code** (`APPROVAL_POLICY` in `backend/agent.py`), not in the prompt:
the agent pauses before `create_calendar_event` and `send_email`, and the UI shows **Approve / Edit / Reject**.
Checking the calendar and saving a draft run without approval.

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

1. **LLM key.** In `.env`, set `GROQ_API_KEY` (a Groq key starts with `gsk_`).
   For DeepSeek on OpenRouter instead: `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY=sk-or-...`, `MODEL=deepseek/deepseek-chat-v3.1`.
2. **Google OAuth client.** In [Google Cloud Console](https://console.cloud.google.com/):
   - Enable **Google Calendar API** and **Gmail API**.
   - OAuth consent screen: External, add your Google account under **Test users**.
   - Credentials → Create OAuth client ID → **Desktop app** → download JSON → save as `credentials.json` in the project root.
3. **Sign in once** (opens a browser, writes `token.json`):
   ```powershell
   python -m scripts.google_auth
   ```

## Run

Two terminals, both from the project root with the venv active:

```powershell
uvicorn backend.main:app --reload --port 8000
```

```powershell
streamlit run frontend/app.py
```

Open http://localhost:8501 and try:

- *What's free on my calendar tomorrow afternoon?*
- *Book 30 minutes with alex@example.com on Friday at 3pm about the demo* → approval card
- *Draft an email to alex@example.com thanking them for the meeting*, then *Send it* → approval card

## API

```http
POST /chat    {"message": "...", "thread_id": null}
POST /resume  {"thread_id": "...", "decisions": [{"type": "approve"} | {"type": "edit", "args": {...}} | {"type": "reject", "message": "..."}]}
GET  /health
```

Both POSTs return `{"thread_id", "status": "done" | "needs_approval", "reply", "pending": [...]}`.

## Test without Google or an API key

```powershell
python -m tests.test_flow
```

Runs the full approve / edit / reject loop with a scripted fake LLM and stubbed Google calls.
