"""Live data providers. Each one switches on only when its key is in .env, caches answers on disk,
and returns None on any error so the agents fall back to the workbook data.

  GOOGLE_PLACES_API_KEY  Google Places API (New): current hours, open/closed status, price level,
                         website, phone, parking options, "takes reservations"
  TICKETMASTER_API_KEY   Ticketmaster Discovery API v2: real concerts, games and shows by date + place
  SEATGEEK_CLIENT_ID     SeatGeek Platform API: the same (games, concerts, shows), used when there's no Ticketmaster key
  TAVILY_API_KEY         Tavily web search: menus, discounts, official-site summaries (with sources)
  (no key of its own)    Web search events: GPT-4o + OpenAI's built-in web search on the traveler's own OpenAI key
                         finds games, concerts, shows, festivals and pop-ups on the trip dates when there's no
                         Ticketmaster / SeatGeek key. One search per city and dates, cached; every result needs a
                         date inside the trip and a source link.
  TOMTOM_API_KEY         TomTom Routing API: drive times with live / predicted traffic

Privacy: only place names, addresses, coordinates, dates and search phrases are sent - never anything
about the traveler. AZ_OFFLINE=1 turns every provider off (tests, demos without internet).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .config import DATA_DIR
from .security import redact, safe_url

log = logging.getLogger(__name__)
CACHE_DIR = DATA_DIR / "cache"
TTL = {"places": 24 * 3600, "events": 6 * 3600, "search": 24 * 3600, "route": 3600}
AZ_TZ = timezone(timedelta(hours=-7))  # Arizona: UTC-7 all year

# ------------------------------------------------------------------ plumbing


def _key(name: str) -> str | None:
    if os.getenv("AZ_OFFLINE", "0") == "1":
        return None
    v = os.getenv(name, "").strip()
    return v or None


LIVE_SOURCES = ("Ticketmaster", "SeatGeek", "Web search", "Team schedule")  # events with a real date (not "usually in March")


def web_events_on() -> bool:
    """GPT-4o web search for events: on whenever an OpenAI key is in use (AZ_WEB_EVENTS=0 turns it off)."""
    from . import llm
    return os.getenv("AZ_WEB_EVENTS", "1") != "0" and llm.llm_enabled()


def status() -> dict[str, bool]:
    return {"Google Places": bool(_key("GOOGLE_PLACES_API_KEY")), "Ticketmaster": bool(_key("TICKETMASTER_API_KEY")),
            "SeatGeek": bool(_key("SEATGEEK_CLIENT_ID")),
            "Live events": bool(_key("TICKETMASTER_API_KEY") or _key("SEATGEEK_CLIENT_ID")) or web_events_on(),
            "Web search (Tavily)": bool(_key("TAVILY_API_KEY")), "Traffic (TomTom)": bool(_key("TOMTOM_API_KEY"))}


def _cache_get(kind: str, ident: str):
    p = CACHE_DIR / kind / (hashlib.sha1(ident.encode()).hexdigest() + ".json")
    if p.exists() and time.time() - p.stat().st_mtime < TTL[kind]:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _cache_put(kind: str, ident: str, value) -> None:
    p = CACHE_DIR / kind / (hashlib.sha1(ident.encode()).hexdigest() + ".json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value), encoding="utf-8")


def http_json(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None, timeout: float = 8.0):
    """Small JSON HTTP helper (stdlib only). Tests monkeypatch this function."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _safe(kind: str, ident: str, fetch):
    hit = _cache_get(kind, ident)
    if hit is not None:
        return hit
    try:
        val = fetch()
    except urllib.error.HTTPError as e:
        log.warning("%s HTTP %s: %s", kind, e.code, redact(e.read()[:200] if hasattr(e, "read") else e))
        return None
    except Exception as e:  # timeouts, DNS, bad JSON
        log.warning("%s failed: %s", kind, redact(e))
        return None
    if val is not None:
        _cache_put(kind, ident, val)
    return val


def checked_now() -> str:
    return datetime.now(AZ_TZ).strftime("%b %d, %Y %I:%M %p")


# ------------------------------------------------------------------ Google Places (New)
PLACES_FIELDS = ",".join("places." + f for f in (
    "id", "displayName", "formattedAddress", "businessStatus", "regularOpeningHours", "currentOpeningHours",
    "priceLevel", "websiteUri", "nationalPhoneNumber", "parkingOptions", "reservable", "rating", "userRatingCount",
    "googleMapsUri", "location", "editorialSummary", "servesVegetarianFood", "reviews"))
PRICE = {"PRICE_LEVEL_FREE": 0, "PRICE_LEVEL_INEXPENSIVE": 1, "PRICE_LEVEL_MODERATE": 2,
         "PRICE_LEVEL_EXPENSIVE": 3, "PRICE_LEVEL_VERY_EXPENSIVE": 4}
PARKING = {"freeParkingLot": "free lot", "paidParkingLot": "paid lot", "freeStreetParking": "free street",
           "paidStreetParking": "paid street", "valetParking": "valet", "freeGarageParking": "free garage",
           "paidGarageParking": "paid garage"}


def _clean_hours(lines: list[str]) -> str:
    """Google's weekday descriptions -> the workbook's 'Monday: 9AM–5PM; ...' format the agents parse."""
    out = []
    for ln in lines:
        ln = re.sub(r"[   ]", " ", ln)
        ln = re.sub(r":00\s*(AM|PM)", r"\1", ln)
        ln = re.sub(r"\s*(AM|PM)", r"\1", ln)
        ln = re.sub(r"\s*[–—-]\s*", "–", ln.split(": ", 1)[1]) if ": " in ln else ln
        day = lines[len(out)].split(":", 1)[0].strip()
        out.append(f"{day}: {ln}")
    return "; ".join(out)


def place_details(name: str, address: str | None, lat: float, lon: float) -> dict | None:
    """Current facts for one place (matched by name + location)."""
    key = _key("GOOGLE_PLACES_API_KEY")
    if not key:
        return None

    def fetch():
        res = http_json("https://places.googleapis.com/v1/places:searchText", method="POST",
                        headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": PLACES_FIELDS},
                        body={"textQuery": f"{name}, {address or ''}".strip(", "), "maxResultCount": 1,
                              "locationBias": {"circle": {"center": {"latitude": lat, "longitude": lon}, "radius": 800.0}}})
        places = res.get("places") or []
        if not places:
            return {"found": False}
        g = places[0]
        loc = g.get("location") or {}
        # Reject a match that is far from where our record says the place is (wrong business).
        if loc and abs(loc.get("latitude", lat) - lat) + abs(loc.get("longitude", lon) - lon) > 0.03:
            return {"found": False}
        hours = (g.get("regularOpeningHours") or {}).get("weekdayDescriptions")
        return {"found": True, "name": (g.get("displayName") or {}).get("text"), "status": g.get("businessStatus"),
                "hours": _clean_hours(hours) if hours else None,
                "open_now": (g.get("currentOpeningHours") or {}).get("openNow"),
                "price_level": PRICE.get(g.get("priceLevel")), "website": safe_url(g.get("websiteUri")),
                "phone": g.get("nationalPhoneNumber"),
                "parking": [v for k, v in PARKING.items() if (g.get("parkingOptions") or {}).get(k)],
                "reservable": g.get("reservable"), "rating": g.get("rating"), "reviews": g.get("userRatingCount"),
                "maps_url": safe_url(g.get("googleMapsUri")), "summary": (g.get("editorialSummary") or {}).get("text"),
                "reviews": [{"stars": r.get("rating"), "when": r.get("relativePublishTimeDescription"),
                             "text": ((r.get("text") or {}).get("text") or "")[:500],
                             "author": ((r.get("authorAttribution") or {}).get("displayName") or "")[:40]}
                            for r in (g.get("reviews") or [])[:5] if (r.get("text") or {}).get("text")],
                "checked": checked_now()}
    return _safe("places", f"{name}|{lat:.4f}|{lon:.4f}", fetch)


# ------------------------------------------------------------------ Ticketmaster
def events(lat: float, lon: float, start: datetime, end: datetime, radius_mi: int = 30, keyword: str | None = None,
           size: int = 12) -> list[dict] | None:
    """Real games, concerts and shows near a place between two times: Ticketmaster, else SeatGeek. None = no key."""
    key = _key("TICKETMASTER_API_KEY")
    if not key:
        return seatgeek_events(lat, lon, start, end, radius_mi, keyword, size)
    q = {"apikey": key, "latlong": f"{lat:.4f},{lon:.4f}", "radius": radius_mi, "unit": "miles", "size": size,
         "sort": "date,asc", "startDateTime": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "endDateTime": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if keyword:
        q["keyword"] = keyword

    def fetch():
        res = http_json("https://app.ticketmaster.com/discovery/v2/events.json?" + urllib.parse.urlencode(q))
        out = []
        for e in (res.get("_embedded") or {}).get("events", []):
            v = ((e.get("_embedded") or {}).get("venues") or [{}])[0]
            st = (e.get("dates") or {}).get("start") or {}
            pr = (e.get("priceRanges") or [{}])[0]
            cls = (e.get("classifications") or [{}])[0]
            out.append({"name": (e.get("name") or "")[:150], "url": safe_url(e.get("url")), "date": st.get("localDate"), "time": st.get("localTime"),
                        "venue": v.get("name"), "city": (v.get("city") or {}).get("name"),
                        "lat": float((v.get("location") or {}).get("latitude") or 0) or None,
                        "lon": float((v.get("location") or {}).get("longitude") or 0) or None,
                        "price_min": pr.get("min"), "price_max": pr.get("max"),
                        "segment": (cls.get("segment") or {}).get("name"), "genre": (cls.get("genre") or {}).get("name"),
                        "source": "Ticketmaster", "checked": checked_now()})
        return out
    return _safe("events", json.dumps({k: v for k, v in q.items() if k != "apikey"}, sort_keys=True), fetch)


def seatgeek_events(lat: float, lon: float, start: datetime, end: datetime, radius_mi: int = 30,
                    keyword: str | None = None, size: int = 12) -> list[dict] | None:
    """SeatGeek Platform API (free client id): events near a place between two local times, same shape as events()."""
    cid = _key("SEATGEEK_CLIENT_ID")
    if not cid:
        return None
    q = {"client_id": cid, "lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "range": f"{radius_mi}mi", "per_page": size,
         "sort": "datetime_local.asc", "datetime_local.gte": start.strftime("%Y-%m-%dT%H:%M:%S"),
         "datetime_local.lte": end.strftime("%Y-%m-%dT%H:%M:%S")}
    if keyword:
        q["q"] = keyword

    def fetch():
        return parse_seatgeek(http_json("https://api.seatgeek.com/2/events?" + urllib.parse.urlencode(q)))
    return _safe("events", "seatgeek " + json.dumps({k: v for k, v in q.items() if k != "client_id"}, sort_keys=True), fetch)


def parse_seatgeek(res: dict) -> list[dict]:
    out = []
    for e in res.get("events") or []:
        v = e.get("venue") or {}
        loc = v.get("location") or {}
        when = e.get("datetime_local") or ""
        stats = e.get("stats") or {}
        tax = (e.get("taxonomies") or [{}])[0].get("name") or e.get("type") or ""
        out.append({"name": (e.get("title") or e.get("short_title") or "")[:150], "url": safe_url(e.get("url")),
                    "date": when[:10] or None, "time": None if e.get("time_tbd") or e.get("datetime_tbd") else (when[11:19] or None),
                    "venue": v.get("name"), "city": v.get("city"),
                    "lat": float(loc.get("lat") or 0) or None, "lon": float(loc.get("lon") or 0) or None,
                    "price_min": stats.get("lowest_price"), "price_max": stats.get("highest_price"),
                    "segment": "Sports" if "sport" in tax.lower() or e.get("type") in ("nba", "nfl", "mlb", "nhl", "wnba", "ncaa_football",
                                                                                     "ncaa_basketball", "mls") else tax.replace("_", " ").title(),
                    "genre": (e.get("type") or "").replace("_", " ").upper(), "source": "SeatGeek", "checked": checked_now()})
    return out


# ------------------------------------------------------------------ events by GPT-4o web search (traveler's key)
WEB_EVENTS_SYS = ("You find real public events in Arizona with web search. List only events you saw on a web page during "
                  "this search, each with the URL of that page. Never invent an event, date, time, venue or price; leave a "
                  "field null if the page doesn't say. Answer with one JSON object and nothing else.")
SEGMENTS = {"sports": "Sports", "music": "Music", "concert": "Music", "arts & theatre": "Arts & Theatre", "theatre": "Arts & Theatre",
            "theater": "Arts & Theatre", "comedy": "Comedy", "festival": "Festival", "family": "Family"}


def web_events(city: str, start, days: int = 1, keyword: str | None = None) -> dict | None:
    """{"events": [...], "food": [...]} on the trip dates near a city, found by GPT-4o web search. Same event shape as
    events() (source "Web search"; no coordinates - the caller looks the venue up). None = no OpenAI key or it failed."""
    if not web_events_on():
        return None
    from datetime import date as _date
    d0 = _date.fromisoformat(str(start)[:10])
    d1 = d0 + timedelta(days=max(1, int(days)) - 1)
    span = f"{d0:%A, %B} {d0.day}, {d0.year}" + ("" if d1 == d0 else f" to {d1:%A, %B} {d1.day}, {d1.year}")
    focus = f" Focus on: {keyword}." if keyword else ""
    from . import sports
    cal = sports.city_calendar(city)
    where_to_look = (" Check the official team schedule pages (" + ", ".join(t["name"] for t in sports.TEAMS.values())
                     + ")" + (f" and {cal[0]}'s events calendar ({cal[1]})" if cal else "") + " first.")
    prompt = (f"Where: {city}, Arizona, and places within about 30 miles. When: {span} (only these dates).{focus}\n"
              "Find (1) games (NBA, NFL, WNBA, college, soccer, hockey), concerts, comedy, theater, festivals "
              "and other ticketed or public events on those dates, and (2) pop-up restaurants, food truck nights, night "
              f"markets and food festivals on those dates.{where_to_look}\n"
              'Answer as JSON: {"events": [{"name": str, "date": "YYYY-MM-DD", "time": "HH:MM" 24-hour or null, "venue": str, '
              '"city": str, "category": "Sports"|"Music"|"Arts & Theatre"|"Comedy"|"Festival"|"Family"|"Other", '
              '"price_from": number or null, "url": str}], "food": [{"name": str, "date": "YYYY-MM-DD", "end_date": '
              '"YYYY-MM-DD" or null, "venue": str or null, "city": str, "note": "one sentence", "url": str}]}. '
              "Up to 10 events and 5 food events, soonest first. Use empty lists if nothing is posted for those dates.")
    from . import llm

    def fetch():
        data = llm.web_search_json(WEB_EVENTS_SYS, prompt)
        if data is None:
            raise RuntimeError("web search returned nothing usable")  # not cached, so the next plan tries again
        return parse_web_events(data, d0, d1)
    return _safe("events", "web " + json.dumps({"city": city, "from": str(d0), "to": str(d1), "kw": keyword}), fetch)


TICKET_HOSTS = ("ticketmaster.com", "nba.com", "wnba.com", "nfl.com", "azcardinals.com", "arizonawildcats.com",
                "sundevils.com", "gculopes.com", "nauathletics.com", "phxrisingfc.com", "tucsonroadrunners.com")


def game_ticket_pages(team: str, games: list[dict]) -> dict[str, str]:
    """{date: url} - each game's own ticket page, found by GPT-4o web search on the traveler's key. Only official
    team sites and Ticketmaster are accepted; a game without one keeps the team's ticket page. {} without a key."""
    if not games or not web_events_on():
        return {}
    from . import llm
    from .sports import TEAMS
    tm = TEAMS[team]
    lst = "; ".join(f"{g['date']} vs {g['opponent']}" for g in games)
    prompt = (f"Team: {tm['name']} ({tm['sport']}), home games at {tm['venue_now']}: {lst}.\n"
              f"For each game, find the page where a fan buys tickets for that exact game - on the team's official site "
              f"(start from {tm['schedule']}) or Ticketmaster. Answer as JSON: "
              '{"games": [{"date": "YYYY-MM-DD", "url": str or null}]}. Use null if you did not see a page for that game.')

    def fetch():
        data = llm.web_search_json(WEB_EVENTS_SYS, prompt, max_tokens=800)
        if data is None:
            raise RuntimeError("web search returned nothing usable")
        dates, out = {g["date"] for g in games}, {}
        for g in data.get("games") or []:
            url = safe_url((g or {}).get("url")) if isinstance(g, dict) else None
            host = (re.match(r"https://([^/]+)", url or "") or [None, ""])[1].lower()
            if url and g.get("date") in dates and any(host == h or host.endswith("." + h) for h in TICKET_HOSTS):
                out[g["date"]] = url
        return out
    return _safe("events", "tickets " + json.dumps({"team": team, "games": lst}), fetch) or {}


def parse_web_events(data: dict, d0, d1) -> dict:
    """Keep only well-formed results: a name, a date inside the trip, a real http(s) link; trim every field."""
    from datetime import date as _date

    def day(v):
        try:
            return _date.fromisoformat(str(v)[:10])
        except (TypeError, ValueError):
            return None

    def txt(v, n):
        return re.sub(r"[\[\]<>*_`|]", "", str(v or "")).strip()[:n] or None

    now, events, food, seen = checked_now(), [], [], set()
    for e in data.get("events") or []:
        if not isinstance(e, dict):
            continue
        name, d, url = txt(e.get("name"), 150), day(e.get("date")), safe_url(e.get("url"))
        if not (name and d and url and d0 <= d <= d1) or (name.lower(), d) in seen:
            continue
        seen.add((name.lower(), d))
        tm = re.match(r"^\s*([01]?\d|2[0-3]):([0-5]\d)\s*([ap])?", str(e.get("time") or ""), re.I)
        hh = None
        if tm:
            hh = int(tm.group(1))
            if tm.group(3):  # "8:30 PM" -> 20:30
                hh = None if hh > 12 else hh % 12 + (12 if tm.group(3).lower() == "p" else 0)
        try:
            price = float(e.get("price_from")) if e.get("price_from") not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        cat = str(e.get("category") or "").lower()
        events.append({"name": name, "url": url, "date": d.isoformat(),
                       "time": f"{hh:02d}:{tm.group(2)}:00" if hh is not None else None,
                       "venue": txt(e.get("venue"), 120), "city": txt(e.get("city"), 60), "lat": None, "lon": None,
                       "price_min": price if price and 0 < price < 5000 else None, "price_max": None,
                       "segment": SEGMENTS.get(cat, txt(e.get("category"), 30)), "genre": None,
                       "source": "Web search", "checked": now})
    for e in data.get("food") or []:
        if not isinstance(e, dict):
            continue
        name, d, url = txt(e.get("name"), 150), day(e.get("date")), safe_url(e.get("url"))
        end = day(e.get("end_date")) or d
        if not (name and d and url and d <= d1 and end >= d0) or (name.lower(), d) in seen:
            continue
        seen.add((name.lower(), d))
        where = ", ".join(x for x in (txt(e.get("venue"), 80), txt(e.get("city"), 40)) if x)
        when = f"{d:%a %b} {d.day}" + (f" - {end:%b} {end.day}" if end != d else "")
        food.append({"name": name, "url": url, "note": f"{when}" + (f" · {where}" if where else "") + (f" - {txt(e.get('note'), 200)}"
                                                                                                    if e.get("note") else ""),
                     "date": d.isoformat(), "source": "Web search", "checked": now})
    return {"events": events, "food": food}


# ------------------------------------------------------------------ Tavily web search
def web_search(query: str, max_results: int = 4) -> dict | None:
    key = _key("TAVILY_API_KEY")
    if not key:
        return None

    def fetch():
        res = http_json("https://api.tavily.com/search", method="POST", headers={"Authorization": f"Bearer {key}"},
                        body={"query": query, "max_results": max_results, "include_answer": True, "search_depth": "basic"})
        return {"answer": res.get("answer"), "checked": checked_now(),
                "results": [{"title": (r.get("title") or "")[:200], "url": safe_url(r.get("url")), "content": (r.get("content") or "")[:600]}
                            for r in res.get("results", [])]}
    return _safe("search", query, fetch)


# ------------------------------------------------------------------ TomTom traffic routing
def traffic_route(lat1: float, lon1: float, lat2: float, lon2: float, depart: datetime | None) -> dict | None:
    """Drive time with traffic. `depart` in Arizona time; past/now -> live traffic, future -> predicted."""
    key = _key("TOMTOM_API_KEY")
    if not key:
        return None
    now = datetime.now(AZ_TZ)
    when = "now" if not depart or depart <= now else depart.strftime("%Y-%m-%dT%H:%M:%S-07:00")
    q = {"key": key, "traffic": "true", "travelMode": "car", "departAt": when, "routeType": "fastest"}
    url = (f"https://api.tomtom.com/routing/1/calculateRoute/{lat1:.5f},{lon1:.5f}:{lat2:.5f},{lon2:.5f}/json?"
           + urllib.parse.urlencode(q))

    def fetch():
        s = (http_json(url).get("routes") or [{}])[0].get("summary") or {}
        if not s:
            return None
        return {"km": round(s.get("lengthInMeters", 0) / 1000, 1), "minutes": round(s.get("travelTimeInSeconds", 0) / 60),
                "delay_min": round(s.get("trafficDelayInSeconds", 0) / 60), "checked": checked_now(), "source": "TomTom"}
    ident = f"{lat1:.4f},{lon1:.4f}>{lat2:.4f},{lon2:.4f}@{when[:13]}"
    return _safe("route", ident, fetch)
