"""Thin wrapper over the cal.com v2 REST API (versions per endpoint from the docs)."""
import os
import requests

BASE = "https://api.cal.com/v2"
V_SLOTS, V_BOOKINGS_WRITE, V_BOOKINGS_LIST, V_EVENT_TYPES = "2024-09-04", "2026-02-25", "2026-05-01", "2024-06-14"


class CalError(Exception):
    pass


def _call(method, path, version, params=None, body=None):
    r = requests.request(
        method, BASE + path, params=params, json=body, timeout=30,
        headers={"Authorization": f"Bearer {os.environ['CAL_API_KEY']}", "cal-api-version": version},
    )
    try:
        data = r.json()
    except ValueError:
        raise CalError(f"HTTP {r.status_code}: {r.text[:300]}")
    if r.status_code >= 400 or data.get("status") == "error":
        raise CalError(f"HTTP {r.status_code}: {data.get('error') or data}")
    return data


def me():
    return _call("GET", "/me", V_EVENT_TYPES)["data"]


def event_types():
    data = _call("GET", "/event-types", V_EVENT_TYPES)["data"]
    return [
        {"id": e["id"], "title": e["title"], "slug": e["slug"], "length_minutes": e.get("lengthInMinutes"),
         "hidden": e.get("hidden", False)}
        for e in data
    ]


def slots(event_type_id, start, end, time_zone):
    data = _call("GET", "/slots", V_SLOTS, params={
        "eventTypeId": event_type_id, "start": start, "end": end, "timeZone": time_zone, "format": "range",
    })["data"]
    return data  # {date: [{start, end}, ...]}


def create_booking(event_type_id, start_utc, name, email, time_zone, notes=None):
    body = {"start": start_utc, "eventTypeId": event_type_id,
            "attendee": {"name": name, "email": email, "timeZone": time_zone}}
    if notes:
        body["bookingFieldsResponses"] = {"notes": notes}
    return _call("POST", "/bookings", V_BOOKINGS_WRITE, body=body)["data"]


def list_bookings(status="upcoming", after_start=None, before_end=None):
    params = {"status": status, "limit": 50, "sortStart": "asc"}
    if after_start:
        params["afterStart"] = after_start
    if before_end:
        params["beforeEnd"] = before_end
    return _call("GET", "/bookings", V_BOOKINGS_LIST, params=params)["data"]


def cancel_booking(uid, reason=None):
    return _call("POST", f"/bookings/{uid}/cancel", V_BOOKINGS_WRITE,
                 body={"cancellationReason": reason} if reason else {})["data"]


def reschedule_booking(uid, new_start_utc, reason=None):
    body = {"start": new_start_utc}
    if reason:
        body["reschedulingReason"] = reason
    return _call("POST", f"/bookings/{uid}/reschedule", V_BOOKINGS_WRITE, body=body)["data"]
