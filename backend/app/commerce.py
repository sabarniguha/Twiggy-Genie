"""Cart, preview, placement, tracking. The only code that mutates commerce state.

Every function takes the authenticated user's row and scopes every query by user id.
"""
import hashlib
import json
import secrets
import time

from . import db, geo
from .catalog import is_accepting
from .config import settings
from .safety import HIGH_VALUE_LIMIT, CommerceError, Restrictions, violations

MAX_QUANTITY = 50
FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = ("PLACED", "ACCEPTED")


def _user(c, user_id):
    return c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def _cart_rows(c, user_id):
    return c.execute(
        "SELECT d.*, ci.quantity, r.name r_name, r.city r_city, r.is_open, r.open_hours, r.lat, r.lng "
        "FROM cart_items ci JOIN dishes d ON d.id=ci.dish_id JOIN restaurants r ON r.id=d.restaurant_id "
        "WHERE ci.user_id=? ORDER BY ci.added_at, d.id", (user_id,)).fetchall()


def _cart_view(c, user) -> dict:
    rows = _cart_rows(c, user["id"])
    total = sum(r["price"] * r["quantity"] for r in rows)
    location = geo.user_location(user)
    eta = max((r["prep_minutes"] for r in rows), default=0) + geo.travel_minutes(rows[0], location) if rows else 0
    return {
        "restaurant_id": rows[0]["restaurant_id"] if rows else None,
        "restaurant_name": rows[0]["r_name"] if rows else None,
        "items": [{"dish_id": r["id"], "name": r["name"], "price": r["price"], "quantity": r["quantity"],
                   "line_total": r["price"] * r["quantity"], "veg_type": r["veg_type"],
                   "spice_level": r["spice_level"], "allergens": json.loads(r["allergens"])} for r in rows],
        "total": total, "eta_minutes": eta, "warnings": _warnings(user, total),
    }


def _warnings(user, total) -> list[str]:
    out = []
    if user["budget"] and total > user["budget"]:
        out.append(f"Total ₹{total} is above your default budget of ₹{user['budget']}.")
    if total > HIGH_VALUE_LIMIT:
        out.append(f"Total ₹{total} is above ₹{HIGH_VALUE_LIMIT} and needs an additional explicit confirmation.")
    return out


def view_cart(user) -> dict:
    with db.read() as c:
        return _cart_view(c, _user(c, user["id"]))


def _check_dish(user, dish, restrictions: Restrictions):
    """Availability and safety for one dish. Raises with a specific reason."""
    if not is_accepting(dish):
        raise CommerceError("restaurant_closed", f"{dish['r_name']} is closed and not accepting orders.", 409)
    if dish["r_city"] != user["city"]:
        raise CommerceError("out_of_area", f"{dish['r_name']} is in {dish['r_city']}; you are in {user['city']}.", 409)
    reasons = violations(dish, restrictions)
    if reasons:
        raise CommerceError("restricted_dish", f"{dish['name']} is blocked: {', '.join(reasons)}.", 422)


def _dish(c, dish_id):
    row = c.execute(
        "SELECT d.*, r.name r_name, r.city r_city, r.is_open, r.open_hours FROM dishes d "
        "JOIN restaurants r ON r.id=d.restaurant_id WHERE d.id=?", (dish_id.strip().upper(),)).fetchone()
    if not row:
        raise CommerceError("not_found", f"Dish {dish_id} does not exist.", 404)
    return row


def _bump(c, user_id):
    c.execute("UPDATE users SET cart_version=cart_version+1 WHERE id=?", (user_id,))


def add_to_cart(user, dish_id: str, quantity: int = 1, *, set_quantity: bool = False,
                replace_cart: bool = False, restrictions: Restrictions | None = None) -> dict:
    """Add units (or with set_quantity, set the line; 0 removes it). One restaurant per cart."""
    if not isinstance(quantity, int) or quantity < (0 if set_quantity else 1) or quantity > MAX_QUANTITY:
        raise CommerceError("invalid_quantity", f"Quantity must be between 1 and {MAX_QUANTITY}.", 422)
    with db.tx() as c:
        user = _user(c, user["id"])
        dish = _dish(c, dish_id)
        existing = c.execute("SELECT quantity FROM cart_items WHERE user_id=? AND dish_id=?",
                             (user["id"], dish["id"])).fetchone()
        new_quantity = quantity if set_quantity else quantity + (existing["quantity"] if existing else 0)
        if new_quantity == 0:
            c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user["id"], dish["id"]))
        else:
            if new_quantity > MAX_QUANTITY:
                raise CommerceError("invalid_quantity", f"At most {MAX_QUANTITY} of one dish.", 422)
            _check_dish(user, dish, restrictions or Restrictions.for_user(user))
            other = c.execute(
                "SELECT r.id, r.name FROM cart_items ci JOIN dishes d ON d.id=ci.dish_id "
                "JOIN restaurants r ON r.id=d.restaurant_id WHERE ci.user_id=? AND r.id<>?",
                (user["id"], dish["restaurant_id"])).fetchone()
            if other and not replace_cart:
                raise CommerceError(
                    "different_restaurant",
                    f"Your cart has items from {other['name']}. One order is one restaurant; "
                    "pass replace_cart=true to start a new cart.", 409)
            if other:
                c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
            c.execute("INSERT INTO cart_items VALUES(?,?,?,?) ON CONFLICT(user_id,dish_id) "
                      "DO UPDATE SET quantity=excluded.quantity", (user["id"], dish["id"], new_quantity, time.time()))
        _bump(c, user["id"])
        return _cart_view(c, user)


def remove_from_cart(user, dish_id: str) -> dict:
    with db.tx() as c:
        cur = c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user["id"], dish_id.upper()))
        if not cur.rowcount:
            raise CommerceError("not_found", "That dish is not in your cart.", 404)
        _bump(c, user["id"])
        return _cart_view(c, _user(c, user["id"]))


def clear_cart(user) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
        _bump(c, user["id"])


def _cart_hash(user, rows) -> str:
    """Fingerprint of everything the user approved: items, prices, address and restrictions."""
    payload = [user["id"], user["cart_version"], user["address"], user["city"], user["diet"], user["allergens"],
               sorted((r["id"], r["quantity"], r["price"]) for r in rows)]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _validate_cart(user, rows, restrictions):
    if not rows:
        raise CommerceError("empty_cart", "Your cart is empty.", 409)
    for row in rows:
        _check_dish(user, row, restrictions or Restrictions.for_user(user))


def preview_order(user, *, restrictions: Restrictions | None = None) -> dict:
    with db.tx() as c:
        user = _user(c, user["id"])
        rows = _cart_rows(c, user["id"])
        _validate_cart(user, rows, restrictions)
        view = _cart_view(c, user)
        confirmation_id = "cnf_" + secrets.token_urlsafe(24)
        now = time.time()
        expires = now + settings.confirmation_ttl
        c.execute("INSERT INTO confirmations(id,user_id,cart_hash,total,expires_at,created_at) VALUES(?,?,?,?,?,?)",
                  (confirmation_id, user["id"], _cart_hash(user, rows), view["total"], expires, now))
        return {**view, "confirmation_id": confirmation_id, "expires_at": int(expires),
                "expires_in_seconds": settings.confirmation_ttl,
                "delivery_address": user["address"] or f"{user['city']} (city centre; no street address set)",
                "requires_high_value_ack": view["total"] > HIGH_VALUE_LIMIT}


def pending_approval(user) -> dict | None:
    """The newest live preview of the current cart that the person has not approved yet."""
    with db.read() as c:
        user = _user(c, user["id"])
        rows = _cart_rows(c, user["id"])
        conf = c.execute("SELECT * FROM confirmations WHERE user_id=? AND used_at IS NULL AND approved_at IS NULL "
                         "AND expires_at>? AND cart_hash=? ORDER BY created_at DESC LIMIT 1",
                         (user["id"], time.time(), _cart_hash(user, rows))).fetchone()
        if not conf or not rows:
            return None
        return {**_cart_view(c, user), "confirmation_id": conf["id"], "expires_at": int(conf["expires_at"])}


def approve(user, confirmation_id: str) -> None:
    with db.tx() as c:
        done = c.execute("UPDATE confirmations SET approved_at=? WHERE id=? AND user_id=? AND used_at IS NULL "
                         "AND expires_at>?", (time.time(), confirmation_id, user["id"], time.time()))
        if done.rowcount != 1:
            raise CommerceError("invalid_confirmation", "That preview is no longer valid.", 404)


def require_approved(user, confirmation_id: str) -> None:
    """For external AI clients: a live preview is not enough, the person must have approved it in the app."""
    with db.read() as c:
        conf = c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",
                         (confirmation_id, user["id"])).fetchone()
    if conf and conf["used_at"] is None and conf["approved_at"] is None:
        raise CommerceError("approval_required", "Ask the user to open the Cart page in Twiggy Genie and approve "
                                                 "this order, then call place_order again.", 409)


def place_order(user, confirmation_id: str, *, acknowledge_high_value: bool = False,
                restrictions: Restrictions | None = None) -> dict:
    """Consume a confirmation and create exactly one order, all inside one write transaction."""
    if not confirmation_id:
        raise CommerceError("confirmation_required", "Call preview_order first and pass its confirmation_id.", 409)
    with db.tx() as c:
        user = _user(c, user["id"])
        conf = c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",
                         (confirmation_id, user["id"])).fetchone()
        if not conf:  # same message for unknown and other users' ids
            raise CommerceError("invalid_confirmation", "Confirmation id is not valid.", 404)
        if conf["used_at"] is not None:
            raise CommerceError("confirmation_used", "This confirmation was already used.", 409)
        if time.time() >= conf["expires_at"]:
            raise CommerceError("confirmation_expired", "Confirmation expired. Preview the order again.", 409)
        rows = _cart_rows(c, user["id"])
        if _cart_hash(user, rows) != conf["cart_hash"]:
            raise CommerceError("cart_changed", "Cart or profile changed after preview. Preview again.", 409)
        _validate_cart(user, rows, restrictions)
        view = _cart_view(c, user)
        if view["total"] > HIGH_VALUE_LIMIT and not acknowledge_high_value:
            raise CommerceError(
                "high_value_confirmation_required",
                f"Total ₹{view['total']} exceeds ₹{HIGH_VALUE_LIMIT}. Ask the user to confirm the amount again, "
                "then retry with acknowledge_high_value=true.", 409)
        now = time.time()
        claimed = c.execute("UPDATE confirmations SET used_at=? WHERE id=? AND used_at IS NULL", (now, conf["id"]))
        if claimed.rowcount != 1:
            raise CommerceError("confirmation_used", "This confirmation was already used.", 409)
        order_id = "ord_" + secrets.token_urlsafe(9)
        c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (order_id, user["id"], view["restaurant_id"], view["total"], "PLACED",
                   user["address"] or user["city"], view["eta_minutes"], conf["id"], now, now))
        c.executemany("INSERT INTO order_items VALUES(?,?,?,?,?)",
                      [(order_id, r["id"], r["name"], r["price"], r["quantity"]) for r in rows])
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
        _bump(c, user["id"])
        return _order_view(c, c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone())


def advance_orders() -> None:
    """Status simulator: status is a function of elapsed time. Terminal orders never move."""
    now = time.time()
    step = max(settings.step_seconds, 0.001)
    with db.tx() as c:
        for o in c.execute("SELECT id, status, created_at FROM orders WHERE status NOT IN ('DELIVERED','CANCELLED')"):
            status = FLOW[min(int((now - o["created_at"]) / step), len(FLOW) - 1)]
            if FLOW.index(status) > FLOW.index(o["status"]):
                c.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (status, now, o["id"]))


def _order_view(c, o) -> dict:
    items = c.execute("SELECT dish_id,name,price,quantity FROM order_items WHERE order_id=?", (o["id"],)).fetchall()
    name = c.execute("SELECT name FROM restaurants WHERE id=?", (o["restaurant_id"],)).fetchone()["name"]
    return {"order_id": o["id"], "status": o["status"], "restaurant_id": o["restaurant_id"],
            "restaurant_name": name, "items": [dict(i) for i in items], "total": o["total"],
            "eta_minutes": o["eta_minutes"], "delivery_address": o["address"], "created_at": int(o["created_at"]),
            "can_cancel": o["status"] in CANCELLABLE}


def _own_order(c, user, order_id):
    row = c.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user["id"])).fetchone()
    if not row:
        raise CommerceError("not_found", "Order not found.", 404)
    return row


def list_orders(user) -> list[dict]:
    advance_orders()
    with db.read() as c:
        rows = c.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC", (user["id"],)).fetchall()
        return [_order_view(c, r) for r in rows]


def track_order(user, order_id: str) -> dict:
    advance_orders()
    with db.read() as c:
        return _order_view(c, _own_order(c, user, order_id))


def cancel_order(user, order_id: str) -> dict:
    advance_orders()
    with db.tx() as c:
        order = _own_order(c, user, order_id)
        if order["status"] not in CANCELLABLE:
            raise CommerceError("not_cancellable", f"An order that is {order['status']} cannot be cancelled.", 409)
        c.execute("UPDATE orders SET status='CANCELLED', updated_at=? WHERE id=?", (time.time(), order_id))
        return _order_view(c, _own_order(c, user, order_id))
