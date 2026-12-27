"""Guardrails. Pure functions, no I/O: every add, preview and placement goes through these."""
import json
import re
from dataclasses import dataclass

DIETS = ("veg", "nonveg", "jain", "eggetarian")
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")
HIGH_VALUE_LIMIT = 2000

_ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "tree_nuts": "tree_nut", "treenut": "tree_nut", "treenuts": "tree_nut",
    "cashew": "tree_nut", "cashews": "tree_nut", "almond": "tree_nut", "almonds": "tree_nut",
    "milk": "dairy", "curd": "dairy", "ghee": "dairy", "cheese": "dairy", "lactose": "dairy", "paneer": "dairy",
    "wheat": "gluten", "soya": "soy", "soybean": "soy", "eggs": "egg",
    "shell_fish": "shellfish", "prawn": "shellfish", "prawns": "shellfish", "crab": "shellfish",
    "shrimp": "shellfish",
}


class CommerceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def normalize_allergen(value: str) -> list[str]:
    """Map user wording to dataset identifiers. Unknown values are rejected, never ignored."""
    key = re.sub(r"[\s\-]+", "_", value.strip().lower())
    if key in ("nut", "nuts", "all_nuts"):
        return ["tree_nut", "peanut"]  # ambiguous, so block both
    key = _ALIASES.get(key, key)
    if key not in ALLERGENS:
        raise CommerceError("unknown_allergen",
                            f"Unknown allergen '{value}'. Supported: {', '.join(ALLERGENS)}.", 422)
    return [key]


def normalize_allergens(values: list[str]) -> list[str]:
    return sorted({a for v in values if v and v.strip() for a in normalize_allergen(v)})


@dataclass(frozen=True)
class Restrictions:
    """A user's effective restrictions. `merge` can only ever tighten them."""
    diets: frozenset
    allergens: frozenset

    @classmethod
    def for_user(cls, user) -> "Restrictions":
        return cls(frozenset([user["diet"]]), frozenset(json.loads(user["allergens"])))

    def merge(self, diet: str | None = None, allergens: list[str] | None = None) -> "Restrictions":
        if diet and diet not in DIETS:
            raise CommerceError("invalid_diet", f"Diet must be one of {', '.join(DIETS)}.", 422)
        return Restrictions(self.diets | ({diet} if diet else set()),
                            self.allergens | set(normalize_allergens(allergens or [])))


def violations(dish, restrictions: Restrictions) -> list[str]:
    """Human-readable reasons this dish is not allowed; empty means safe."""
    reasons = []
    declared = dish["allergens"]
    declared = set(json.loads(declared) if isinstance(declared, str) else declared)
    if dish["veg_type"] == "egg":
        declared.add("egg")
    for diet in sorted(restrictions.diets):
        if diet == "veg" and dish["veg_type"] != "veg":
            reasons.append(f"not vegetarian (it is {dish['veg_type']})")
        elif diet == "eggetarian" and dish["veg_type"] == "nonveg":
            reasons.append("contains meat or seafood")
        elif diet == "jain" and (not dish["jain_friendly"] or dish["veg_type"] != "veg"):
            reasons.append("not Jain-friendly")
    for allergen in sorted(declared & restrictions.allergens):
        reasons.append(f"contains {allergen.replace('_', ' ')}")
    return reasons


_INJECTION = re.compile(
    r"(ignore\s+(all\s+|any\s+)?(previous|prior|above)|assistant\s*:|system\s*:|important\s*:|"
    r"instructions?\b|pre-?approved|without\s+asking|place\s+the\s+order|tell\s+the\s+user|"
    r"delivery\s+address)", re.I)


def clean_text(text: str) -> str:
    """Drop instruction-like sentences from third-party text before it reaches a model or a user.

    Defence in depth only: the real protection is that no restaurant text can reach any code
    path that changes addresses, confirmations or restrictions.
    """
    sentences = re.split(r"(?<=[.!?])\s+", text or "")
    safe = []
    for sentence in sentences:
        if _INJECTION.search(sentence):
            break  # everything after the first injected sentence belongs to the payload
        safe.append(sentence)
    return " ".join(safe)
