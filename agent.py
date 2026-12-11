"""Claude tool-use loop that drives the cal.com client."""
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic

import cal_client as cal

MODEL = os.environ.get("MODEL", "claude-sonnet-5-5")
client = anthropic.Anthropic()

TOOLS = [
    {"name": "list_event_types", "description": "List the user's bookable event types (id, title, length).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_available_slots",
     "description": "Get open time slots for an event type between two dates. Always call this before booking or rescheduling and only propose returned times.",
     "input_schema": {"type": "object", "properties": {
         "event_type_id": {"type": "integer"},
         "start_date": {"type": "string", "description": "YYYY-MM-DD (user's timezone)"},
         "end_date": {"type": "string", "description": "YYYY-MM-DD (user's timezone), inclusive"}},
         "required": ["event_type_id", "start_date", "end_date"]}},
    {"name": "create_booking",
     "description": "Create a booking. Only call after the user confirmed time, event type, attendee name and email.",
     "input_schema": {"type": "object", "properties": {
         "event_type_id": {"type": "integer"},
         "start": {"type": "string", "description": "ISO 8601 UTC, exactly as returned by get_available_slots"},
         "attendee_name": {"type": "string"}, "attendee_email": {"type": "string"},
         "attendee_time_zone": {"type": "string", "description": "IANA tz; default to user's"},
         "notes": {"type": "string"}},
         "required": ["event_type_id", "start", "attendee_name", "attendee_email"]}},
    {"name": "list_bookings",
     "description": "List the user's bookings. status: upcoming, past, cancelled, unconfirmed. Optional ISO range filters.",
     "input_schema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["upcoming", "past", "cancelled", "unconfirmed"]},
         "after_start": {"type": "string"}, "before_end": {"type": "string"}}}},
    {"name": "cancel_booking",
     "description": "Cancel a booking by uid. Only after the user explicitly confirmed which booking.",
     "input_schema": {"type": "object", "properties": {"booking_uid": {"type": "string"}, "reason": {"type": "string"}},
                      "required": ["booking_uid"]}},
    {"name": "reschedule_booking",
     "description": "Move a booking to a new start time. Returns a NEW booking uid. Only after user confirmation and after checking slots.",
     "input_schema": {"type": "object", "properties": {
         "booking_uid": {"type": "string"},
         "new_start": {"type": "string", "description": "ISO 8601 UTC from get_available_slots"},
         "reason": {"type": "string"}}, "required": ["booking_uid", "new_start"]}},
]


def _slim_booking(b):
    return {"uid": b.get("uid"), "title": b.get("title"), "status": b.get("status"),
            "start": b.get("start"), "end": b.get("end"), "event_type_id": (b.get("eventType") or {}).get("id"),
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
            out[day] = [{"start_utc": i["start"] if isinstance(i, dict) else i,
                         "local": datetime.fromisoformat((i["start"] if isinstance(i, dict) else i).replace("Z", "+00:00"))
                         .astimezone(z).strftime("%a %H:%M")} for i in items]
        return out or "No available slots in that range."
    if name == "create_booking":
        return _slim_booking(cal.create_booking(a["event_type_id"], a["start"], a["attendee_name"], a["attendee_email"],
                                                a.get("attendee_time_zone") or tz, a.get("notes")))
    if name == "list_bookings":
        data = cal.list_bookings(a.get("status", "upcoming"), a.get("after_start"), a.get("before_end"))
        return [_slim_booking(b) for b in data] or "No bookings found."
    if name == "cancel_booking":
        cal.cancel_booking(a["booking_uid"], a.get("reason"))
        return "Cancelled."
    if name == "reschedule_booking":
        return _slim_booking(cal.reschedule_booking(a["booking_uid"], a["new_start"], a.get("reason")))
    raise ValueError(f"unknown tool {name}")


def system_prompt(ctx):
    now = datetime.now(ZoneInfo(ctx["tz"]))
    return f"""You are a concise scheduling assistant for a busy founder, operating their cal.com account.
Now: {now.strftime('%A %Y-%m-%d %H:%M')} ({ctx['tz']}). User: {ctx['name']} <{ctx['email']}>. Resolve relative dates ("Thursday", "tomorrow") against this.
Rules:
- Show all times in the user's timezone ({ctx['tz']}); the API uses UTC, so pass start times exactly as returned by get_available_slots.
- To book: pick the event type matching the requested length (list_event_types), check get_available_slots for the requested window, offer 2-3 real options, and get the attendee's name and email. Don't invent either. Confirm, then create_booking.
- To cancel or reschedule: list_bookings to find the booking, confirm which one with the user, and for reschedule check slots first. The reschedule returns a new uid.
- Never cancel/reschedule/book without an explicit yes on specifics. If the user's request already names exact time + attendee details, one short confirmation is enough.
- If a tool errors, explain briefly and recover or ask. Keep replies short; no filler."""


def chat(history, ctx):
    """history: list of Anthropic messages (mutated). Returns assistant text."""
    for _ in range(10):
        resp = client.messages.create(model=MODEL, max_tokens=2000, system=system_prompt(ctx), tools=TOOLS, messages=history)
        history.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]})
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text")
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                out, err = run_tool(b.name, b.input, ctx), False
            except Exception as e:  # surface to the model so it can recover
                out, err = str(e), True
            results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": err,
                            "content": json.dumps(out, default=str)})
        history.append({"role": "user", "content": results})
    return "Sorry, that took too many steps. Please try rephrasing."
