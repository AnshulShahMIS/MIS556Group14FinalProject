"""Local event intelligence: recurring Arizona events by month.

This is a curated list of *recurring* events with their usual timing. Exact dates change every
year, so the agent always says "usual timing - check the official site" and never claims a date.
"""
from __future__ import annotations

import re

# name, months (1-12), metro/city, interest tags, note
EVENTS = [
    ("Cactus League spring training (MLB)", [2, 3], "Phoenix metro", ["sports"], "15 MLB teams usually play at 10 Phoenix-area ballparks - the MLB lockout may change that, so check before you go."),
    ("WM Phoenix Open (PGA golf)", [2], "Scottsdale", ["sports", "nightlife"], "Famous 16th-hole 'stadium' crowd at TPC Scottsdale."),
    ("Tucson Gem, Mineral & Fossil Showcase", [1, 2], "Tucson", ["shopping", "science"], "Dozens of shows across Tucson, one of the biggest of its kind."),
    ("Scottsdale Arabian Horse Show", [2], "Scottsdale", ["animals", "family"], "Large Arabian horse show at WestWorld."),
    ("Sedona International Film Festival", [2, 3], "Sedona", ["arts"], "Week of screenings and filmmaker talks."),
    ("Tucson Festival of Books", [3], "Tucson", ["arts", "family", "free"], "Free book festival on the University of Arizona campus."),
    ("Phoenix Suns home games (NBA)", [10, 11, 12, 1, 2, 3, 4], "Phoenix", ["sports", "nightlife"], "Mortgage Matchup Center (formerly Footprint Center), downtown Phoenix."),
    ("Phoenix Mercury home games (WNBA)", [5, 6, 7, 8, 9], "Phoenix", ["sports", "family"], "Mortgage Matchup Center, downtown Phoenix."),
    ("Arizona Cardinals home games (NFL)", [9, 10, 11, 12, 1], "Glendale", ["sports"], "State Farm Stadium, Glendale."),
    ("ASU Sun Devils football", [9, 10, 11], "Tempe", ["sports", "college"], "Mountain America Stadium in Tempe."),
    ("Arizona Wildcats football", [9, 10, 11], "Tucson", ["sports", "college"], "Arizona Stadium on the UA campus."),
    ("ASU Sun Devils basketball", [11, 12, 1, 2, 3], "Tempe", ["sports", "college"], "Desert Financial Arena on the ASU campus."),
    ("Arizona Wildcats basketball", [11, 12, 1, 2, 3], "Tucson", ["sports", "college"], "McKale Center on the UA campus."),
    ("GCU Lopes basketball", [11, 12, 1, 2, 3], "Phoenix", ["sports", "college"], "Global Credit Union Arena on the GCU campus in Phoenix."),
    ("Arizona State Fair", [9, 10], "Phoenix", ["family", "food"], "Rides, fair food and concerts at the state fairgrounds."),
    ("Phoenix Pride", [10], "Phoenix", ["nightlife", "arts", "free"], "Festival and parade, usually in October."),
    ("Las Noches de las Luminarias", [11, 12], "Phoenix", ["gardens", "family"], "Thousands of luminarias at the Desert Botanical Garden (ticketed)."),
    ("Glendale Glitters holiday lights", [11, 12, 1], "Glendale", ["family", "free"], "Holiday lights in historic downtown Glendale."),
    ("Fiesta Bowl & Fiesta Bowl Parade", [12, 1], "Phoenix metro", ["sports", "family"], "College bowl game around New Year plus a downtown Phoenix parade."),
    ("Tucson Meet Yourself folklife festival", [10], "Tucson", ["food", "arts", "free"], "Free festival of Tucson's food and cultures."),
    ("All Souls Procession", [11], "Tucson", ["arts", "free"], "Large community procession in downtown Tucson, early November."),
    ("Flagstaff summer & monsoon season", [7, 8], "Flagstaff", ["outdoors"], "Cooler pines (about 80°F) when the desert is 105°F+; afternoon storms are common."),
    ("Wildflower season in the Sonoran Desert", [3, 4], "Phoenix metro", ["outdoors", "free"], "Peak poppies and blooms after wet winters - Picacho Peak, Lost Dutchman."),
    ("Grand Canyon North Rim season", [5, 6, 7, 8, 9, 10], "Grand Canyon Village", ["outdoors"], "The North Rim is only open mid-May to mid-October."),
]

METRO = {"Phoenix metro": {"Phoenix", "Scottsdale", "Tempe", "Mesa", "Chandler", "Gilbert", "Glendale", "Peoria",
                           "Surprise", "Goodyear", "Avondale", "Paradise Valley", "Fountain Hills", "Cave Creek",
                           "Queen Creek", "Buckeye", "Apache Junction", "Litchfield Park", "Tolleson", "Sun City"}}


def _matches_place(ev_place: str, city: str | None) -> bool:
    if not city:
        return True
    if ev_place == city:
        return True
    for metro, cities in METRO.items():
        if ev_place == metro and city in cities:
            return True
        if ev_place in cities and city in cities:  # a Scottsdale event is relevant to a Tempe trip
            return True
    return False


# venues renamed since the 2021 place data: today's name -> the name in our data
RENAMED = {"footprint center": "Phoenix Suns Arena", "talking stick resort arena": "Phoenix Suns Arena",
           "mortgage matchup center": "Phoenix Suns Arena", "desert diamond arena": "Gila River Arena"}


def _venue_spot(venue: str | None, lat: float, lon: float) -> tuple[float, float] | None:
    """Where a web-search event's venue is, from the place data: a place near the city sharing a distinctive word."""
    if not venue:
        return None
    from .catalog import get_catalog
    venue = next((old for new, old in RENAMED.items() if new in venue.lower()), venue)
    generic = {"center", "centre", "theatre", "theater", "arena", "stadium", "park", "the", "and", "hall", "field", "club"}
    words = {w for w in re.findall(r"[a-z0-9]+", venue.lower()) if len(w) > 3 and w not in generic}
    if not words:
        return None
    for c in get_catalog().search(venue, center=(lat, lon), radius_km=50, k=8, reviews=False):
        if len(words & set(re.findall(r"[a-z0-9]+", c["name"].lower()))) >= min(2, len(words)):
            return c["lat"], c["lon"]
    return None


def live_events(lat: float, lon: float, start_date: str, days: int = 1, keyword: str | None = None,
                radius_mi: int = 30, city: str | None = None) -> list[dict] | None:
    """Real events for the trip date(s): Ticketmaster, else SeatGeek, else GPT-4o web search on the traveler's own
    OpenAI key (needs `city`). None when none of them is available / they all failed."""
    from datetime import datetime, timedelta

    from . import live
    start = datetime.fromisoformat(start_date).replace(tzinfo=live.AZ_TZ)
    evs = live.events(lat, lon, start, start + timedelta(days=days), radius_mi=radius_mi, keyword=keyword)
    if evs is None and city:
        found = live.web_events(city, start_date, days, keyword)
        evs = [dict(e) for e in found["events"]] if found else None
        for e in evs or []:
            spot = _venue_spot(e.get("venue"), lat, lon)
            if spot:
                e["lat"], e["lon"] = spot
    if evs is None:
        return None
    for e in evs:
        price = f"from ${e['price_min']:.0f}" if e.get("price_min") else "price on site"
        when = e.get("time")[:5] if e.get("time") else "time TBA"
        e.update(where=e.get("venue") or "", note=f"{e.get('date')} {when} at {e.get('venue')} ({e.get('city')}) - {price}", relevant=True)
    return evs


def events_for(month: int, city: str | None = None, interests: list[str] | None = None) -> list[dict]:
    out = []
    for name, months, place, tags, note in EVENTS:
        if month in months and _matches_place(place, city):
            out.append({"name": name, "where": place, "tags": tags, "note": note,
                        "relevant": bool(interests and set(tags) & {i.split("_")[0] for i in interests})})
    out.sort(key=lambda e: not e["relevant"])
    return out


# ------------------------------------------------------------------ markets and pop-ups on the trip's days
MARKET_NAMES = r"farmers|swap|flea|night market|artisan|craft|public market|open air|bazaar|mercado|makers"


def markets_on(day_date, lat: float, lon: float, radius_km: float = 25.0, k: int = 5) -> list[dict]:
    """Farmers markets, flea / swap meets and other markets (from the place data) that are open on that date near the
    city - with that day's hours. Farmers markets first, then by rating and distance."""
    import re

    from . import hours as H
    from .catalog import get_catalog, haversine_km
    cat = get_catalog()
    df = cat.df
    prim = df["primary_category"].fillna("")
    is_market = prim.isin(["Farmers' market", "Flea market"]) | (
        prim.eq("Market") & df["name"].fillna("").str.contains(MARKET_NAMES, case=False, regex=True))
    t = df[is_market & ~df["likely_closed"].fillna(False)]
    wd = day_date.weekday()
    out = []
    for i, r in t.iterrows():
        d_km = haversine_km(lat, lon, r["lat"], r["lon"])
        if d_km > radius_km:
            continue
        sched = cat.schedule(i)
        if not sched or not sched.get(H.DAYS[wd]):  # closed that day, or no hours listed (can't promise it's on)
            continue
        out.append({"name": r["name"], "city": r["city"], "kind": "market",
                    "category": r["primary_category"], "hours": H.hours_on(r.get("hours"), wd),
                    "rating": float(r.get("rating") or 0), "reviews": int(r.get("n_reviews") or 0),
                    "distance_km": round(float(d_km), 1), "url": r.get("url") if isinstance(r.get("url"), str) else None,
                    "date": day_date.isoformat(), "farmers": bool(re.search(r"farmers", f"{r['name']} {r['primary_category']}", re.I)),
                    "weekly": sum(1 for v in sched.values() if v) <= 3})  # open 1-3 days a week: a real market day, not a store or farm stand
    out.sort(key=lambda m: (not m["weekly"], not m["farmers"], -(m["rating"] * min(1.0, m["reviews"] / 40)), m["distance_km"]))
    return out[:k]


def popups(city: str, start_date: str, days: int = 1) -> list[dict] | None:
    """Pop-up restaurants, food truck nights and food festivals on the trip dates, from a web search (Tavily if its key is
    set, else GPT-4o web search on the traveler's key - the same search as the events, so no extra cost). None when
    neither is available. Results are only as good as what's been posted online."""
    from datetime import date, timedelta

    from . import live
    d0 = date.fromisoformat(str(start_date)[:10])
    d1 = d0 + timedelta(days=max(1, days) - 1)
    when = f"{d0:%B} {d0.day}" + (f"-{d1.day}" if d1 != d0 and d1.month == d0.month else f" - {d1:%B} {d1.day}" if d1 != d0 else "")
    res = live.web_search(f"pop-up restaurant OR food truck event OR food festival in {city}, Arizona {when} {d0.year}", 5)
    if res is None:
        found = live.web_events(city, d0.isoformat(), days)
        return list(found["food"]) if found else None
    return [{"name": r["title"], "url": r["url"], "note": r["content"][:220], "source": "web search", "checked": res["checked"]}
            for r in res.get("results") or [] if r.get("url")]
