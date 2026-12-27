"""Deterministic delivery-time approximation. This is NOT geocoding or live traffic.

The user's location is their profile lat/lng if set, otherwise the centroid of the restaurants
in their city. travel = haversine distance x 1.3 (road detour) at 25 km/h.
"""
import math
from functools import lru_cache

from . import db
from .safety import CommerceError

ROAD_FACTOR = 1.3
SPEED_KMPH = 25.0
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai",
                 "poona": "Pune"}


@lru_cache(maxsize=1)
def city_centres() -> dict:
    with db.read() as c:
        rows = c.execute("SELECT city, AVG(lat) lat, AVG(lng) lng FROM restaurants GROUP BY city").fetchall()
    return {r["city"]: (r["lat"], r["lng"]) for r in rows}


def normalize_city(value: str) -> str:
    key = value.strip().lower()
    cities = {c.lower(): c for c in city_centres()}
    city = _CITY_ALIASES.get(key) or cities.get(key)
    if not city:
        raise CommerceError("unsupported_city", f"We deliver in: {', '.join(sorted(city_centres()))}.", 422)
    return city


def user_location(user) -> tuple[float, float]:
    if user["lat"] is not None and user["lng"] is not None:
        return user["lat"], user["lng"]
    return city_centres()[user["city"]]


def travel_minutes(restaurant, location: tuple[float, float]) -> int:
    lat1, lng1, lat2, lng2 = map(math.radians, (restaurant["lat"], restaurant["lng"], *location))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    km = 2 * 6371 * math.asin(math.sqrt(h))
    return math.ceil(km * ROAD_FACTOR / SPEED_KMPH * 60)
