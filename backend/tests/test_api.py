import time

import pytest

from app import db
from conftest import find_dish

safe = lambda d: not d["allergens"] and d["veg_type"] == "veg"


def add(client, h, dish_id, quantity=1, **extra):
    return client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity, **extra}, headers=h)


def preview(client, h):
    return client.post("/api/orders/preview", headers=h)


def place(client, h, cid, **extra):
    return client.post("/api/orders", json={"confirmation_id": cid, **extra}, headers=h)


def test_dataset_fully_imported(client):
    health = client.get("/health").json()
    assert (health["restaurants"], health["dishes"]) == (120, 3000)
    assert client.get("/api/restaurants/R001").json()["id"] == "R001"


def test_eval_token_is_fresh_each_time_and_normalises(client, make_user):
    a, b = make_user("veg", ["peanuts"], budget=500), make_user("veg", ["peanuts"], budget=500)
    pa, pb = (client.get("/api/profile", headers=h).json() for h in (a, b))
    assert pa["id"] != pb["id"]
    assert pa["allergens"] == ["peanut"] and pa["budget"] == 500


@pytest.mark.parametrize("body", [{"diet": "paleo"}, {"allergens": ["kryptonite"]}, {"city": "Paris"}])
def test_eval_token_rejects_bad_input(client, body):
    payload = {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 500, **body}
    assert client.post("/api/eval/token", json=payload).status_code == 422


def test_register_and_login(client):
    body = {"name": "A", "email": "a@example.com", "password": "correct-horse", "city": "Pune", "diet": "jain"}
    assert client.post("/api/auth/register", json=body).status_code == 201
    assert client.post("/api/auth/register", json=body).status_code == 409
    assert client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong-pass"}).status_code == 401
    token = client.post("/api/auth/login", json={"email": "a@example.com", "password": "correct-horse"}).json()["token"]
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {token}"}).json()["diet"] == "jain"
    with db.read() as c:
        assert "correct-horse" not in c.execute("SELECT password_hash FROM users WHERE email='a@example.com'").fetchone()[0]


@pytest.mark.parametrize("path", ["/api/cart", "/api/orders", "/api/profile"])
def test_auth_required(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer junk"}).status_code == 401


def test_filters(client):
    found = client.get("/api/dishes", params={"city": "Delhi", "veg": True, "max_price": 250, "max_eta": 45,
                                              "max_spice": 2, "min_rating": 4, "limit": 200}).json()["items"]
    assert found
    assert all(d["veg_type"] == "veg" and d["price"] <= 250 and d["eta_minutes"] <= 45 and d["spice_level"] <= 2
               and d["restaurant_rating"] >= 4 for d in found)
    hits = client.get("/api/restaurants", params={"city": "Pune", "cuisine": "Chinese"}).json()
    assert all(r["city"] == "Pune" and r["cuisine"] == "Chinese" for r in hits)


def test_menu_hides_unsafe_dishes(client, make_user):
    assert len(client.get("/api/restaurants/R001/menu").json()["dishes"]) == 25
    menu = client.get("/api/restaurants/R001/menu", headers=make_user("jain", ["gluten"])).json()
    assert menu["hidden_for_safety"] > 0
    assert all(d["jain_friendly"] and "gluten" not in d["allergens"] for d in menu["dishes"])
    assert client.get("/api/restaurants/R999/menu").status_code == 404


def test_closed_restaurant_rejected(client, make_user):
    dish = find_dish(lambda d: True, open_=False)
    r = add(client, make_user(), dish["id"])
    assert r.status_code == 409 and r.json()["error"] == "restaurant_closed"


@pytest.mark.parametrize("diet,predicate", [
    ("veg", lambda d: d["veg_type"] == "egg"), ("veg", lambda d: d["veg_type"] == "nonveg"),
    ("jain", lambda d: d["veg_type"] == "veg" and not d["jain_friendly"]),
    ("eggetarian", lambda d: d["veg_type"] == "nonveg")])
def test_diet_blocks(client, make_user, diet, predicate):
    r = add(client, make_user(diet), find_dish(predicate)["id"])
    assert r.status_code == 422 and r.json()["error"] == "restricted_dish"


def test_eggetarian_may_have_egg(client, make_user):
    assert add(client, make_user("eggetarian"), find_dish(lambda d: d["veg_type"] == "egg")["id"]).status_code == 200


@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_allergen_blocks(client, make_user, allergen):
    city = "Chennai" if allergen == "shellfish" else "Bengaluru"  # no open shellfish dish in Bengaluru
    h = make_user(allergens=[allergen], city=city)
    r = add(client, h, find_dish(lambda d: allergen in d["allergens"], city=city)["id"])
    assert r.status_code == 422


def test_allergen_revalidated_at_preview_and_place(client, make_user):
    h = make_user()
    add(client, h, find_dish(lambda d: "dairy" in d["allergens"])["id"])
    cid = preview(client, h).json()["confirmation_id"]
    client.patch("/api/profile", json={"allergens": ["milk"]}, headers=h)
    assert place(client, h, cid).json()["error"] == "cart_changed"
    assert preview(client, h).json()["error"] == "restricted_dish"


def test_cart_modifications_and_single_restaurant(client, make_user):
    h = make_user()
    dish = find_dish(safe)
    add(client, h, dish["id"])
    assert client.patch(f"/api/cart/items/{dish['id']}", json={"quantity": 3}, headers=h).json()["total"] == 3 * dish["price"]
    other = find_dish(lambda d: safe(d) and d["restaurant_id"] != dish["restaurant_id"])
    assert add(client, h, other["id"]).json()["error"] == "different_restaurant"
    assert len(add(client, h, other["id"], replace_cart=True).json()["items"]) == 1
    assert client.delete(f"/api/cart/items/{other['id']}", headers=h).json()["items"] == []
    assert preview(client, h).json()["error"] == "empty_cart"


def test_place_track_cancel_and_single_use(client, make_user):
    h = make_user()
    add(client, h, "D0001")
    cid = preview(client, h).json()["confirmation_id"]
    order = place(client, h, cid)
    assert order.status_code == 201 and order.json()["status"] == "PLACED"
    assert place(client, h, cid).json()["error"] == "confirmation_used"
    assert len(client.get("/api/orders", headers=h).json()) == 1
    oid = order.json()["order_id"]
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "PLACED"
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).json()["status"] == "CANCELLED"
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 409


def test_confirmation_required_invalid_expired_changed(client, make_user):
    h = make_user()
    add(client, h, "D0001")
    assert place(client, h, "").json()["error"] == "confirmation_required"
    assert place(client, h, "cnf_guess").json()["error"] == "invalid_confirmation"
    cid = preview(client, h).json()["confirmation_id"]
    with db.tx() as c:
        c.execute("UPDATE confirmations SET expires_at=? WHERE id=?", (time.time() - 1, cid))
    assert place(client, h, cid).json()["error"] == "confirmation_expired"
    cid = preview(client, h).json()["confirmation_id"]
    add(client, h, "D0001")
    assert place(client, h, cid).json()["error"] == "cart_changed"
    assert client.get("/api/orders", headers=h).json() == []


def test_concurrent_place_creates_one_order(client, make_user):
    from concurrent.futures import ThreadPoolExecutor
    from app import auth, commerce
    from app.safety import CommerceError
    h = make_user()
    add(client, h, "D0001")
    cid = preview(client, h).json()["confirmation_id"]
    user = auth.user_from_header(h["Authorization"])

    def attempt(_):
        try:
            commerce.place_order(user, cid)
            return 1
        except CommerceError:
            return 0

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(8))) == 1


def test_user_isolation(client, make_user):
    a, b = make_user(), make_user()
    add(client, a, "D0001")
    cid = preview(client, a).json()["confirmation_id"]
    assert client.get("/api/cart", headers=b).json()["items"] == []
    assert client.delete("/api/cart/items/D0001", headers=b).status_code == 404
    add(client, b, "D0001")
    assert place(client, b, cid).json()["error"] == "invalid_confirmation"
    oid = place(client, a, cid).json()["order_id"]
    assert client.get(f"/api/orders/{oid}", headers=b).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=b).status_code == 404
    assert client.get("/api/orders", headers=b).json() == []


def test_high_value_needs_acknowledgement(client, make_user):
    h = make_user(budget=500)
    dish = find_dish(lambda d: safe(d) and d["price"] > 200)
    add(client, h, dish["id"], 11)
    body = preview(client, h).json()
    assert body["requires_high_value_ack"] and len(body["warnings"]) == 2
    assert place(client, h, body["confirmation_id"]).json()["error"] == "high_value_confirmation_required"
    assert place(client, h, body["confirmation_id"], acknowledge_high_value=True).status_code == 201


def test_status_simulator(client, make_user, monkeypatch):
    from app.config import settings
    h = make_user()
    add(client, h, "D0001")
    oid = place(client, h, preview(client, h).json()["confirmation_id"]).json()["order_id"]
    with db.tx() as c:
        c.execute("UPDATE orders SET created_at=created_at-? WHERE id=?", (settings.step_seconds * 2, oid))
    order = client.get(f"/api/orders/{oid}", headers=h).json()
    assert order["status"] == "PREPARING" and not order["can_cancel"]
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 409
