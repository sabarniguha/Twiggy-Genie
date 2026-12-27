"""Security, approval and allergy-wording behaviour added after the first version."""
import uuid

import pytest

from app import db
from app.agent import nlu

from conftest import find_dish

PASSWORD = "correct-horse-1"


def register(client):
    email = f"{uuid.uuid4().hex}@example.com"
    r = client.post("/api/auth/register", json={"name": "A", "email": email, "password": PASSWORD, "budget": 5000})
    assert r.status_code == 201, r.text
    return email, r.json(), {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.mark.parametrize("message,expected", [
    ("I am severely allergic to peanuts", {"peanut"}),
    ("peanuts make me very sick", {"peanut"}),
    ("I'm peanut allergic", {"peanut"}),
    ("I can't have any nuts", {"peanut", "tree_nut"}),
    ("keep it nut free", {"peanut", "tree_nut"}),
    ("I cannot eat eggs", {"egg"}),
    ("nothing with peanuts please", {"peanut"}),
    ("please don't add cashews", {"tree_nut"}),
    ("I am intolerant to gluten", {"gluten"}),
    ("mujhe peanuts se allergy hai", {"peanut"}),
    ("my allergies: soy, egg", {"soy", "egg"}),
    ("I am celiac", {"gluten"}),
    ("vegan food please", {"dairy", "egg"}),
    ("I'm not allergic to anything", set()),
    ("paneer biryani please, no peanuts", {"peanut"}),
])
def test_allergy_wording(client, message, expected):
    assert set(nlu.allergens(message)) == expected
    assert not nlu.unclear_allergy(message)


def test_unclear_or_unsupported_restriction_never_searches(make_user, chat):
    for message in ("I have a bad allergic reaction sometimes", "I'm allergic to peanuts and sesame",
                    "I can't eat onion, get me dinner"):
        text, events = chat(make_user(), message)
        assert not events[-1]["tool_calls"], text


def test_chat_allergy_is_saved_but_not_for_a_friend(client, chat):
    _, _, headers = register(client)
    chat(headers, "my friend is allergic to soy, get dinner")
    assert client.get("/api/profile", headers=headers).json()["allergens"] == []
    text, _ = chat(headers, "I'm allergic to peanuts, get me dinner")
    assert "saved" in text
    assert client.get("/api/profile", headers=headers).json()["allergens"] == ["peanut"]


def test_login_is_rate_limited(client):
    email, _, _ = register(client)
    codes = [client.post("/api/auth/login", json={"email": email, "password": "wrong-pass"}).status_code
             for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 429


def test_reset_revokes_old_tokens_and_code_is_single_use(client):
    email, data, headers = register(client)
    body = {"email": email, "recovery_code": data["recovery_code"], "new_password": "brand-new-pass-2"}
    assert client.post("/api/auth/reset", json=body).status_code == 200
    assert client.get("/api/profile", headers=headers).status_code == 401
    assert client.post("/api/auth/reset", json=body).status_code == 401


def test_revoke_kills_all_tokens(client):
    _, _, headers = register(client)
    assert client.post("/api/auth/revoke", headers=headers).status_code == 200
    assert client.get("/api/profile", headers=headers).status_code == 401


def test_mcp_token_cannot_use_rest_or_approve(client):
    _, _, headers = register(client)
    mcp = client.post("/api/auth/mcp-token", headers=headers).json()["token"]
    scoped = {"Authorization": f"Bearer {mcp}"}
    assert client.get("/api/profile", headers=scoped).status_code == 401
    assert client.post("/api/approvals/x", headers=scoped).status_code == 401


def test_mcp_order_waits_for_human_approval(client):
    _, _, headers = register(client)
    dish = find_dish(lambda d: d["price"] < 500)
    client.post("/api/cart/items", json={"dish_id": dish["id"]}, headers=headers)
    preview = client.post("/api/orders/preview", headers=headers).json()
    mcp = client.post("/api/auth/mcp-token", headers=headers).json()["token"]

    def place():
        r = client.post("/mcp", headers={"Authorization": f"Bearer {mcp}",
                                         "Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                            "name": "place_order", "arguments": {"confirmation_id": preview["confirmation_id"]}}})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    assert "approval_required" in str(place())
    assert client.get("/api/approvals", headers=headers).json()["confirmation_id"] == preview["confirmation_id"]
    assert client.post(f"/api/approvals/{preview['confirmation_id']}", headers=headers).status_code == 200
    assert not place().get("isError")


def test_old_database_is_upgraded(client):
    with db.read() as c:
        columns = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
    assert {"token_version", "require_approval", "recovery_hash"} <= columns


@pytest.mark.parametrize("message", [
    "peanuts will literally kill me", "please make sure there are no traces of nuts", "eggs give me hives",
    "can you exclude cashews", "I react badly to prawns", "zero dairy tonight", "I'm off gluten",
    "no dairy, and peanuts are dangerous for me"])
def test_unrecognised_allergen_wording_stops_and_asks(make_user, chat, message):
    text, events = chat(make_user(), message)
    assert events[-1]["tool_calls"] == [] and "haven't searched" in text


@pytest.mark.parametrize("message", ["get me peanut chikki", "egg fried rice under 300", "I want prawns"])
def test_ordering_an_allergen_dish_does_not_ask(client, message):
    assert nlu.unexplained_allergens(message) == []


@pytest.mark.parametrize("message", ["no seafood please", "I get a reaction from seafood",
                                     "keep away anything with sesame"])
def test_untagged_foods_stop_and_ask(make_user, chat, message):
    _, events = chat(make_user(), message)
    assert events[-1]["tool_calls"] == []


@pytest.mark.parametrize("query", ["spicy", "spicy vegetarian food"])
def test_descriptive_words_do_not_empty_the_search(client, make_user, query):
    from app import auth, tools
    user = auth.user_from_header(make_user(diet="veg", allergens=["peanut"])["Authorization"])
    found = tools.search_restaurants(user, query=query, max_price=300, max_eta_minutes=30, min_spice=3)
    assert found["restaurants"]
