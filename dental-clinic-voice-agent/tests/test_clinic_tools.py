from datetime import date, datetime

import pytest

from app.store import Store
from app.tools import call, clinic
from app.tools.registry import ToolError, ToolRegistry

TODAY = date(2026, 10, 19)  # A Monday; the fake clock reads 10:10.
TUESDAY = "2026-10-20"
SUNDAY = "2026-10-25"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Fixed date and time, empty store on disk in tmp, and no 2 s delay."""
    monkeypatch.setattr(clinic, "today", lambda: TODAY)
    monkeypatch.setattr(clinic, "now", lambda: datetime(2026, 10, 19, 10, 10))
    monkeypatch.setattr(clinic, "store", Store(tmp_path / "appointments.json"))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(clinic.asyncio, "sleep", no_sleep)


def book(**overrides) -> dict:
    details = dict(patient_name="Omar Al Mansoori", treatment="cleaning", day=TUESDAY,
                   time="09:00", phone="+971 50 123 4567")
    return clinic.book_appointment(**{**details, **overrides})


async def test_check_availability_lists_open_slots():
    result = await clinic.check_availability(TUESDAY, "cleaning")
    assert (result["treatment"], result["duration_min"], result["price_aed"]) == ("teeth cleaning", 45, 350)
    times = result["available_times"]
    assert (times[0], times[-1], len(times)) == ("09:00", "17:00", 17)  # A 45 min visit must end by 18:00.


async def test_last_slot_depends_on_treatment_length():
    checkup = await clinic.check_availability(TUESDAY, "check-up")
    whitening = await clinic.check_availability(TUESDAY, "whitening")
    assert checkup["available_times"][-1] == "17:30"
    assert whitening["available_times"][-1] == "17:00"


async def test_slots_that_have_passed_today_are_skipped():
    result = await clinic.check_availability("2026-10-19", "check-up")
    assert result["available_times"][0] == "10:30"


@pytest.mark.parametrize("day, error", [
    ("23/10/2026", "YYYY-MM-DD"),
    ("2026-10-12", "in the past"),
    (SUNDAY, "closed on Sundays"),
])
async def test_check_availability_rejects_bad_days(day, error):
    with pytest.raises(ToolError, match=error):
        await clinic.check_availability(day, "check-up")


async def test_check_availability_rejects_unknown_treatment():
    with pytest.raises(ToolError, match="We offer: check-up"):
        await clinic.check_availability(TUESDAY, "root canal")


async def test_both_chairs_taken_blocks_overlapping_slots():
    book(patient_name="Sara Khan")
    book(patient_name="Omar Al Mansoori")
    result = await clinic.check_availability(TUESDAY, "check-up")
    assert result["available_times"][0] == "10:00"  # 09:00 to 09:45 is full, so 09:30 overlaps too.
    for time in ("09:00", "09:30"):
        with pytest.raises(ToolError, match="isn't available"):
            book(patient_name="Third Patient", time=time)


def test_book_appointment_saves_it():
    appointment = book(time="9:30")
    assert appointment["code"].startswith("DC-") and len(appointment["code"]) == 7
    assert (appointment["treatment"], appointment["time"], appointment["price_aed"]) == ("teeth cleaning", "09:30", 350)
    assert appointment["status"] == "confirmed"
    assert "Payment" in appointment["payment"]
    assert clinic.store.all("appointments")[0]["code"] == appointment["code"]


@pytest.mark.parametrize("overrides, error", [
    ({"patient_name": "  "}, "name"),
    ({"phone": "123"}, "phone number"),
    ({"time": "25:00"}, "HH:MM"),
    ({"time": "09:10"}, "isn't available"),
    ({"time": "08:30"}, "isn't available"),
    ({"treatment": "braces"}, "We don't offer"),
    ({"day": SUNDAY}, "closed"),
])
def test_book_appointment_validation(overrides, error):
    with pytest.raises(ToolError, match=error):
        book(**overrides)


async def test_cancel_appointment_frees_the_slot():
    booked = [book(patient_name="Sara Khan"), book(patient_name="Omar Al Mansoori")]
    spoken_code = booked[0]["code"].lower().replace("-", " ")  # "dc 1042" as heard over the phone.
    result = clinic.cancel_appointment(spoken_code, "sara khan")
    assert (result["status"], result["code"]) == ("cancelled", booked[0]["code"])
    assert clinic.store.all("appointments")[0]["status"] == "cancelled"
    assert "09:00" in (await clinic.check_availability(TUESDAY, "cleaning"))["available_times"]
    with pytest.raises(ToolError, match="can't find"):
        clinic.cancel_appointment(booked[0]["code"], "Sara Khan")


def test_cancel_appointment_checks_the_name():
    appointment = book()
    with pytest.raises(ToolError, match="doesn't match"):
        clinic.cancel_appointment(appointment["code"], "Someone Else")
    assert clinic.store.all("appointments")[0]["status"] == "confirmed"


def test_get_clinic_info():
    assert "Monday to Saturday" in clinic.get_clinic_info("hours")["info"]
    with pytest.raises(ToolError, match="I can help with"):
        clinic.get_clinic_info("casino")


def test_transfer_to_human():
    assert "Callback request logged" in clinic.transfer_to_human("insurance question")["status"]
    assert clinic.store.all("handoffs") == [{"reason": "insurance question"}]


def test_end_call_is_registered_and_returns_status():
    assert call.end_call() == {"status": "Call ended."}
    assert "end_call" in ToolRegistry(("app.tools.clinic", "app.tools.call")).tools
