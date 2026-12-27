"""REST API."""
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import auth, catalog, commerce, db, geo, ratelimit
from .agent import service as genie
from .config import settings
from .safety import ALLERGENS, DIETS, CommerceError

router = APIRouter(prefix="/api")
Diet = Literal["veg", "nonveg", "jain", "eggetarian"]
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def current_user(authorization: str | None = Header(default=None)):
    return auth.user_from_header(authorization)


def optional_user(authorization: str | None = Header(default=None)):
    return auth.user_from_header(authorization) if authorization else None


class Register(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(pattern=EMAIL, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    address: str = Field(default="", max_length=300)
    city: str = "Bengaluru"
    diet: Diet = "nonveg"
    allergens: list[str] = []
    budget: int = Field(default=1000, ge=1, le=100000)


class Login(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = None
    diet: Diet | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, ge=1, le=100000)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    require_approval: bool | None = None


class EvalToken(BaseModel):
    diet: Diet
    allergens: list[str] = []
    city: str
    budget: int = Field(ge=1, le=100000)


@router.post("/auth/register", status_code=201)
def register(body: Register):
    data = body.model_dump()
    uid = auth.create_user(data.pop("email"), data.pop("password"), require_approval=1, **data)
    return {"token": auth.make_token(uid), "user": auth.public_profile(auth.get_user(uid)),
            "recovery_code": auth.new_recovery_code(uid)}


def _verified(email: str, secret: str, column: str, request: Request):
    """Rate-limited check of a password or recovery code. Same error for unknown email and wrong secret."""
    email, ip = email.strip().lower(), request.client.host if request.client else "?"
    ratelimit.check(email, ip)
    with db.read() as c:
        user = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not auth.verify_password(secret, user[column]):
        ratelimit.fail(email, ip)
        raise CommerceError("bad_credentials", "Wrong email or password." if column == "password_hash"
                            else "Wrong email or recovery code.", 401)
    ratelimit.succeed(email, ip)
    return user


@router.post("/auth/login")
def login(body: Login, request: Request):
    user = _verified(body.email, body.password, "password_hash", request)
    return {"token": auth.make_token(user["id"]), "user": auth.public_profile(user)}


class Reset(BaseModel):
    email: str
    recovery_code: str = Field(max_length=100)
    new_password: str = Field(min_length=8, max_length=128)


@router.post("/auth/reset")
def reset_password(body: Reset, request: Request):
    user = _verified(body.email, body.recovery_code.strip(), "recovery_hash", request)
    auth.set_password(user["id"], body.new_password)
    return {"token": auth.make_token(user["id"]), "recovery_code": auth.new_recovery_code(user["id"])}


class PasswordCheck(BaseModel):
    password: str = Field(max_length=128)


class PasswordChange(PasswordCheck):
    new_password: str = Field(min_length=8, max_length=128)


@router.post("/auth/password")
def change_password(body: PasswordChange, request: Request, user=Depends(current_user)):
    _verified(user["email"], body.password, "password_hash", request)
    auth.set_password(user["id"], body.new_password)
    return {"token": auth.make_token(user["id"])}


@router.post("/auth/recovery-code")
def recovery_code(body: PasswordCheck, request: Request, user=Depends(current_user)):
    _verified(user["email"], body.password, "password_hash", request)
    return {"recovery_code": auth.new_recovery_code(user["id"])}


@router.post("/auth/revoke")
def revoke(user=Depends(current_user)):
    """Sign out everywhere: every login and MCP token stops working."""
    auth.revoke_tokens(user["id"])
    return {"ok": True}


@router.post("/auth/mcp-token")
def mcp_token(user=Depends(current_user)):
    return {"token": auth.make_token(user["id"], scope="mcp")}


@router.get("/approvals")
def approvals(user=Depends(current_user)):
    return commerce.pending_approval(user)


@router.post("/approvals/{confirmation_id}")
def approve(confirmation_id: str, user=Depends(current_user)):
    commerce.approve(user, confirmation_id)
    return {"ok": True}


@router.post("/eval/token")
def eval_token(body: EvalToken):
    """Challenge contract: a fresh user per call, no registration, token usable on /mcp."""
    uid = auth.create_user(f"eval-{secrets.token_hex(12)}@eval.local", None, name="Evaluator",
                           **body.model_dump())
    return {"token": auth.make_token(uid)}


@router.get("/profile")
def profile(user=Depends(current_user)):
    return auth.public_profile(user)


@router.patch("/profile")
def edit_profile(body: ProfileUpdate, user=Depends(current_user)):
    changes = body.model_dump(exclude_unset=True)
    auth.update_user(user["id"], changes)
    if changes.get("allergens") is not None or changes.get("diet"):
        genie.reset(user)  # the chat must not keep enforcing something the user just removed
    return auth.public_profile(auth.get_user(user["id"]))


@router.get("/meta")
def meta():
    return {"cities": sorted(geo.city_centres()), "diets": DIETS, "allergens": ALLERGENS,
            "groq_configured": bool(settings.groq_api_key), "groq_model": settings.groq_model}


def filters(city: str | None = None, cuisine: str | None = None, q: str | None = None, veg: bool = False,
            max_price: int | None = None, min_rating: float | None = None, max_eta: int | None = None,
            min_spice: int | None = None, max_spice: int | None = None):
    return dict(city=city, cuisine=cuisine, query=q, veg_only=veg, max_price=max_price, min_rating=min_rating,
                max_eta=max_eta, min_spice=min_spice, max_spice=max_spice)


@router.get("/restaurants")
def restaurants(f=Depends(filters), limit: int = 120, open_only: bool = False, user=Depends(optional_user)):
    return catalog.search_restaurants(user, limit=max(1, min(limit, 120)), open_only=open_only, **f)


@router.get("/restaurants/{restaurant_id}")
def restaurant(restaurant_id: str):
    return catalog.restaurant_view(catalog.get_restaurant(restaurant_id))


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user=Depends(optional_user)):
    return catalog.get_menu(restaurant_id, user)


@router.get("/dishes")
def dishes(f=Depends(filters), restaurant_id: str | None = None, limit: int = 50, offset: int = 0,
           user=Depends(optional_user)):
    found = catalog.search_dishes(user, restaurant_id=restaurant_id, open_only=False, **f)
    limit, offset = max(1, min(limit, 200)), max(0, offset)
    return {"total": len(found), "items": found[offset:offset + limit]}


class CartAdd(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    replace_cart: bool = False


class CartSet(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PlaceOrder(BaseModel):
    confirmation_id: str = ""
    acknowledge_high_value: bool = False


@router.post("/cart/items")
def cart_add(body: CartAdd, user=Depends(current_user)):
    return commerce.add_to_cart(user, body.dish_id, body.quantity, replace_cart=body.replace_cart)


@router.get("/cart")
def cart_view(user=Depends(current_user)):
    return commerce.view_cart(user)


@router.patch("/cart/items/{dish_id}")
def cart_set(dish_id: str, body: CartSet, user=Depends(current_user)):
    if not any(i["dish_id"] == dish_id.upper() for i in commerce.view_cart(user)["items"]):
        raise CommerceError("not_found", "That dish is not in your cart.", 404)
    return commerce.add_to_cart(user, dish_id, body.quantity, set_quantity=True)


@router.delete("/cart/items/{dish_id}")
def cart_delete(dish_id: str, user=Depends(current_user)):
    return commerce.remove_from_cart(user, dish_id)


@router.post("/orders/preview")
def order_preview(user=Depends(current_user)):
    return commerce.preview_order(user)


@router.post("/orders", status_code=201)
def order_place(body: PlaceOrder, user=Depends(current_user)):
    return commerce.place_order(user, body.confirmation_id, acknowledge_high_value=body.acknowledge_high_value)


@router.get("/orders")
def orders(user=Depends(current_user)):
    return commerce.list_orders(user)


@router.get("/orders/{order_id}")
def order(order_id: str, user=Depends(current_user)):
    return commerce.track_order(user, order_id)


@router.post("/orders/{order_id}/cancel")
def order_cancel(order_id: str, user=Depends(current_user)):
    return commerce.cancel_order(user, order_id)


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@router.post("/chat")
def chat(body: ChatMessage, user=Depends(current_user),
         x_groq_api_key: str | None = Header(default=None)):
    """Server-sent events. A user-supplied Groq key is used for this request only, never stored."""
    return StreamingResponse(genie.stream(user, body.message, x_groq_api_key), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/chat")
def chat_reset(user=Depends(current_user)):
    genie.reset(user)
    return {"ok": True}
