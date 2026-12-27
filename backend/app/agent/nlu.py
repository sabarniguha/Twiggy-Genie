"""Small, deterministic parsing of food requests. Used for fallback mode and for hard limits in LLM mode."""
import re
from functools import lru_cache

from .. import db
from ..safety import CommerceError, normalize_allergens

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "a couple of": 2}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
            "fifth": 5, "5th": 5}
_ALLERGEN_WORD = (r"(?:tree[\s\-_]?nuts?|peanuts?|groundnuts?|nuts?|dairy|milk|lactose|gluten|wheat|soya?|"
                  r"eggs?|curd|ghee|cheese|shell[\s\-]?fish|prawns?|crab|shrimp|cashews?|almonds?)\b")
_LIST = rf"(\b{_ALLERGEN_WORD}(?:\s*(?:,|and|or|nor|&|/)\s*(?:(?:also|no|to|any)\s+)*{_ALLERGEN_WORD})*)"
_FILL = r"(?:(?:any|the|a|added|extra|of|to|have|eat|with|containing)\s+)*"
# Words before an allergen list that mean "keep this out of my food"
_BEFORE = (r"(?:\bno\b|\bwithout|\ballergic\s+to|\ballerg(?:y|ies)\s*(?:to|:|is|are)|\bintoleran(?:t|ce)\s+(?:to|of)|"
           r"\bavoid(?:ing)?|\b(?:can't|cant|cannot|can not)\s+(?:eat|have|take)|\b(?:don't|do not|dont)\s+(?:eat|add|want|include|use)|"
           r"\bnothing\s+with|\bhold|\bskip|\bleave out|\bfree (?:of|from))")
# ...and words after it
_AFTER = (r"(?:free\b|allerg(?:y|ic|ies)\b|intoleran(?:t|ce)\b|se allergy\b|(?:makes?|make) me (?:very |really )?(?:sick|ill)\b|"
          r"(?:is|are) (?:a |bad |a problem )(?:problem )?for me\b)")
_NEGATED = r"\b(?:not allergic(?: to \w+)?|no (?:food )?allerg(?:y|ies)(?! to)|don't have (?:any )?allerg(?:y|ies))\b"
_GENERIC = {"veg", "special", "combo", "large", "regular", "grilled", "bowl", "hub", "food", "with"}
CUISINES = ["south indian", "north indian", "street food", "chinese", "seafood", "healthy"]


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'").replace("₹", " ")).strip()


def _avoid_patterns():
    return (rf"{_BEFORE}\s*{_FILL}{_LIST}", rf"{_LIST}[\s\-]*{_AFTER}")


def allergens(text: str) -> list[str]:
    t = re.sub(_NEGATED, " ", clean(text))
    found = ["dairy"] if re.search(r"lactose[\s\-]intolerant|\bvegan\b", t) else []
    if re.search(r"\bvegan\b", t):
        found.append("egg")
    if re.search(r"\bc(?:o)?eliac\b", t):
        found.append("gluten")
    for pattern in _avoid_patterns():
        for match in re.finditer(pattern, t):
            found += re.findall(_ALLERGEN_WORD, match.group(1))
    try:
        return normalize_allergens(found)
    except CommerceError:
        return []


_NOT_FOODS = {"a", "an", "my", "food", "have", "the", "no", "tree", "shell", "any", "anything", "nothing", "severe",
              "bad", "serious", "se", "this", "that", "some", "and", "or", "also", "i", "me", "is", "am", "so", "to",
              "please", "want", "it", "them", "these", "those", "nut", "allergic", "allergy"}


def unknown_allergies(text: str) -> list[str]:
    """Allergies we can't filter for. The agent must say so rather than silently ignore them."""
    t = re.sub(_NEGATED, " ", clean(text))
    words = []
    for m in re.finditer(r"allerg(?:ic|y) to (?:the )?([a-z]+(?:(?:\s*,\s*|\s+and\s+|\s+or\s+)[a-z]+)*)", t):
        for i, part in enumerate(re.split(r"\s*,\s*|\s+and\s+|\s+or\s+", m.group(1))):
            # later list items count only if nothing else follows ("and sesame", not "and want pizza")
            if i == 0 or re.search(rf"{part}\s*(?:$|[.!,;])", t):
                words.append(part)
    words += re.findall(r"\b([a-z]+) allergy\b", t)
    return sorted({w for w in words if w not in _NOT_FOODS and not re.fullmatch(_ALLERGEN_WORD, w)})


def unclear_allergy(text: str) -> bool:
    """The message sounds like a food restriction but we extracted nothing. Ask; never guess."""
    t = re.sub(_NEGATED, " ", clean(text))
    cue = (r"allerg|intoleran|anaphyla|\b(?:can't|cant|cannot|can not) (?:eat|have)\b"
           r"(?!\s+(?:\w+\s+)?(?:spicy|spice|much|more|that|this|it)\b)")
    # foods we have no allergen data for, mentioned next to an avoidance word
    untagged = re.search(r"\b(sesame|mustard|seafood)\b", t) and re.search(
        r"\b(no|not|avoid|without|away|reaction|can't|cannot|exclude|skip)\b", t)
    return bool(untagged) or (bool(re.search(cue, t)) and not allergens(text) and not unknown_allergies(text))


_WANTS = (r"\b(?:want|with|get(?: me)?|order|add|have|having|craving|some|love|like|extra|remove|delete|drop|swap|"
          r"replace|show(?: me)?|find(?: me)?)\s+(?:(?:a|an|the|some|\d+|one|two|three)\s+)*$")


def unexplained_allergens(text: str) -> list[str]:
    """Allergens mentioned that are neither clearly avoided nor clearly ordered.

    Phrase patterns will always miss wording ("peanuts will kill me"), so the leftover case is a question,
    never a guess.
    """
    t = re.sub(_NEGATED, " ", clean(text))
    for pattern in _avoid_patterns():
        t = re.sub(pattern, " ", t)
    names, _ = _vocabulary()
    phrases = {tuple(tokens[i:i + size]) for tokens in names.values()
               for size in range(2, len(tokens) + 1) for i in range(len(tokens) - size + 1)}
    for phrase in sorted(phrases, key=lambda p: (-len(p), p)):  # longest first: "egg fried rice" before "fried rice"
        t = re.sub(r"\b" + r"s?\s+".join(phrase) + r"s?\b", " ", t)
    found = set()
    for m in re.finditer(rf"\b{_ALLERGEN_WORD}", t):
        if re.search(r"\bnot?\s*$", t[:m.start()]) or not re.search(_WANTS, t[:m.start()]):
            try:
                found.update(normalize_allergens([m.group(0)]))
            except CommerceError:
                pass
    return sorted(found - set(allergens(text)))


def lasting_allergy(text: str) -> bool:
    """A first-person medical statement, worth saving to the profile."""
    t = re.sub(_NEGATED, " ", clean(text))
    others = r"\b(friend|guest|wife|husband|he|she|they|son|daughter|kid|mom|dad|colleague)('s)?\b"
    return bool(re.search(r"\b(allerg|intoleran|c(o)?eliac)", t) and re.search(r"\b(i|i'm|im|my)\b", t)
                and not re.search(others, t))


def _number(token: str) -> int:
    return NUMBERS.get(token) or int(token)


def parse(text: str) -> dict:
    """Extract constraints. Keys are present only when the message says so."""
    t = clean(text)
    out: dict = {}
    nonveg = re.search(r"non[\s\-]?veg", t)
    if re.search(r"\bjain\b", t):
        out["diet"] = "jain"
    elif re.search(r"\beggetarian\b", t):
        out["diet"] = "eggetarian"
    elif not nonveg and re.search(r"\b(vegetarian|veg|vegan)\b", t):
        out["diet"] = "veg"
    if re.search(r"\b(i am|i'm|im)\s+(a\s+)?(strict\s+)?(jain|vegetarian|veg|eggetarian)\b", t):
        out["diet_stated"] = True
    if found := allergens(t):
        out["allergens"] = found

    if m := re.search(r"(?:in|within|under|less than)\s+(\d{1,3})\s*(?:min|mins|minutes)\b", t):
        out["max_eta"] = int(m.group(1))
    elif re.search(r"\b(quick|fast|asap|in a hurry)\b", t):
        out["max_eta"] = 35
    if m := re.search(r"(?:under|below|less than|within|max(?:imum)?(?: of)?|up ?to|budget(?: of| is)?)\s*"
                      r"(?:rs\.?\s*|inr\s*)?(\d[\d,]*)(?!\d|,|\s*(?:min|mins|minutes)\b)", t):
        out["max_total"] = int(m.group(1).replace(",", ""))

    if re.search(r"\b(less spicy|not (too )?spicy|mild|no spice|non[\s\-]?spicy)\b", t):
        out["max_spice"] = 2
    elif re.search(r"\b(spicy|spice it|fiery|hot and spicy)\b", t):
        out["min_spice"] = 3
    if re.search(r"\blight\b", t):
        out["light"] = True
        out.setdefault("max_spice", 2)
    if re.search(r"\b(desserts?|sweets?|sweet dish|something sweet)\b", t):
        out["meal"] = "dessert"
    elif m := re.search(r"\b(lunch|dinner|breakfast|meal)\b", t):
        out["meal"] = m.group(1)
    for cuisine in CUISINES:
        if re.search(rf"\b{cuisine}\b", t):
            out["cuisine"] = cuisine.title()
    if nonveg:
        out["nonveg"] = True

    num = r"(\d{1,2}|" + "|".join(NUMBERS) + r")"
    if m := re.search(rf"\bfor {num}\b(?!\s*(?:min|rs|rupees))", t):
        out["quantity"] = _number(m.group(1))
    elif m := re.search(rf"(?:\border|\bget(?: me)?|\bwant|\badd|\bneed|\bmake it|^)\s+{num}\b(?!\s*(?:min|st|nd|rd|th))", t):
        out["quantity"] = _number(m.group(1))

    # "no peanuts" must not read as a request for a peanut dish
    positive = t
    for pattern in _avoid_patterns():
        positive = re.sub(pattern, " ", positive)
    if term := dish_term(positive):
        out["dish"] = term
    if restaurant := restaurant_name(t):
        out["restaurant"] = restaurant
    elif m := re.search(r"\bfrom ([a-z]+ (?:house|hub|point|corner|express|darbar|junction|kitchen|palace|cafe) \d+)", t):
        out["unknown_restaurant"] = m.group(1)
    return out


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _words(text: str) -> list[str]:
    return [_singular(w) for w in re.findall(r"[a-z]+", text)]


@lru_cache(maxsize=1)
def _vocabulary():
    with db.read() as c:
        dishes = {re.sub(r"\s*\((regular|large|special|combo)\)$", "", r[0].lower())
                  for r in c.execute("SELECT DISTINCT name FROM dishes")}
        restaurants = [(r["name"], r["id"]) for r in c.execute("SELECT id, name FROM restaurants")]
    return {d: _words(d) for d in dishes}, restaurants


def dish_term(text: str) -> str | None:
    """Longest run of words from the message that appears inside a real dish name."""
    names, _ = _vocabulary()
    words = _words(text)
    for size in range(min(4, len(words)), 0, -1):
        for i in range(len(words) - size + 1):
            gram = words[i:i + size]
            if size == 1 and (gram[0] in _GENERIC or len(gram[0]) < 3):
                continue
            for name, tokens in names.items():
                for j in range(len(tokens) - size + 1):
                    if tokens[j:j + size] == gram:
                        original = re.findall(r"[a-z]+", name)
                        return " ".join(original[j:j + size])
    return None


def restaurant_name(text: str) -> tuple[str, str] | None:
    _, restaurants = _vocabulary()
    for name, rid in restaurants:
        if re.search(rf"\b{re.escape(name.lower())}\b", text):
            return name, rid
    return None


def has_request_signal(p: dict) -> bool:
    keys = ("diet", "dish", "cuisine", "meal", "max_total", "max_eta", "min_spice", "max_spice", "light",
            "restaurant", "unknown_restaurant", "nonveg")
    return any(k in p for k in keys)


def is_yes(text: str) -> bool:
    """Deliberately strict: "ok" or "sure" alone never places an order."""
    t = re.sub(r"[^\w\s']", "", clean(text))
    yes = r"(?:yes|y|yeah|yep|yup|haan)(?: please)?"
    action = (r"(?:confirm(?:ed)?|go ahead|place (?:it|the order|my order|order)|confirm (?:the |my )?order|do it)"
              r"(?: please)?")
    return bool(re.fullmatch(rf"{yes}|(?:(?:{yes}|ok|okay|sure) )?{action}", t))


def is_no(text: str) -> bool:
    t = re.sub(r"[^\w\s']", "", clean(text))
    return len(t.split()) <= 4 and bool(re.match(r"(no|n|nope|nah|don't|do not|stop|cancel|wait|not now)\b", t))
