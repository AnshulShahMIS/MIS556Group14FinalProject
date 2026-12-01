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
    ("fees", r"(?:cost|price|fee|pay|much)\b.*\b(?:get in|get into|enter|entry|entrance|admission)|"
             r"(?:entrance|entry|park|admission) (?:fee|cost|price)s?|\bantelope canyon\b.*\b(?:reserv|book|tour|ticket|need)|"
             r"(?:reserv|book|tour|ticket|need)\w*\b.*\bantelope canyon"),
    ("daytrip", r"\bday trip\b|\bin (?:a|one) day\b|\bsame day\b|\bthere and back\b"),
    ("compare", r"\b(?:better|vs\.?|versus|or)\b.*\?|which (?:is|one is) (?:better|nicer|best)|compare"),
    ("distance", r"how (?:far|long)\b.*\b(?:from|to|between|drive|away)\b|(?:drive|driving|distance) (?:from|to|between)\b|"
                 r"how many (?:miles|hours|km)\b"),
    ("pack", r"\b(?:pack|packing|bring|wear|clothes|clothing|dress)\b"),
    ("safety", r"\b(?:safe|safety|dangerous|danger|crime|scorpions?|snakes?|rattlesnakes?)\b"),
    ("cost", r"how much (?:does|do|will|would|is) (?:a |an |the )?(?:trip|vacation|visit|it cost|week|day|weekend)|"
             r"(?:trip|vacation|travel)(?:ing)? (?:to|in) arizona cost|\bbudget for (?:a|my|the|our) trip|(?:is|are) arizona expensive|"
             r"how expensive"),
    ("pets", r"\b(?:dogs?|pets?|puppy|pupp(?:y|ies))\b"),
    ("days", r"how (?:many|much) (?:days?|nights?|time)|how long (?:should|do|would|to|is|for)|"
             r"(?:days?|nights?|week|time) (?:is |are |do |would be )?(?:it )?(?:worth|enough|needed|ideal|too (?:long|short|much|little))|"
             r"how long (?:does it take|do you need) to (?:see|visit|explore)|how long .*\b(?:trip|stay|visit)"),
    ("cities", r"(?:what|which) (?:cities|city|towns?|places|areas|parts|spots|destinations)|where should (?:i|we) (?:go|visit|stay|start)|"
               r"must[- ]see|best (?:cities|towns|places to (?:visit|go))|worth (?:visiting|seeing)\b(?!.*\bdays?\b)"),
    ("season", r"best time|best (?:month|season|weather)|when (?:should|is the best time|to) (?:i |we )?(?:go|visit|come|see)?|"
               r"what (?:month|season|time of year)|"
               r"too hot|how hot|(?:summer|winter|spring|fall|monsoon) (?:in|weather)"),
    ("around", r"need a car|get(?:ting)? around|rent(?:al)? (?:a )?car|public transport|without a car|"
               r"(?:fly|flying) into|airports?|uber|lyft|drive between"),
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
    kind = next((name for name, rx in TOPICS if re.search(rx, ql)), None)
    if kind == "distance" and re.search(r"how long (?:does it take|do (?:i|we|you) need) to (?:see|visit|explore|do)\b", ql):
        kind = "days"  # time to spend there, not to drive there
    if kind == "distance" and len(_places_named(q)) < 1:
        return None  # "how far is stop 3?" - a question about the plan, not between cities
    if kind == "daytrip" and not _places_named(q):
        return None
    if kind == "compare" and len(_places_named(q)) < 2:
        return None  # comparing places in the plan is the Compare tool's job
    if kind == "cities" and re.search(r"\bstay\b", ql):
        from .agents.planner import mentioned_az_city
        if mentioned_az_city(q):
            return None  # "where should I stay in Scottsdale?" - hotels there (place search)
    if kind in ("pack", "pets", "safety") and re.search(r"\b(stop \d|this (place|hike|trail|restaurant)|the (first|second|third|last) stop)\b", ql):
        return None
    return kind


def _places_named(q: str) -> list[str]:
    """Arizona cities / landmarks named in a question, in order ("Grand Canyon" counts)."""
    from .agents.planner import cities_in_order, mentioned_az_city
    out = [c for _, c in cities_in_order(q)]
    if not out and mentioned_az_city(q):
        out = [mentioned_az_city(q)]
    return list(dict.fromkeys(out))


def _distance(q: str, cat) -> str:
    from .catalog import haversine_km
    from .units import dist
    named = _places_named(q)
    if len(named) == 1:
        named = ["Phoenix", named[0]] if named[0] != "Phoenix" else named
    if len(named) < 2:
        return ""
    a, b = named[0], named[1]
    pa, pb = cat.locate(a), cat.locate(b)
    if not pa or not pb:
        return ""
    road = haversine_km(pa[0], pa[1], pb[0], pb[1]) * 1.28  # roads aren't straight lines
    mins = road / (95 if road > 80 else 50) * 60
    h, m = int(mins // 60), int(round(mins % 60 / 5) * 5)
    when = f"{h} h {m:02d} min" if h else f"{m} min"
    return (f"**{a.replace(' Village', '')} to {b.replace(' Village', '')}: about {dist(road)} by road, roughly {when} of "
            f"driving** without stops or traffic." + (" Most people break it up with a night or two on the way."
                                                         if mins > 240 else ""))


PACK = ("**What to pack:** sunscreen, a hat and sunglasses all year; a refillable water bottle (carry 1 liter per person "
        "per hour of hiking); comfortable shoes with grip for rocky trails; and layers, since deserts cool off fast at night. "
        "**Summer:** light breathable clothes, electrolytes, and start hikes at sunrise. **Winter:** a warm jacket for "
        "Flagstaff, Sedona evenings and the Grand Canyon (it can snow up north), but t-shirt weather in Phoenix and Tucson.")
SAFETY = ("**Arizona is a safe, popular place to visit**; the main risks are the outdoors, not crime. Heat is the big one: "
          "carry plenty of water, hike early, and turn back if you run low. Stay on marked trails, watch for rattlesnakes "
          "and scorpions (shake out shoes at campsites), and don't cross flooded washes during summer monsoon storms. "
          "In cities, the usual care applies: lock your car and keep valuables out of sight at trailheads.")
PETS = ("**Dogs:** most city parks and Sedona's national forest trails allow leashed dogs - bring extra water and avoid hot "
        "pavement and midday hikes (paws burn on summer rock). Grand Canyon National Park allows leashed pets only on the "
        "South Rim trails above the rim, not below it; some Phoenix preserves (like Camelback Mountain) ban dogs in the "
        "heat. Check the trail's own page before you go.")


REGION_OF = {c: name for name, (cities, _, _) in REGIONS.items() for c in cities}


def _days_for(q: str) -> str:
    """'How many days in Sedona?', 'Is 3 days enough for the Grand Canyon?'"""
    from .agents.planner import USUAL_STAY
    city = _places_named(q)[0]
    region = REGION_OF.get(city)
    d = REGIONS[region][1] if region else str(USUAL_STAY.get(city, 1))
    about = REGIONS[region][2] if region else ""
    m = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven)\s+(?:days?|nights?)\b", q.lower())
    asked = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}.get(m.group(1), None) if m else None
    asked = asked or (int(m.group(1)) if m and m.group(1).isdigit() else None)
    hi = int(d.split("-")[-1])
    lead = (f"**Yes, {asked} day{'s' if asked > 1 else ''} is {'plenty' if asked > hi else 'enough'}** for {city.replace(' Village', '')}"
            + (f" - most people spend {d}, so you'll have time to slow down or add a nearby stop." if asked > hi else ".")
            if asked and asked >= int(d.split("-")[0]) else
            f"**Plan {d} day{'s' if d != '1' else ''} for {city.replace(' Village', '')}**"
            + (f" - {asked} {'day is' if asked == 1 else 'days is'} doable but rushed." if asked else "."))
    return lead + (f" It's {about}." if about else "")


def _daytrip(q: str, cat) -> str:
    named = _places_named(q)
    from .agents.planner import mentioned_az_city
    m = re.search(r"\bfrom ([a-z .']+?)(?:\?|$|,| and | in )", q.lower())
    base = (mentioned_az_city(m.group(1)) if m else None) or "Phoenix"
    far = next((c for c in named if c != base), None)
    if not far or far == base:
        return ""
    pa, pb = cat.locate(base), cat.locate(far)
    from .catalog import haversine_km
    road = haversine_km(pa[0], pa[1], pb[0], pb[1]) * 1.28 if pa and pb else 0
    hours = road / 95
    name = far.replace(" Village", "")
    if hours > 3.25:
        return (f"**You can, but it's a long day:** {name} is about {hours:.1f} hours each way from {base}, so roughly "
                f"{2 * hours:.0f} hours in the car and only a few hours there. Staying one night nearby is much more relaxed.")
    return (f"**Yes, {name} works as a day trip from {base}** - about {hours:.1f} hours each way. Leave early to beat the "
            "crowds (and the heat in summer).")


def _compare(q: str, cat) -> str:
    named = _places_named(q)[:2]
    lines = []
    for c in named:
        region = REGION_OF.get(c)
        hl = _highlights(cat, REGIONS[region][0] if region else [c])
        about = REGIONS[region][2] if region else "a smaller stop"
        lines.append(f"- **{c.replace(' Village', '')}**: {about}." + (f" Top rated: {', '.join(hl)}." if hl else ""))
    return ("They're different trips, so it depends on what you want:" + chr(10) * 2 + chr(10).join(lines) + chr(10) * 2
            + "Many visitors do both - they're close enough to combine. Tell me what you're into and I'll plan it.")


AIRPORTS = {"Sedona": "Phoenix Sky Harbor (PHX), about 2 hours away, has the most flights; Flagstaff (FLG) is 45 minutes away but small",
            "Grand Canyon Village": "Flagstaff (FLG) is closest, about 1.5 hours away; Phoenix (PHX) is about 3.5 hours and has far more flights and cheaper rental cars; Las Vegas is about 4.5 hours",
            "Page": "Page has a tiny airport; most people fly into Phoenix (PHX, about 4.5 hours) or Las Vegas (about 4.5 hours)",
            "Tucson": "Tucson International (TUS) is 15 minutes from downtown; Phoenix (PHX) is about 2 hours away",
            "Flagstaff": "Flagstaff (FLG) is in town but small; Phoenix (PHX) is about 2 hours away",
            "Phoenix": "Phoenix Sky Harbor (PHX) is 10 minutes from downtown and the state's main airport",
            "Scottsdale": "Phoenix Sky Harbor (PHX) is about 20 minutes away"}
RIDES = {"Sedona": "Uber and Lyft run in Sedona but there are few drivers, so waits can be long and pickups at trailheads are "
                   "unreliable - a car is much easier there (the free Sedona Shuttle covers the busiest trailheads)",
         "Grand Canyon Village": "there's almost no Uber or Lyft at the Grand Canyon; use a car or the free park shuttle buses",
         "Page": "rideshare is very limited in Page; Antelope Canyon tours start from town, so plan on a car",
         "Flagstaff": "Uber and Lyft work in Flagstaff, though with fewer drivers late at night"}


def _around_for(q: str) -> str:
    city = _places_named(q)[0]
    bits = []
    if re.search(r"airport|fly", q.lower()) and city in AIRPORTS:
        bits.append(f"**Flying to {city.replace(' Village', '')}:** {AIRPORTS[city]}.")
    if re.search(r"uber|lyft|rideshare|taxi|without a car|need a car|get around", q.lower()):
        bits.append(f"**Getting around {city.replace(' Village', '')}:** " + RIDES.get(
            city, "Uber and Lyft work well in Phoenix, Scottsdale, Tempe and Tucson, and the light rail / streetcar covers "
                  "downtown, but you'll want a car to reach trails and other towns") + ".")
    return " ".join(bits) or AROUND


ANTELOPE = ("**Yes - Antelope Canyon can only be visited on a guided tour** run by Navajo-licensed companies (Upper or "
            "Lower Antelope, about $90-120 per person), so book ahead, especially for spring and summer and for the midday "
            "light-beam tours. Tours leave from Page; plan on 1.5-2 hours, and bring cash for the Navajo Parks permit if "
            "it isn't included.")


FEES = ("**Park fees and bookings (2024 prices, check the official sites):** Grand Canyon National Park is $35 per car "
        "(good for 7 days) or $20 per person on foot/bike; Saguaro National Park is $25 per car; the $80 America the "
        "Beautiful pass covers all national parks for a year. **Antelope Canyon** can only be visited on a guided tour run "
        "by Navajo-licensed companies (about $90-120 per person) - book ahead, especially in spring and summer. Most city "
        "parks, trails and viewpoints are free; Sedona's Red Rock Pass ($5 a day) is needed at some trailheads.")


def _cost(cat) -> str:
    df = cat.df
    def med(kind: str, default: float) -> float:
        v = df[(df.kind == kind) & (df.cost_pp.fillna(0) > 0)].cost_pp.median()
        return float(v) if v == v and v else default  # (NaN != NaN when there's no data)
    food, hotel, act = med("restaurant", 20.0), med("lodging", 75.0), med("attraction", 20.0)
    room = hotel  # the data's lodging cost is per room per night; two people share it
    low = round(food * 2 + room / 2 * 0.7)
    high = round(food * 3.5 + room / 2 * 1.6 + act * 1.5)
    return (f"**Roughly ${low}-{high} per person per day** before flights and a car, based on the places in my data: a meal "
            f"is typically about ${food:.0f} per person, a hotel room about ${room:.0f} a night (about ${room / 2:.0f} each "
            f"when two share), "
            f"and paid attractions about ${act:.0f} (many hikes and viewpoints are free; the Grand Canyon charges $35 per car). "
            "A rental car adds about $45-85 a day. Tell me your budget and I'll plan within it.")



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
    if kind == "days" and _places_named(q):
        return _days_for(q)
    if kind == "around" and _places_named(q):
        return _around_for(q)
    if kind == "fees" and "antelope" in q.lower():
        return ANTELOPE
    if kind == "days":
        return ("**About 7 days is ideal for a first visit** - enough for Phoenix, Sedona and the Grand Canyon without rushing. "
                "Shorter or longer:" + chr(10) * 2 + chr(10).join(f"- **{n}:** {route}" for n, route in FIRST_TRIP)
                + chr(10) * 2 + "With only a weekend, pick one area (Phoenix & Scottsdale, or Sedona) rather than driving between them.")
    if kind == "cities":
        return _cities(cat)
    if kind == "daytrip":
        return _daytrip(q, cat)
    if kind == "compare":
        return _compare(q, cat)
    if kind == "fees":
        return FEES
    if kind == "distance":
        return _distance(q, cat)
    if kind == "cost":
        return _cost(cat)
    return {"season": SEASONS, "around": AROUND, "pack": PACK, "safety": SAFETY, "pets": PETS}.get(kind, "")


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
