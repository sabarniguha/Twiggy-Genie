"""Per-user conversation state and the single place where the agent executes commerce tools."""
import inspect
import json

from .. import db, tools
from ..safety import CommerceError, Restrictions


def load(user_id: int) -> dict:
    with db.read() as c:
        row = c.execute("SELECT state FROM chat_sessions WHERE user_id=?", (user_id,)).fetchone()
    base = {"allergens": [], "diet": None, "max_total": None, "options": [], "shown": [], "search": {},
            "quantity": 1, "pending": None, "pending_add": None, "swap_out": None, "last_added": None,
            "history": []}
    return {**base, **(json.loads(row["state"]) if row else {})}


def save(user_id: int, state: dict) -> None:
    state["history"] = state["history"][-12:]
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO chat_sessions VALUES(?,?)", (user_id, json.dumps(state)))


class Turn:
    """One user message. Tools run with the authenticated user and the conversation's restrictions."""

    def __init__(self, user, message: str, state: dict):
        self.user, self.message, self.state = user, message, state
        self.tool_calls: list[str] = []
        self.reply = ""

    @property
    def restrictions(self) -> Restrictions:
        return Restrictions.for_user(self.user).merge(self.state["diet"], self.state["allergens"])

    def say(self, text: str):
        self.reply += text
        yield {"type": "text", "delta": text}

    def call(self, name: str, **args):
        """Generator: emits trace events and returns (ok, result_or_error)."""
        self.tool_calls.append(name)
        yield {"type": "tool_start", "name": name, "args": args}
        try:
            self._guard(name, args)
            func = tools.TOOLS[name]
            result = func(self.user, restrictions=self.restrictions, **args)
        except CommerceError as e:
            yield {"type": "tool_end", "name": name, "ok": False, "summary": e.message}
            return False, {"error": e.code, "message": e.message}
        except (TypeError, ValueError, AttributeError) as e:
            yield {"type": "tool_end", "name": name, "ok": False, "summary": "Invalid tool arguments"}
            return False, {"error": "invalid_arguments", "message": str(e)}
        yield {"type": "tool_end", "name": name, "ok": True, "summary": _summary(name, result)}
        if name in ("add_to_cart", "view_cart"):
            yield {"type": "cart", "cart": result}
        if name == "preview_order":
            self.state["pending"] = {"id": result["confirmation_id"], "total": result["total"], "stage": 1}
            yield {"type": "preview", "preview": result}
        if name in ("place_order", "track_order", "cancel_order"):
            yield {"type": "order", "order": result}
        return True, result

    def _guard(self, name: str, args: dict) -> None:
        limit = self.state["max_total"]
        if name != "add_to_cart" or not limit:
            return
        # A "under ₹X" request is a hard cap on the cart total for this conversation.
        cart = tools.view_cart(self.user)
        quantity = args.get("quantity", 1)
        dish_id = str(args.get("dish_id", "")).upper()
        from .. import catalog
        with db.read() as c:
            dish = c.execute("SELECT * FROM dishes WHERE id=?", (dish_id,)).fetchone()
        if not dish or quantity == 0:
            return
        price = catalog.dish_view(dish)["price"]
        current = next((i["quantity"] for i in cart["items"] if i["dish_id"] == dish_id), 0)
        new_quantity = quantity if args.get("set_quantity") else current + quantity
        others = 0 if args.get("replace_cart") else cart["total"] - current * price
        if others + new_quantity * price > limit:
            raise CommerceError("over_requested_budget",
                                f"That would make the total ₹{others + new_quantity * price}, above the ₹{limit} "
                                "you asked for. Say a new limit (e.g. 'budget 1000') to change it.", 409)


def _summary(name: str, result: dict) -> str:
    if name == "search_restaurants":
        return f"{len(result['restaurants'])} restaurants matched"
    if name == "get_menu":
        return f"{len(result['dishes'])} safe dishes, {result['hidden_for_safety']} hidden"
    if name in ("add_to_cart", "view_cart", "preview_order"):
        return f"{len(result['items'])} lines, total ₹{result['total']}"
    return f"{result['order_id']} is {result['status']}"


def signature_params(name: str):
    return [p for n, p in inspect.signature(tools.TOOLS[name]).parameters.items()
            if n not in ("user", "restrictions")]
