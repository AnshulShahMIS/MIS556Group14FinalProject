"""Team schedules (Dec 2026 play-test notes): plan the actual game, link to official tickets, city event calendars."""
import os
import sys
from pathlib import Path

os.environ["AZ_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from azmulti import sports as SP  # noqa: E402
from azmulti.graph import Planner  # noqa: E402


def stops(out):
    return [s for s in out["slots"] if s.get("place")]


def test_teams_named():
    assert SP.teams_in("the Suns game next Thursday") == ["suns"]
    assert SP.teams_in("U of A basketball in Tucson") == ["arizona_mbb"]
    assert SP.teams_in("a Sun Devils game") == ["asu_mbb"]
    assert SP.teams_in("GCU Lopes") == ["gcu_mbb"]
    assert SP.teams_in("hiking in Sedona") == []


def test_schedule_is_in_arizona_time_with_official_tickets():
    g = SP.games("2026-12-10", 1, teams=["suns"])[0]
    assert g["name"] == "Phoenix Suns vs Oklahoma City" and g["time"] == "19:00"  # 9 PM Eastern
    assert g["url"].startswith("https://www.nba.com/suns/tickets")
    assert all(not r["team"].startswith("dback") for r in SP.schedule())  # MLB lockout: no Diamondbacks


def test_named_game_goes_into_the_plan():
    out = Planner().ask("Suns game on 2026-12-10 in Phoenix for 2 guys, $150 each")
    game = next(s for s in stops(out) if s["label"] == "Game")
    assert game["place"]["name"] == "Phoenix Suns Arena" and 18 * 60 + 30 <= game["start"] <= 18 * 60 + 45  # arrive before tip-off (7 PM)
    assert game["booking"]["links"]["Buy tickets"].startswith("https://www.nba.com/suns/tickets")
    dinner = next(s for s in stops(out) if s.get("meal") == "dinner")
    assert dinner["end"] <= game["start"]  # dinner before the game, not during it
    assert not any("arena" in s["place"]["name"].lower() for s in stops(out) if s is not game)


def test_college_game_in_tucson():
    out = Planner().ask("Arizona Wildcats basketball game in Tucson on December 12 2026 for 4 friends")
    game = next(s for s in stops(out) if s["label"] == "Game")
    assert game["place"]["city"] == "Tucson" and "McKale" in game["place"]["name"]
    assert game["event"]["time"] == "12:30"


def test_no_game_that_day_lists_the_next_ones():
    out = Planner().ask("Suns game on 2026-12-11 in Phoenix for 2 people")
    note = next(n for n in out["notes"] if "No Phoenix Suns home game" in n)
    assert "Sat Dec 12 vs Minnesota" in note and "nba.com/suns/schedule" in note


def test_city_events_calendar_and_diamondbacks_note():
    out = Planner().ask("Saturday in Tucson for 2 people, and maybe a Diamondbacks game")
    assert any("visittucson.org/events" in n for n in out["notes"])
    assert any("MLB lockout" in n for n in out["notes"])


def test_asking_for_a_game_lists_real_games_with_ticket_links():
    out = Planner().ask("I would like to figure out a way to go to a Suns game")
    a = out["answer"]
    assert "Usually happening" not in a  # not the recurring-events list
    assert "vs Oklahoma City" in a and "[Buy tickets](https://www.nba.com/suns/tickets" in a


def test_game_question_with_a_plan_open_shows_that_month():
    p = Planner()
    p.ask("Saturday 2027-01-09 in Phoenix for 2 friends")
    a = p.ask("I would like to figure out a way to go to a Suns game")["answer"]
    assert "No Phoenix Suns home game on your trip dates" in a and "in January" in a and "Buy tickets" in a


def test_add_a_scheduled_game_to_an_existing_plan():
    p = Planner()
    p.ask("Sunday 2026-12-20 in Glendale for 4 friends, $120 each")
    out = p.ask("add the Cardinals game to my plan")
    game = next(s for s in stops(out) if (s.get("event") or {}).get("team") == "cardinals")
    assert game["place"]["name"] == "State Farm Stadium"
