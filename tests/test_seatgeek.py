"""SeatGeek live events (used when there's no Ticketmaster key), with a sample SeatGeek reply - no network."""
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SAMPLE = {"events": [
    {"title": "Los Angeles Lakers at Phoenix Suns", "url": "https://seatgeek.com/lakers-at-suns-tickets/nba/2026-12-12-7-00-pm/123",
     "datetime_local": "2026-12-12T19:00:00", "time_tbd": False, "type": "nba", "taxonomies": [{"name": "sports"}],
     "venue": {"name": "Footprint Center", "city": "Phoenix", "location": {"lat": 33.4457, "lon": -112.0712}},
     "stats": {"lowest_price": 48, "highest_price": 950}}]}


def test_seatgeek_events_and_adding_the_game(monkeypatch, tmp_path):
    monkeypatch.setenv("AZ_OFFLINE", "0")
    monkeypatch.setenv("SEATGEEK_CLIENT_ID", "test-client-id")
    for k in ("TICKETMASTER_API_KEY", "OPENAI_API_KEY", "GOOGLE_PLACES_API_KEY", "TAVILY_API_KEY", "TOMTOM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    from azmulti import live
    calls = []
    monkeypatch.setattr(live, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(live, "http_json", lambda url, **kw: (calls.append(url), SAMPLE)[1])
    evs = live.events(33.45, -112.07, datetime(2026, 12, 12), datetime(2026, 12, 13))
    assert "api.seatgeek.com/2/events" in calls[0] and "client_id=test-client-id" in calls[0]
    e = evs[0]
    assert (e["source"], e["date"], e["time"], e["venue"], e["price_min"]) == ("SeatGeek", "2026-12-12", "19:00:00", "Footprint Center", 48)
    assert live.status()["Live events"]

    from azmulti.graph import Planner
    p = Planner()
    p.ask("Saturday December 12 2026 in Phoenix for 2, museums and dinner")
    assert any(x.get("source") == "SeatGeek" for x in p.state()["events"])
    out = p.ask("add the Suns game to my plan")
    assert "Lakers at Phoenix Suns" in out["answer"]
    game = next(s for s in p.state()["slots"] if s.get("event"))
    assert game["place"]["name"] == "Phoenix Suns Arena"  # the arena, not whatever is nearby
    os.environ["AZ_OFFLINE"] = "1"
