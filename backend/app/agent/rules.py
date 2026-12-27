"""Deterministic Genie: works with no API key. Every fact it states comes from a tool result."""
import re

from .. import catalog, commerce
from ..safety import HIGH_VALUE_LIMIT, violations
from . import nlu
from .session import Turn

_PICK = r"(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|\b[1-5]\b)"


def _index(token: str) -> int:
    return nlu.ORDINALS.get(token) or int(token)


def _line(d: dict, i: int) -> str:
    return (f"\n{i}. **{d['name']}** ({d['id']}), ₹{d['price']}, {d['restaurant_name']}, "
            f"about {d['eta_minutes']} min, spice {d['spice_level']}/5")


def _cart_text(cart: dict) -> str:
    if not cart["items"]:
        return "Your cart is empty."
    lines = "".join(f"\n{i}. {x['quantity']} × {x['name']} = ₹{x['line_total']}"
                    for i, x in enumerate(cart["items"], 1))
    extra = "".join(f"\n⚠️ {w}" for w in cart["warnings"])
    return f"Cart from **{cart['restaurant_name']}**:{lines}\nTotal **₹{cart['total']}**, about {cart['eta_minutes']} min.{extra}"


def preview(turn: Turn):
    ok, result = yield from turn.call("preview_order")
    if not ok:
        yield from turn.say(result["message"])
        return
    second = "\nThis is above ₹2,000, so I will ask you to confirm the amount once more." \
        if result["requires_high_value_ack"] else ""
    avoided = ", ".join(a.replace("_", " ") for a in sorted(turn.restrictions.allergens)) or "none on file"
    yield from turn.say(f"{_cart_text(result)}\nAllergies checked: **{avoided}**\n"
                        f"Deliver to: {result['delivery_address']}{second}\n\n"
                        "**Place this order?** Reply **yes** or **no**. The confirmation lasts 5 minutes.")


def add(turn: Turn, dish_id: str, quantity: int, set_quantity=False, replace_cart=False):
    args = {"dish_id": dish_id, "quantity": quantity}
    if set_quantity:
        args["set_quantity"] = True
    if replace_cart:
        args["replace_cart"] = True
    ok, result = yield from turn.call("add_to_cart", **args)
    if not ok:
        if result["error"] == "different_restaurant":
            turn.state["pending_add"] = {"dish_id": dish_id, "quantity": quantity, "replace_cart": True}
            yield from turn.say(result["message"].split(" pass ")[0] + " Replace your cart with this dish? (yes/no)")
        else:
            yield from turn.say(result["message"])
        return
    turn.state["last_added"] = dish_id
    yield from turn.say(f"{_cart_text(result)}\n\nSay **checkout** to preview the order, or keep adding.")


def _run_search(turn: Turn, spec: dict, exclude=()):
    args = {k: v for k, v in spec.items() if k in (
        "query", "cuisine", "max_price", "max_eta_minutes", "min_spice", "max_spice", "veg_only")}
    ok, result = yield from turn.call("search_restaurants", **args, limit=25)
    if not ok:
        return []
    dishes = [{**d, "restaurant_name": r["name"], "restaurant_cuisine": r["cuisine"]}
              for r in result["restaurants"] for d in r["top_dishes"]]
    if spec.get("meal") in ("lunch", "dinner", "meal"):
        dishes = [d for d in dishes if d["restaurant_cuisine"] != "Desserts"]
    if spec.get("light"):
        dishes.sort(key=lambda d: d["restaurant_cuisine"] != "Healthy")
    if spec.get("nonveg"):
        dishes = [d for d in dishes if d["veg_type"] == "nonveg"]
    dishes = [d for d in dishes if d["id"] not in exclude]
    # one option per dish name, so the choices are genuinely different
    unique, names = [], set()
    for d in dishes:
        base = d["name"].split(" (")[0]
        if base not in names:
            names.add(base)
            unique.append(d)
    if len(unique) < 3:
        unique += [d for d in dishes if d not in unique]
    return unique


def _offer(turn: Turn, dishes: list, intro: str):
    top = dishes[:3]
    state = turn.state
    state["options"] = top
    state["shown"] = list(dict.fromkeys(state["shown"] + [d["id"] for d in top]))
    yield {"type": "dishes", "items": top}
    quantity = state["quantity"]
    text = intro + "".join(_line(d, i) for i, d in enumerate(top, 1))
    if quantity > 1:
        total = top[0]["price"] * quantity
        text += f"\n\n{quantity} × {top[0]['name']} would be ₹{total}."
        budget = turn.user["budget"]
        if total > HIGH_VALUE_LIMIT or total > budget:
            limits = ([f"₹{HIGH_VALUE_LIMIT}"] if total > HIGH_VALUE_LIMIT else []) + \
                     ([f"your ₹{budget} budget"] if total > budget else [])
            state["pending_add"] = {"dish_id": top[0]["id"], "quantity": quantity}
            yield from turn.say(text + f" That is above {' and '.join(limits)}. "
                                "**Do you really want that many?** Reply yes to add option 1, or no.")
            return
    yield from turn.say(text + "\n\nReply **add 1**, **add 2** or **add 3**, or ask for something else.")


def recommend(turn: Turn, p: dict):
    state = turn.state
    state["quantity"] = min(p.get("quantity", 1), 50)
    state["shown"] = []
    state["swap_out"] = None
    spec: dict = {}
    if "dish" in p:
        spec["query"] = p["dish"]
    if p.get("meal") == "dessert":
        spec["cuisine"] = "Desserts"
    elif "cuisine" in p and "dish" not in p:
        spec["cuisine"] = p["cuisine"]
    for key in ("min_spice", "max_spice", "meal", "light", "nonveg"):
        if key in p:
            spec[key] = p[key]
    if "max_eta" in p:
        spec["max_eta_minutes"] = p["max_eta"]
    # A per-request "vegetarian" narrows this search even if the profile is broader.
    if p.get("diet") in ("veg", "jain"):
        spec["veg_only"] = True
    budget = state["max_total"] or turn.user["budget"]
    spec["max_price"] = max(1, budget // state["quantity"]) if state["max_total"] else budget

    notes = []
    if "unknown_restaurant" in p:
        notes.append(f"I couldn't find a restaurant called “{p['unknown_restaurant'].title()}”.")
    if "restaurant" in p:
        name, rid = p["restaurant"]
        ok, menu = yield from turn.call("get_menu", restaurant_id=rid)
        if ok and menu["restaurant"]["is_open"] and menu["restaurant"]["city"] == turn.user["city"]:
            dishes = [{**d, "restaurant_name": name, "restaurant_cuisine": menu["restaurant"]["cuisine"]}
                      for d in menu["dishes"] if d["price"] <= spec["max_price"]]
            dishes.sort(key=lambda d: -d["rating"])
            if dishes:
                state["search"] = spec
                yield from _offer(turn, dishes, f"Top-rated dishes at {name} that are safe for you:")
                return
        notes.append(f"{name} can't take that order (closed, outside {turn.user['city']}, or nothing safe in budget).")

    state["search"] = spec
    dishes = yield from _run_search(turn, spec)
    if not dishes and "query" in spec:
        yield from _alternatives(turn, p, spec, notes)
        return
    if not dishes:
        dishes, spec, note = yield from _relax(turn, spec)
        notes.append(note)
    if not dishes:
        what = "dessert" if spec.get("cuisine") == "Desserts" else "dish"
        yield from turn.say(f"I couldn't find any {what} in {turn.user['city']} that is safe for you and costs "
                            f"₹{spec['max_price']} or less, from a restaurant that is open. I won't suggest an "
                            "unsafe one. Would you like to try something else?")
        return
    state["search"] = spec
    intro = (" ".join(notes) + " " if notes else "") + "Here are my picks that fit your diet and allergies:"
    yield from _offer(turn, dishes, intro)


def _relax(turn: Turn, spec: dict):
    """Relax soft preferences only, say which one. Diet, allergens and budget are never relaxed."""
    relaxed = dict(spec)
    for keys, label in ((("max_eta_minutes",), "delivery time"), (("min_spice", "max_spice"), "spice level"),
                        (("cuisine",), "cuisine")):
        if not any(k in relaxed for k in keys):
            continue
        if keys == ("cuisine",) and relaxed.get("cuisine") == "Desserts":
            continue  # a dessert request stays a dessert request
        for k in keys:
            relaxed.pop(k, None)
        dishes = yield from _run_search(turn, relaxed)
        if dishes:
            what = spec.get("cuisine", "") if label == "cuisine" else ""
            reason = f"No {what} dish is safe for you within your limits, so these are other cuisines." \
                if what else f"Nothing matched exactly, so I relaxed the {label}."
            return dishes, relaxed, reason
    return [], relaxed, "I couldn't match that."


def _alternatives(turn: Turn, p: dict, spec: dict, notes: list):
    term = spec["query"]
    everything = catalog.search_dishes(None, city=turn.user["city"], query=term)
    blocked = [violations(d, turn.restrictions) for d in everything]
    if everything and all(blocked):
        notes.append(f"I won't add {term}: it {', '.join(blocked[0]).replace('not ', 'is not ')}.")
    elif everything:
        notes.append(f"No {term} fits your price or delivery limits.")
    else:
        notes.append(f"I couldn't find {term} in {turn.user['city']}.")
    words = term.split()
    queries = [" ".join(words[i:]) for i in range(1, len(words))]
    if len(words) > 1:
        queries.append(words[0])  # "paneer biryani" -> other paneer dishes
    attempts = [{**spec, "query": q} for q in queries]
    if everything:
        attempts.append({**{k: v for k, v in spec.items() if k != "query"}, "cuisine": everything[0]["cuisine"]})
    attempts.append({k: v for k, v in spec.items() if k in ("max_price", "veg_only")})
    for attempt in attempts:
        dishes = yield from _run_search(turn, attempt)
        if dishes:
            turn.state["search"] = attempt
            yield from _offer(turn, dishes, " ".join(notes) + " Safe alternatives:")
            return
    yield from turn.say(" ".join(notes) + " I have no safe alternative within your limits.")


def respond(turn: Turn):
    t = nlu.clean(turn.message)
    state = turn.state
    options = state["options"]

    if re.search(r"\b(track|where('s| is)? my (order|food)|order status)\b", t):
        orders = commerce.list_orders(turn.user)
        if not orders:
            yield from turn.say("You have no orders yet.")
            return
        ok, o = yield from turn.call("track_order", order_id=orders[0]["order_id"])
        yield from turn.say(f"Order {o['order_id']} is **{o['status']}** (₹{o['total']}, {o['restaurant_name']})."
                            if ok else o["message"])
        return
    if re.search(r"\bcancel\b.*\border\b", t):
        active = [o for o in commerce.list_orders(turn.user) if o["can_cancel"]]
        if not active:
            yield from turn.say("You have no order that can still be cancelled.")
            return
        ok, o = yield from turn.call("cancel_order", order_id=active[0]["order_id"])
        yield from turn.say(f"Order {o['order_id']} is cancelled." if ok else o["message"])
        return
    if re.search(r"\b(clear|empty) (my |the )?cart\b", t):
        for item in commerce.view_cart(turn.user)["items"]:
            yield from turn.call("add_to_cart", dish_id=item["dish_id"], quantity=0, set_quantity=True)
        yield from turn.say("Your cart is empty.")
        return
    if re.search(r"\b(show|view|see|what'?s in)\b.*\bcart\b|^(my )?cart$", t):
        ok, cart = yield from turn.call("view_cart")
        yield from turn.say(_cart_text(cart) if ok else cart["message"])
        return
    if re.fullmatch(r"(check ?out|preview( (the |my )?order)?|place (the |my )?order|order (it|this|these)|proceed|"
                    r"that'?s (all|it)|confirm( (the |my )?order)?|i'?m done)[.! ]*( please)?", t):
        yield from preview(turn)
        return

    cart = commerce.view_cart(turn.user)

    if re.search(r"\b(remove|delete|drop)\b", t):
        item = _find_line(t, cart["items"], state["last_added"])
        if not item:
            yield from turn.say("Which item should I remove? " + _cart_text(cart))
            return
        ok, result = yield from turn.call("add_to_cart", dish_id=item["dish_id"], quantity=0, set_quantity=True)
        yield from turn.say(f"Removed {item['name']}.\n{_cart_text(result)}" if ok else result["message"])
        return

    if m := re.search(r"\bmake (it|that) (\d{1,2}|" + "|".join(nlu.NUMBERS) + r")\b", t):
        quantity = nlu.NUMBERS.get(m.group(2)) or int(m.group(2))
        item = _find_line(t, cart["items"], state["last_added"])
        if not item and len(cart["items"]) == 1:
            item = cart["items"][0]
        if not item:
            yield from turn.say("Which dish should I change? Your cart has nothing I can tell you mean.")
            return
        yield from add(turn, item["dish_id"], quantity, set_quantity=True)
        return

    if re.search(r"\b(swap|replace|change)\b", t):
        item = _find_line(t.split(" for ")[0].split(" with ")[0], cart["items"], state["last_added"])
        if not item:
            yield from turn.say("Which cart item should I swap?")
            return
        spec = {"max_price": state["max_total"] or turn.user["budget"], "meal": "meal"}
        if re.search(r"less spicy|milder", t):
            spec["max_spice"] = max(0, item["spice_level"] - 1)
        elif re.search(r"more spicy|spicier", t):
            spec["min_spice"] = min(5, item["spice_level"] + 1)
        if re.search(r"cheaper", t):
            spec["max_price"] = item["price"] - 1
        ok, menu = yield from turn.call("get_menu", restaurant_id=cart["restaurant_id"])
        if not ok:
            yield from turn.say(menu["message"])
            return
        dishes = [{**d, "restaurant_name": cart["restaurant_name"]} for d in menu["dishes"]
                  if d["id"] != item["dish_id"] and d["price"] <= spec["max_price"]
                  and d["spice_level"] <= spec.get("max_spice", 5) and d["spice_level"] >= spec.get("min_spice", 0)]
        dishes.sort(key=lambda d: -d["rating"])
        if not dishes:
            yield from turn.say(f"I found nothing suitable to swap for {item['name']} at this restaurant.")
            return
        state.update(swap_out=item["dish_id"], quantity=item["quantity"])
        yield from _offer(turn, dishes, f"Swap {item['name']} for one of these:")
        return

    pick = None
    by_number = False  # in "add 2" the 2 names an option, it is not a quantity
    if m := re.search(r"\bd\d{4}\b", t):
        pick = {"id": m.group(0).upper()}
    elif options:
        m = re.fullmatch(rf"(?:add |order |i'?ll take |i'?ll have |get me |give me |take )?(?:the |option |number |#)?"
                         rf"{_PICK}(?: one| option| dish)?(?: please)?[.!]?", t)
        if m:
            i = _index(m.group(1))
            pick = options[i - 1] if i <= len(options) else None
            by_number = True
        elif re.search(r"\b(add|take|have)\b", t):
            pick = next((o for o in options if o["name"].split(" (")[0].lower() in t), None)
            if not pick and re.fullmatch(r"(add|take|i'?ll (take|have)) (it|that|this)( please)?[.!]?", t):
                pick = options[0]
    if pick:
        p = nlu.parse(t)
        quantity = (None if by_number else p.get("quantity")) or state["quantity"]
        swap = state.pop("swap_out", None)
        state["swap_out"] = None
        if swap:
            removed = next((i for i in commerce.view_cart(turn.user)["items"] if i["dish_id"] == swap), None)
            yield from turn.call("add_to_cart", dish_id=swap, quantity=0, set_quantity=True)
            yield from add(turn, pick["id"], quantity)
            if removed and state["last_added"] != pick["id"]:  # the new dish was refused: restore
                yield from turn.call("add_to_cart", dish_id=swap, quantity=removed["quantity"], set_quantity=True)
                yield from turn.say(f"\nI kept {removed['name']} in your cart.")
            return
        total = pick.get("price", 0) * quantity
        if total > HIGH_VALUE_LIMIT:
            state["pending_add"] = {"dish_id": pick["id"], "quantity": quantity}
            yield from turn.say(f"{quantity} × {pick['name']} is ₹{total}, above ₹2,000. Add it anyway? (yes/no)")
            return
        yield from add(turn, pick["id"], quantity)
        return

    p = nlu.parse(turn.message)
    if re.search(r"\bcheaper\b", t) and state["search"]:
        prices = [o["price"] for o in options] or [state["search"].get("max_price", 1000)]
        spec = {**state["search"], "max_price": min(prices) - 1}
        dishes = yield from _run_search(turn, spec)
        if dishes:
            state["search"] = spec
            yield from _offer(turn, dishes, "Cheaper options:")
        else:
            yield from turn.say("I don't have anything cheaper that matches.")
        return
    if re.search(r"\b(what else|anything else|more options|other options|something else|show more)\b", t) \
            and state["search"]:
        dishes = yield from _run_search(turn, state["search"], exclude=state["shown"])
        if dishes:
            yield from _offer(turn, dishes, "More options:")
        else:
            yield from turn.say("That's everything that matches. Try another cuisine or budget.")
        return

    if nlu.has_request_signal(p):
        yield from recommend(turn, p)
        return
    if re.fullmatch(r"(hi|hello|hey|namaste)[.! ]*", t):
        yield from turn.say("Hi, I'm Genie. What are you craving? Tell me a dish, cuisine, budget or time limit.")
        return
    yield from turn.say("What are you in the mood for? For example a cuisine or dish, your budget, "
                        "or how soon you need it.")


def _find_line(text: str, items: list, last_added):
    if not items:
        return None
    if m := re.search(_PICK + r"|\blast\b", text):
        if m.group(0) == "last":
            return items[-1]
        i = _index(m.group(1))
        return items[i - 1] if i <= len(items) else None
    words = set(re.findall(r"[a-z]{3,}", text)) - {"remove", "delete", "drop", "swap", "replace", "change",
                                                   "the", "item", "from", "cart", "make"}
    for item in items:
        if words & set(re.findall(r"[a-z]{3,}", item["name"].lower())):
            return item
    if re.search(r"\b(it|that|this)\b", text):
        return next((i for i in items if i["dish_id"] == last_added), items[-1])
    return None
