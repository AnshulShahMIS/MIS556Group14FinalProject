"""Explore a city before (or without) planning: its must-see staples and its local favorites, from the place data.

- Must-sees: what nearly every visitor goes to - TripAdvisor's ranking first, then the most-reviewed places rated
  4.3+. Chains, malls, arenas and tour operators are left out (they're not what makes the city).
- Local favorites: places rated 4.6+ with a smaller following (40-800 reviews) that aren't chains and aren't already
  must-sees - the spots people who live there rate highly but tourists mostly miss. Reviews that mention locals rank
  higher and are marked.
"""
from __future__ import annotations

import re
from functools import lru_cache

import pandas as pd

KINDS = {"Things to do": "attraction", "Restaurants": "restaurant", "Bars & nightlife": "nightlife"}
NOT_STAPLES = re.compile(r"shopping mall|shopping center|outlet mall|arena|stadium|event venue|tour operator|tour agency|"
                         r"travel agency|escape room|bed & breakfast|hotel|motel|apartment|bowling|cinema|movie theater|"
                         r"gym|fitness|car rental|airport", re.I)


def _clean(s: pd.Series) -> pd.Series:
    return s.fillna("").str.lower().str.replace(r"[^a-z ]", "", regex=True).str.strip()


@lru_cache(maxsize=1)
def _chains(n_rows: int) -> frozenset:
    from .catalog import get_catalog
    counts = _brand(get_catalog().df["name"]).value_counts()
    return frozenset(counts[counts >= 3].index)  # the same name in 3+ places ("Crumbl Cookies - Norterra"...): a chain


def _brand(s: pd.Series) -> pd.Series:
    return _clean(s.str.split(r" [-|(@]", n=1, regex=True).str[0]).str.split().str[:2].str.join(" ")


def _base(city: str, kind: str) -> pd.DataFrame:
    from .catalog import get_catalog
    df = get_catalog().df
    t = df[df["city"].eq(city) & df["kind"].eq(kind) & ~df["likely_closed"].fillna(False)]
    if kind == "attraction":
        t = t[~t["not_a_destination"].fillna(False)]
    t = t[~_brand(t["name"]).isin(_chains(len(df)))]
    cats = t["primary_category"].fillna("") + " " + t["categories"].fillna("")
    return t[~cats.str.contains(NOT_STAPLES)]


def _dedupe(rows: list[dict], skip: set[str] = frozenset()) -> list[dict]:
    """One entry per place: 'Cathedral Rock' and 'Cathedral Rock Trailhead' are the same visit."""
    out, seen = [], set(skip)
    for r in rows:
        key = " ".join(re.sub(r"[^a-z ]", "", r["name"].lower()).replace("trailhead", "").replace("trail", "").split()[:2])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def must_sees(city: str, kind: str, k: int = 8) -> list[dict]:
    t = _base(city, kind)
    t = t[(t["rating"] >= 4.3) & (t["n_reviews"] >= 100)]
    rank = (pd.to_numeric(t["ta_rank"].astype(str).str.extract(r"(\d+)")[0], errors="coerce") if "ta_rank" in t
            else pd.Series(float("nan"), index=t.index))  # "#18 of Attractions in Arizona" -> 18
    # how well known it is here (review count, as a percentile in this city) + a boost for TripAdvisor's ranking
    score = t["n_reviews"].rank(pct=True) + (1 - rank.clip(upper=100).fillna(100) / 100) * 0.8
    t = t.assign(_score=score).sort_values("_score", ascending=False)
    return _dedupe([_row(r) for _, r in t.head(k * 3).iterrows()])[:k]


def local_favorites(city: str, kind: str, k: int = 8) -> list[dict]:
    staples = {" ".join(re.sub(r"[^a-z ]", "", r["name"].lower()).replace("trailhead", "").replace("trail", "").split()[:2])
               for r in must_sees(city, kind, 12)}
    t = _base(city, kind)
    t = t[(t["rating"] >= 4.6) & t["n_reviews"].between(40, 800)]
    text = (t["review_quotes"].astype(str) if "review_quotes" in t else "") + " " + (t["ev_love"].astype(str) if "ev_love" in t else "")
    locals_ = text.str.contains(r"\blocals?\b|\bhidden gem\b|\blocal favorite\b", case=False) if len(t) else pd.Series(dtype=bool)
    t = t.assign(_local=locals_, _score=t["bayes_rating"].fillna(t["rating"]) + locals_.astype(float) * 0.15)
    t = t.sort_values("_score", ascending=False)
    return _dedupe([_row(r, local=bool(r["_local"])) for _, r in t.head(k * 3).iterrows()], staples)[:k]


def _text(v) -> str:
    return v if isinstance(v, str) else ""  # missing values come back as NaN


def _row(r, local: bool = False) -> dict:
    cost = r.get("cost_pp")
    return {"id": r["id"], "name": r["name"], "city": r["city"], "kind": r["kind"],
            "category": _text(r.get("primary_category")), "rating": float(r.get("rating") or 0),
            "reviews": int(r.get("n_reviews") or 0), "cost_pp": float(cost) if cost == cost and cost is not None else None,
            "description": _text(r.get("description")), "url": _text(r.get("url")) or None, "loved_by_locals": local}
