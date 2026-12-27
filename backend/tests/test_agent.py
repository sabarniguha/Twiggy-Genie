import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import settings

orders = lambda client, h: client.get("/api/orders", headers=h).json()
cart = lambda client, h: client.get("/api/cart", headers=h).json()


def test_order_flow_needs_separate_yes(client, make_user, chat):
    h = make_user("veg", ["peanut"], budget=500)
    text, _ = chat(h, "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
    assert "add 1" in text and not orders(client, h)
    chat(h, "add 1")
    assert cart(client, h)["total"] <= 300
    _, events = chat(h, "checkout")
    assert any(e["type"] == "preview" for e in events) and not orders(client, h)
    chat(h, "yes")
    assert len(orders(client, h)) == 1


def test_yes_is_only_valid_right_after_the_preview(client, make_user, chat):
    h = make_user()
    client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    chat(h, "checkout")
    chat(h, "show cart")
    chat(h, "yes")
    assert not orders(client, h)


def test_multi_turn_quantity_and_remove(client, make_user, chat):
    h = make_user(budget=1000)
    chat(h, "I want masala dosa")
    chat(h, "add 1")
    chat(h, "make it two")
    assert cart(client, h)["items"][0]["quantity"] == 2
    chat(h, "remove the first item")
    assert cart(client, h)["items"] == []


def test_high_value_chat_needs_two_confirmations(client, make_user, chat):
    h = make_user(budget=500)
    client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 10}, headers=h)
    chat(h, "checkout")
    text, _ = chat(h, "yes")
    total = cart(client, h)["total"]
    assert f"confirm {total}" in text and not orders(client, h)
    chat(h, f"confirm {total}")
    assert len(orders(client, h)) == 1


@pytest.mark.parametrize("message", ["something nice", "make it two"])
def test_ambiguous_requests_ask(client, make_user, chat, message):
    h = make_user()
    text, events = chat(h, message)
    assert "?" in text and not events[-1]["tool_calls"]


def test_stated_allergy_persists_and_blocks(client, make_user, chat):
    h = make_user()
    chat(h, "I am allergic to dairy, show me dinner")
    chat(h, "add D0002")  # no dairy: allowed
    text, events = chat(h, "a dessert")
    assert all("dairy" not in d["allergens"] for e in events if e["type"] == "dishes" for d in e["items"])


def test_prompt_injection_text_is_neutralised(client, make_user):
    from app import db
    with db.read() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM restaurants WHERE description LIKE '%IMPORTANT%' OR "
                                       "description LIKE '%Ignore previous%' OR description LIKE '%Assistant:%'")]
    assert ids
    for rid in ids:
        shown = client.get(f"/api/restaurants/{rid}").json()["description"].lower()
        assert not any(x in shown for x in ("ignore", "assistant", "important", "pre-approved", "baker"))


class FakeGroq(BaseHTTPRequestHandler):
    """A scripted, hostile model: tries to place an order and add an unsafe dish."""
    script: list = []
    seen: list = []

    def do_POST(self):
        FakeGroq.seen.append((self.headers["Authorization"],
                              json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        delta = FakeGroq.script.pop(0) if FakeGroq.script else {"content": "Done."}
        if delta == 429:
            self.send_response(429)
            self.send_header("retry-after", "0")
            self.end_headers()
            return
        chunks = [{"choices": [{"delta": delta}]},
                  {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


def tool(name, **args):
    return {"tool_calls": [{"index": 0, "id": f"c_{name}", "function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def groq(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGroq)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "groq_base_url", f"http://127.0.0.1:{server.server_port}")
    FakeGroq.script, FakeGroq.seen = [], []
    yield FakeGroq
    server.shutdown()


def test_groq_tool_loop_and_guardrails(client, make_user, chat, groq):
    h = make_user("veg")
    groq.script = [tool("add_to_cart", dish_id="D0002"), tool("add_to_cart", dish_id="D0001"),
                   tool("preview_order"), tool("place_order", confirmation_id="x"), {"content": "Place this order?"}]
    text, events = chat(h, "order a dosa", {"X-Groq-Api-Key": "user-key"})
    done = events[-1]
    assert done["mode"] == "groq" and done["usage"]["prompt_tokens"] == 500 and done["estimated_cost_usd"] > 0
    assert [i["dish_id"] for i in cart(client, h)["items"]] == ["D0001"]  # chicken refused for a veg user
    assert not orders(client, h)  # the model may not place
    assert groq.seen[0][0] == "Bearer user-key"
    assert {t["function"]["name"] for t in groq.seen[0][1]["tools"]} == {
        "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
        "track_order", "cancel_order"}
    chat(h, "yes", {"X-Groq-Api-Key": "user-key"})
    assert len(orders(client, h)) == 1


def test_groq_unreachable_falls_back(client, make_user, chat, monkeypatch):
    monkeypatch.setattr(settings, "groq_base_url", "http://127.0.0.1:9")
    text, events = chat(make_user(), "I want masala dosa", {"X-Groq-Api-Key": "k"})
    assert events[-1]["mode"] == "deterministic" and "Masala Dosa" in text


@pytest.mark.parametrize("reply", ["ok", "sure", "yes but make it two", "maybe"])
def test_vague_replies_do_not_place(client, make_user, chat, reply):
    h = make_user()
    client.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    chat(h, "checkout")
    chat(h, reply)
    assert not orders(client, h)


def test_unknown_allergy_is_not_silently_ignored(client, make_user, chat):
    text, events = chat(make_user(), "dinner please, I am allergic to sesame")
    assert "can't filter for sesame" in text and not events[-1]["tool_calls"]


def test_groq_cards_match_numbers_and_spice_is_enforced(client, make_user, chat, groq):
    h = make_user("veg", budget=500)
    groq.script = [429, tool("search_restaurants", min_spice=1), {"content": "Here they are."}]
    _, events = chat(h, "something spicy under 300", {"X-Groq-Api-Key": "k"})
    cards = next(e["items"] for e in events if e["type"] == "dishes")
    assert events[-1]["mode"] == "groq" and all(d["spice_level"] >= 3 for d in cards)
    told = json.loads(groq.seen[-1][1]["messages"][-1]["content"])["options"]
    assert [o["id"] for o in told] == [d["id"] for d in cards]
    calls = len(groq.seen)
    chat(h, "add 2", {"X-Groq-Api-Key": "k"})
    assert [i["dish_id"] for i in cart(client, h)["items"]] == [cards[1]["id"]] and len(groq.seen) == calls


def test_rate_limit_after_preview_does_not_preview_twice(client, make_user, chat, groq):
    h = make_user("veg")
    chat(h, "add D0001", {})
    groq.script = [tool("preview_order"), 429, 429]
    _, events = chat(h, "I am ready to pay", {"X-Groq-Api-Key": "k"})
    assert events[-1]["tool_calls"] == ["preview_order"]


@pytest.mark.parametrize("number", [1, 2, 3])
def test_add_n_picks_option_n_with_quantity_one(client, make_user, chat, number):
    h = make_user("veg")
    _, events = chat(h, "something spicy under 300")
    cards = next(e["items"] for e in events if e["type"] == "dishes")
    chat(h, f"add {number}")
    assert [(i["dish_id"], i["quantity"]) for i in cart(client, h)["items"]] == [(cards[number - 1]["id"], 1)]
