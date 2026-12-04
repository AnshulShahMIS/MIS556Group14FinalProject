"""Arizona pro and college teams: their home games (data/sports_schedule.csv), official schedule and ticket pages.

The schedule file holds real home games (2026-27 seasons, from the teams' ESPN schedule pages, times in Arizona
time); it needs no key and works offline. Teams whose games aren't in the file still get their official schedule and
ticket links, and the Events Scout's web search covers them on the traveler's own OpenAI key. Every game links to the
team's official ticket page, so the traveler buys tickets there. The Diamondbacks are left out: the MLB lockout
(December 2026) leaves their season uncertain.
"""
from __future__ import annotations

import csv
import re
from datetime import date, timedelta
from functools import lru_cache

from .config import DATA_DIR

# key: name, words that mean this team, sport, venue (name in the place data), city, lat, lon,
#      official schedule page, official single-game ticket page (None = buy from the schedule page)
TEAMS = {
    "suns": dict(name="Phoenix Suns", rx=r"\bsuns\b|phoenix suns", sport="NBA basketball",
                 venue="Phoenix Suns Arena", venue_now="Mortgage Matchup Center", city="Phoenix", lat=33.4457, lon=-112.0712,
                 schedule="https://www.nba.com/suns/schedule", tickets="https://www.nba.com/suns/tickets/single/"),
    "mercury": dict(name="Phoenix Mercury", rx=r"\bmercury\b(?! ?(?:retrograde|thermometer))", sport="WNBA basketball",
                    venue="Phoenix Suns Arena", venue_now="Mortgage Matchup Center", city="Phoenix", lat=33.4457, lon=-112.0712,
                    schedule="https://mercury.wnba.com/schedule", tickets="https://mercury.wnba.com/single-game-tickets/"),
    "cardinals": dict(name="Arizona Cardinals", rx=r"\bcardinals\b|\bcards game\b", sport="NFL football",
                      venue="State Farm Stadium", venue_now="State Farm Stadium", city="Glendale", lat=33.5276, lon=-112.2626,
                      schedule="https://www.azcardinals.com/schedule/", tickets="https://www.azcardinals.com/tickets/individual/"),
    "arizona_mbb": dict(name="Arizona Wildcats men's basketball", rx=r"\bwildcats\b|\bu ?of ?a\b|\buofa\b|\bua (?:game|basketball)\b|"
                                                                    r"university of arizona (?:game|basketball)|arizona basketball",
                        sport="college basketball", venue="McKale Memorial Center", venue_now="McKale Center", city="Tucson",
                        lat=32.2297, lon=-110.946, schedule="https://arizonawildcats.com/calendar", tickets=None),
    "asu_mbb": dict(name="Arizona State Sun Devils men's basketball", rx=r"\bsun ?devils?\b|\basu (?:game|basketball|football)\b|"
                                                                        r"arizona state (?:game|basketball)",
                    sport="college basketball", venue="Desert Financial Arena", venue_now="Desert Financial Arena", city="Tempe",
                    lat=33.4245, lon=-111.931, schedule="https://sundevils.com/sports/schedule", tickets="https://sundevils.com/tickets"),
    "gcu_mbb": dict(name="GCU Lopes men's basketball", rx=r"\bgcu\b|\blopes\b|grand canyon university (?:game|basketball)|"
                                                         r"grand canyon antelopes",
                    sport="college basketball", venue="GCU Arena", venue_now="Global Credit Union Arena", city="Phoenix",
                    lat=33.5097, lon=-112.1286, schedule="https://gculopes.com/calendar", tickets=None),
    "nau": dict(name="NAU Lumberjacks", rx=r"\blumberjacks\b|\bnau (?:game|basketball|football)\b", sport="college sports",
                venue=None, venue_now=None, city="Flagstaff", lat=35.1795, lon=-111.6545,
                schedule="https://nauathletics.com/calendar", tickets="https://nauathletics.com/tickets"),
    "rising": dict(name="Phoenix Rising FC", rx=r"phoenix rising|\brising fc\b", sport="USL soccer",
                   venue="Phoenix Rising FC Stadium", venue_now="Phoenix Rising FC Stadium", city="Phoenix", lat=33.2714, lon=-111.9775,
                   schedule="https://www.phxrisingfc.com/schedule", tickets="https://www.phxrisingfc.com/tickets"),
    "roadrunners": dict(name="Tucson Roadrunners", rx=r"\broadrunners\b", sport="AHL hockey",
                        venue="Tucson Arena", venue_now="Tucson Arena", city="Tucson", lat=32.2181, lon=-110.9718,
                        schedule="https://www.tucsonroadrunners.com/schedule", tickets="https://www.tucsonroadrunners.com/tickets"),
}
DIAMONDBACKS_RX = re.compile(r"diamondbacks|d-?backs|chase field", re.I)
DIAMONDBACKS_NOTE = ("The Arizona Diamondbacks aren't included: the MLB lockout leaves their season uncertain, so check "
                     "[mlb.com/dbacks](https://www.mlb.com/dbacks/schedule) before you plan around a game.")

# Cities with their own official tourism site (like Visit Tucson), each linking to that site's events calendar.
# Every link was checked to load (Dec 2026). Any other Arizona city uses the statewide Visit Arizona calendar.
CITY_EVENTS = {
    "Phoenix": ("Visit Phoenix", "https://www.visitphoenix.com/events/"),
    "Tucson": ("Visit Tucson", "https://www.visittucson.org/events/"),
    "Scottsdale": ("Experience Scottsdale", "https://www.experiencescottsdale.com/events/"),
    "Tempe": ("Tempe Tourism", "https://www.tempetourism.com/events/"),
    "Mesa": ("Visit Mesa", "https://www.visitmesa.com/events/"),
    "Chandler": ("Visit Chandler", "https://www.visitchandler.com/events/"),
    "Glendale": ("Experience Glendale", "https://experienceglendaleaz.com/events/"),
    "Gilbert": ("Discover Gilbert", "https://www.discovergilbert.com/plan/events-calendar/"),
    "Sedona": ("Visit Sedona", "https://visitsedona.com/events-calendar/"),
    "Flagstaff": ("Discover Flagstaff", "https://www.flagstaffarizona.org/events/"),
    "Grand Canyon Village": ("Grand Canyon National Park", "https://www.nps.gov/grca/planyourvisit/calendar.htm"),
    "Yuma": ("Visit Yuma", "https://www.visityuma.com/events/"),
    "Lake Havasu City": ("Go Lake Havasu", "https://www.golakehavasu.com/events/"),
    "Prescott": ("Experience Prescott", "https://experienceprescott.com/events/annual-events/"),
    "Page": ("Visit Page", "https://events.cityofpage.org/"),
    "Williams": ("Experience Williams", "https://experiencewilliams.com/events-williams/"),
    "Kingman": ("Explore Kingman", "https://www.explorekingman.com/events/"),
    "Payson": ("Payson Rim Country", "https://www.paysonrimcountry.com/events/"),
    "Camp Verde": ("Visit Camp Verde", "https://visitcampverde.com/events/"),
    "Wickenburg": ("Visit Wickenburg", "https://www.wickenburgchamber.com/events"),
    "Winslow": ("Visit Winslow", "https://winslowarizona.org/events/"),
    "Casa Grande": ("Visit Casa Grande", "https://www.visitcasagrande.com/events"),
    "Superior": ("Visit Superior", "https://www.superiorarizona.com/events"),
    "Oro Valley": ("Visit Oro Valley", "https://www.visitorovalley.com/events"),
    "Marana": ("Discover Marana", "https://www.discovermarana.org/events/"),
    "Patagonia": ("Visit Patagonia", "https://www.patagoniaaz.com/events/"),
    "Sierra Vista": ("Visit Sierra Vista", "https://visit.sierravistaaz.gov/"),
    "Bisbee": ("Discover Bisbee", "https://www.discoverbisbee.com/"),
    "Tombstone": ("Discover Tombstone", "https://discovertombstone.com/events/month/"),
    "Benson": ("Visit Benson", "https://www.bensonvisitorcenter.com/events/"),
}
# Arizona's official tourism office: the statewide events calendar
VISIT_ARIZONA = ("Visit Arizona", "https://www.visitarizona.com/events/")
METRO_PHX = {"Phoenix", "Scottsdale", "Tempe", "Mesa", "Chandler", "Gilbert", "Glendale", "Peoria", "Paradise Valley",
             "Surprise", "Goodyear", "Avondale", "Fountain Hills", "Cave Creek", "Queen Creek"}


def city_calendar(city: str | None) -> tuple[str, str] | None:
    """(site name, url) of a trip city's official events calendar: its own tourism site, else Visit Arizona."""
    if not city:
        return None
    return CITY_EVENTS.get(city, VISIT_ARIZONA)


def teams_in(text: str) -> list[str]:
    """Teams the traveler named ("the Suns game", "U of A basketball", "a Sun Devils game")."""
    t = (text or "").lower()
    return [k for k, tm in TEAMS.items() if re.search(tm["rx"], t)]


def ticket_url(key: str) -> str:
    tm = TEAMS[key]
    return tm["tickets"] or tm["schedule"]


@lru_cache(maxsize=1)
def schedule() -> tuple[dict, ...]:
    path = DATA_DIR / "sports_schedule.csv"
    if not path.exists():
        return ()
    with path.open(encoding="utf-8") as f:
        rows = csv.DictReader(line for line in f if not line.startswith("#"))
        return tuple(r for r in rows if r.get("team") in TEAMS)


def _near(tm: dict, city: str | None) -> bool:
    if not city:
        return True
    if tm["city"] == city:
        return True
    return tm["city"] in METRO_PHX and city in METRO_PHX


def as_event(r: dict) -> dict:
    """A home game in the same shape as a live event (Events tab, notes, 'add the ... game to my plan')."""
    tm = TEAMS[r["team"]]
    when = r["time_az"] or None
    return {"name": f"{tm['name']} vs {r['opponent']}", "date": r["date"], "time": when, "venue": tm["venue_now"] or tm["venue"],
            "city": tm["city"], "lat": tm["lat"], "lon": tm["lon"], "url": ticket_url(r["team"]), "schedule_url": tm["schedule"],
            "segment": "Sports", "source": "Team schedule", "team": r["team"], "opponent": r["opponent"], "price_min": None, "home_game": True}


def games(start: str, days: int = 1, city: str | None = None, teams: list[str] | None = None) -> list[dict]:
    """Home games on the trip dates, near the city (or for the named teams, wherever they play)."""
    d0 = date.fromisoformat(start)
    d1 = d0 + timedelta(days=max(1, days) - 1)
    out = []
    for r in schedule():
        tm = TEAMS[r["team"]]
        if not (d0.isoformat() <= r["date"] <= d1.isoformat()):
            continue
        if (teams and r["team"] in teams) or (not teams and _near(tm, city)) or (teams and _near(tm, city)):
            out.append(as_event(r))
    out.sort(key=lambda e: (e["date"], e["time"] or "99"))
    return out


def next_games(team: str, after: str, k: int = 3) -> list[dict]:
    return [as_event(r) for r in schedule() if r["team"] == team and r["date"] >= after][:k]


def has_schedule(team: str) -> bool:
    return any(r["team"] == team for r in schedule())
