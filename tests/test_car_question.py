"""Getting around: "I need a car" adds a rental car, the guided questions ask about it, and a typed trip
request that never says how they'll get around ends with "Will you need a rental car?"."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("AZ_OFFLINE", "1")

from azmulti import interview as IV  # noqa: E402
from azmulti.agents.planner import parse_request_rules  # noqa: E402
from azmulti.graph import Planner  # noqa: E402


def test_need_a_car_means_a_rental():
    for s in ("I need a car", "we need a car for the trip", "we'll rent one", "we need to rent a car", "need wheels"):
        assert parse_request_rules(f"3 days in Phoenix for 2, {s}").rental_car, s
    for s in ("we have our own car", "we don't need a car", "driving our own car", "no rental"):
        assert not parse_request_rules(f"3 days in Phoenix for 2, {s}").rental_car, s


def test_chat_i_need_a_car_adds_the_rental():
    p = Planner()
    out = p.ask("Saturday in Phoenix for 2 people, museums")
    assert "Will you need a rental car?" in out["answer"]
    out = p.ask("I need a car")
    assert "rental car" in out["answer"].lower() and p.state()["rental"]
    out = p.ask("actually we have our own car")
    assert not p.state().get("rental") and "own car" in out["answer"]


def test_not_asked_when_already_said():
    p = Planner()
    assert "Will you need a rental car?" not in p.ask("Saturday in Phoenix for 2 people, museums, we'll take uber")["answer"]
    p = Planner()
    assert "Will you need a rental car?" not in p.ask("Saturday in Phoenix for 2 people, museums, we have our own car")["answer"]


def test_guided_questions_ask_how_youll_get_around():
    iv, q = IV.start("custom", "help me plan a trip to Sedona")
    keys = []
    while q:
        keys.append(q["key"])
        ans = {"when": "This Saturday", "who": "2 adults", "around": "We'll need a rental car"}.get(q["key"], "skip")
        if q["key"] == "confirm":
            iv, q, done = IV.answer(iv, "Plan it")
            break
        iv, q, done = IV.answer(iv, ans)
    assert "around" in keys
    assert "we need a rental car" in IV.compose(iv)
    assert parse_request_rules(IV.compose(iv)).rental_car
