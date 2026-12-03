"""Team play-test notes (Dec 2026): two people is not a couple, and a hotel is not an evening activity."""
import os
import re
import sys
from pathlib import Path

os.environ["AZ_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from azmulti.agents.planner import parse_request_rules  # noqa: E402
from azmulti.agents.concierge import template_answer  # noqa: E402
from azmulti.agents.specialists import ROMANTIC_RX, romantic_ok  # noqa: E402
from azmulti.graph import Planner  # noqa: E402


def stops(out):
    return [s for s in out["slots"] if s.get("place")]


def test_group_type_only_when_said():
    assert parse_request_rules("Saturday in Scottsdale for 2 people, $100 each").group_type is None
    assert parse_request_rules("Saturday in Scottsdale, me and my buddy, two guys hanging out").group_type == "guys"
    assert parse_request_rules("girls' trip to Sedona for 3").group_type == "girls"
    assert parse_request_rules("Sedona weekend with my wife").group_type == "couple"
    assert parse_request_rules("a couple of days in Tucson for 2 people").group_type is None  # "a couple of days"
    assert parse_request_rules("Phoenix for 4 friends").group_type == "friends"


def test_romantic_places_only_for_couples():
    assert not romantic_ok({"party_size": 2})
    assert not romantic_ok({"party_size": 2, "group_type": "guys"})
    assert romantic_ok({"group_type": "couple"}) and romantic_ok({"occasion": "date night"})
    assert ROMANTIC_RX.search("Couples Massage, Day spa") and not ROMANTIC_RX.search("Spa, Massage")


def test_two_guys_get_no_romantic_plan():
    out = Planner().ask("Saturday in Scottsdale for two guys hanging out, relaxing day, spa and dinner, $150 each")
    assert out["request"]["group_type"] == "guys"
    for s in out["slots"]:
        assert "romantic" not in s["query"]
    for s in stops(out):
        assert not ROMANTIC_RX.search(f"{s['place']['name']} {s['place'].get('categories', '')}"), s["place"]["name"]


def test_hotel_is_an_overnight_stay_not_a_timed_stop():
    p = Planner()
    out = p.ask("Saturday in Phoenix for 2 people from 9am to 10pm and a hotel to stay overnight")
    hotels = [s for s in stops(out) if s["kind"] == "lodging"]
    assert len(hotels) == 1
    text = template_answer(out)
    hotel_line = next(line for line in text.splitlines() if hotels[0]["place"]["name"] in line and re.match(r"\d+\. ", line))
    assert "Overnight stay" in hotel_line and "PM" not in hotel_line.split("[")[0]


def test_one_day_trip_has_no_hotel_unless_asked():
    out = Planner().ask("Saturday in Phoenix for 2 people from 9am to 10pm, $100 each")
    assert not any(s["kind"] == "lodging" for s in out["slots"])


def test_remove_the_hotel_drops_every_night():
    p = Planner()
    out = p.ask("3 days in Sedona for 2 people, hiking")
    assert sum(s["kind"] == "lodging" for s in stops(out)) == 2
    out = p.ask("remove the hotel")
    assert not any(s["kind"] == "lodging" for s in stops(out))
