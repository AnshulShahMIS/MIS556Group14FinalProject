"""General Arizona trip questions the place search can't answer on its own: how many days, which cities, the best
time to go, getting around. Used by the Q&A agent, alongside the place records, for any part of a message that is one
of these questions.

split_questions() breaks a message with several questions into separate ones ("How many days ... and what cities
should I visit?" → two), so every question gets an answer.

Guidance (trip lengths, drive times, seasons) is general Arizona travel knowledge, labelled "about"; the highlights
named for each place come from the dataset (top-rated attractions with plenty of reviews).
"""
from __future__ import annotations

import re

QWORDS = r"(?:what|which|how|where|when|why|who|is|are|do|does|did|can|could|should|would|will|any)"

TOPICS = (
    ("days", r"how (?:many|much) (?:days?|nights?|time)|how long (?:should|do|would|to|is|for)|"
             r"(?:days?|nights?|week|time) (?:is|are|do|would be) (?:it )?(?:worth|enough|needed|ideal)|how long .*\b(?:trip|stay|visit)"),
    ("cities", r"(?:what|which) (?:cities|city|towns?|places|areas|parts|spots|destinations)|where should (?:i|we) (?:go|visit|stay|start)|"
               r"must[- ]see|best (?:cities|towns|places to (?:visit|go))|worth (?:visiting|seeing)\b(?!.*\bdays?\b)"),
    ("season", r"best time|when (?:should|is the best time|to) (?:i |we )?(?:go|visit|come)?|what (?:month|season|time of year)|"
               r"too hot|how hot|(?:summer|winter|spring|fall|monsoon) (?:in|weather)"),
    ("around", r"need a car|get(?:ting)? around|rent(?:al)? (?:a )?car|public transport|without a car|"
               r"(?:fly|flying) into|which airport|uber|drive between"),
)

# region: (cities in the data for its highlights, suggested days, one line about it)
REGIONS = {
    "Phoenix & Scottsdale": (["Phoenix", "Scottsdale", "Tempe"], "2-3",
                             "the big city base: desert hikes, museums, Old Town Scottsdale, food and nightlife; most flights land at PHX"),
    "Sedona": (["Sedona"], "2", "red rock trails, scenic drives and sunset views, about 2 hours north of Phoenix"),
    "Grand Canyon (South Rim)": (["Grand Canyon Village", "Williams"], "1-2",
                                 "rim viewpoints and hikes; about 2 hours past Sedona, staying at the park or in Williams / Flagstaff"),
    "Page": (["Page"], "1", "Antelope Canyon tours and Horseshoe Bend, about 2.5 hours from the Grand Canyon"),
    "Tucson": (["Tucson"], "2", "Saguaro National Park, the Desert Museum and Sonoran food, about 2 hours south of Phoenix"),
    "Flagstaff": (["Flagstaff"], "1", "a cool mountain town, handy as a base between Sedona and the Grand Canyon"),
}
FIRST_TRIP = (("5 days", "Phoenix (2) → Sedona (2) → Grand Canyon (1)"),
              ("7 days", "Phoenix (2) → Sedona (2) → Grand Canyon (2) → Phoenix (1) to fly home"),
              ("10 days", "Phoenix (2) → Sedona (2) → Grand Canyon (2) → Page (1) → back via Flagstaff (1) → Tucson (2)"))


def topic(q: str) -> str | None:
    ql = q.lower()
    return next((name for name, rx in TOPICS if re.search(rx, ql)), None)


def split_questions(msg: str) -> list[str]:
    """The separate questions in a message (statements around them are dropped; one question → [it])."""
    sentences = [s.strip() for s in re.split(r"(?<=[?.!])\s+|\n+", msg or "") if s.strip()]
    out = []
    for s in sentences:
        is_q = s.endswith("?") or re.match(rf"{QWORDS}\b", s, re.I)
        if not is_q:
            continue
        # "How many days ... and what cities should I visit?" → two questions
        parts = re.split(rf",?\s+(?:and|also|plus)\s+(?={QWORDS}\b)", s, flags=re.I)
        out += [p.strip()[0].upper() + p.strip()[1:].rstrip("?").strip() + "?" for p in parts if len(p.strip()) > 3]
    return out or ([msg.strip()] if msg and msg.strip() else [])


def _highlights(cat, cities: list[str], k: int = 3) -> list[str]:
    df = cat.df
    t = df[df.city.isin(cities) & df.kind.eq("attraction") & ~df.not_a_destination & ~df.likely_closed & (df.n_reviews >= 200)]
    t = t[~t.name.str.contains(r"escape room|visitor center|dog park|campground|brewing|council", case=False, regex=True)]
    return list(t.sort_values("bayes_rating", ascending=False).name.head(k))


def facts(cat) -> dict:
    """The guidance and data highlights, for the GPT-4o prompt."""
    return {"regions": {name: {"suggested_days": d, "about": about, "top_rated_in_data": _highlights(cat, cities)}
                        for name, (cities, d, about) in REGIONS.items()},
            "first_trip_routes": dict(FIRST_TRIP),
            "seasons": SEASONS, "getting_around": AROUND}


SEASONS = ("Spring (March-May) and fall (October-November) are the best all round: warm days, cool nights. "
           "Summer (June-September) is very hot in Phoenix and Tucson (often over 105 F): hike at sunrise, and spend the "
           "afternoons in Flagstaff, Sedona or the Grand Canyon, which are cooler; July-September also brings monsoon storms. "
           "Winter is mild and sunny in Phoenix and Tucson (great for hiking and golf) but cold, sometimes snowy, up north.")
AROUND = ("A car is the easiest way to see Arizona: the highlights are hours apart (Phoenix to Sedona about 2 hours, "
          "Sedona to the Grand Canyon about 2 hours, Phoenix to Tucson about 2 hours) and there's little transit between them. "
          "Fly into Phoenix (PHX), which has the most flights and rental cars; Tucson (TUS) and Flagstaff (FLG) are smaller. "
          "Inside Phoenix, Tempe and Tucson you can get by with rideshare or the light rail / streetcar, and the Grand Canyon "
          "South Rim has free park shuttles.")


def answer(q: str, cat, kind: str | None = None) -> str:
    """A plain-language answer for one general question (no GPT-4o needed)."""
    kind = kind or topic(q)
    if kind == "days":
        return ("**About 7 days is ideal for a first visit** - enough for Phoenix, Sedona and the Grand Canyon without rushing. "
                "Shorter or longer:" + chr(10) * 2 + chr(10).join(f"- **{n}:** {route}" for n, route in FIRST_TRIP)
                + chr(10) * 2 + "With only a weekend, pick one area (Phoenix & Scottsdale, or Sedona) rather than driving between them.")
    if kind == "cities":
        return _cities(cat)
    return {"season": SEASONS, "around": AROUND}.get(kind, "")


PLAN_IT = ("Want me to plan it? Say something like *2 days in Phoenix, then 2 days in Sedona, then 2 days at the "
           "Grand Canyon, starting March 12, for 2 people*.")


def closing(kinds) -> str:
    """The offer to plan the trip, once, after answers about trip length or cities."""
    return PLAN_IT if {"days", "cities"} & set(kinds) else ""


def _cities(cat) -> str:
    lines = []
    for name, (cities, d, about) in REGIONS.items():
        hl = _highlights(cat, cities)
        lines.append(f"- **{name}** ({d} day{'s' if d != '1' else ''}): {about}."
                     + (f" Top rated: {', '.join(hl)}." if hl else ""))
    return ("**For a first trip, the classic loop is Phoenix → Sedona → Grand Canyon**, adding Page or Tucson if you "
            "have more time:" + chr(10) * 2 + chr(10).join(lines))
