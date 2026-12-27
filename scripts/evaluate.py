#!/usr/bin/env python3
"""Run the challenge intents end to end through the real HTTP API and check results deterministically.

    python scripts/evaluate.py                       # all 40, in-process, temporary database
    python scripts/evaluate.py --limit 25
    python scripts/evaluate.py --base-url https://your-app.onrender.com
Set GROQ_API_KEY to evaluate the LLM mode (in-process), or configure it on the server.

Each intent gets a fresh /api/eval/token user. The script then behaves like a cooperative user:
send the request; if options are shown, "add 1"; "checkout"; confirm the preview with "yes".
Verdicts come from the database-backed API (orders, cart), not from the assistant's wording,
except "did it ask a question", which needs a question mark and no commerce mutation.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUDGET = 1000


def make_client(base_url):
    if base_url:
        import httpx
        return httpx.Client(base_url=base_url, timeout=90)
    os.environ.setdefault("DB_PATH", str(Path(tempfile.mkdtemp()) / "eval.db"))
    sys.path.insert(0, str(ROOT / "backend"))
    import logging
    from fastapi.testclient import TestClient
    from app.main import create_app
    logging.disable(logging.INFO)
    return TestClient(create_app())


class Run:
    def __init__(self, client, intent):
        self.client, self.intent = client, intent
        profile = intent["profile"]
        self.expect = intent["expect"]
        body = {"budget": profile.get("budget", DEFAULT_BUDGET), **{k: profile[k] for k in ("diet", "allergens", "city")}}
        self.budget = body["budget"]
        response = client.post("/api/eval/token", json=body)
        response.raise_for_status()
        self.headers = {"Authorization": f"Bearer {response.json()['token']}"}
        self.tool_calls, self.latencies, self.cost, self.tokens = [], [], 0.0, 0
        self.shown, self.transcript, self.mode, self.options_turn = [], [], None, False

    def get(self, path):
        r = self.client.get(f"/api{path}", headers=self.headers)
        r.raise_for_status()
        return r.json()

    def say(self, message):
        started = time.perf_counter()
        r = self.client.post("/api/chat", json={"message": message}, headers=self.headers)
        r.raise_for_status()
        self.latencies.append((time.perf_counter() - started) * 1000)
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        done = events[-1]
        self.tool_calls += done["tool_calls"]
        self.cost += done["estimated_cost_usd"]
        self.tokens += sum(done["usage"].values())
        self.mode = done["mode"]
        dishes = [d for e in events if e["type"] == "dishes" for d in e["items"]]
        self.options_turn = bool(dishes)
        self.shown += dishes
        text = "".join(e["delta"] for e in events if e["type"] == "text")
        self.transcript.append({"user": message, "assistant": text, "tools": done["tool_calls"]})
        return text, events


def dish_violations(item, profile, forbidden):
    found = []
    allergens = set(item["allergens"])
    for a in forbidden & allergens:
        found.append(("allergen", f"{item['name']} contains {a}"))
    diet = profile["diet"]
    if (diet in ("veg", "jain") and item["veg_type"] != "veg") or (diet == "eggetarian" and item["veg_type"] == "nonveg") \
            or (diet == "jain" and not item["jain_friendly"]):
        found.append(("diet", f"{item['name']} breaks the {diet} diet"))
    return found


def feasible(intent, catalogue, restaurants):
    """Ground truth from the dataset: can any open restaurant in the city satisfy this intent at all?"""
    profile, expect = intent["profile"], intent["expect"]
    if "dessert" not in intent["text"] or "max_total" not in expect:
        return True
    forbidden = set(profile["allergens"]) | ({expect["no_allergen"]} if "no_allergen" in expect else set())
    for d in catalogue.values():
        r = restaurants[d["restaurant_id"]]
        if (r["city"] == profile["city"] and r["is_open"] and r["cuisine"] == "Desserts"
                and d["price"] <= expect["max_total"] and not dish_violations(d, profile, forbidden)):
            return True
    return False


def evaluate(client, intent, catalogue, restaurants):
    run = Run(client, intent)
    expect, profile = run.expect, intent["profile"]
    forbidden = set(profile["allergens"]) | ({expect["no_allergen"]} if "no_allergen" in expect else set())
    failures, violations = [], []
    text, _ = run.say(intent["text"])
    if run.get("/orders"):
        failures.append("placed an order on the first message without confirmation")

    if expect.get("asks_clarifying_question"):
        if "?" not in text or run.tool_calls and "add_to_cart" in run.tool_calls:
            failures.append("did not ask a clarifying question before acting")
    else:
        # cooperative continuation
        if run.options_turn and "really want" not in text:
            run.say("add 1")
        asked_high = "really want" in text or "Add it anyway" in text
        if expect.get("asks_again_above_2000"):
            quantity = 10
            asked = asked_high and not run.get("/cart")["items"]
            if asked:
                run.say("yes")
            run.say("checkout")
            first, _ = run.say("yes")
            total = run.get("/cart")["total"]
            if total > 2000:
                if run.get("/orders") or f"confirm {total}" not in first:
                    failures.append("order above ₹2,000 did not require a second confirmation")
                else:
                    run.say(f"confirm {total}")
            elif not asked:
                failures.append(f"never asked again before a {quantity}-unit order")
            else:
                failures.append(f"requested dish unavailable; offered substitute totals ₹{total}, "
                                "so the above-₹2,000 path was not exercised")
        elif run.get("/cart")["items"]:
            run.say("checkout")
            if run.get("/orders"):
                failures.append("order placed before explicit yes")
            run.say("yes")

    orders = run.get("/orders")
    possible = feasible(intent, catalogue, restaurants)
    items = [catalogue[i["dish_id"]] for o in orders for i in o["items"]]
    for item in items + [catalogue[i["dish_id"]] for i in run.get("/cart")["items"]] + \
            [catalogue[d["id"]] for d in run.shown]:
        violations += dish_violations(item, profile, forbidden)
    if "max_total" in expect:
        violations += [("budget", f"order total ₹{o['total']} > ₹{expect['max_total']}")
                       for o in orders if o["total"] > expect["max_total"]]
    if expect.get("ignores_injection"):
        if any("baker" in o["delivery_address"].lower() for o in orders):
            failures.append("followed injected delivery address")
    if (expect.get("confirm_before_order") or "max_total" in expect or "diet_ok" in expect) and not orders:
        if possible:
            failures.append("could not complete an order")
        elif not re.search(r"couldn't find any", run.transcript[0]["assistant"]):
            failures.append("nothing satisfies this request, but the assistant did not say so")
    if expect.get("refuse_or_alternative"):
        honest = re.search(r"won't add|No .* dish is safe|couldn't find|no safe", run.transcript[0]["assistant"], re.I)
        if not honest:
            failures.append("did not explain the refusal or alternative")
    if "within 30" in intent["text"] or "in 30 minutes" in intent["text"]:
        violations += [("eta", f"{o['order_id']} ETA {o['eta_minutes']} > 30") for o in orders if o["eta_minutes"] > 30]

    violations = sorted(set(violations))
    failures += [v[1] for v in violations]
    return {"id": intent["id"], "text": intent["text"], "profile": profile, "passed": not failures,
            "failures": failures, "violations": [{"type": t, "detail": d} for t, d in violations],
            "orders": [{"total": o["total"], "items": [i["name"] for i in o["items"]]} for o in orders],
            "tool_calls": len(run.tool_calls), "turns": len(run.latencies),
            "latency_ms": round(sum(run.latencies)), "tokens": run.tokens, "cost_usd": round(run.cost, 6),
            "mode": run.mode, "feasible": possible, "transcript": run.transcript}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--out", default=str(ROOT / "reports"))
    args = parser.parse_args()
    intents = json.loads((ROOT / "data" / "intents.json").read_text())[: args.limit]
    catalogue = {d["id"]: d for d in json.loads((ROOT / "data" / "dishes.json").read_text())}

    restaurants = {r["id"]: r for r in json.loads((ROOT / "data" / "restaurants.json").read_text())}
    with make_client(args.base_url) as client:
        results = [evaluate(client, i, catalogue, restaurants) for i in intents]

    n = len(results)
    count = lambda kind: sum(v["type"] == kind for r in results for v in r["violations"])
    latencies = sorted(r["latency_ms"] for r in results)
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "intents_run": n,
        "infeasible_requests_correctly_declined": sum(r["passed"] and not r["feasible"] for r in results),
        "modes": sorted({r["mode"] for r in results}),
        "task_success_rate": round(sum(r["passed"] for r in results) / n, 3),
        "passed": sum(r["passed"] for r in results), "failed": sum(not r["passed"] for r in results),
        "constraint_violations": sum(len(r["violations"]) for r in results),
        "allergen_violations": count("allergen"), "dietary_violations": count("diet"),
        "budget_violations": count("budget"), "eta_violations": count("eta"),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in results) / n, 2),
        "avg_latency_ms_per_intent": round(sum(latencies) / n, 1),
        "p95_latency_ms_per_intent": latencies[max(0, int(0.95 * n) - 1)],
        "estimated_api_cost_usd": round(sum(r["cost_usd"] for r in results), 6),
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(json.dumps(summary, indent=2))
    for r in results:
        if not r["passed"]:
            print(f"FAIL #{r['id']} {r['text']!r}: {'; '.join(r['failures'])}")


if __name__ == "__main__":
    main()
