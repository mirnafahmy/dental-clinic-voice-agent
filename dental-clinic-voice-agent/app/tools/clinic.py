"""Reception tools for the dental clinic. Each @tool becomes a Live API function."""

import asyncio
import json
import logging
import random
import re
from datetime import date
from pathlib import Path
from typing import Literal

from app.config import now, today
from app.store import store
from app.tools.registry import ToolError, tool

log = logging.getLogger(__name__)

CLINIC = json.loads((Path(__file__).parent.parent / "data" / "clinic.json").read_text(encoding="utf-8"))
HOURS: dict = CLINIC["hours"]
TREATMENTS: dict[str, dict] = CLINIC["treatments"]

Topic = Literal[
    "hours", "location", "first_visit", "insurance", "payment", "parking", "metro", "cancellation", "emergency"
]


def minutes(hhmm: str) -> int:
    """Convert a 24-hour 'HH:MM' time to minutes after midnight."""
    try:
        hour, minute = map(int, hhmm.strip().split(":"))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ValueError
    except ValueError:
        raise ToolError("Please give the time as HH:MM in 24-hour format, for example 14:30.") from None
    return hour * 60 + minute


def clock(total: int) -> str:
    """Convert minutes after midnight back to 'HH:MM'."""
    return f"{total // 60:02d}:{total % 60:02d}"


def parse_day(day: str) -> date:
    """Validate an ISO date: a real date, not in the past, on a day the clinic is open."""
    try:
        visit = date.fromisoformat(day)
    except ValueError:
        raise ToolError("Please give the date as YYYY-MM-DD, for example 2026-10-23.") from None
    if visit < today():
        raise ToolError("That date is in the past.")
    if f"{visit:%A}" in HOURS["closed_days"]:
        raise ToolError(f"We're closed on {visit:%A}s. {CLINIC['info']['hours']}")
    return visit


def find_treatment(treatment: str) -> str:
    """Resolve a spoken treatment name or alias, e.g. 'cleaning', to its key."""
    wanted = treatment.strip().lower()
    for name, details in TREATMENTS.items():
        if wanted == name or wanted in details["aliases"]:
            return name
    raise ToolError(f"We don't offer '{treatment}'. We offer: {', '.join(TREATMENTS)}.")


def active_appointments(visit: date) -> list[dict]:
    """Appointments on a day that haven't been cancelled."""
    return [a for a in store.all("appointments") if a["day"] == visit.isoformat() and a.get("status") != "cancelled"]


def free_slots(visit: date, treatment: str) -> list[str]:
    """Start times (HH:MM) where the treatment fits before closing and a chair is free.

    A chair is free if fewer than HOURS['chairs'] appointments overlap the requested time.
    Times that have already passed today are skipped.
    """
    duration = TREATMENTS[treatment]["duration_min"]
    opens, closes = minutes(HOURS["open"]), minutes(HOURS["close"])
    current = now()
    earliest = current.hour * 60 + current.minute if visit == today() else -1
    booked = [(minutes(a["time"]), minutes(a["time"]) + a["duration_min"]) for a in active_appointments(visit)]
    slots = []
    for start in range(opens, closes - duration + 1, HOURS["slot_minutes"]):
        end = start + duration
        overlapping = sum(1 for s, e in booked if s < end and start < e)
        if start > earliest and overlapping < HOURS["chairs"]:
            slots.append(clock(start))
    return slots


@tool(blocking=False)
async def check_availability(day: str, treatment: str) -> dict:
    """Check which appointment times are free on a day for a treatment, and what it costs.

    Args:
        day: Date to check, ISO format YYYY-MM-DD.
        treatment: What the patient needs, e.g. "cleaning", "check-up", "whitening" or "filling".
    """
    await asyncio.sleep(2)  # Simulate a slow booking system so async calling is visible.
    visit = parse_day(day)
    name = find_treatment(treatment)
    slots = free_slots(visit, name)
    details = {
        "treatment": name,
        "day": visit.isoformat(),
        "duration_min": TREATMENTS[name]["duration_min"],
        "price_aed": TREATMENTS[name]["price"],
    }
    if not slots:
        return {**details, "available_times": [], "message": "Nothing is free that day. Try another day."}
    return {**details, "available_times": slots}


@tool
def book_appointment(patient_name: str, treatment: str, day: str, time: str, phone: str) -> dict:
    """Book an appointment. Only call this after reading the details back and the patient confirming.

    Args:
        patient_name: Full name of the patient.
        treatment: Treatment, e.g. "teeth cleaning" or "check-up".
        day: Appointment date, ISO format YYYY-MM-DD.
        time: Start time in 24-hour HH:MM format, one of the available times.
        phone: Contact phone number.
    """
    if not patient_name.strip():
        raise ToolError("I need the patient's name for the booking.")
    if len(re.sub(r"\D", "", phone)) < 7:
        raise ToolError("That phone number looks too short. Could you repeat it?")
    visit = parse_day(day)
    name = find_treatment(treatment)
    start = clock(minutes(time))
    if start not in free_slots(visit, name):
        raise ToolError(f"Sorry, {start} isn't available for a {name} on that day. Let's check the other times.")
    appointment = store.add("appointments", {
        "code": f"DC-{random.randint(1000, 9999)}",
        "patient_name": patient_name.strip(),
        "treatment": name,
        "day": visit.isoformat(),
        "time": start,
        "duration_min": TREATMENTS[name]["duration_min"],
        "phone": phone,
        "price_aed": TREATMENTS[name]["price"],
        "status": "confirmed",
    })
    return {**appointment, "payment": CLINIC["info"]["payment"], "arrival": CLINIC["info"]["first_visit"]}


@tool
def cancel_appointment(code: str, patient_name: str) -> dict:
    """Cancel an appointment, after the patient gives the confirmation code and their name.

    Args:
        code: Confirmation code, e.g. "DC-1042".
        patient_name: Full name the appointment was booked under.
    """
    wanted = re.sub(r"[^A-Z0-9]", "", code.upper())
    for appointment in store.all("appointments"):
        if re.sub(r"[^A-Z0-9]", "", appointment["code"]) == wanted and appointment.get("status") != "cancelled":
            if appointment["patient_name"].strip().lower() != patient_name.strip().lower():
                raise ToolError("That name doesn't match the booking. Could you spell the patient's name again?")
            appointment["status"] = "cancelled"
            store.save()
            return {
                "code": appointment["code"],
                "status": "cancelled",
                "day": appointment["day"],
                "time": appointment["time"],
                "note": CLINIC["info"]["cancellation"],
            }
    raise ToolError(f"I can't find an active appointment with the code {code}. Could you check it again?")


@tool
def get_clinic_info(topic: Topic) -> dict:
    """Look up clinic facts: opening hours, location, what to bring, insurance, payment, parking, the nearest Metro, the cancellation policy or emergencies.

    Args:
        topic: The subject the caller asked about.
    """
    if topic not in CLINIC["info"]:
        raise ToolError(f"I can help with: {', '.join(CLINIC['info'])}.")
    return {"info": CLINIC["info"][topic]}


@tool
def transfer_to_human(reason: str) -> dict:
    """Log a callback from a human colleague, after offering one for something you can't answer.

    Args:
        reason: Short summary of what the caller needs.
    """
    log.info("Handoff to human: %s", reason)
    store.add("handoffs", {"reason": reason})
    return {"status": "Callback request logged. You already told the caller; just continue the conversation."}
