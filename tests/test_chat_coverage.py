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


# ---------------------------------------------------------------- trip length, cities and dates said many ways

@pytest.mark.parametrize("msg, legs, days", [
    ("3 days in Phoenix then Sedona", [("Phoenix", 3), ("Sedona", 2)], 5),
    ("5 days: Phoenix then Sedona", [("Phoenix", 3), ("Sedona", 2)], 5),
    ("Start in Tucson for 2 days then head to Phoenix", [("Tucson", 2), ("Phoenix", 2)], 4),
    ("10 days: 3 in Phoenix, 2 in Sedona, 2 at the Grand Canyon, 1 in Page and 2 in Tucson",
     [("Phoenix", 3), ("Sedona", 2), ("Grand Canyon Village", 2), ("Page", 1), ("Tucson", 2)], 10),
    ("Grand Canyon and Page for 3 days", None, 3),
    ("Fly into Phoenix and spend 4 days in Sedona", [], 4),
    ("Long weekend in Tucson", [], 3),
    ("Sedona for a night", [], 2),
    ("A few days in Sedona", [], 3),
    ("Tucson in two weeks", [], 1),
])
def test_trip_length_phrasings(msg, legs, days):
    r = parse_request_rules(msg)
    if legs is not None:
        assert [(lg["city"], lg["days"]) for lg in r.legs or []] == legs
    assert r.days == days


def test_more_details_phrasings():
    assert parse_request_rules("Fly into Phoenix and spend 4 days in Sedona").city == "Sedona"
    assert parse_request_rules("Two couples, a day in Sedona").party_size == 4
    assert parse_request_rules("Sedona on 12/20").trip_date.endswith("-12-20")
    assert parse_request_rules("Flagstaff Christmas Eve").trip_date.endswith("-12-24")


@pytest.mark.parametrize("msg, check", [
    ("Push dinner back an hour", lambda p, b: _t(p, "Dinner") == b + 60),
    ("Can we eat dinner at 7?", lambda p, b: _t(p, "Dinner") == 1140),
    ("Start the day at 7am", lambda p, b: stops(p)[0]["target"] == 420),
    ("Fewer stops please", lambda p, b: len(stops(p)) == 3),
    ("Cut stop 2", lambda p, b: len(stops(p)) == 3),
    ("Remove the afternoon activity", lambda p, b: len(stops(p)) == 3),
])
def test_plan_changes_said_differently(msg, check):
    p = Planner()
    p.ask(PLAN)
    assert len(stops(p)) == 4
    before = _t(p, "Dinner")
    p.ask(msg)
    assert check(p, before)


def _t(p, label):
    return next(s["target"] for s in stops(p) if s["label"] == label)


def test_yes_no_question_does_not_change_the_plan():
    p = Planner()
    p.ask(PLAN)
    before = [s["place"]["id"] for s in stops(p)]
    out = p.ask("Is lunch kid friendly?")
    assert out["intent"] == "question" and [s["place"]["id"] for s in stops(p)] == before


def test_no_meal_that_isnt_there():
    p = Planner()
    p.ask(PLAN)
    assert "no breakfast in your plan" in p.ask("No breakfast")["answer"]


@pytest.mark.parametrize("q, expect", [
    ("How many days should I spend in Sedona?", "Plan 2 days for Sedona"),
    ("Is 3 days enough for the Grand Canyon?", "Yes, 3 days"),
    ("How long does it take to see the Grand Canyon?", "Plan 1-2 days"),
    ("What's better, Sedona or Flagstaff?", "depends on what you want"),
    ("Best month to see the Grand Canyon?", "Spring"),
    ("Can I do the Grand Canyon as a day trip from Phoenix?", "long day"),
    ("What's the best airport for the Grand Canyon?", "Flagstaff (FLG)"),
    ("Is Uber available in Sedona?", "few drivers"),
    ("How much does it cost to get into the Grand Canyon?", "$35 per car"),
    ("Do I need reservations for Antelope Canyon?", "guided tour"),
])
def test_general_questions_said_differently(q, expect):
    assert expect.lower() in Planner().ask(q)["answer"].lower()


def test_sunset_spot_is_a_place_question():
    out = Planner().ask("Where's a good place to watch the sunset in Sedona?")
    assert out["intent"] == "question" and "Sedona" in out["answer"]


# ---------------------------------------------------------------- booking a car, hotel options

def test_book_a_car_in_chat():
    p = Planner()
    assert "plan" in p.ask("Can I book a rental car?")["answer"].lower()
    p.ask("3 days in Tucson starting 2027-03-12 for 4 people, museums")
    out = p.ask("Book a rental car")
    assert p.state().get("rental") and "kayak.com/cars/TUS/2027-03-12/2027-03-14" in out["answer"]
    p.ask("We booked the car")
    assert next(i for i in p.checklist() if i["kind"] == "car")["done"]


def test_multi_day_trips_get_hotels_with_options():
    assert parse_request_rules("3 days in Tucson for 4").need_hotel
    assert not parse_request_rules("2 days in Phoenix, we live here").need_hotel
    p = Planner()
    p.ask("3 days in Tucson starting 2027-03-12 for 4 people, museums")
    hotels = [s for s in stops(p) if s["kind"] == "lodging"]
    assert len(hotels) == 2 and hotels[0].get("alternatives")
    assert "a room per night" in p.ask("Show me hotel options")["answer"]
    p.ask("use option 2 for the hotel")
    names = {s["place"]["name"] for s in stops(p) if s["kind"] == "lodging"}
    assert len(names) == 1 and hotels[0]["place"]["name"] not in names  # every night switched
    p.ask("We don't need a hotel")
    assert not any(s["kind"] == "lodging" for s in stops(p))


# ---------------------------------------------------------------- "will it rain?"

def test_rain_questions_answer_the_chance_of_rain():
    p = Planner()
    p.ask("Saturday March 13 2027 in Sedona for 2")
    a = p.ask("Will it rain?")["answer"]
    assert a.startswith("**") and "chance on any given day" in a and "Sedona usually gets rain on about 5 days in March" in a
    a = Planner().ask("Will it rain in Flagstaff in August?")["answer"]
    assert "about 12 days in August" in a and "monsoon" in a
    assert "chance" in Planner().ask("Should I bring an umbrella to Sedona in March?")["answer"]


def test_rain_answer_from_a_forecast():
    from azmulti.agents.tools import rain_answer
    c = {"date": "2027-03-13", "forecast": True, "rain_pct": 60}
    assert rain_answer("Sedona", c).startswith("**Rain is likely** in Sedona on Saturday, March 13")
    assert "unlikely" in rain_answer("Sedona", {**c, "rain_pct": 5})


# ---------------------------------------------------------------- the chat reply is day by day, with GPT-4o too

def test_multi_day_reply_is_day_by_day_with_gpt(monkeypatch):
    import re as _re

    import azmulti.agents.concierge as C
    monkeypatch.setattr(C, "text", lambda system, user, fb: ("A holiday trip built around animals and shopping.", "llm"))
    p = Planner()
    out = p.ask("trip in Phoenix from 2026-12-25 to 2027-01-06, for 3 people, $120 per person, we like zoo and animals, "
                "fun activities, shopping, seafood food for dinner, wheelchair accessible, hidden gems")
    assert out["request"]["days"] == 13
    assert out["answer"].startswith("A holiday trip")  # GPT-4o's short intro
    assert len(_re.findall(r"\*\*Day \d+ ", out["answer"])) == 13  # then every day, in order


# ---------------------------------------------------------------- teammate feedback (Dec 1)

def test_several_cities_in_one_day():
    r = parse_request_rules("Saturday trip in Phoenix, Mesa and Scottsdale all in one day for 2")
    assert r.days == 1 and r.same_day_cities == ["Phoenix", "Mesa", "Scottsdale"] and not r.legs
    p = Planner()
    p.ask("Saturday trip in Phoenix, Mesa and Scottsdale all in one day for 2, museums and hiking")
    s = stops(p)
    assert [x.get("city") for x in s][0] == "Phoenix" and s[-1].get("city") == "Scottsdale"
    assert {x["place"]["city"] for x in s} >= {"Phoenix", "Scottsdale"}  # the stops really move between the cities
    # the start form's switch
    r = parse_request_rules("trip in Phoenix, Chandler and Tempe, several cities each day, from December 12 to December 13, for 4")
    assert r.days == 2 and r.same_day_cities == ["Phoenix", "Chandler", "Tempe"]


def test_food_for_each_meal():
    r = parse_request_rules("Saturday in Phoenix for 2, a cafe for breakfast, mexican food for lunch, seafood food for dinner")
    assert r.meal_cuisines == {"breakfast": "coffee", "lunch": "mexican", "dinner": "seafood"}
    p = Planner()
    p.ask("Saturday in Phoenix for 2, a cafe for breakfast, mexican food for lunch, seafood food for dinner")
    meals = {s["label"]: (s["place"].get("categories") or "").lower() for s in stops(p) if s["kind"] == "restaurant"}
    assert "mexican" in meals["Lunch"] and "seafood" in meals["Dinner"] and ("coffee" in meals["Breakfast"] or "cafe" in meals["Breakfast"])


def test_itinerary_has_website_links():
    a = Planner().ask("2 days in Tucson starting 2027-03-12 for 2, museums")["answer"]
    assert "[Website](" in a and "[Menu](" in a and "[Map](" in a


def test_explore_must_sees_and_local_favorites():
    from azmulti import explore as EX
    must = [r["name"] for r in EX.must_sees("Phoenix", "attraction", 8)]
    assert "Camelback Mountain" in must and "Musical Instrument Museum" in must
    rest = [r["name"] for r in EX.must_sees("Tucson", "restaurant", 8)]
    assert not any(n in rest for n in ("Texas Roadhouse", "Cracker Barrel Old Country Store", "In-N-Out Burger"))  # no chains
    local = EX.local_favorites("Sedona", "attraction", 8)
    assert local and not set(r["name"] for r in local) & set(must)
    assert all(r["rating"] >= 4.6 for r in local)


# ---------------------------------------------------------------- opening hours, day times, category budgets

def test_no_stop_is_planned_while_closed():
    from datetime import date, timedelta

    from azmulti import hours as H
    from azmulti.catalog import get_catalog
    cat = get_catalog()
    by_id = {pid: i for i, pid in enumerate(cat.df["id"])}
    for msg in ("3 days in Phoenix starting 2027-03-12 for 2, museums and tacos",  # day 3 is a Sunday
                "Saturday in Sedona from 6am to 2pm, hiking and breakfast",
                "Thursday in Phoenix 10am to 10pm for 2, art, coffee, dinner and a bar"):
        p = Planner()
        p.ask(msg)
        st = p.state()
        d0 = date.fromisoformat(st["conditions"]["date"])
        for s in stops(p):
            i = by_id.get(s["place"]["id"])
            if s["kind"] == "lodging" or i is None or bool(cat.df.at[i, "event_venue"]):
                continue
            wd = (d0 + timedelta(days=s["day"] - 1)).weekday()
            assert H.open_for(cat.schedule(i), wd, s["start"], s["end"] - s["start"]) is not False, (msg, s["place"]["name"])


def test_day_start_and_end_times():
    r = parse_request_rules("trip in Phoenix on Saturday, December 12, for 2 people, from 11am to midnight")
    assert (r.start_time, r.end_time) == (660, 1439)
    p = Planner()
    p.ask("Saturday in Tucson for 2, from 7am to 4pm, hiking")
    s = stops(p)
    assert s[0]["target"] == 420 and max(x["end"] for x in s) <= 960 and len(s) >= 4  # no 3-hour gap, ends by 4
    p = Planner()
    p.ask("Saturday in Phoenix for 4 people with 2 kids, from 11am to 11pm, museums")
    assert any(x["label"] == "Evening activity" for x in stops(p))  # a later evening without bars


def test_budgets_by_category():
    r = parse_request_rules("3 days in Phoenix for 2, $120 per person, food budget $40, hotel budget $120, activities budget $20")
    assert (r.budget_per_person, r.food_budget, r.hotel_budget, r.activity_budget) == (120, 40, 120, 20)
    p = Planner()
    p.ask("3 days in Phoenix starting 2027-03-12 for 2, museums, food budget $40, hotel budget $120, activities budget $20")
    cats = {c["category"]: c for c in p.state()["budget"]["by_category"]}
    assert set(cats) == {"Food", "Activities", "Hotel"} and all(c["status"] == "within" for c in cats.values())
    p = Planner()
    p.ask("Saturday in Tucson for 2, $25 a day for food and $0 for activities")
    assert all(s.get("place") for s in p.state()["slots"])  # a tight budget still fills every meal
    assert all((s.get("cost_pp") or 0) == 0 for s in stops(p) if s["kind"] == "attraction")


# ---------------------------------------------------------------- markets and pop-ups on the trip's days

def test_markets_open_on_the_trip_days():
    from datetime import date

    from azmulti import events as EV
    from azmulti.catalog import get_catalog
    phx = get_catalog().locate("Phoenix")
    sat = EV.markets_on(date(2026, 12, 12), *phx)
    assert sat and sat[0]["farmers"] and sat[0]["weekly"] and all(m["hours"] for m in sat)
    p = Planner()
    p.ask("Saturday December 12 2026 in Phoenix for 2, museums and tacos")
    assert p.state()["markets"] and p.state()["popups"] is None  # (no web search key in tests)
    assert "Markets near Phoenix" in p.ask("Are there any farmers markets that day?")["answer"]
    assert "Markets near Tucson" in Planner().ask("Any farmers markets in Tucson this weekend?")["answer"]
    assert "search the web" in p.ask("Any pop-up restaurants or food trucks?")["answer"]
