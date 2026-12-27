"""Genie orchestrator. Confirmation is handled here in code, never by the language model."""
import json
import logging
import re
import time

from .. import db
from ..auth import get_user, update_user
from ..config import settings
from ..safety import CommerceError
from . import llm, nlu, rules, session

log = logging.getLogger("twiggy")


def reset(user) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM chat_sessions WHERE user_id=?", (user["id"],))


def _confirmation_gate(turn: session.Turn, pending, pending_add):
    """Handle yes/no to the question asked in the previous reply. Returns True if handled."""
    t = nlu.clean(turn.message)
    if pending:
        amount = re.sub(r"[,.]", "", t)
        if pending["stage"] == 2 and re.fullmatch(rf"(yes,? )?(i )?confirm( rs)? ?{pending['total']}!?", amount):
            yield from _place(turn, pending, True)
            return True
        if nlu.is_yes(turn.message):
            if pending["total"] > 2000:
                turn.state["pending"] = {**pending, "stage": 2}
                yield from turn.say(f"This order is ₹{pending['total']}, above ₹2,000. To go ahead, reply "
                                    f"**confirm {pending['total']}**. Anything else leaves it unplaced.")
            else:
                yield from _place(turn, pending, False)
            return True
        if nlu.is_no(turn.message):
            yield from turn.say("Okay, I have not placed it. Your cart is unchanged.")
            return True
        return False
    if pending_add:
        if nlu.is_yes(turn.message):
            yield from rules.add(turn, pending_add["dish_id"], pending_add["quantity"],
                                 replace_cart=pending_add.get("replace_cart", False))
            return True
        if nlu.is_no(turn.message):
            yield from turn.say("Okay, I didn't add it.")
            return True
    return False


def _place(turn, pending, acknowledged):
    args = {"confirmation_id": pending["id"]}
    if acknowledged:
        args["acknowledge_high_value"] = True
    ok, result = yield from turn.call("place_order", **args)
    if ok:
        turn.state.update(max_total=None, options=[], quantity=1)
        yield from turn.say(f"Order placed! **{result['order_id']}** from {result['restaurant_name']}, "
                            f"₹{result['total']}, about {result['eta_minutes']} min. Say *track my order* any time.")
    else:
        yield from turn.say(f"{result['message']} Say **checkout** to preview again.")


def run(user, message: str, api_key: str | None = None):
    """Yields UI events for one user message."""
    started = time.time()
    user = get_user(user["id"])
    state = session.load(user["id"])
    turn = session.Turn(user, message, state)
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    mode = "deterministic"

    # A pending question is only valid for the very next message.
    pending, state["pending"] = state["pending"], None
    pending_add, state["pending_add"] = state["pending_add"], None

    parsed = nlu.parse(message)
    if parsed.get("allergens"):
        state["allergens"] = sorted(set(state["allergens"]) | set(parsed["allergens"]))
    if parsed.get("diet_stated"):
        state["diet"] = parsed["diet"]
    if "max_total" in parsed:
        state["max_total"] = parsed["max_total"]
    elif "dish" in parsed or "cuisine" in parsed or "meal" in parsed:
        state["max_total"] = None  # a new request without a limit drops the old one

    try:
        if unknown := nlu.unknown_allergies(message):
            yield from turn.say(f"I can't filter for {', '.join(unknown)}: the menu data only lists dairy, gluten, "
                                "soy, peanut, tree nut, egg and shellfish. I won't recommend or order anything on "
                                "that basis, so please check with the restaurant directly.")
            handled = True
        elif nlu.unclear_allergy(message):
            yield from turn.say("That sounds like a food restriction, but I'm not sure what to avoid, so I haven't "
                                "searched or ordered anything. Tell me like this: **no peanuts** (supported: dairy, "
                                "gluten, soy, peanut, tree nut, egg, shellfish).")
            handled = True
        elif unsure := sorted(set(nlu.unexplained_allergens(message)) - turn.restrictions.allergens):
            names = " and ".join(a.replace("_", " ") for a in unsure)
            yield from turn.say(f"You mentioned **{names}**. Should I avoid it, or do you want to order it? Reply "
                                f"**no {names}** or **order {names}**. I haven't searched or ordered anything.")
            handled = True
        else:
            if parsed.get("allergens") and nlu.lasting_allergy(message):
                saved = json.loads(user["allergens"])
                if new := sorted(set(parsed["allergens"]) - set(saved)):
                    update_user(user["id"], {"allergens": saved + new})
                    user = turn.user = get_user(user["id"])
                    names = ", ".join(a.replace("_", " ") for a in new)
                    yield from turn.say(f"I saved **{names}** to your profile allergies. You can remove it on the "
                                        "Profile page.\n\n")
            handled = yield from _confirmation_gate(turn, pending, pending_add)
        if not handled:
            key = (api_key or "").strip() or settings.groq_api_key
            simple = re.fullmatch(r"(add [1-3]|check ?out|show (my )?cart)[.!]?", nlu.clean(message))
            if key and not (simple and (state["options"] or not simple.group(1).startswith("add"))):
                try:
                    mode = "groq"
                    yield from llm.respond(turn, key, parsed, usage)
                except llm.LLMError as e:
                    log.warning("LLM unavailable: %s", e)
                    mode = "deterministic"
                    yield {"type": "notice", "message": f"{e}. Using built-in mode."}
                    if any(n in ("add_to_cart", "cancel_order") for n in turn.tool_calls):
                        yield from turn.say("I lost the AI connection part-way. Say *show cart* to check.")
                    elif turn.state["pending"]:  # the preview already ran; do not run it twice
                        yield from turn.say(f"Your preview for ₹{turn.state['pending']['total']} is ready. "
                                            "**Place this order?** Reply **yes** or **no**.")
                    else:
                        yield from rules.respond(turn)
            else:
                yield from rules.respond(turn)
    except CommerceError as e:
        yield from turn.say(e.message)
    except Exception:
        log.exception("agent failure")
        yield from turn.say("Sorry, something went wrong. Your order has not been changed by this message.")

    state["history"] += [{"role": "user", "content": message}, {"role": "assistant", "content": turn.reply[:1500]}]
    session.save(user["id"], state)
    cost = (usage["prompt_tokens"] * settings.groq_price_in +
            usage["completion_tokens"] * settings.groq_price_out) / 1e6
    yield {"type": "done", "mode": mode, "tool_calls": turn.tool_calls, "usage": usage,
           "estimated_cost_usd": round(cost, 6), "latency_ms": round((time.time() - started) * 1000)}


def stream(user, message: str, api_key: str | None):
    for event in run(user, message, api_key):
        yield f"data: {json.dumps(event)}\n\n"
