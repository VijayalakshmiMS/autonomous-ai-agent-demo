"""The four tools from the architecture diagram.

    Check Calendar         -> get_available_slots     (runs freely)
    Create Calendar Event  -> create_calendar_event   (Human Approval Gate, see agent.APPROVAL_POLICY)
    Draft New Email        -> create_email_draft      (runs freely: a draft sends nothing)
    Send Email             -> send_email              (Human Approval Gate)

Errors raised here are turned into a message for the model by the agent's
tool-error middleware, so the agent can explain or retry instead of crashing.
"""

import base64
from datetime import datetime, time, timedelta
from email.message import EmailMessage

from langchain.tools import tool

from backend.config import settings
from backend.google_clients import calendar_service, gmail_service
from backend.log import get_logger

log = get_logger("tools")

WORKDAY_START = time(9, 0)
WORKDAY_END = time(18, 0)
MAX_SLOTS = 20


# ---------------------------------------------------------------- helpers

def _parse_dt(value: str) -> datetime:
    """Parse an ISO 8601 date/time; a value without an offset is in the user's time zone."""
    dt = datetime.fromisoformat(value.strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=settings.tz)
    return dt.astimezone(settings.tz)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(settings.tz).strftime("%a %d %b %Y %H:%M")


def _as_list(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    return [v.strip() for v in value if v and v.strip()]


def _build_raw_email(to: list[str], subject: str, body: str, cc: list[str]) -> str:
    msg = EmailMessage()
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def _free_windows(start: datetime, end: datetime, working_hours_only: bool):
    """Yield the (start, end) windows to search for free time."""
    if not working_hours_only:
        yield start, end
        return
    day = start.date()
    while day <= end.date():
        w_start = max(start, datetime.combine(day, WORKDAY_START, settings.tz))
        w_end = min(end, datetime.combine(day, WORKDAY_END, settings.tz))
        if w_start < w_end:
            yield w_start, w_end
        day += timedelta(days=1)


# ---------------------------------------------------------------- tools

@tool(parse_docstring=True)
def get_available_slots(
    start: str,
    end: str,
    min_duration_minutes: int = 30,
    working_hours_only: bool = True,
) -> str:
    """Check the user's Google Calendar and list free time slots in a date range.

    Use this before proposing or creating a meeting time.

    Args:
        start: Start of the range, ISO 8601, e.g. "2026-12-15T09:00:00" (user's time zone if no offset).
        end: End of the range, ISO 8601, e.g. "2026-12-15T18:00:00".
        min_duration_minutes: Only return free slots at least this long.
        working_hours_only: If true, only look between 09:00 and 18:00 each day.
    """
    t_start, t_end = _parse_dt(start), _parse_dt(end)
    if t_end <= t_start:
        return "Error: 'end' must be after 'start'."

    body = {
        "timeMin": t_start.isoformat(),
        "timeMax": t_end.isoformat(),
        "timeZone": settings.timezone,
        "items": [{"id": "primary"}],
    }
    result = calendar_service().freebusy().query(body=body).execute()
    busy = sorted(
        (_parse_dt(b["start"]), _parse_dt(b["end"]))
        for b in result["calendars"]["primary"].get("busy", [])
    )
    log.info("freebusy %s -> %s: %d busy blocks", t_start, t_end, len(busy))

    min_len = timedelta(minutes=min_duration_minutes)
    slots: list[tuple[datetime, datetime]] = []
    for w_start, w_end in _free_windows(t_start, t_end, working_hours_only):
        cursor = w_start
        for b_start, b_end in busy:
            if b_end <= cursor or b_start >= w_end:
                continue
            if b_start - cursor >= min_len:
                slots.append((cursor, b_start))
            cursor = max(cursor, b_end)
        if w_end - cursor >= min_len:
            slots.append((cursor, w_end))

    lines = [f"Time zone: {settings.timezone}"]
    lines.append(
        "Busy: " + ("; ".join(f"{_fmt(s)} to {e:%H:%M}" for s, e in busy) if busy else "nothing")
    )
    if slots:
        lines.append("Free slots:")
        lines += [f"- {_fmt(s)} to {e:%H:%M}" for s, e in slots[:MAX_SLOTS]]
        if len(slots) > MAX_SLOTS:
            lines.append(f"... and {len(slots) - MAX_SLOTS} more")
    else:
        lines.append("Free slots: none in this range.")
    return "\n".join(lines)


@tool(parse_docstring=True)
def create_calendar_event(
    summary: str,
    start: str,
    end: str,
    attendees: list[str] | None = None,
    description: str = "",
    location: str = "",
) -> str:
    """Create an event in the user's Google Calendar and invite any attendees.

    Requires human approval before it runs.

    Args:
        summary: Event title.
        start: Start time, ISO 8601, e.g. "2026-12-15T15:00:00" (user's time zone if no offset).
        end: End time, ISO 8601.
        attendees: Email addresses to invite. Only use addresses the user gave you.
        description: Optional event description or agenda.
        location: Optional location or meeting link.
    """
    t_start, t_end = _parse_dt(start), _parse_dt(end)
    if t_end <= t_start:
        return "Error: 'end' must be after 'start'."

    guests = _as_list(attendees)
    event = {
        "summary": summary,
        "start": {"dateTime": t_start.isoformat(), "timeZone": settings.timezone},
        "end": {"dateTime": t_end.isoformat(), "timeZone": settings.timezone},
    }
    if description:
        event["description"] = description
    if location:
        event["location"] = location
    if guests:
        event["attendees"] = [{"email": g} for g in guests]

    created = (
        calendar_service()
        .events()
        .insert(calendarId="primary", body=event, sendUpdates="all" if guests else "none")
        .execute()
    )
    log.info("created event %s", created.get("id"))
    who = f", invited {', '.join(guests)}" if guests else ""
    return (
        f"Event created: '{summary}' {_fmt(t_start)} to {t_end:%H:%M}{who}. "
        f"Link: {created.get('htmlLink', '(none)')}"
    )


@tool(parse_docstring=True)
def create_email_draft(
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
) -> str:
    """Save an email as a draft in the user's Gmail. Nothing is sent.

    Args:
        to: Recipient email addresses. Only use addresses the user gave you.
        subject: Email subject.
        body: Plain-text email body.
        cc: Optional CC addresses.
    """
    recipients = _as_list(to)
    if not recipients:
        return "Error: at least one recipient is required."
    raw = _build_raw_email(recipients, subject, body, _as_list(cc))
    draft = gmail_service().users().drafts().create(
        userId="me", body={"message": {"raw": raw}}
    ).execute()
    log.info("created draft %s", draft["id"])
    return f"Draft saved (draft_id: {draft['id']}) to {', '.join(recipients)}, subject '{subject}'."


@tool(parse_docstring=True)
def send_email(
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    draft_id: str = "",
) -> str:
    """Send an email from the user's Gmail. Requires human approval before it runs.

    Always pass the full final content. If the email was drafted earlier, also pass its
    draft_id: the draft is updated with this content and then sent.

    Args:
        to: Recipient email addresses. Only use addresses the user gave you.
        subject: Email subject.
        body: Plain-text email body.
        cc: Optional CC addresses.
        draft_id: Optional id of an existing draft to send.
    """
    recipients = _as_list(to)
    if not recipients:
        return "Error: at least one recipient is required."
    raw = _build_raw_email(recipients, subject, body, _as_list(cc))
    drafts = gmail_service().users().drafts()

    if draft_id:
        drafts.update(
            userId="me", id=draft_id, body={"id": draft_id, "message": {"raw": raw}}
        ).execute()
    else:
        draft_id = drafts.create(userId="me", body={"message": {"raw": raw}}).execute()["id"]

    sent = drafts.send(userId="me", body={"id": draft_id}).execute()
    log.info("sent message %s", sent.get("id"))
    return f"Email sent to {', '.join(recipients)}, subject '{subject}' (message_id: {sent.get('id')})."


ALL_TOOLS = [get_available_slots, create_calendar_event, create_email_draft, send_email]
