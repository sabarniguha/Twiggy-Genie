# Twiggy Genie

**Live app:** https://twiggy-genie-xos7.onrender.com

Order food by chatting. Tell Genie what you want, check the preview, say yes, and track the order.

It uses the challenge data: **120 restaurants, 3,000 dishes, 6 cities** (Bengaluru, Mumbai, Delhi, Hyderabad,
Chennai, Pune) and 40 sample requests. Orders and delivery are simulated. No real food or money is involved.

## Contents
1. [What it does](#what-it-does)
2. [How it works](#how-it-works)
3. [Run it on your computer](#run-it-on-your-computer)
4. [Use the app](#use-the-app)
5. [Settings](#settings)
6. [Connect an AI app (MCP)](#connect-an-ai-app-mcp)
7. [REST API](#rest-api)
8. [Safety and security](#safety-and-security)
9. [Tests and results](#tests-and-results)
10. [Deploy on Render](#deploy-on-render)
11. [Problems and fixes](#problems-and-fixes)
12. [Limitations](#limitations)

## What it does
- Chat ordering, with follow-ups such as "add 1", "what else", "cheaper" or "swap it for something less spicy".
- Browse restaurants and menus, and filter by city, price, rating, spice and delivery time.
- Respects diet (veg, jain, eggetarian, nonveg), allergies, closed restaurants and budgets.
- Always shows a preview and waits for a clear yes before ordering.
- Order tracking and cancellation.
- Accounts with password reset and "sign out everywhere".
- Works with outside AI apps through MCP (a standard way for AI apps to use tools).

## How it works
- **One server** (Python, FastAPI) runs the API, the MCP server and the website.
- **Database:** SQLite, a single file. The food data is loaded on every start.
- **Website:** React, TypeScript and Tailwind.
- **Genie has two modes.** With a Groq key, an AI model reads your message. Without one, built-in rules do.
- **The server enforces the rules, not the AI.** Diet, allergies and order confirmation are checked in code.
  The AI model cannot place an order by itself.

More detail and diagrams are in [ARCHITECTURE.md](ARCHITECTURE.md).

| Folder | What is in it |
|---|---|
| `backend/app/` | Server: accounts, cart, orders, safety rules, MCP, Genie (`agent/`) |
| `backend/tests/` | Automated tests |
| `frontend/` | Website |
| `data/` | Challenge dataset |
| `scripts/evaluate.py` | Runs the sample requests and scores them |
| `reports/` | Latest evaluation report |

## Run it on your computer
You need **Python 3.11 or newer** and **Node 20 or newer**. Run these from the project folder.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env

cd frontend
npm install
npm run build
cd ..

uvicorn app.main:app --app-dir backend --port 8000
```

Open **http://localhost:8000**.

**Groq key (optional).** Get one at https://console.groq.com/keys. Put it in `.env` as `GROQ_API_KEY=...`
and restart. You can also paste a key on the Profile page. That key stays in your browser tab and is not saved
on the server.

**Changing the website?** Keep the server running, then run `npm run dev` in `frontend/` and open
http://localhost:5173.

## Use the app
1. **Sign up.** Choose your city, diet, allergies and budget.
2. **Save the recovery code.** It is shown once and is the only way to reset a forgotten password.
3. **Open Genie** and type a request.
4. **Reply `add 1`** to pick the first dish.
5. **Type `checkout`**, read the preview, then reply `yes`.
6. **Type `track my order`**, or open the Orders page.

Messages to try:

| You type | What happens |
|---|---|
| `Something spicy under 300, no peanuts` | Shows safe picks |
| `I want dinner in 35 minutes` | Filters by delivery time |
| `what else` / `cheaper` | Shows other or cheaper picks |
| `show cart` / `checkout` | Shows the cart or the order preview |
| `cancel my order` | Cancels, if the order is not yet being prepared |

Rules that may surprise you:
- A limit typed in chat ("under 300") is a **hard cap**. "make it two" is refused if it goes over. Type `budget 1000` to raise it.
- Going over your **profile** budget only shows a warning.
- Orders above ₹2,000 need a second confirmation.
- One order comes from **one restaurant**, in your city.
- `ok` or `sure` alone does not place an order.
- A preview expires after 5 minutes.

## Settings
Set these in `.env` on your computer, or in Render's Environment tab. All are optional.

| Name | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | empty | Turns on the AI model |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Which model to use |
| `GROQ_BASE_URL` | Groq's address | Where model requests go |
| `GROQ_PRICE_IN_PER_M`, `GROQ_PRICE_OUT_PER_M` | 0.33, 0.71 | US dollars per million tokens, for the cost estimate only |
| `JWT_SECRET` | generated | Signs login tokens |
| `JWT_TTL_HOURS` | 72 | How long a login lasts |
| `DB_PATH` | `var/twiggy.db` | Database file |
| `DATA_DIR` | `data` | Dataset folder |
| `CONFIRMATION_TTL_SECONDS` | 300 | How long a preview stays valid |
| `ORDER_STEP_SECONDS` | 30 | Time between order status changes |
| `ENFORCE_OPEN_HOURS` | false | Also block orders outside opening hours (IST) |
| `CORS_ORIGINS` | `http://localhost:5173` | Only needed if the website is hosted separately |
| `VITE_API_URL` | empty | Set when building a separately hosted website |

## Connect an AI app (MCP)
Address: `http://localhost:8000/mcp` (on Render: `https://YOUR-APP.onrender.com/mcp`).
Every request needs `Authorization: Bearer <token>`.

**Get a token** in one of two ways:
- Signed-up users: **Profile → Copy MCP token**. Orders then need your approval on the Cart page before the AI
  app can place them. You can turn this off in your profile.
- Automated checks: create a test user. These skip the approval step.

```bash
curl -s -X POST localhost:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

**Try it with MCP Inspector:**
```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
```

**App settings (for apps that accept headers):**
```json
{"mcpServers": {"twiggy-genie": {"type": "http", "url": "https://YOUR-APP.onrender.com/mcp",
  "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

| Tool | What it does |
|---|---|
| `search_restaurants` | Find restaurants and dishes |
| `get_menu` | Show one restaurant's safe dishes |
| `add_to_cart` | Add a dish. `set_quantity` changes it (0 removes). `replace_cart` starts over |
| `view_cart` | Show the cart |
| `preview_order` | Check the order and get a confirmation id |
| `place_order` | Place the previewed order |
| `track_order` | Show order status |
| `cancel_order` | Cancel, if still allowed |

## REST API
The full interactive list is at `/docs` on the running server.

| Area | Addresses |
|---|---|
| Accounts | `POST /api/auth/register`, `login`, `reset`, `password`, `recovery-code`, `revoke`, `mcp-token` |
| Profile | `GET`, `PATCH /api/profile` |
| Food | `GET /api/restaurants`, `/api/restaurants/{id}`, `/api/restaurants/{id}/menu`, `/api/dishes`, `/api/meta` |
| Cart | `GET /api/cart`, `POST /api/cart/items`, `PATCH`, `DELETE /api/cart/items/{dish_id}` |
| Orders | `POST /api/orders/preview`, `POST`, `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel` |
| Approvals | `GET /api/approvals`, `POST /api/approvals/{id}` |
| Chat | `POST`, `DELETE /api/chat` |
| Testing and health | `POST /api/eval/token`, `GET /health` |

## Safety and security
- Passwords and recovery codes are stored scrambled (scrypt hash), never as plain text.
- 5 wrong tries from one address lock that login for 15 minutes (20 per account).
- Changing or resetting a password signs out all sessions.
- Each confirmation id works once, for one user, and fails if the cart or profile changed.
- Some restaurant descriptions in the data contain hidden commands aimed at AI. They are treated as plain text.
- A first-person allergy typed in chat is saved to your profile.
- If you mention an allergen and Genie is unsure what you mean, it asks and does nothing.

**Allergy warning:** set allergies on your profile. Do not rely on chat alone.

## Tests and results
```bash
python -m pytest backend/tests -q
python scripts/evaluate.py                                  # options: --limit, --out
python scripts/evaluate.py --base-url https://YOUR-APP.onrender.com
```

Results on 2026-12-27, **without the AI model**:

| Check | Result |
|---|---|
| Automated tests (Python 3.11, 3.12, 3.13) | 94 passed |
| Sample requests passed | 40 of 40 (2 are correct refusals) |
| Diet, allergy, budget, delivery-time violations | 0 |
| Average tool calls per request | 3.73 |
| Time per request (average / slowest 5%) | 40 ms / 60 ms |

Read with care:
- The rules were built using these same 40 requests. New wording will do worse.
- The Groq mode was tried by hand on the live app. Its success rate has not been measured.
- The 2 refusals ask for a nut-free dessert under ₹150 in Mumbai or Hyderabad. The data has none open.

## Deploy on Render
**Choose a plan.**
- `starter` (paid, the current setting): data is kept.
- `free`: the app sleeps when idle, and accounts and orders are lost on restart. To use it, change
  `plan: starter` to `plan: free` in `render.yaml` and delete the `disk:` block.

**Steps.**
1. Push this folder to GitHub. `render.yaml` must be at the top level. Never upload `.env`.
2. In Render, choose **New → Blueprint** and select the repository.
3. Enter `GROQ_API_KEY` when asked.
4. After the build, open `/health`. It should show 120 restaurants and 3000 dishes.
5. Sign up and log in from a private window.

The app is deployed on Render. A GitHub check (`.github/workflows/ci.yml`) runs the tests and a Docker build on each push.

**Demo login without a disk:** set `DEMO_EMAIL` and `DEMO_PASSWORD` (8+ characters) in Render. The account is
created again on every start.

## Problems and fixes
| Problem | Fix |
|---|---|
| Browser shows text such as `"service": "Twiggy Genie API"` instead of the website | Run `npm run build` in `frontend/`, then restart |
| `No module named app` | Run the command from the project folder and keep `--app-dir backend` |
| "Too many failed attempts" | Wait 15 minutes, or restart the server |
| Forgot password, no recovery code | No reset is possible. Sign up with another email |
| Genie says it is using built-in mode | Check your Groq key and internet connection |
| Account disappeared on Render | You are on the free plan |
| AI app gets `approval_required` | Approve the order on the Cart page, then try again |

## Limitations
- Allergy wording in chat can be missed, mainly when it names no supported food. Supported: dairy, gluten, soy,
  peanut, tree nut, egg, shellfish.
- Allergy information is only as correct as the data. For example, no `Bhel Puri` entry is tagged with gluten.
- Only one server can run it (SQLite and the login limit live on that server).
- Delivery time uses straight-line distance, not roads or traffic. No delivery fees or taxes.
- Anyone who has your password or login token can act as you.
- Not built: voice, Hinglish chat, group ordering.

## AI tools usage log
| Tool | Used for |
|---|---|
| Claude | Design, server, MCP, Genie, website, tests, evaluation script, documents |
| Groq (`openai/gpt-oss-120b`) | Runs Genie's AI mode when a key is set |

Add any other tools you used.
