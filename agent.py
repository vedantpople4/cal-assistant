"""Gemini function-calling loop that drives the cal.com client."""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from google import genai
from google.genai import _interactions_errors as gerr, types

import cal_client as cal

MODEL = os.environ.get("MODEL", "gemini-3.5-flash-lite")
# reads GEMINI_API_KEY. No silent retries: a rate limit or outage must reach the chat as an error, not a hang.
client = genai.Client(http_options=types.HttpOptions(timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)))

TOOLS = [
    {"name": "list_event_types", "description": "List the user's bookable event types (id, title, length).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_available_slots",
     "description": "Get open time slots for an event type between two dates. Always call this before booking or rescheduling and only propose returned times.",
     "parameters": {"type": "object", "properties": {
         "event_type_id": {"type": "integer"},
         "start_date": {"type": "string", "description": "YYYY-MM-DD (user's timezone)"},
         "end_date": {"type": "string", "description": "YYYY-MM-DD (user's timezone), inclusive"}},
         "required": ["event_type_id", "start_date", "end_date"]}},
    {"name": "create_booking",
     "description": "Create a booking. Only call after the user confirmed time, event type, attendee name and email.",
     "parameters": {"type": "object", "properties": {
         "event_type_id": {"type": "integer"},
         "start": {"type": "string", "description": "ISO 8601 UTC, exactly as returned by get_available_slots"},
         "attendee_name": {"type": "string"}, "attendee_email": {"type": "string"},
         "attendee_time_zone": {"type": "string", "description": "IANA tz; default to user's"},
         "notes": {"type": "string"}},
         "required": ["event_type_id", "start", "attendee_name", "attendee_email"]}},
    {"name": "list_bookings",
     "description": "List the user's bookings. status: upcoming, past, cancelled, unconfirmed. Optional ISO range filters.",
     "parameters": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["upcoming", "past", "cancelled", "unconfirmed"]},
         "after_start": {"type": "string"}, "before_end": {"type": "string"}}}},
    {"name": "cancel_booking",
     "description": "Cancel a booking by uid. Call it as soon as you know which booking; it only executes after the user confirms.",
     "parameters": {"type": "object", "properties": {"booking_uid": {"type": "string"}, "reason": {"type": "string"}},
                      "required": ["booking_uid"]}},
    {"name": "reschedule_booking",
     "description": "Move a booking to a new start time (check slots first). Returns a NEW booking uid. Call it as soon as the booking and time are chosen; it only executes after the user confirms.",
     "parameters": {"type": "object", "properties": {
         "booking_uid": {"type": "string"},
         "new_start": {"type": "string", "description": "ISO 8601 UTC from get_available_slots"},
         "reason": {"type": "string"}}, "required": ["booking_uid", "new_start"]}},
]

TOOLS = [{"type": "function", **t} for t in TOOLS]


def _utc(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _filter_utc(iso, tz):
    """Model-supplied range filters often have no offset; they mean the user's local time, not UTC."""
    if not iso:
        return None
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return _utc((d if d.tzinfo else d.replace(tzinfo=ZoneInfo(tz))).isoformat())


def _local(iso, tz):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo(tz)).strftime("%a %b %d %H:%M")


def _slim_booking(b, tz):
    return {"uid": b.get("uid"), "title": b.get("title"), "status": b.get("status"),
            "start": b.get("start"), "end": b.get("end"),
            "start_local": _local(b["start"], tz) if b.get("start") else None, "event_type_id": (b.get("eventType") or {}).get("id"),
            "attendees": [{"name": a.get("name"), "email": a.get("email")} for a in b.get("attendees", [])],
            "meeting_url": b.get("meetingUrl")}


def run_tool(name, a, ctx):
    tz = ctx["tz"]
    if name == "list_event_types":
        return [e for e in cal.event_types() if not e["hidden"]]
    if name == "get_available_slots":
        z = ZoneInfo(tz)
        s = datetime.fromisoformat(a["start_date"]).replace(tzinfo=z)
        e = datetime.fromisoformat(a["end_date"]).replace(hour=23, minute=59, tzinfo=z)
        raw = cal.slots(a["event_type_id"], s.isoformat(), e.isoformat(), tz)
        out = {}
        for day, items in raw.items():
            out[day] = [{"start_utc": _utc(i["start"]), "local": _local(i["start"], tz)} for i in items]
        return out or "No available slots in that range."
    if name == "create_booking":
        return _slim_booking(cal.create_booking(a["event_type_id"], a["start"], a["attendee_name"], a["attendee_email"],
                                                a.get("attendee_time_zone") or tz, a.get("notes")), tz)
    if name == "list_bookings":
        data = cal.list_bookings(a.get("status", "upcoming"), _filter_utc(a.get("after_start"), tz),
                                 _filter_utc(a.get("before_end"), tz))
        return [_slim_booking(b, tz) for b in data] or "No bookings found."
    if name == "cancel_booking":
        cal.cancel_booking(a["booking_uid"], a.get("reason") or "Cancelled by host")  # cal.com requires one
        return "Cancelled."
    if name == "reschedule_booking":
        return _slim_booking(cal.reschedule_booking(a["booking_uid"], a["new_start"], a.get("reason")), tz)
    raise ValueError(f"unknown tool {name}")


def system_prompt(ctx):
    now = datetime.now(ZoneInfo(ctx["tz"]))
    calendar = ", ".join((now + timedelta(days=i)).strftime("%a %Y-%m-%d") for i in range(15))
    return f"""You are a concise scheduling assistant for a busy founder, operating their cal.com account.
Now: {now.strftime('%A %Y-%m-%d %H:%M')} ({ctx['tz']}). User: {ctx['name']} <{ctx['email']}>. Resolve relative dates ("Thursday", "tomorrow") against this.
Calendar from today: {calendar}.
Rules:
- A weekday name means its next date in the calendar above. If that is today and the requested part of the day has passed, use the following week. Never swap in a different day; if it has no slots, say so and ask.
- Show all times in the user's timezone ({ctx['tz']}); the API uses UTC, so pass start times exactly as returned by get_available_slots.
- To book: pick the event type matching the requested length (list_event_types), check get_available_slots for the requested window, offer 2-3 real options, and get the attendee's name and email. Don't invent either. Confirm, then create_booking.
- To cancel or reschedule: list_bookings to find the booking, confirm which one with the user, and for reschedule check slots first. The reschedule returns a new uid.
- Never book without an explicit yes on specifics. For cancel/reschedule, call the tool; when it answers NOT DONE, ask the user to confirm, and call it again with the same arguments only after they say yes.
- If the user did not name an exact new time, offer 2-3 open slots and let them pick before calling reschedule_booking.
- If a tool errors, explain briefly and recover or ask. Keep replies short; no filler."""


WRITES = {"create_booking", "cancel_booking", "reschedule_booking"}


def _model_call(**kw):
    """Retry brief overloads / rate limits ourselves, with a bounded wait."""
    for delay in (2, 5, None):
        try:
            return client.interactions.create(**kw)
        except (gerr.InternalServerError, gerr.RateLimitError):
            if delay is None:
                raise
            time.sleep(delay)


NEEDS_CONFIRMATION = {"cancel_booking", "reschedule_booking"}


def _confirmed(state, name, args):
    """Enforced in code, not just the prompt: the same change must have been proposed on the previous user turn."""
    start = args.get("new_start")
    key = (name, args.get("booking_uid"), _utc(start) if start else None)
    pending = state.setdefault("pending", {})
    if pending.get(key) == state["turn"] - 1:
        del pending[key]
        return True
    pending[key] = state["turn"]
    return False


def chat(state, message, ctx):
    """state: per-session dict; Gemini keeps the history, we keep the last interaction id. Returns reply text."""
    turn_input, previous = message, state.get("last_id")
    state["turn"] = state.get("turn", 0) + 1
    changed = []  # calendar writes that succeeded during this turn
    for _ in range(10):
        # tools and system_instruction apply per interaction, so send them every time
        try:
            resp = _model_call(model=MODEL, input=turn_input, tools=TOOLS, system_instruction=system_prompt(ctx),
                               previous_interaction_id=previous)
        except Exception as e:
            if changed:
                return (f"Your calendar was already updated ({', '.join(changed)}), but the AI service failed before "
                        "I could confirm the details. Don't repeat the request; ask me what's on your calendar.")
            if isinstance(e, (gerr.InternalServerError, gerr.RateLimitError)):
                return "The AI service is busy or rate limited. Nothing was changed. Please try again in a minute."
            raise
        previous = resp.id
        calls = [s for s in resp.steps if s.type == "function_call"]
        if not calls:
            state["last_id"] = previous
            return resp.output_text or "Sorry, I have no answer for that. Please try rephrasing."
        turn_input = []
        for call in calls:
            if call.name in NEEDS_CONFIRMATION and not _confirmed(state, call.name, call.arguments):
                out, err = ("NOT DONE: needs the user's confirmation. Show the booking title and local time (and the new "
                            "time if moving), ask them to confirm, then stop."), False
            else:
                try:
                    out, err = run_tool(call.name, call.arguments, ctx), False
                    if call.name in WRITES:
                        changed.append(call.name)
                except Exception as e:  # surface to the model so it can recover
                    out, err = str(e), True
            state.setdefault("tools_used", []).append(call.name)
            turn_input.append({"type": "function_result", "name": call.name, "call_id": call.id, "is_error": err,
                               "result": [{"type": "text", "text": json.dumps(out, default=str)}]})
    return "Sorry, that took too many steps. Please try rephrasing."
