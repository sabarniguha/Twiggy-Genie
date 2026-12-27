"""Restaurant and dish discovery. With a user, results are filtered to what that user may safely eat."""
import json
import re
from datetime import datetime, timedelta, timezone

from . import db, geo
from .config import settings
from .safety import CommerceError, Restrictions, clean_text, violations

IST = timezone(timedelta(hours=5, minutes=30))


def is_accepting(restaurant) -> bool:
    if not restaurant["is_open"]:
        return False
    if not settings.enforce_open_hours:
        return True
    start, end = restaurant["open_hours"].split("-")
    now = datetime.now(IST).strftime("%H:%M")
    return start <= now < end if start < end else now >= start or now < end


def restaurant_view(r, location=None) -> dict:
    view = {"id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"],
            "description": clean_text(r["description"]), "rating": r["rating"],
            "open_hours": r["open_hours"], "is_open": is_accepting(r), "price_band": r["price_band"]}
    if location:
        view["travel_minutes"] = geo.travel_minutes(r, location)
    return view


def dish_view(d, travel: int | None = None) -> dict:
    view = {"id": d["id"], "restaurant_id": d["restaurant_id"], "name": d["name"], "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]), "spice_level": d["spice_level"],
            "allergens": json.loads(d["allergens"]), "price": d["price"],
            "prep_minutes": d["prep_minutes"], "rating": d["rating"]}
    if travel is not None:
        view["eta_minutes"] = d["prep_minutes"] + travel
    return view


def get_restaurant(restaurant_id: str):
    with db.read() as c:
        row = c.execute("SELECT * FROM restaurants WHERE id=?", (restaurant_id.upper(),)).fetchone()
    if not row:
        raise CommerceError("not_found", f"Restaurant {restaurant_id} does not exist.", 404)
    return row


DESCRIPTIVE_WORDS = {"spicy", "mild", "hot", "vegetarian", "vegan", "food", "dish", "dishes", "something",
                     "meal", "lunch", "dinner"}


def search_dishes(user=None, restrictions: Restrictions | None = None, *, city=None, cuisine=None,
                  query=None, veg_only=None, max_price=None, min_rating=None, max_eta=None,
                  min_spice=None, max_spice=None, restaurant_id=None, open_only=True,
                  exclude_cuisines=()) -> list[dict]:
    """Every filter is applied in code. Returns safe dishes, each with its restaurant attached."""
    if user is not None and restrictions is None:
        restrictions = Restrictions.for_user(user)
    city = geo.normalize_city(city) if city else (user["city"] if user is not None else None)
    location = geo.user_location(user) if user is not None and city == user["city"] else None

    sql = ("SELECT d.*, r.name r_name, r.city r_city, r.cuisine r_cuisine, r.rating r_rating, r.lat, r.lng,"
           " r.is_open, r.open_hours FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE 1=1")
    args: list = []
    for clause, value in (("r.city=?", city), ("LOWER(r.cuisine)=LOWER(?)", cuisine),
                          ("d.price<=?", max_price), ("r.rating>=?", min_rating),
                          ("d.spice_level>=?", min_spice), ("d.spice_level<=?", max_spice),
                          ("r.id=?", restaurant_id)):
        if value is not None:
            sql += f" AND {clause}"
            args.append(value)
    if veg_only:
        sql += " AND d.veg_type='veg'"
    # AI clients often put descriptions ("spicy food") in the text search; no dish is named that
    words = [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if w not in DESCRIPTIVE_WORDS]
    if words:  # all words in the dish name, or all words in the restaurant name / cuisine
        in_dish = " AND ".join("LOWER(d.name) LIKE ?" for _ in words)
        in_place = " AND ".join("LOWER(r.name || ' ' || r.cuisine) LIKE ?" for _ in words)
        sql += f" AND (({in_dish}) OR ({in_place}))"
        args += [f"%{w}%" for w in words] * 2

    with db.read() as c:
        rows = c.execute(sql, args).fetchall()
    out = []
    centres = geo.city_centres()
    for row in rows:
        if open_only and not is_accepting(row):
            continue
        if row["r_cuisine"] in exclude_cuisines:
            continue
        if restrictions and violations(row, restrictions):
            continue
        travel = geo.travel_minutes(row, location or centres[row["r_city"]])
        if max_eta is not None and row["prep_minutes"] + travel > max_eta:
            continue
        item = dish_view(row, travel)
        item.update(restaurant_name=row["r_name"], cuisine=row["r_cuisine"],
                    restaurant_rating=row["r_rating"], is_open=is_accepting(row))
        out.append(item)
    out.sort(key=lambda d: (-d["rating"], -d["restaurant_rating"], d["eta_minutes"], d["price"], d["id"]))
    return out


def search_restaurants(user=None, restrictions=None, *, limit=10, **filters) -> list[dict]:
    dish_level = any(filters.get(k) not in (None, False) for k in
                     ("query", "veg_only", "max_price", "max_eta", "min_spice", "max_spice"))
    dishes = search_dishes(user, restrictions, **filters)
    grouped: dict[str, list] = {}
    for d in dishes:
        grouped.setdefault(d["restaurant_id"], []).append(d)

    city = filters.get("city")
    city = geo.normalize_city(city) if city else (user["city"] if user is not None else None)
    with db.read() as c:
        rows = c.execute("SELECT * FROM restaurants ORDER BY rating DESC, id").fetchall()
    results = []
    for r in rows:
        if city and r["city"] != city:
            continue
        if filters.get("cuisine") and r["cuisine"].lower() != filters["cuisine"].lower():
            continue
        if filters.get("min_rating") is not None and r["rating"] < filters["min_rating"]:
            continue
        if filters.get("open_only", True) and not is_accepting(r):
            continue
        matches = grouped.get(r["id"], [])
        if not matches and (dish_level or user is not None):
            continue
        location = geo.user_location(user) if user is not None and r["city"] == user["city"] \
            else geo.city_centres()[r["city"]]
        view = restaurant_view(r, location)
        view["eta_minutes"] = min((m["eta_minutes"] for m in matches), default=view["travel_minutes"])
        view["matching_dish_count"] = len(matches)
        view["top_dishes"] = matches[:3]
        results.append(view)
    return results[:limit]


def get_menu(restaurant_id: str, user=None, restrictions: Restrictions | None = None) -> dict:
    r = get_restaurant(restaurant_id)
    if user is not None and restrictions is None:
        restrictions = Restrictions.for_user(user)
    location = geo.user_location(user) if user is not None and r["city"] == user["city"] \
        else geo.city_centres()[r["city"]]
    travel = geo.travel_minutes(r, location)
    with db.read() as c:
        rows = c.execute("SELECT * FROM dishes WHERE restaurant_id=? ORDER BY id", (r["id"],)).fetchall()
    safe = [d for d in rows if not restrictions or not violations(d, restrictions)]
    return {"restaurant": restaurant_view(r, location), "dishes": [dish_view(d, travel) for d in safe],
            "hidden_for_safety": len(rows) - len(safe)}
