# Architecture

```mermaid
flowchart LR
  UI[React app] -->|REST + SSE, JWT| API
  MCPC[MCP client] -->|Streamable HTTP, JWT| MCP
  subgraph One FastAPI process
    API[REST api.py] --> C
    API --> G[Genie agent]
    MCP[/mcp mcp_server.py/] --> T[8 tools tools.py]
    G --> T
    G -.tool calling.-> Groq[(Groq API)]
    T --> C[catalog.py + commerce.py]
    C --> S[safety.py guardrails]
    SIM[status simulator] --> DB
    C --> DB[(SQLite)]
  end
```

## Database
| Table | Key columns |
|---|---|
| restaurants | id (R001), city, cuisine, lat, lng, rating, open_hours, is_open, description |
| dishes | id (D0001), restaurant_id, veg_type, jain_friendly, spice_level, allergens (JSON), price, prep_minutes |
| users | id, email (unique), password_hash (scrypt), address, city, diet, allergens, budget, cart_version, token_version, require_approval, recovery_hash |
| cart_items | (user_id, dish_id), quantity |
| confirmations | id, user_id, cart_hash, total, expires_at, used_at, approved_at |
| orders | id, user_id, restaurant_id, total, status, address, confirmation_id (unique) |
| order_items | order_id, dish_id, name, price, quantity |
| chat_sessions | user_id, state (constraints, shown options, pending question, history) |

## Authentication
Register, login or `/api/eval/token` issue an HS256 JWT (`sub` = user id, `exp`). REST reads it through a
dependency. `/mcp` is wrapped by middleware that rejects a missing or bad token with 401 before the SDK sees the
request, and each tool resolves the user again from the request header. The user id never comes from a tool
argument, and every query is scoped by it.

Tokens carry a version (bumped to revoke) and a scope. `app` tokens work everywhere; `mcp` tokens work only at
`/mcp`, so an external AI cannot call the approval route. When `require_approval` is set, the MCP `place_order`
refuses until the person approves that confirmation in the app. Failed password checks are rate limited.

## MCP request flow
```mermaid
sequenceDiagram
  Client->>Middleware: POST /mcp + Bearer
  Middleware->>SDK: valid token only
  SDK->>Tool: typed arguments (Pydantic)
  Tool->>Commerce: user from header
  Commerce->>Commerce: guardrails
  Commerce-->>Client: structured output, or isError with a code
```

## Agent flow
```mermaid
flowchart TD
  M[User message] --> P[Parse stated constraints: allergies only tighten]
  P --> U{Allergen mentioned but unclear?}
  U -- yes --> Z[Ask, call no tools]
  U -- no --> Q{Answering a pending yes/no?}
  Q -- yes --> X[Code calls place_order or add_to_cart]
  Q -- no --> K{Groq key?}
  K -- yes --> L[LLM tool loop, max 6 steps, policy-filtered]
  K -- no or failed --> R[Deterministic rules]
  L --> T[Shared tools]
  R --> T
  T --> E[SSE: tool trace, dishes, cart, preview, text]
```
Both modes call the same eight functions that MCP exposes. In LLM mode `place_order` is always refused: only the
app places orders, when the message right after a preview is an explicit yes. "ok" or "sure" alone do not count.

## Order confirmation security
1. `preview_order` validates the cart and stores a 192-bit random id bound to the user, with a SHA-256 of items,
   quantities, prices, address, city, diet, allergens and cart version, expiring in 5 minutes.
2. `place_order` runs in one `BEGIN IMMEDIATE` transaction: ownership, unused, unexpired, hash unchanged,
   safety and availability rechecked, above ₹2,000 acknowledgement, then
   `UPDATE ... WHERE used_at IS NULL` and the order insert. `orders.confirmation_id` is also unique.
3. Unknown and other users' ids return the same error. A test fires 8 concurrent placements and gets one order.

## Guardrails
| Rule | Where |
|---|---|
| Diet and allergens | `safety.violations`, on search, menu, add, preview, place |
| Unknown allergen names | Rejected (422); Genie says it cannot filter for them |
| Egg dishes | `veg_type == egg` counts as the egg allergen |
| Closed / out of city | `commerce._check_dish` |
| ₹2,000 | `commerce.place_order`; stated chat budget in `agent/session.py` |
| Prompt injection | No tool can change address or restrictions; model never receives descriptions from search or menu; displayed text is sanitised; `place_order` is not available to the model |

The dataset is stored unmodified; sanitising happens on output. The sanitiser is pattern based and is only
defence in depth.

## Trade-offs
- **SQLite + plain SQL**: little to explain, real transactions; single instance only.
- **One process** for API, MCP and UI: one deploy, no CORS; they scale together.
- **Stateless MCP**: survives restarts and proxies; no server-initiated messages.
- **Rules fallback**: predictable and free, but understands a limited range of phrasing.
- **Lazy + background status**: status is derived from elapsed time, so restarts don't stall orders.
- **Over-budget is a warning, not a block**: the user sees it before saying yes; only ₹2,000 and limits stated in chat block.
