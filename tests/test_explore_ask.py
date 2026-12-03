"""Explore's Ask button ("Tell me about <place> in <city>") answers about that place, even with a plan open."""
import os
import sys
from pathlib import Path

os.environ["AZ_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from azmulti.agents.concierge import _place_docs  # noqa: E402
from azmulti.graph import Planner  # noqa: E402


def test_ask_about_a_place_with_a_plan_open():
    p = Planner()
    st = p.ask("Saturday in Phoenix for 2 friends")
    docs, _ = _place_docs(st, "Tell me about Camelback Mountain in Phoenix")
    assert docs[0]["name"] == "Camelback Mountain" and docs[0]["asked_about"]
    assert not any(d.get("in_plan_as") for d in docs)  # the plan's stops don't crowd it out
    a = p.ask("Tell me about Camelback Mountain in Phoenix")["answer"]
    assert a.startswith("Here's what I know about Camelback Mountain")


def test_exact_name_wins_over_a_similar_one():
    docs, _ = _place_docs({"slots": [], "request": {}}, "Tell me about Slide Rock State Park in Sedona")
    assert docs[0]["name"] == "Slide Rock State Park"
