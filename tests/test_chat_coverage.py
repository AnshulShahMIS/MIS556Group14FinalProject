"""What users actually type, end to end (offline rules mode): trip requests, general Arizona questions, and changes
to an existing plan. Each one comes from a full sweep of the platform; these keep the fixes from coming back."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("AZ_OFFLINE", "1")

from azmulti.agents.planner import parse_request_rules  # noqa: E402
from azmulti.graph import Planner  # noqa: E402

PLAN = "Saturday in Phoenix for 2 people, hiking and Mexican food, $120 each"


def stops(p):
    return [s for s in p.state()["slots"] if s.get("place")]


# ---------------------------------------------------------------- reading trip requests

def test_trip_details_are_read_right():
    assert parse_request_rules("Family trip to Tucson for 2 adults and 2 kids aged 6 and 9").party_size == 4
    r = parse_request_rules("A romantic anniversary in Sedona, 2 nights, upscale")
    assert r.days == 3 and r.need_hotel
    assert parse_request_rules("Bachelorette weekend in Scottsdale for 8").occasion == "bachelorette"
    assert parse_request_rules("Sunrise hike and breakfast in Phoenix on Saturday").sunrise


@pytest.mark.parametrize("msg", ["I want to go to Arizona", "One week in Arizona in April for 14 people"])
def test_vague_trip_requests_ask_where(msg):
    out = Planner().ask(msg)
    assert out["interview"]["q"]["key"] == "where"


def test_sunrise_hike_starts_early():
    p = Planner()
    p.ask("Sunrise hike and breakfast in Phoenix on Saturday")
    assert stops(p)[0]["kind"] == "attraction" and stops(p)[0]["target"] < 540


def test_indoor_day_for_toddlers_stays_indoors():
    p = Planner()
    p.ask("Kid friendly day in Mesa with toddlers, indoor because of the heat, July")
    acts = [s["place"] for s in stops(p) if s["kind"] == "attraction"]
    assert acts and not any(a.get("outdoor") for a in acts)


# ---------------------------------------------------------------- general questions

@pytest.mark.parametrize("q, expect", [
    ("How far is the Grand Canyon from Phoenix?", "by road"),
    ("What should I pack for a trip to Arizona in summer?", "What to pack"),
    ("Is Arizona safe for tourists?", "safe"),
    ("How much does a trip to Arizona cost?", "per person per day"),
    ("Are dogs allowed on trails in Sedona?", "Dogs"),
    ("What time does the sun set in Phoenix in March?", "sunset"),
    ("What's the capital of France?", "trip planner for **Arizona**"),
    ("What are some kid friendly things to do in Phoenix?", "Top 5"),
])
def test_general_questions_get_real_answers(q, expect):
    assert expect.lower() in Planner().ask(q)["answer"].lower()


def test_where_to_stay_lists_hotels():
    p = Planner()
    out = p.ask("Where should I stay in Sedona?")
    assert "resort" in out["answer"].lower() or "hotel" in out["answer"].lower() or "inn" in out["answer"].lower()


# ---------------------------------------------------------------- changing a plan

def test_move_dinner_later_keeps_the_plan():
    p = Planner()
    p.ask(PLAN)
    before = [s["place"]["id"] for s in stops(p)]
    dinner = next(s for s in stops(p) if s["label"] == "Dinner")["target"]
    p.ask("Move dinner later")
    assert [s["place"]["id"] for s in stops(p)] == before
    assert next(s for s in stops(p) if s["label"] == "Dinner")["target"] == dinner + 60


def test_start_earlier_and_at_a_time():
    p = Planner()
    p.ask(PLAN)
    first = stops(p)[0]["target"]
    p.ask("Start earlier")
    assert stops(p)[0]["target"] == first - 60
    p.ask("Start at 10am")
    assert stops(p)[0]["target"] == 600


def test_skip_lunch_removes_it():
    p = Planner()
    p.ask(PLAN)
    p.ask("Skip lunch")
    assert not any(s["label"] == "Lunch" for s in stops(p))


def test_more_hiking_swaps_an_activity_not_a_meal():
    p = Planner()
    p.ask(PLAN)
    meals = [s["place"]["id"] for s in stops(p) if s["kind"] == "restaurant"]
    out = p.ask("More hiking")
    assert "More hiking" in out["answer"]
    assert [s["place"]["id"] for s in stops(p) if s["kind"] == "restaurant"] == meals


def test_hotel_add_and_no_hotel_to_change():
    p = Planner()
    p.ask(PLAN)
    assert "no hotel" in p.ask("Find a cheaper hotel")["answer"].lower()
    p.ask("Add a hotel")
    assert any(s["kind"] == "lodging" for s in stops(p))


def test_relaxed_and_total_drive_time():
    p = Planner()
    p.ask(PLAN)
    n = len(stops(p))
    assert "total" in p.ask("What's the total drive time?")["answer"].lower()
    p.ask("Make it more relaxed")
    assert len(stops(p)) == n - 1


def test_undo_puts_the_plan_back():
    p = Planner()
    assert "nothing to undo" in p.ask("Undo")["answer"].lower()
    p.ask(PLAN)
    before = [s["place"]["id"] for s in stops(p)]
    p.ask("Swap dinner")
    assert [s["place"]["id"] for s in stops(p)] != before
    assert "Undone" in p.ask("Undo")["answer"]
    assert [s["place"]["id"] for s in stops(p)] == before


def test_two_questions_about_the_plan_both_answered():
    p = Planner()
    p.ask(PLAN)
    out = p.ask("Is the first stop good for kids and how long is the drive to the second stop?")
    assert "good for kids" in out["answer"] and "min" in out["answer"]


def test_why_and_open_on_a_day():
    p = Planner()
    p.ask(PLAN)
    assert p.ask("Why did you pick stop 1?")["answer"].startswith("Why ")
    a = p.ask("Is stop 2 open on Saturday?")["answer"]
    assert a.startswith(("Yes - on Saturday", "No - "))


def test_change_dates_is_not_a_time_move():
    p = Planner()
    p.ask(PLAN)
    out = p.ask("change the dates to 2027-04-10 to 2027-04-11")
    assert out["request"]["days"] == 2
