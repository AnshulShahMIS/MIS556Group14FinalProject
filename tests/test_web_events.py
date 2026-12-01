"""Events and pop-ups found by GPT-4o web search on the traveler's own OpenAI key (no Ticketmaster / SeatGeek key).
Uses a sample model answer - no network, no OpenAI call."""
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

ANSWER = {
    "events": [
        {"name": "Los Angeles Lakers at Phoenix Suns", "date": "2026-12-12", "time": "19:00", "venue": "Footprint Center",
         "city": "Phoenix", "category": "Sports", "price_from": 52, "url": "https://www.nba.com/suns/schedule"},
        {"name": "Holiday comedy night", "date": "2026-12-12", "time": "8:30 PM", "venue": "Stand Up Live", "city": "Phoenix",
         "category": "Comedy", "price_from": "n/a", "url": "https://standuplive.com/phoenix"},
        {"name": "Made-up concert with no link", "date": "2026-12-12", "venue": "Somewhere", "url": ""},
        {"name": "Concert the week after", "date": "2026-12-19", "venue": "The Van Buren", "url": "https://thevanburenphx.com"},
        {"name": "Bad link", "date": "2026-12-12", "venue": "X", "url": "javascript:alert(1)"},
        {"name": "Los Angeles Lakers at Phoenix Suns", "date": "2026-12-12", "url": "https://example.com/dupe"},
    ],
    "food": [
        {"name": "Downtown Phoenix food truck Friday", "date": "2026-12-11", "end_date": "2026-12-13", "venue": "Civic Space Park",
         "city": "Phoenix", "note": "Twenty trucks and live music.", "url": "https://example.org/food-trucks"},
        {"name": "Pop-up in January", "date": "2027-01-09", "city": "Phoenix", "url": "https://example.org/jan"},
    ],
}


def test_parse_keeps_only_dated_linked_results():
    from azmulti.live import parse_web_events
    out = parse_web_events(ANSWER, date(2026, 12, 12), date(2026, 12, 12))
    names = [e["name"] for e in out["events"]]
    assert names == ["Los Angeles Lakers at Phoenix Suns", "Holiday comedy night"]  # no link / other week / bad link / dupe dropped
    suns, comedy = out["events"]
    assert (suns["time"], suns["price_min"], suns["segment"], suns["source"]) == ("19:00:00", 52.0, "Sports", "Web search")
    assert comedy["time"] == "20:30:00" and comedy["price_min"] is None  # "8:30 PM" read right; "n/a" isn't a price: left blank
    assert [f["name"] for f in out["food"]] == ["Downtown Phoenix food truck Friday"]  # runs over the trip day; January dropped


def test_plan_uses_web_search_and_the_game_can_be_added(monkeypatch, tmp_path):
    monkeypatch.setenv("AZ_OFFLINE", "0")
    for k in ("TICKETMASTER_API_KEY", "SEATGEEK_CLIENT_ID", "OPENAI_API_KEY", "GOOGLE_PLACES_API_KEY", "TAVILY_API_KEY", "TOMTOM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    from azmulti import live, llm
    calls = []
    monkeypatch.setattr(live, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(live, "web_events_on", lambda: True)
    monkeypatch.setattr(llm, "web_search_json", lambda sys_, prompt, **kw: (calls.append(prompt), ANSWER)[1])

    from azmulti.graph import Planner
    p = Planner()
    p.ask("Saturday December 12 2026 in Phoenix for 2, museums and dinner")
    st = p.state()
    assert len(calls) == 1, "events and pop-ups share one search per city and dates"
    assert "Phoenix, Arizona" in calls[0] and "December 12, 2026" in calls[0]
    assert any(e.get("source") == "Web search" for e in st["events"])
    assert [f["name"] for f in st["popups"]] == ["Downtown Phoenix food truck Friday"]

    out = p.ask("add the Suns game to my plan")
    assert "Lakers at Phoenix Suns" in out["answer"]
    game = next(s for s in p.state()["slots"] if s.get("event"))
    assert game["place"]["name"] == "Phoenix Suns Arena"  # "Footprint Center" today, renamed since the 2021 data
    assert len(calls) == 1  # answered from the cache
    os.environ["AZ_OFFLINE"] = "1"


def test_off_without_a_key(monkeypatch, tmp_path):
    monkeypatch.setenv("AZ_OFFLINE", "1")
    from azmulti import events, live
    monkeypatch.setattr(live, "CACHE_DIR", tmp_path)
    assert live.web_events("Phoenix", "2026-12-12") is None
    assert events.live_events(33.45, -112.07, "2026-12-12", city="Phoenix") is None
    assert events.popups("Phoenix", "2026-12-12") is None
