"""EVENTS SCOUT agent: what's on during the trip, in every city, on the exact dates.

Tools, in order of preference:
  1. Ticketmaster or SeatGeek APIs (when the app has their key): games, concerts and shows with ticket links.
  2. GPT-4o with OpenAI's built-in web search, on the traveler's own OpenAI key: the agent searches the web for
     games, concerts, shows, festivals and food pop-ups on those dates and keeps only results with a date inside
     the trip and a source link (live.web_events). One search per city stay, run in parallel and cached.
  3. Recurring Arizona events by month (curated list) when nothing live is available.
Plus farmers markets / swap meets open on each day (place data). It then suggests the live event that best fits
the traveler's interests; "add the <event> to my plan" puts it in at its real start time.
Runs after the Weather agent (needs the trip dates and cities) and before the specialists.
"""
from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from .. import events as EV
from .. import live
from ..catalog import get_catalog
from ..state import PlannerState

# traveler interests -> event kinds worth suggesting
FITS = {"sports": {"Sports"}, "nightlife": {"Music", "Comedy"}, "music": {"Music"}, "arts": {"Arts & Theatre", "Music"},
        "family": {"Family", "Sports"}, "comedy": {"Comedy"}, "food": {"Festival"}}


def stays(req: dict, cond: dict) -> list[tuple[str, str, int]]:
    """[(city, first date, number of days)] in visiting order."""
    by_day = cond.get("by_day")
    if not by_day:
        return [(req.get("city") or "Phoenix", cond["date"], max(1, req.get("days", 1)))]
    out: list[list] = []
    for d in sorted(by_day, key=int):
        c = by_day[d]
        if out and out[-1][0] == c["city"]:
            out[-1][2] += 1
        else:
            out.append([c["city"], c["date"], 1])
    return [tuple(x) for x in out]


def _search_in_parallel(trip: list[tuple[str, str, int]]) -> None:
    """Several city stays: run their web searches at the same time (each takes several seconds); the answers land in
    the cache, so the per-city calls below just read them. Not needed when a Ticketmaster / SeatGeek key is set."""
    if len(trip) < 2 or not live.web_events_on() or live._key("TICKETMASTER_API_KEY") or live._key("SEATGEEK_CLIENT_ID"):
        return
    with ThreadPoolExecutor(max_workers=min(4, len(trip))) as ex:
        for f in [ex.submit(contextvars.copy_context().run, live.web_events, c, d, n) for c, d, n in trip]:
            try:
                f.result(timeout=120)
            except Exception:
                pass


def suggest(live_evs: list[dict], interests: list[str]) -> dict | None:
    """The live event that fits the traveler's interests best (sports fans get the game), if any."""
    want = set().union(*(FITS.get(i, set()) for i in interests or []))
    fits = [e for e in live_evs if e.get("segment") in want and e.get("time")]
    return fits[0] if fits else None


def events_node(state: PlannerState) -> dict:
    if not state.get("needs_events"):
        return {}
    req, cond = state["request"], state.get("conditions") or {}
    if not cond.get("date"):
        return {"needs_events": False}
    cat = get_catalog()
    home = cat.center_for(req)
    trip = stays(req, cond)
    _search_in_parallel(trip)
    months = {int(d["month"]) for d in (cond.get("by_day") or {}).values()} or {cond["month"]}

    evs, live_evs, popups, markets, searched = [], [], None, [], False
    for city, d0, n in trip:
        lat, lon = cat.locate(city) or home
        month = date.fromisoformat(d0).month
        evs += [dict(e, city=city) for e in EV.events_for(month, city, req.get("interests"))]
        found = EV.live_events(lat, lon, d0, n, city=city)
        searched = searched or found is not None  # None = no source available, [] = searched and found nothing
        live_evs += [dict(e, city=e.get("city") or city) for e in found or []]
        got = EV.popups(city, d0, n)  # same search the events came from (no extra cost)
        if got is not None:
            popups = (popups or []) + got
    seen: set = set()
    evs = [e for e in evs if not (e["name"] in seen or seen.add(e["name"]))]

    # markets open on each day, near that day's city
    start = date.fromisoformat(cond["date"])
    by_day = cond.get("by_day") or {}
    for day in range(1, max(1, req.get("days", 1)) + 1):
        city = (by_day.get(day) or by_day.get(str(day)) or {}).get("city") or req.get("city")
        lat, lon = cat.locate(city) or home
        markets += [dict(m, day=day) for m in EV.markets_on(start + timedelta(days=day - 1), lat, lon, k=3)]

    notes = list(state.get("notes", []))
    trace = []
    src = live_evs[0].get("source", "live") if live_evs else None
    if live_evs:
        notes.append(f"Live events on your date(s) ({'web search' if src == 'Web search' else src}): " + "; ".join(
            f"[{e['name']}]({e['url']}) - {e['note']}" for e in live_evs[:4]) + ". Say *add the <event> to my plan* to fit one in.")
        pick = suggest(live_evs, req.get("interests") or [])
        if pick:
            notes.append(f"Events Scout pick for you: **{pick['name']}** ({pick['note']}). Say *add the {pick['name'][:40]} to my plan*.")
        trace.append({"agent": "Events Scout", "via": "llm + web search" if src == "Web search" else "api",
                      "did": f"{len(live_evs)} live event(s) on your dates from {'a web search' if src == 'Web search' else src}"
                             + (f"; suggested {pick['name'][:50]}" if pick else "")})
        evs = live_evs + evs
    else:
        if evs:
            notes.append("Happening around then (usual timing, check the official site for dates): "
                         + "; ".join(f"**{e['name']}** - {e['note']}" for e in evs[:3]))
        trace.append({"agent": "Events Scout", "via": "rules",
                      "did": ("no live listings found for your dates; " if searched else "")
                             + f"{len(evs)} recurring event(s) in month {', '.join(map(str, sorted(months)))}"})
    if markets:
        notes.append("Markets on your days: " + "; ".join(
            f"**{m['name']}** (day {m['day']}, {m['hours']})" for m in markets[:3]) + ". See the Events tab for more.")
    trace.append({"agent": "Events Scout", "via": "rules" if popups is None else "llm + web search" if live.web_events_on() else "api",
                  "did": f"{len(markets)} market(s) open on your days"
                         + (f", {len(popups)} pop-up / food event(s)" if popups is not None else "")})
    return {"events": evs, "markets": markets, "popups": popups, "notes": notes, "needs_events": False,
            "trace": state.get("trace", []) + trace}
