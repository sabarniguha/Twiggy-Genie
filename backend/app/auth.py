"""Password hashing (scrypt), JWTs and user records."""
import hashlib
import hmac
import json
import secrets
import time

import jwt

from . import db, geo
from .config import settings
from .safety import DIETS, CommerceError, normalize_allergens


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(candidate.hex(), digest)


def make_token(user_id: int, scope: str = "app") -> str:
    """scope "app" is a full login; scope "mcp" works only at /mcp, so an AI client cannot approve its own order."""
    now = int(time.time())
    claims = {"sub": str(user_id), "iat": now, "exp": now + settings.jwt_ttl_hours * 3600,
              "v": get_user(user_id)["token_version"], "scope": scope}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def user_from_header(authorization: str | None, *, mcp: bool = False):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise CommerceError("unauthorized", "Missing bearer token.", 401)
    try:
        claims = jwt.decode(authorization[7:].strip(), settings.jwt_secret, algorithms=["HS256"],
                            options={"require": ["sub", "exp"]})
        user = get_user(int(claims["sub"]))
    except (jwt.PyJWTError, ValueError):
        claims, user = {}, None
    allowed = ("app", "mcp") if mcp else ("app",)
    if user is None or claims.get("v", 0) != user["token_version"] or claims.get("scope", "app") not in allowed:
        raise CommerceError("unauthorized", "Invalid or expired token.", 401)
    return user


def revoke_tokens(user_id: int) -> None:
    with db.tx() as c:
        c.execute("UPDATE users SET token_version=token_version+1 WHERE id=?", (user_id,))


def new_recovery_code(user_id: int) -> str:
    """Password reset without an email service: shown once, stored only as a hash."""
    code = secrets.token_urlsafe(12)
    with db.tx() as c:
        c.execute("UPDATE users SET recovery_hash=? WHERE id=?", (hash_password(code), user_id))
    return code


def set_password(user_id: int, password: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE users SET password_hash=?, token_version=token_version+1 WHERE id=?",
                  (hash_password(password), user_id))


def get_user(user_id: int):
    with db.read() as c:
        return c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def _profile_fields(data: dict) -> dict:
    out = {}
    if data.get("diet") is not None:
        if data["diet"] not in DIETS:
            raise CommerceError("invalid_diet", f"Diet must be one of {', '.join(DIETS)}.", 422)
        out["diet"] = data["diet"]
    if data.get("allergens") is not None:
        out["allergens"] = json.dumps(normalize_allergens(data["allergens"]))
    if data.get("city") is not None:
        out["city"] = geo.normalize_city(data["city"])
    for key in ("name", "address", "budget", "lat", "lng", "require_approval"):
        if key in data and data[key] is not None:
            out[key] = data[key]
    return out


def create_user(email: str, password: str | None, **profile) -> int:
    fields = {"name": "Guest", "address": "", "city": "Bengaluru", "diet": "nonveg",
              "allergens": "[]", "budget": 1000, "lat": None, "lng": None}
    fields.update(_profile_fields(profile))
    fields.update(email=email.strip().lower(), created_at=time.time(),
                  password_hash=hash_password(password) if password else "!")
    columns = ",".join(fields)
    marks = ",".join("?" * len(fields))
    with db.tx() as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (fields["email"],)).fetchone():
            raise CommerceError("email_taken", "That email is already registered.", 409)
        return c.execute(f"INSERT INTO users({columns}) VALUES({marks})", list(fields.values())).lastrowid


def update_user(user_id: int, data: dict) -> None:
    fields = _profile_fields(data)
    if "city" in fields and "lat" not in fields:
        fields.update(lat=None, lng=None)  # a new city invalidates old coordinates
    if not fields:
        return
    with db.tx() as c:
        sets = ",".join(f"{k}=?" for k in fields)
        # Any profile change bumps cart_version so outstanding confirmations become stale.
        c.execute(f"UPDATE users SET {sets}, cart_version=cart_version+1 WHERE id=?",
                  [*fields.values(), user_id])


def public_profile(user) -> dict:
    return {"id": user["id"], "name": user["name"], "email": user["email"], "address": user["address"],
            "city": user["city"], "diet": user["diet"], "allergens": json.loads(user["allergens"]),
            "budget": user["budget"], "require_approval": bool(user["require_approval"])}
