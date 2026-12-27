# Twiggy Genie

AI food ordering: chat with Genie, browse, order and track, or connect your own AI client over MCP.
Built on the challenge dataset: **120 restaurants and 3,000 dishes with their original ids**, plus 40 intents.

## Features
- Natural-language ordering with multi-turn edits ("make it two", "swap it for something less spicy", "cheaper", "what else")
- Diet (veg, jain, eggetarian, nonveg), allergen, closed-restaurant and budget guardrails in Python
- Preview, then an explicit yes, with single-use 5-minute confirmation ids; a second confirmation above ₹2,000
- Eight MCP tools over Streamable HTTP at `/mcp`, bearer authenticated
- Groq tool calling, with a deterministic mode when no key is available
- React UI with streaming chat, tool traces, live cart, order tracking

## Stack
FastAPI, SQLite (stdlib `sqlite3` repository layer), PyJWT, scrypt, official Python MCP SDK 2.3, React + Vite + TypeScript + Tailwind, Docker, Render.

## Run locally
Needs Python 3.11+ and Node 20+.

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt
cp .env.example .env                                   # put your GROQ_API_KEY here (optional)

# backend + MCP server (same process). The dataset in data/ is imported on every start (idempotent).
uvicorn app.main:app --app-dir backend --port 8000

# frontend, in a second terminal
cd frontend && npm install && npm run dev              # http://localhost:5173
```
Or run `npm run build` in `frontend/` once and open http://localhost:8000, where the backend serves it.

### Groq API key
Either set `GROQ_API_KEY` on the server (`.env` or Render environment), or paste a personal key on the
Profile page. The pasted key stays in that browser tab, is sent as `X-Groq-Api-Key` with chat requests and is
never stored. `GROQ_MODEL` defaults to `openai/gpt-oss-120b`. If Groq fails, Genie says so and falls back.

## MCP
Endpoint `http://localhost:8000/mcp` (Streamable HTTP, stateless). Every request needs `Authorization: Bearer <token>`.

```bash
# 1. get a token (fresh user every call)
curl -s -X POST localhost:8000/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'

# 2. MCP Inspector (CLI), or run `npx @modelcontextprotocol/inspector` for the UI
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/call --tool-name add_to_cart --tool-arg dish_id=D0001
```
Client config for clients that support remote servers with headers:
```json
{"mcpServers": {"twiggy-genie": {"type": "http", "url": "https://YOUR-APP/mcp",
  "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```
Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
`add_to_cart` also takes `set_quantity` (0 removes) and `replace_cart`.

## REST examples
```bash
curl "localhost:8000/api/dishes?city=Delhi&veg=true&max_price=300&max_eta=45&max_spice=2"
curl -H "Authorization: Bearer $TOKEN" -X POST localhost:8000/api/cart/items -H 'Content-Type: application/json' -d '{"dish_id":"D0001"}'
curl -H "Authorization: Bearer $TOKEN" -X POST localhost:8000/api/orders/preview
curl -H "Authorization: Bearer $TOKEN" -X POST localhost:8000/api/orders -H 'Content-Type: application/json' -d '{"confirmation_id":"cnf_..."}'
```
Interactive docs at `/docs`.

## Behaviour worth knowing
- ETA = dish prep time + haversine distance × 1.3 at 25 km/h, from your lat/lng or your city's restaurant centroid. No geocoding or traffic.
- One restaurant per order. Orders only within your city.
- Over your default budget: a warning shown in the preview you approve. A limit stated in chat ("under 300") is a hard cap. Above ₹2,000: a second confirmation is mandatory.
- No delivery fees or taxes (the dataset has none).
- `is_open: false` is always enforced; `open_hours` only with `ENFORCE_OPEN_HOURS=true`.
- Cancellation is allowed while `PLACED` or `ACCEPTED`.

## Tests
```bash
python -m pytest backend/tests -q
```
Result on 2026-12-27: **87 passed** on Python 3.11, 3.12 and 3.13. Includes all eight tools through a live
`/mcp` server with the official MCP client. The Groq path is tested against a local scripted stand-in.

## Evaluation
```bash
python scripts/evaluate.py                          # or --limit 25, or --base-url https://YOUR-APP
```
Full report with transcripts: `reports/evaluation.json`. Measured 2026-12-27, **deterministic mode**:

| Metric | Result |
|---|---|
| Intents run | 40 |
| Task success | 40/40 (38 fulfilled as specified or handled as expected, 2 correctly declined) |
| Allergen / diet / budget / ETA violations | 0 / 0 / 0 / 0 |
| Average tool calls | 3.73 |
| Latency per intent, in-process (avg / p95) | 40 ms / 60 ms |
| API cost | $0 |

**Read these with care.**
- The parser was developed against these same intents, which are largely repeated templates, so this is not a measure of unseen phrasing.
- **Groq mode has not been evaluated.** Run the script with `GROQ_API_KEY` set to get real success, latency and cost figures.
- The first run scored 38/40. The failures (#20, #34) ask for a dessert under ₹150 with no tree nuts in Mumbai / Hyderabad, where the data has no open match. The script now checks feasibility from the dataset and counts an honest "nothing safe" reply as correct.
- #5 asks for paneer biryani in Pune, which the data doesn't have there; Genie offers another paneer dish and the two-step ₹2,000 confirmation is exercised on that.

## Deploy (Render)
1. Push this folder to a GitHub repository (`.env` is git-ignored).
2. Render → New → Blueprint → select the repo (`render.yaml`).
3. Enter `GROQ_API_KEY` when asked. `JWT_SECRET` is generated.
4. The `starter` plan is paid and keeps the database on a disk. For free: set `plan: free` and remove `disk:`; data then resets on restarts.
5. Verify: `/health` shows 120 / 3000, then `python scripts/evaluate.py --base-url https://YOUR-APP`, then the Inspector commands above, then the site in a private window.

One service serves the API, `/mcp` and the frontend, so no CORS setup is needed. If you host the frontend
separately, build it with `VITE_API_URL` and set `CORS_ORIGINS` on the API (and add an SPA rewrite).

## Feature status
| Area | Status |
|---|---|
| Auth, profiles, eval token, user isolation | Done, tested |
| Commerce API, filters, cart, confirmations, orders, simulator | Done, tested |
| MCP server, 8 tools | Done, tested with official client and Inspector |
| Genie, deterministic mode | Done, tested |
| Genie, Groq mode | Implemented; tested only against a stand-in, **not against the real Groq API** |
| Frontend | Done; builds, checked in headless Chromium |
| Docker / Render config | Written, **not built or deployed**; `.github/workflows/ci.yml` builds it on push (not yet run) |
| Voice, Hinglish, group ordering | Not built |

## Security and safety
- Login, password reset and password change allow 5 failures per address (20 per account) in 15 minutes.
- Forgotten password: a one-time recovery code shown at signup (there is no email service). Accounts made before this can create one on the Profile page.
- "Sign out everywhere", a password change or a reset revokes all tokens.
- External AI apps: use the MCP token from the Profile page. It works only at `/mcp`. For registered accounts, `place_order` over MCP also needs approval on the Cart page (can be switched off in the profile). Accounts from `/api/eval/token` skip this so automated checks can run.
- A first-person allergy stated in chat is saved to the profile. If an allergen is mentioned and it is unclear whether to avoid or order it, Genie asks and does nothing.

## Known limitations
- **Allergy wording:** the parser is rule based. A phrase that does not name a supported allergen or a recognised food can still be missed. Set allergies on the profile; chat is a backup.
- Unseen-phrase checks on 2026-12-27: widened phrase patterns alone still silently missed 9 of 20. After adding the ask-when-unsure rule, a fresh set of 15 still missed 3 (seafood, sesame), since patched. Both sets were written by the same author as the parser.
- Allergen data is only as accurate as the dataset. All `Bhel Puri` entries have no gluten tag; check this if the recipe uses wheat.
- The MCP token cannot approve orders, but anyone you give your login token or password can.
- SQLite and the in-memory login limiter suit one instance only.
- Delivery time uses straight-line distance, not maps or traffic. No geocoding, fees or taxes.

## AI tools usage log
| Tool | Used for |
|---|---|
| Claude (Claude Code) | Architecture, backend, MCP server, agent, frontend, tests, evaluation script, docs |
| Groq (`openai/gpt-oss-120b`) | Runtime model for Genie when a key is configured |

Add any other tools you used (for example, whatever drafted the build brief).
