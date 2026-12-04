"""EVENTS SCOUT agent: what's on during the trip, in every city, on the exact dates.

Tools, in order of preference:
  1. Ticketmaster or SeatGeek APIs (when the app has their key): games, concerts and shows with ticket links.
  2. GPT-4o with OpenAI's built-in web search, on the traveler's own OpenAI key: the agent searches the web for
     games, concerts, shows, festivals and food pop-ups on those dates and keeps only results with a date inside
     the trip and a source link (live.web_events). One search per city stay, run in parallel and cached.
  3. Team schedules (data/sports_schedule.csv): real home games for the Suns, Cardinals, Arizona, ASU and GCU, with
     the team's official ticket page. Always on, no key needed. A team the traveler names ("the Suns game next
     Thursday") goes straight into the plan at tip-off, with dinner moved before it.
  4. Recurring Arizona events by month (curated list) when nothing live is available, plus each city's official
     events calendar (Visit Phoenix, Visit Tucson, ...; Visit Arizona for cities without one).
Plus farmers markets / swap meets open on each day (place data). It then suggests the live event that best fits
the traveler's interests; "add the <event> to my plan" puts it in at its real start time.
Runs after the Weather agent (needs the trip dates and cities) and before the specialists.
"""
from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import copy
import re
from datetime import datetime

from .. import events as EV
from .. import live
from .. import sports as SP
from ..hours import fmt_time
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


def venue_place(ev: dict) -> dict | None:
    """The game's arena in the place data (venues get renamed: Mortgage Matchup Center is "Phoenix Suns Arena")."""
    cat = get_catalog()
    tm = SP.TEAMS.get(ev.get("team") or "") or {}
    for q in (tm.get("venue"), ev.get("venue")):
        if not q:
            continue
        near = cat.search(q, center=(ev["lat"], ev["lon"]), radius_km=2.0, k=10)
        words = {w for w in re.findall(r"[a-z0-9]+", q.lower()) if len(w) > 3 and w not in ("center", "arena", "stadium")}
        hit = [c for c in near if words & set(re.findall(r"[a-z0-9]+", c["name"].lower()))]
        if hit:
            return hit[0]
    return None


def put_game_in(slots: list[dict], ev: dict, day: int) -> list[dict] | None:
    """The game as a locked stop at tip-off (arrive 30 min early). Stops that overlap it are dropped, a dinner that
    would clash moves to before the game, and anything planned to visit the same arena is replaced."""
    place = venue_place(ev)
    if place is None or not ev.get("time"):
        return None
    hh, mm = map(int, ev["time"][:5].split(":"))
    start = hh * 60 + mm - 30
    game = dict(id=f"d{day}-game", day=day, kind="attraction", label="Game", target=start, duration=180,
                query=ev["name"], place=dict(place, event_venue=True, cost_pp=place.get("cost_pp") or 60.0),
                alternatives=[], reason=f"{ev['name']} - home game from the team's schedule; tickets on the official site.",
                locked=True, event=ev, city=SP.TEAMS[ev["team"]]["city"] if ev.get("team") else None)
    out = []
    for s in copy.deepcopy(slots):
        same_day = s.get("day") == day
        overlaps = s["target"] < game["target"] + game["duration"] and s["target"] + s["duration"] > game["target"]
        if same_day and s["kind"] == "attraction" and re.search(r"suns|arena|stadium|game|basketball|football|cardinals|"
                                                                r"wildcats|sun devils|lopes", (s.get("query") or "").lower()) \
                and not s.get("locked"):
            continue  # "visit the arena" becomes the actual game
        if same_day and overlaps and s["kind"] != "lodging":
            if s["kind"] == "restaurant" and s.get("meal") == "dinner" and game["target"] >= 17 * 60:
                s["target"] = max(15 * 60 + 30, game["target"] - s["duration"] - 45)  # dinner, then the drive
                s["place"] = None if s.get("place") and not s.get("locked") else s.get("place")
                out.append(s)
            continue
        if same_day and s["kind"] == "lodging":
            s["target"] = max(s["target"], game["target"] + game["duration"])
        out.append(s)
    out.append(game)
    out.sort(key=lambda s: (s["day"], s["target"]))
    return out


def team_games(req: dict, cond: dict, trip: list[tuple[str, str, int]]) -> tuple[list[dict], list[str]]:
    """The games for the teams the traveler named: (games on the trip dates, notes about the rest)."""
    found, notes = [], []
    for team in req.get("teams") or []:
        tm = SP.TEAMS[team]
        evs = [e for c, d0, n in trip for e in SP.games(d0, n, teams=[team]) if e["team"] == team]
        if evs:
            found += evs
            continue
        if SP.has_schedule(team):
            nxt = SP.next_games(team, cond["date"], 3)
            notes.append(f"No {tm['name']} home game on your date(s)."
                         + (" Next home games: " + "; ".join(f"{datetime.fromisoformat(e['date']):%a %b} "
                                                             f"{int(e['date'][8:])} vs {e['opponent']}"
                                                             for e in nxt) + "." if nxt else "")
                         + f" [Full schedule]({tm['schedule']}) · [Tickets]({SP.ticket_url(team)})")
        else:
            notes.append(f"{tm['name']} ({tm['sport']}): I don't have their game times - see the "
                         f"[official schedule]({tm['schedule']}) and [tickets]({SP.ticket_url(team)}).")
    return found, notes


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
        have = {(e.get("date"), (e.get("venue") or "").lower()[:12]) for e in live_evs}
        for g in SP.games(d0, n, city=city):  # home games from the team schedules (no key needed)
            if (g["date"], g["venue"].lower()[:12]) not in have:
                g["note"] = (f"{g['date']} {fmt_time(int(g['time'][:2]) * 60 + int(g['time'][3:5])) if g['time'] else 'time TBA'} "
                             f"at {g['venue']} ({g['city']}) - tickets on the official site")
                g.update(where=g["venue"], relevant=True)
                live_evs.append(g)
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
    slots = state.get("slots") or []
    named, team_notes = team_games(req, cond, trip)
    notes += team_notes
    placed = []
    for g in named[:1]:  # the game they asked for goes into the plan (one per trip; more with "add the ... game")
        exact = live.game_ticket_pages(g["team"], [g])  # with the traveler's key: this game's own ticket page
        if exact.get(g["date"]):
            g = dict(g, url=exact[g["date"]], exact_ticket=True)
        day =(date.fromisoformat(g["date"]) - start_date(cond)).days + 1
        new = put_game_in(slots, g, day)
        if new:
            slots = new
            placed.append(g)
            notes.append(f"{g['name']} is in your plan on day {day} at {fmt_time(int(g['time'][:2]) * 60 + int(g['time'][3:5]))} "
                         f"(arrive 30 min early). [Buy tickets]({g['url']}) on the official site · [schedule]({g['schedule_url']}).")
            trace.append({"agent": "Events Scout", "via": "rules", "did": f"put {g['name']} in the plan (team schedule)"})
        elif not g.get("time"):
            notes.append(f"{g['name']} is on {g['date']}, but the time isn't announced yet - check the "
                         f"[schedule]({g['schedule_url']}) and [tickets]({g['url']}).")
    if SP.DIAMONDBACKS_RX.search(state.get("user_message") or ""):
        notes.append(SP.DIAMONDBACKS_NOTE)
    src = live_evs[0].get("source", "live") if live_evs else None
    taken = {(e["name"], e["date"]) for e in placed}
    others = [e for e in live_evs if (e.get("name"), e.get("date")) not in taken]
    if others:
        notes.append(f"Live events on your date(s) ({'web search' if src == 'Web search' else src.lower() if src == 'Team schedule' else src}): "
                     + "; ".join(f"[{e['name']}]({e['url']}) - {e['note']}" for e in others[:4])
                     + ". Say *add the <event> to my plan* to fit one in.")
    if live_evs:
        pick = None if placed else suggest(live_evs, req.get("interests") or [])
        if pick:
            notes.append(f"Events Scout pick for you: **{pick['name']}** ({pick['note']}). Say *add the {pick['name'][:40]} to my plan*.")
        trace.append({"agent": "Events Scout", "via": "llm + web search" if src == "Web search" else "rules" if src == "Team schedule" else "api",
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
    cals = list(dict.fromkeys(SP.city_calendar(c) for c, _, _ in trip if SP.city_calendar(c)))
    if cals:
        notes.append("More events on your dates: " + " · ".join(f"[{n}]({u})" for n, u in cals) + " (official calendars).")
    if markets:
        notes.append("Markets on your days: " + "; ".join(
            f"**{m['name']}** (day {m['day']}, {m['hours']})" for m in markets[:3]) + ". See the Events tab for more.")
    trace.append({"agent": "Events Scout", "via": "rules" if popups is None else "llm + web search" if live.web_events_on() else "api",
                  "did": f"{len(markets)} market(s) open on your days"
                         + (f", {len(popups)} pop-up / food event(s)" if popups is not None else "")})
    out = {"events": evs, "markets": markets, "popups": popups, "notes": notes, "needs_events": False,
           "trace": state.get("trace", []) + trace}
    if placed:
        out["slots"] = slots
    return out


def start_date(cond: dict) -> date:
    return date.fromisoformat(cond["date"])
