"""CONCIERGE agent and Q&A agent.

- Concierge turns the checked plan into what the traveler gets, in two steps:
  1. prepare_bookings: official reservation / ticket / hotel links pre-filled with the date, time and party, flags
     where booking ahead is advisable, and the calendar (.ics) file. It never books anything: purchases need the
     traveler's approval.
  2. the write-up: the final answer from the itinerary + retrieved evidence (Method 3: RAG, grounded in the
     workbook's descriptions, amenities and TripAdvisor review summaries).
- Q&A answers follow-up questions with retrieval over the plan and the catalog.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from .. import prompts
from ..catalog import get_catalog
from ..config import TIMEZONE
from ..hours import DAYS, fmt_time
from ..llm import text
from ..security import safe_url
from ..state import PlannerState
from ..units import city_stays, dist, snip
from .logistics import rooms_needed


def _trip_date(weekday: int | None, cond: dict | None = None) -> datetime:
    if cond and cond.get("date"):
        return datetime.fromisoformat(cond["date"])
    now = datetime.now(ZoneInfo(TIMEZONE)).replace(tzinfo=None)
    if weekday is None:
        return now
    return now + timedelta(days=(weekday - now.weekday()) % 7 or 7)


def _when(s: dict, base: datetime) -> tuple[datetime, datetime]:
    day0 = base.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=s["day"] - 1)
    return day0 + timedelta(minutes=s["start"]), day0 + timedelta(minutes=s["end"])


def gcal_link(s: dict, base: datetime) -> str:
    """'Add to Google Calendar' link for one stop (times as Arizona local, which is UTC-7 all year)."""
    st, en = _when(s, base)
    st_u, en_u = st + timedelta(hours=7), en + timedelta(hours=7)
    p = s["place"]
    return ("https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote_plus(s['label'] + ': ' + p['name'])}&dates={st_u:%Y%m%dT%H%M%SZ}/{en_u:%Y%m%dT%H%M%SZ}"
            f"&location={quote_plus(p.get('address') or p['name'])}&details={quote_plus('Planned with Saguaro. ' + (p.get('url') or ''))}")


def _ics(text: str) -> str:
    """Escape a value for iCalendar (RFC 5545): no line breaks that could inject extra fields."""
    s = re.sub(r"[\r\n]+", " ", str(text or ""))
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")[:300]


def build_ics(slots: list[dict], weekday: int | None, cond: dict | None = None) -> str:
    base = _trip_date(weekday, cond)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Saguaro AZ Planner//EN"]
    for s in slots:
        p = s.get("place")
        if not p or "start" not in s:
            continue
        st, en = _when(s, base)
        lines += ["BEGIN:VEVENT", f"UID:{s['id']}-{p['id'][-8:]}@saguaro", f"DTSTART;TZID=America/Phoenix:{st:%Y%m%dT%H%M%S}",
                  f"DTEND;TZID=America/Phoenix:{en:%Y%m%dT%H%M%S}", f"SUMMARY:{_ics(s['label'] + ': ' + p['name'])}",
                  f"LOCATION:{_ics(p.get('address'))}", f"URL:{safe_url(p.get('url')) or ''}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


def web_links(p: dict, kind: str) -> dict:
    """Website (and menu for restaurants / bars) for one place.

    The workbook has no official-website or menu URLs, so: with a Google Places key the Live Info agent's
    `websiteUri` is the real official site; otherwise the link searches for the official site. The menu link
    searches for that restaurant's menu (Google shows the menu card / menu pages first)."""
    q = quote_plus(f"{p['name']} {p.get('city', '')} AZ")
    site = safe_url((p.get("live") or {}).get("website"))
    out = {"Website": site} if site else {"Find website": f"https://www.google.com/search?q={q}+official+website"}
    if kind in ("restaurant", "nightlife"):
        out["Menu"] = f"https://www.google.com/search?q={q}+menu"
    return out


RESERVABLE = ("restaurant", "nightlife", "lodging", "attraction")


def reservation_links(kind: str, name: str, city: str, day: datetime, time_min: int | None, party: int,
                      nights: int = 1, rooms: int = 1) -> dict:
    """Booking pages pre-filled with the date, time, party size (and nights / rooms for hotels).

    Real-time availability and in-app confirmation need partner access (OpenTable / Resy / hotel APIs), which this
    project doesn't have, so the agent opens each platform's own search with everything filled in and the user picks
    from the live times there. Nothing is ever booked or paid for by the agent."""
    q = quote_plus(f"{name} {city} AZ")
    party = max(1, int(party or 1))
    if kind == "attraction":  # tickets, tours and experiences
        nq = quote_plus(f"{name} {city}")
        return {"Find official tickets": f"https://www.google.com/search?q={q}+official+tickets",
                "GetYourGuide": f"https://www.getyourguide.com/s/?q={nq}&date_from={day:%Y-%m-%d}&date_to={day:%Y-%m-%d}",
                "Viator": f"https://www.viator.com/searchResults/all?text={nq}"}
    if kind == "lodging":
        cin, cout = day.date(), (day + timedelta(days=max(1, nights))).date()
        return {"Booking.com": f"https://www.booking.com/searchresults.html?ss={q}&checkin={cin}&checkout={cout}"
                               f"&group_adults={party}&no_rooms={max(1, rooms)}",
                "Expedia": f"https://www.expedia.com/Hotel-Search?destination={q}&startDate={cin}&endDate={cout}"
                           f"&adults={party}&rooms={max(1, rooms)}",
                "Google Hotels": f"https://www.google.com/travel/search?q={q}&checkin={cin}&checkout={cout}&adults={party}"}
    when = day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=time_min or 19 * 60)
    return {"OpenTable": f"https://www.opentable.com/s?term={q}&covers={party}&dateTime={when:%Y-%m-%dT%H:%M}",
            "Resy": f"https://resy.com/cities/phoenix-az?query={quote_plus(name)}&date={when:%Y-%m-%d}&seats={party}",
            "Google (Reserve a table)": f"https://www.google.com/maps/search/?api=1&query={q}"}


def prepare_bookings(state: PlannerState) -> dict:
    """The Concierge's first step: booking links, booking-ahead flags and the calendar file (nothing is booked)."""
    req = state["request"]
    slots = [dict(s) for s in state["slots"]]
    weekend = req.get("weekday") in (4, 5)
    party = req.get("party_size", 2)
    base = _trip_date(req.get("weekday"), state.get("conditions"))
    n_flag = 0
    for s in slots:
        p = s.get("place")
        if not p:
            continue
        q = quote_plus(p["name"] + " " + p["city"] + " AZ")
        links = {"Google Maps": p.get("url"),
                 "Directions": f"https://www.google.com/maps/dir/?api=1&destination={p['lat']},{p['lon']}"}
        if "start" in s:
            links["Add to Google Calendar"] = gcal_link(s, base)
        advice = []
        sit_down = (p.get("cost_pp") or 0) >= 25 and "fast food" not in (p.get("categories") or "").lower() \
            and "counter" not in (p.get("description") or "").lower()
        if s["kind"] in ("restaurant", "nightlife") and s.get("meal") != "dessert":
            if p.get("reservations_recommended") or (sit_down and (party >= 5 or (p.get("price_level") or 0) >= 3
                                                                   or (s.get("meal") == "dinner" and (weekend or req.get("occasion"))))):
                advice.append("Reservation recommended" + (" (Google lists it as 'reservations recommended')" if p.get("reservations_recommended") else "") + ".")
            elif p.get("accepts_reservations"):
                advice.append("Takes reservations.")
            if p.get("usually_wait"):
                advice.append("Google notes there is usually a wait.")
            if p.get("accepts_reservations") or advice:
                day = base + timedelta(days=s["day"] - 1)
                links.update({k: v for k, v in reservation_links(s["kind"], p["name"], p["city"], day, s.get("start", s.get("target")),
                                                                  party).items() if k != "Google (Reserve a table)"})
            if party >= 8:
                advice.append(f"Party of {party}: call ahead - many places cap online bookings at 6-8 guests.")
        elif s["kind"] == "lodging":
            advice.append(f"About ${p.get('cost_pp') or 0:.0f} a night per room (estimate) - compare rates before booking. "
                          "Check-in is usually from 3-4 PM.")
            nights = sum(1 for x in slots if x.get("place") and x["place"]["id"] == p["id"])
            links.update(reservation_links("lodging", p["name"], p["city"], base + timedelta(days=s["day"] - 1), None, party,
                                           nights=nights, rooms=rooms_needed(req)))
        elif s.get("event") and s["event"].get("source") == "Team schedule":  # a game: the team's own ticket page
            ev = s["event"]
            advice.append("Buy tickets on the team's official site (prices change with demand). Arrive 30-45 min early "
                          "for security and parking.")
            links["Buy tickets"] = ev["url"]
            if ev.get("schedule_url"):
                links["Team schedule"] = ev["schedule_url"]
        elif s["kind"] == "attraction" and (s.get("cost_pp") or 0) >= 15:
            advice.append("Ticketed - buy from the official site (compare with authorized resellers) and verify the current price.")
            links.update(reservation_links("attraction", p["name"], p["city"], base + timedelta(days=s["day"] - 1),
                                           s.get("start"), party))
            if party >= 10:
                advice.append(f"Group of {party}: ask about group rates and capacity limits.")
        if p.get("ta_rank") or p.get("ta_rating"):
            links["TripAdvisor"] = f"https://www.tripadvisor.com/Search?q={q}"
        lv = p.get("live") or {}
        if lv.get("website"):
            links = {"Official website": lv["website"], **links}
        links.update({k: v for k, v in web_links(p, s["kind"]).items() if k != "Website"})
        if lv.get("phone"):
            advice.append(f"Phone: {lv['phone']}.")
        if p.get("military_discount") and "military" in req.get("discounts", []):
            advice.append("Google lists active-military discounts here.")
        n_flag += bool(advice)
        s["booking"] = {"links": links, "advice": " ".join(advice) or None, "requires_approval": True}
    ics = build_ics(slots, req.get("weekday"), state.get("conditions"))
    trace = {"agent": "Concierge", "via": "rules", "did": f"booking links for {sum(1 for s in slots if s.get('place'))} stops, {n_flag} reservation/ticket flag(s), calendar file ready (nothing booked)"}
    return {"slots": slots, "booking": {"ics": ics, "route_url": (state.get("route") or {}).get("maps_url")},
            "trace": state.get("trace", []) + [trace]}


# ---------------------------------------------------------------- writer

def _evidence(p: dict) -> dict:
    ev = {k: p.get(k) for k in ("description", "ev_love", "ev_complaints", "ev_tip", "hike_length", "hike_difficulty",
                                "amenities", "ta_rank") if p.get(k)}
    if "amenities" in ev:
        ev["amenities"] = ev["amenities"][:300]
    return ev


def _quotes(p: dict) -> list[dict]:
    """Real review quotes for the writer (never the file's AI-generated sample reviews)."""
    try:
        return [q for q in json.loads(p.get("review_quotes") or "[]") if q.get("text")]
    except Exception:
        return []


def itinerary_payload(state: PlannerState) -> dict:
    out = []
    for n, s in enumerate([s for s in state["slots"] if s.get("place")], 1):
        p = s["place"]
        out.append({"n": n, "day": s["day"],
                    "time": "overnight (where you sleep, not an activity)" if s["kind"] == "lodging" else s.get("time"),
                    "stop": s["label"],
                    "game": (s.get("event") or {}).get("name") if (s.get("event") or {}).get("source") == "Team schedule" else None,
                    "tickets": (s.get("event") or {}).get("url"), "name": p["name"], "city": p["city"],
                    "category": p["primary_category"], "rating": round(p["rating"] or 0, 1), "reviews": int(p["n_reviews"]),
                    "review_source": p.get("review_source"), "est_cost_pp": s.get("cost_pp"),
                    "cost_basis": "price level" if p.get("cost_known") else "estimate", "drive_min": s.get("drive_min"),
                    "hours_that_day": s.get("hours_that_day"), "why_picked": s.get("reason"), "start_min": s.get("start"),
                    "reservation": (s.get("booking") or {}).get("advice"), "evidence": _evidence(p),
                    "constraints_relaxed": s.get("relaxed") or [], "kind": s["kind"],
                    "day_city": s.get("city"), "transfer": s.get("transfer"),
                    "review_quote": (p.get("review_evidence") or {}).get("text"),  # retrieved for this request (Method 3)
                    "review_quotes": _quotes(p)[:2],
                    "menu_highlights": p.get("menu_highlights") if s["kind"] != "attraction" else None,
                    "atmosphere": p.get("atmosphere"), "url": p.get("url"), "web": web_links(p, s["kind"]),
                    "live": {k: v for k, v in (p.get("live") or {}).items() if k in ("status", "website", "parking", "checked", "summary", "rating", "reviews")} or None,
                    "traffic": s.get("traffic"),
                    "sources": ["Google Maps listing (2021 snapshot)"] + (["TripAdvisor (gathered Nov 2026)"] if p.get("review_source") == "TripAdvisor" or p.get("ev_love") else [])})
    return {"request": {k: v for k, v in state["request"].items() if v not in (None, [], "", False)},
            "stops": out, "budget": {k: v for k, v in state.get("budget", {}).items() if k != "lines"},
            "quality": state.get("quality"), "issues": [i["msg"] for i in state.get("issues", [])],
            "notes": state.get("notes", []), "route_url": (state.get("route") or {}).get("maps_url"),
            "transport": state["request"].get("transport", "car")}


def day_weather(cond: dict | None, day: int) -> dict | None:
    """One day's weather on a multi-city trip (keys may be strings once a plan has been saved)."""
    by_day = (cond or {}).get("by_day") or {}
    return by_day.get(day) or by_day.get(str(day))


def template_answer(state: PlannerState) -> str:
    pay = itinerary_payload(state)
    r = state["request"]
    who = f"{r['party_size']} {'people' if r['party_size'] > 1 else 'person'}"
    day = DAYS[r["weekday"]] if r.get("weekday") is not None else "your day"
    cond = state.get("conditions") or {}
    date_txt = f" {datetime.fromisoformat(cond['date']):%b %d}" if cond.get("date") else ""
    if cond.get("date") and r.get("days", 1) > 1:  # a multi-day trip: show the date range
        last = datetime.fromisoformat(cond["date"]) + timedelta(days=r["days"] - 1)
        date_txt += f" - {DAYS[last.weekday()]} {last:%b %d} ({r['days']} days)"
    base = datetime.fromisoformat(cond["date"]) if cond.get("date") else None
    where = " → ".join(f"{lg['city']} ({lg['days']} day{'s' if lg['days'] > 1 else ''})" for lg in r.get("legs") or []) or r["city"]
    lines = [f"### Your {where} plan - {day}{date_txt}, {who}" + (f", {r['occasion']}" if r.get("occasion") else ""), ""]
    cur_day = None
    verb = {"car": "drive", "rideshare": "ride", "walking": "walk", "transit": "by transit"}[pay["transport"]]
    if not pay["stops"]:
        return ("I couldn't find places that match all of that in the Arizona data. Try a nearby bigger city "
                "(Phoenix, Tucson, Flagstaff), a wider time window, or fewer must-haves.")
    for s in pay["stops"]:
        if r.get("days", 1) > 1 and s["day"] != cur_day:
            cur_day = s["day"]
            stay = city_stays(r.get("legs")).get(cur_day)
            if stay:  # multi-city: a section per city (city · N days · dates), its days under it
                city, ndays = stay
                span = ""
                if base:
                    d0, d1 = base + timedelta(days=cur_day - 1), base + timedelta(days=cur_day + ndays - 2)
                    span = f" ({d0:%a %b %d}" + (f" – {d1:%a %b %d}" if ndays > 1 else "") + ")"
                lines += ["", f"#### {city} · {ndays} day{'s' if ndays > 1 else ''}{span}"]
            # each day on its own line, highlighted (the blank lines stop it running on from the last stop's text)
            lines += ["", f":orange-background[**Day {cur_day}" + (f" · {base + timedelta(days=cur_day - 1):%A, %b %d}" if base else "")
                      + "**]", ""]
            wx = day_weather(cond, cur_day)
            if wx and r.get("legs"):  # multi-city: that day's weather where you'll be
                lines.append(f"*{wx['city']}: high {wx['high_f']}°F"
                             + (f", {wx['rain_pct']}% chance of rain" if wx.get("rain_pct") else "")
                             + f", sunset {fmt_time(wx['sunset'])}"
                             + (" - forecast" if "forecast" in (wx.get("source") or "").lower() else " - typical for the month") + "*")
                lines.append("")
            if s.get("transfer"):
                tr = s["transfer"]
                lines.append(f"*Travel day: about {tr['min'] // 60} h {tr['min'] % 60:02d} min ({dist(tr['km'])}) from "
                             f"{tr['from']} to {tr['to']} - leave around {fmt_time(max(420, (s.get('start_min') or 540) - tr['min']))}.*")
                lines.append("")
        cost = (f"~${s['est_cost_pp']:.0f}/person per night" if s.get("kind") == "lodging" and s["est_cost_pp"]
                else f"~${s['est_cost_pp']:.0f}/person" if s["est_cost_pp"] else "free")
        drive = f" · {s['drive_min']} min {verb}" if s.get("drive_min") else ""
        when = "Overnight stay" if s.get("kind") == "lodging" else s["time"]
        if s.get("game"):
            s = dict(s, name=f"{s['game']} - {s['name']}")
        lines.append(f"{s['n']}. **{when} - [{s['name']}]({s['url']})** ({s['city']}) · {s['rating']}★ ({s['reviews']:,} reviews) · {cost}{drive}")
        web = s.get("web") or {}
        site = web.get("Website") or web.get("Find website")
        links = ([f"[Buy tickets]({s['tickets']})"] if s.get("game") and safe_url(s.get("tickets")) else [])             + ([f"[Website]({site})"] if safe_url(site) else []) + ([f"[Menu]({web['Menu']})"] if safe_url(web.get("Menu")) else []) \
            + ([f"[Map]({s['url']})"] if safe_url(s.get("url")) else [])
        if links:
            lines.append("   - " + " · ".join(links))
        lines.append(f"   - *Why:* {s['why_picked']}")
        lv = s.get("live") or {}
        if lv.get("checked"):
            bits = ["open" if lv.get("status") == "OPERATIONAL" else (lv.get("status") or "").replace("_", " ").lower()]
            if s.get("hours_that_day"):
                bits.append(f"hours that day {s['hours_that_day']}")
            if lv.get("parking"):
                bits.append("parking: " + ", ".join(lv["parking"]))
            lines.append(f"   - *Live check (Google, {lv['checked']}):* " + "; ".join(b for b in bits if b))
        if (s.get("traffic") or {}).get("delay_min"):
            lines.append(f"   - *Traffic (TomTom):* about {s['traffic']['delay_min']} min of delay on the way here.")
        if s.get("menu_highlights"):
            lines.append(f"   - *Menu highlights (Google tags):* {s['menu_highlights'][:140]}"
                         + (f" · *Atmosphere:* {s['atmosphere']}" if s.get("atmosphere") else ""))
        ev = s["evidence"]
        if ev.get("ev_tip"):
            lines.append(f"   - *Tip (TripAdvisor summary):* {ev['ev_tip']}")
        if ev.get("ev_complaints"):
            lines.append(f"   - *Heads-up:* {ev['ev_complaints']}")
        if s.get("reservation"):
            lines.append(f"   - {s['reservation']}")
        if s["constraints_relaxed"]:
            gave_up = [c for c in s["constraints_relaxed"] if c not in ("meal tag", "per-stop budget share", "amenity tags")]
            if any("same tier" in c for c in gave_up):
                lines.append("   - Nothing cheaper matched nearby, so this is a different pick in the same price tier.")
            elif gave_up:
                lines.append(f"   - No exact match, so I relaxed: {', '.join(gave_up)}.")
    b = pay["budget"]
    if b:
        tl = {"car": "driving", "rideshare": "rideshare", "walking": "walking", "transit": "transit"}[pay["transport"]]
        lines += ["", f"**Estimated cost:** ${b['total_pp']:.0f}/person (food ${b['food']:.0f}, activities ${b['activities']:.0f}, "
                      f"{tl} ${b['transport']:.0f}) - {b['status']}" + (f" vs. ${b['budget_pp']:.0f}" if b.get("budget_pp") else "")
                  + f". Group of {b.get('party_size', r['party_size'])}: about ${b['group_total']:.0f} total. Tax and tip add roughly ${b['extras_pp']:.0f}/person."]
        if b.get("status") == "over budget":
            lines.append("Say *make it cheaper* or *swap the most expensive stop* and I'll trim it.")
    more = []
    for st_ in state["slots"]:
        if st_.get("place") and st_.get("alternatives") and st_["kind"] in ("lodging", "restaurant", "attraction"):
            if st_["kind"] == "lodging" and any(m.startswith("**Hotel") for m in more):
                continue
            alts = ", ".join(f"{a['name']} ({(a.get('rating') or 0):.1f}★)" for a in st_["alternatives"][:2])
            more.append(f"**{st_['label']}:** {alts}")
    if more:
        lines += ["", "**More options you might like**"] + [f"- {m}" for m in more[:5]]
    if pay.get("route_url"):
        lines.append(f"\n[Open the whole route in Google Maps]({pay['route_url']}) - shareable with your group.")
    notes = pay["notes"] + pay["issues"]
    live_srcs = []
    checked = [s["live"]["checked"] for s in pay["stops"] if (s.get("live") or {}).get("checked")]
    if checked:
        live_srcs.append(f"live Google Places check ({checked[0]})")
    if any(s.get("traffic") for s in pay["stops"]):
        live_srcs.append("TomTom traffic")
    src = next((e["source"] for e in state.get("events") or [] if e.get("source") in __import__("azmulti.live", fromlist=["LIVE_SOURCES"]).LIVE_SOURCES), None)
    if src:
        live_srcs.append("events found by web search" if src == "Web search" else f"{src} events")
    lines += ["", "**Good to know**"] + [f"- {n}" for n in notes] + [
        "- Sources: Google Maps listings (2021 snapshot) and TripAdvisor rankings/review summaries gathered Nov 2026"
        + (f"; {', '.join(live_srcs)}" if live_srcs else "") + ". "
        + ("Hours shown come from the live check where available. " if checked else "Hours, prices and availability can change - verify before you go. ")
        + "Costs marked as estimates are category averages.",
        "", "Want me to swap a stop, *show budget/balanced/premium options*, *compare* stops, find something *near stop 2*, or *book dinner*?"]
    return "\n".join(lines)


RENTAL_QUESTION = ("**Will you need a rental car?** The stops are a drive apart. If you're flying in, say *we need a rental car* "
                   "and I'll add one (pickup at the airport, the cost in your budget and a booking reminder), "
                   "or *we have our own car*.")


def rental_question_needed(state: PlannerState) -> bool:
    """A new driving plan where nobody has said how they'll get around: ask about a rental car (once)."""
    from .planner import TRANSPORT_SAID_RX
    req = state.get("request") or {}
    if state.get("intent") != "new_plan" or req.get("transport", "car") != "car" or req.get("rental_car"):
        return False
    said = [state.get("user_message") or ""] + [m["content"] for m in state.get("history") or [] if m.get("role") == "user"]
    return not any(TRANSPORT_SAID_RX.search(s.lower()) for s in said)


def trip_summary(state: PlannerState) -> dict:
    """A small summary of a (long) trip for GPT-4o's introduction: where, when, who, and each day's main stops."""
    req, b = state.get("request") or {}, state.get("budget") or {}
    by_day: dict[int, list[str]] = {}
    for s in state.get("slots") or []:
        if s.get("place") and s["kind"] != "lodging":
            by_day.setdefault(s["day"], []).append(s["place"]["name"])
    return {"cities": [lg["city"] for lg in req.get("legs") or []] or [req.get("city")], "days": req.get("days", 1),
            "party_size": req.get("party_size"), "kids": req.get("has_kids"), "interests": req.get("interests"),
            "occasion": req.get("occasion"), "wheelchair": req.get("wheelchair"),
            "per_person_total": b.get("total_pp"), "budget_per_person": b.get("budget_pp"), "budget_status": b.get("status"),
            "highlights_by_day": {d: names[:3] for d, names in sorted(by_day.items())}}


def concierge_node(state: PlannerState) -> dict:
    """CONCIERGE agent: prepares the booking links and calendar file, then writes the plan up for the traveler."""
    prepared = prepare_bookings(state)
    return {**prepared, **write_up({**state, **prepared})}


def write_up(state: PlannerState) -> dict:
    """The Concierge's second step: the answer the traveler reads."""
    stops = [s for s in state.get("slots") or [] if s.get("place")]
    days = (state.get("request") or {}).get("days", 1)
    if days > 1 or len(stops) > 8:
        # Multi-day trips: the day-by-day itinerary is built from the plan itself (every day, in order, with times,
        # links and why each stop was picked) - a long trip's data doesn't fit in one GPT-4o reply, and a free-form
        # list lost the days. GPT-4o writes only the short introduction above it.
        body = template_answer(state)
        intro, how = text(prompts.CONCIERGE_INTRO, f"Trip summary (JSON):\n{json.dumps(trip_summary(state), default=str)}",
                          lambda: "")
        intro = re.sub(r"(?m)^\s*#+\s*", "", (intro or "").strip())[:700]
        answer = (intro + "\n\n" if intro else "") + body
    else:
        payload = json.dumps(itinerary_payload(state), default=str)[:14000]
        answer, how = text(prompts.CONCIERGE, f"Itinerary data (JSON):\n{payload}", lambda: template_answer(state))
    if rental_question_needed(state):
        answer += "\n\n" + RENTAL_QUESTION
    trace = {"agent": "Concierge", "via": how, "did": "wrote the grounded itinerary answer"}
    hist = (state.get("history") or []) + [{"role": "user", "content": state["user_message"]}, {"role": "assistant", "content": answer}]
    return {"answer": answer, "history": hist[-12:], "trace": state.get("trace", []) + [trace]}


# ---------------------------------------------------------------- Q&A (RAG)

def _day_hours(hours: str | None, question: str) -> tuple[str, str] | None:
    """('Saturday', '10:30AM–1AM') for the weekday a question names, from Google's 'Monday: ...; Tuesday: ...' text."""
    day = next((d for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
                if re.search(rf"\b{d}s?\b", question)), None)
    if not day or not hours:
        return None
    m = re.search(rf"{day}\s*:\s*([^;|]+)", hours, re.I)
    return (day.title(), m.group(1).strip()) if m else None


GENERIC_NAME_WORDS = {"trail", "trails", "trailhead", "park", "parks", "mountain", "mountains", "preserve", "restaurant", "museum",
                      "grill", "cafe", "hike", "hiking", "easy", "kids", "the", "and", "center", "house", "kitchen", "eatery",
                      "lake", "canyon", "state", "national", "hotel", "resort", "suites", "inn", "bar", "lounge", "arizona"}


def _name_words(name: str, cities: set[str]) -> list[str]:
    """The words that identify a place by name ("camelback" in "Camelback Mountain"), not its type or its city."""
    return [w for w in re.findall(r"[a-z']{4,}", name.lower()) if w not in GENERIC_NAME_WORDS and w not in cities]


def _names(ql: str, name: str, cities: set[str], every: bool = False) -> bool:
    """Does the question name this place? (its full name, or its identifying words: any of them, or every one)."""
    words = _name_words(name, cities)
    if name.lower() in ql:
        return True
    return bool(words) and (all if every else any)(re.search(rf"\b{re.escape(w)}\b", ql) for w in words)


def _place_docs(state: PlannerState, q: str):
    """Retrieved place records for one question, and a plain-language answer from them (when GPT-4o isn't used)."""
    cat = get_catalog()
    cities = {c.lower() for c in cat.cities}
    filled = [s for s in state.get("slots") or [] if s.get("place")]
    plan = [s["place"] for s in filled]
    ql = q.lower()
    focus = [p for p in plan if _names(ql, p["name"], cities)]  # "Phoenix" in a stop's name doesn't count
    ordinals = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
                "fifth": 4, "5th": 4, "last": -1}
    for w, i in ordinals.items():
        if re.search(rf"\b{w}\b", ql) and plan:
            focus.append(plan[i] if -len(plan) <= i < len(plan) else plan[-1])
    for n in re.findall(r"(?:stop|#)\s*(\d)", ql):
        if 0 < int(n) <= len(plan):
            focus.append(plan[int(n) - 1])
    for s in filled:
        if s["label"].lower().split()[0] in ql or s["label"].lower() in ql:
            focus.append(s["place"])
    focus = list({p["id"]: p for p in focus}.values())
    req = state.get("request") or {}
    from .planner import mentioned_az_city
    asked_city = mentioned_az_city(q)
    elsewhere = bool(asked_city and asked_city != req.get("city")
                     and asked_city not in [lg["city"] for lg in req.get("legs") or []])
    center = cat.locate(asked_city) if asked_city else (cat.locate(req.get("city")) if req else None)
    kind = ("lodging" if re.search(r"\b(stay|hotel|motel|resort|lodging|sleep)\b", ql)
            else "attraction" if re.search(r"\b(hikes?|hiking|trails?)\b", ql) else None)
    avoid = ["strenuous"] if re.search(r"\b(easy|easiest|beginner|gentle|flat|short|kids?|family)\b", ql) and kind == "attraction" else None
    hits = cat.search(q, kind=kind, center=center, radius_km=40, k=8, avoid=avoid) if center else cat.search(q, kind=kind, k=8, avoid=avoid)
    if re.search(r"\b(hikes?|hiking|trails?)\b", ql):  # trails first, not campgrounds or visitor centres
        trail = [h for h in hits if re.search(r"trail|hiking|preserve|mountain|park|canyon|peak", (h.get("primary_category") or "") + " " + h["name"], re.I)
                 and not re.search(r"camp", h.get("primary_category") or "", re.I)]
        hits = trail + [h for h in hits if h not in trail]
    in_plan_ids = {p["id"] for p in plan}
    # The place the question names ("Tell me about Camelback Mountain"), from Explore's Ask button or typed: it leads
    # the context, so the plan's stops (and the size limit on what GPT-4o sees) can't push it out.
    m = re.search(r"\b(?:tell me (?:more )?about|what about|info(?:rmation)? (?:on|about)|reviews? (?:of|for))\s+(.+)", q, re.I)
    exact = cat.find_by_name(m.group(1), center) if m else None  # Explore's Ask sends the exact name
    if exact and exact["id"] in in_plan_ids:
        focus = focus + [p for p in plan if p["id"] == exact["id"] and p not in focus]
        exact = None
    asked = ([exact] if exact else []) + [h for h in hits if h["id"] not in in_plan_ids
                                          and _names(ql, h["name"], cities, every=True)]
    seen: set[str] = set()
    asked = [h for h in asked if not (h["name"].lower() in seen or seen.add(h["name"].lower()))][:3]  # one per name, exact match first
    hits = hits[:4]
    if asked:
        ctx = asked + focus
    elif elsewhere:  # "best hikes near Sedona?" while planning Phoenix: answer about Sedona, not the plan
        ctx = hits
    else:
        ctx = focus if focus else plan[:6] + [h for h in hits if h["id"] not in in_plan_ids][:4]
    asked_ids = {h["id"] for h in asked}
    slot_of = {s["place"]["id"]: s for s in filled}
    from ..reviews_index import get_index
    rix = get_index(cat)  # Method 3: top-k real review snippets most similar to the question, per context place
    docs = []
    for p in ctx:
        s = slot_of.get(p["id"])
        d = {"name": p["name"], "city": p["city"], "category": p["categories"], "rating": p["rating"], "reviews": p["n_reviews"],
             "hours": p.get("hours"), "price_level": p.get("price_level"), "url": p.get("url"), **_evidence(p)}
        if p["id"] in asked_ids:
            d["asked_about"] = True
        if p.get("likely_closed"):
            d["closure_warning"] = f"Probably closed: {p['closed_reason']}. Say so and do not recommend it."
        if rix is not None and p.get("_idx") is not None:
            d["retrieved_reviews"] = [f"{r['stars']}★ ({r.get('year')}): {snip(r['text'], 280)}"
                                      for r in rix.top_k(q, [int(p["_idx"])], k=2) if r["similarity"] >= 0.2]
        d.update(good_for_kids=bool(p.get("kids")), good_for_groups=bool(p.get("groups")),
                 wheelchair_entrance=bool(p.get("wheelchair")), strenuous=bool(p.get("strenuous")))
        if s:  # it's in the traveler's plan: add the schedule facts
            d.update(in_plan_as=s["label"], scheduled_time=s.get("time"), est_cost_pp=s.get("cost_pp"),
                     drive_min=s.get("drive_min"), why_picked=s.get("reason"))
        docs.append(d)

    def fallback() -> str:
        """Answer in plain, friendly sentences about what was asked (used when GPT-4o isn't available)."""
        if not docs:
            return ("I couldn't find a good match for that in Arizona. Try naming a city or a place, "
                    "or ask me about a stop in your plan.")
        ql_ = ql
        topic = next((k for k, rx in (("kids", r"\bkids?\b|child|family|toddler|stroller"),
                                       ("access", r"wheelchair|accessib|mobility|walker"),
                                       ("groups", r"\bgroup|big party|large party"),
                                       ("cost", r"\bcost|price|expensive|cheap|how much|\$"),
                                       ("hours", r"\bopen\b|hours|close|closing|when does"))
                      if re.search(rx, ql_)), None)
        flag = {"kids": "good_for_kids", "access": "wheelchair_entrance", "groups": "good_for_groups"}.get(topic)
        in_plan = [d for d in docs if d.get("in_plan_as")]
        about = [d for d in docs if d.get("asked_about")]
        if not in_plan:  # "is Cathedral Rock good for kids?": the place the question names (not just its city)
            named = about or [d for d in docs if _names(ql_, d["name"], cities)]
            in_plan = named[:1] if named and flag else []
        if about and not flag and not in_plan:  # "Tell me about Camelback Mountain"
            pool = about[:2]
            lead = f"Here's what I know about {about[0]['name']}:"
            out = [describe(d, topic) for d in pool]
            return lead + "\n\n" + "\n\n".join(out) + "\n\nWant me to add it to your plan?"
        pool = (in_plan or docs)[:4]
        if flag and in_plan:
            yes = [d for d in in_plan if d.get(flag)]
            what = {"kids": "kid-friendly", "access": "wheelchair accessible", "groups": "good for groups"}[topic]
            if len(in_plan) == 1:
                lead = (f"Yes, {in_plan[0]['name']} is listed as {what}." if yes else
                        f"{in_plan[0]['name']} isn't listed as {what}. Want me to swap it for a place that is?")
            elif len(yes) == len(in_plan):
                lead = f"Good news: every stop in your plan is listed as {what}."
            elif yes:
                lead = (f"{len(yes)} of your {len(in_plan)} stops are listed as {what}. "
                        "Want me to swap the others for ones that are?")
            else:
                lead = f"None of these stops are listed as {what}. I can swap them for ones that are, just say the word."
        elif topic == "hours" and in_plan and _day_hours(in_plan[0].get("hours"), ql_):
            day, hrs = _day_hours(in_plan[0]["hours"], ql_)
            lead = (f"No - {in_plan[0]['name']} is listed as closed on {day}." if "closed" in hrs.lower() else
                    f"Yes - on {day}, {in_plan[0]['name']} is listed as open {hrs}.") + " (Hours are from Google; check before you go.)"
        elif re.search(r"\bwhy\b", ql_) and in_plan and in_plan[0].get("why_picked"):
            lead = f"Why {in_plan[0]['name']}: {in_plan[0]['why_picked']}"
        elif in_plan and len(in_plan) > 1:
            lead = "Here's a quick look at your stops:"
        elif in_plan:
            lead = f"Here's what I know about {in_plan[0]['name']}:"
        else:
            lead = "Here are a few places that fit:"
        out = [describe(d, topic) for d in pool]
        tail = ("\n\nWant me to swap any of these, find something nearby, or book a table?" if in_plan
                else "\n\nWant me to add one of these to your plan?")
        return lead + "\n\n" + "\n\n".join(out) + tail

    def describe(d: dict, topic: str | None) -> str:
            when = (d.get("scheduled_time") or "").split(" - ")[0]
            head = f"**{d['name']}**" + (f" ({d['in_plan_as'].lower()}, {when})" if d.get("in_plan_as") and when else f" in {d['city']}")
            bits = [f"rated {d['rating']}★ by {int(d['reviews']):,} people"]
            if d.get("est_cost_pp"):
                bits.append(f"about ${d['est_cost_pp']:.0f} per person")
            elif d.get("in_plan_as"):
                bits.append("free")
            sent = head + ": " + ", ".join(bits) + "."
            nice = [lbl for k, lbl in (("good_for_kids", "great for kids"), ("wheelchair_entrance", "wheelchair accessible"),
                                       ("good_for_groups", "good for groups")) if d.get(k)]
            if nice:
                sent += f" It's {', '.join(nice[:-1]) + ' and ' + nice[-1] if len(nice) > 1 else nice[0]}."
            if topic == "kids" and d.get("strenuous"):
                sent += " Heads-up: it's a strenuous hike, so it suits older kids who hike more than little ones."
            desc = d.get("description") or ""
            if desc and desc.lower() != (d.get("category") or "").lower() and len(desc) > 25:
                sent += f" {snip(desc, 140).rstrip('.')}."
            if d.get("retrieved_reviews"):
                m = re.match(r"(\d)★ \((\d{4}|None)\): (.*)", d["retrieved_reviews"][0], re.S)
                if m:
                    yr = f", {m.group(2)}" if m.group(2) != "None" else ""
                    sent += f" One visitor ({m.group(1)}★{yr}) wrote: \"{snip(m.group(3), 170)}\""
            elif d.get("ev_love"):
                sent += f" Visitors love {snip(d['ev_love'], 120).rstrip('.')}."
            if topic == "hours" and d.get("hours"):
                sent += f" Listed hours: {snip(d['hours'], 120)} (check before you go)."
            return sent

    return docs, fallback


TRAVEL_RX = re.compile(r"\b(arizona|az|eat|food|restaurants?|hike|hikes|hiking|trails?|visit|stay|hotels?|things|place|places|bar|bars|"
                       r"museums?|parks?|tours?|attractions?|kids?|family|open|cost|price|cheap|weather|drive|trip|travel|go|see|do|"
                       r"breakfast|lunch|dinner|brunch|coffee|drinks|night|shopping|view|views|sunset|sunrise|canyon|desert|lake|"
                       r"stop|plan|itinerary|day|weekend|tacos?|pizza|bbq|sushi|steak|wine|beer|spa|golf|zoo|camping|pool)\b")


def off_topic(q: str, state) -> bool:
    """A question with nothing to do with travel in Arizona ("what's the capital of France?")."""
    from .planner import mentioned_az_city
    if any(s.get("place") for s in state.get("slots") or []) or mentioned_az_city(q):
        return False
    return not TRAVEL_RX.search(q.lower())


def qa_node(state: PlannerState) -> dict:
    """Answers every question in the message: general trip questions (how many days, which cities, when to go,
    getting around) from advice.py, questions about places from the retrieved records and reviews (RAG)."""
    from .. import advice
    q = state.get("question") or state["user_message"]
    cat = get_catalog()
    if off_topic(q, state):
        answer = ("I'm a trip planner for **Arizona**, so I can't help with that one. Ask me about places to go, eat or "
                  "stay in Arizona, or tell me about the trip you have in mind.")
        hist = (state.get("history") or []) + [{"role": "user", "content": state["user_message"]}, {"role": "assistant", "content": answer}]
        return {"answer": answer, "history": hist[-12:],
                "trace": state.get("trace", []) + [{"agent": "Q&A", "via": "rules", "did": "not about an Arizona trip"}]}
    subs = advice.split_questions(q)
    parts = [(s, advice.topic(s)) for s in subs]
    general = [(s, k) for s, k in parts if k]
    several = len(subs) > 1 or bool(general)
    if several:  # each question gets its own retrieval and answer
        per = {s: _place_docs(state, s) for s, k in parts if not k}
    else:
        per = {q: _place_docs(state, q)}
    docs = list({d["name"]: d for ds, _ in per.values() for d in ds}.values())

    def answer_all() -> str:
        if not several:
            return per[q][1]()
        if len(parts) == 1:
            out = [advice.answer(parts[0][0], cat, parts[0][1])]
        else:
            out = [f"**{s}**\n\n" + (advice.answer(s, cat, k) if k else per[s][1]()) for s, k in parts]
        tail = advice.closing(k for _, k in general)
        return "\n\n".join(out + ([tail] if tail else []))

    if several:
        ask = ("The traveler asked these questions - answer EVERY one, in order, each under its question in bold:\n"
               + "\n".join(f"{n}. {s}" for n, s in enumerate(subs, 1)))
        guide = json.dumps(advice.facts(cat), default=str) if general else ""
        prompt = (f"Full message: {q}\n\n{ask}\n\n"
                  + (f"Arizona trip guidance (use it for the general questions; highlights are from the place data):\n{guide}\n\n"
                     if guide else "")
                  + f"Retrieved records:\n{json.dumps(docs, default=str)[:9000]}")
        system = prompts.QA + (" For general trip questions (how long to stay, which cities, when to go, getting around) "
                               "use the trip guidance given. Never skip a question.")
    else:
        prompt, system = f"Question: {q}\n\nRetrieved records:\n{json.dumps(docs, default=str)[:10000]}", prompts.QA
    answer, how = text(system, prompt, answer_all)
    hist = (state.get("history") or []) + [{"role": "user", "content": state["user_message"]}, {"role": "assistant", "content": answer}]
    did = (f"answered {len(subs)} question{'s' if len(subs) > 1 else ''} ({len(general)} general trip "
           f"question{'s' if len(general) != 1 else ''}) " if several else "answered ")
    trace = [{"agent": "Q&A", "via": how, "did": did + f"from {len(docs)} retrieved records and "
                                                    f"{sum(len(d.get('retrieved_reviews') or []) for d in docs)} retrieved reviews"}]
    return {"answer": answer, "history": hist[-12:], "trace": state.get("trace", []) + trace}
