"""Several questions in one message: the Q&A agent answers every one, including general trip questions
(how many days, which cities, when to go, getting around) that the place search can't answer on its own."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("AZ_OFFLINE", "1")

from azmulti.advice import split_questions, topic  # noqa: E402
from azmulti.graph import Planner  # noqa: E402

FIRST = ("Its my first time visiting Arizona. How many days do you think its worth visiting for "
         "and what cities should I visit?")


def test_split_questions():
    assert split_questions(FIRST) == ["How many days do you think its worth visiting for?", "What cities should I visit?"]
    assert split_questions("When is the best time to go? Do I need a car?") == ["When is the best time to go?", "Do I need a car?"]
    assert split_questions("What are the best tacos in Tucson and which hikes in Sedona are easy?") == [
        "What are the best tacos in Tucson?", "Which hikes in Sedona are easy?"]
    assert split_questions("Is Cathedral Rock good for kids?") == ["Is Cathedral Rock good for kids?"]
    assert [topic(q) for q in split_questions(FIRST)] == ["days", "cities"]
    assert topic("Is Cathedral Rock good for kids?") is None


def test_both_general_questions_answered():
    p = Planner()
    a = p.ask(FIRST)["answer"]
    assert "How many days" in a and "7 days" in a
    assert "What cities should I visit?" in a and "Sedona" in a and "Grand Canyon" in a
    assert a.count("Want me to plan it?") == 1
    assert "2 questions" in p.state()["trace"][-1]["did"]


def test_two_place_questions_each_answered():
    a = Planner().ask("What are the best tacos in Tucson and which hikes in Sedona are easy?")["answer"]
    head1, head2 = "**What are the best tacos in Tucson?**", "**Which hikes in Sedona are easy?**"
    assert head1 in a and head2 in a
    tacos, hikes = a.split(head2)
    assert "Tucson" in tacos and "Sedona" in hikes


def test_single_question_unchanged():
    p = Planner()
    a = p.ask("Is Cathedral Rock good for kids?")["answer"]
    assert "Cathedral Rock" in a and "**Is Cathedral Rock" not in a
    assert p.state()["trace"][-1]["did"].startswith("answered from")


def test_suggested_phrase_plans_three_cities():
    p = Planner()
    p.ask("2 days in Phoenix, then 2 days in Sedona, then 2 days at the Grand Canyon, starting March 12, for 2 people")
    r = p.state()["request"]
    assert r["days"] == 6 and [lg["city"] for lg in r["legs"]] == ["Phoenix", "Sedona", "Grand Canyon Village"]
