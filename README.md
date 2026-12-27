# Twiggy Genie

**Food ordering over MCP — one commerce engine, any compatible assistant.**

Twiggy Genie is an AI-ordering prototype for six Indian cities. It uses the official Python MCP SDK with authenticated Streamable HTTP, a FastAPI commerce API, a SQLite transactional store, and a responsive browser chat with a live cart, tool activity and order tracking. A deterministic planner works without a model key; an optional OpenAI-compatible function-calling model interprets natural-language requests while the application retains control of tool execution and approvals.

> **Demo only.** Orders, delivery times and order status are simulated. Allergen checks use the supplied catalogue and conservative named-ingredient rules; real restaurants may have cross-contact. No payment is collected.

## Quick start

Requirements: Python 3.12, Git, and (optionally) a tool-calling LLM API key.

```bash
git clone https://github.com/Nag1361/twiggy-genie.git
cd twiggy-genie
python -m venv .venv
```

Activate the virtual environment:

- Windows PowerShell: `.venv\Scripts\Activate.ps1`
- macOS/Linux/Git Bash: `source .venv/bin/activate`

```bash
pip install -r requirements.txt
python -m uvicorn app:app --host 0.0.0.0 --port 8000
```

Open **http://localhost:8000**. Choose **Try demo** or create an account, select your profile, and ask:

- “Something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian”
- “Make it two”
- “Swap it for something less spicy”
- “Yes” (only after reviewing the cart)
- “Track my order”
- “Order my usual” (after an order exists)

API docs: http://localhost:8000/docs · Health: http://localhost:8000/health · MCP: http://localhost:8000/mcp

### Optional LLM (recommended for the AI demo)

Copy `.env.example` to `.env` and set a private API key and a model name from your provider that supports function calling. Do not commit the key.

```dotenv
LLM_API_KEY=your-private-key
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=your-tool-calling-model-id
```

Other OpenAI-compatible providers can be used by setting their base URL, API key and supported model. The model calls an `interpret_request` function with structured search parameters; the orchestration layer validates the output, merges explicit literal constraints, then calls the real MCP tools. The model cannot bypass approval or execute arbitrary operations. If the provider is missing/unavailable, Genie uses the deterministic planner. The local benchmark did **not** call a paid LLM. Set `LLM_INPUT_USD_PER_MILLION` and `LLM_OUTPUT_USD_PER_MILLION` to your provider's actual rates if measuring LLM cost. Unknown cost is recorded as null, not zero.

## Remote MCP contract

The MCP transport is **Streamable HTTP**, stateless, on `/mcp`. Use the **Authorization: Bearer TOKEN** header on all requests. The test token route creates a brand-new isolated user every time:

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response: `{"token":"..."}`. Replace localhost with the public deployed base URL. Supported diets: `veg`, `jain`, `eggetarian`, `nonveg`. Optional address and `lat`/`lng` may be supplied; otherwise city-centre demo coordinates are used.

### Test with a real MCP client

**MCP Inspector** (Node.js required):

```bash
npx @modelcontextprotocol/inspector
```

Select **Streamable HTTP**, set server URL to `http://localhost:8000/mcp` (or public HTTPS URL), and provide the bearer token in the authentication/custom headers field. Connect, list tools, then call `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order` and `place_order`. Do not call `place_order` until a user explicitly approves the exact preview.

**Cursor**: configure a remote server with a bearer token, e.g. in the project's `.cursor/mcp.json` (keep private; don't commit the token):

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://localhost:8000/mcp",
      "headers": { "Authorization": "Bearer YOUR_TEST_TOKEN" }
    }
  }
}
```

The Python integration tests exercise the actual MCP SDK client over TCP/HTTP, including initialize, tools/list and tools/call. Inspector/Cursor configuration is provided, but these GUI clients were not manually connected in the development environment. The remote endpoint uses manually issued bearer tokens for the contest; it does not implement an OAuth authorization-code login flow.

### Tools

All inputs and structured outputs are generated from explicit Pydantic models using the official MCP SDK.

| Tool | Main parameters | Result |
|---|---|---|
| `search_restaurants` | query, cuisine, city, diet, exclude_allergens, max_price, min_rating, max_eta_minutes, min_spice, max_spice, restaurant_id, limit | Open restaurants + eligible dishes, INR price, ETA |
| `get_menu` | restaurant_id, diet, exclude_allergens, max_price, max_eta_minutes | Safe menu, open flag |
| `add_to_cart` | dish_id, quantity, operation, replace_dish_id, max_total, diet, exclude_allergens, max_eta_minutes | Cart, subtotal/total, revision |
| `view_cart` | — | Cart |
| `preview_order` | — | Confirmation ID, expiry, exact cart, address, extra-confirmation flag |
| `place_order` | confirmation_id, confirm_high_value | Order or second-approval challenge |
| `track_order` | order_id | Owned order/status/history |
| `cancel_order` | order_id | Cancelled order (before out for delivery) |

Cart operations: `add` increments; `set` sets exact quantity; `remove` removes an item; `replace` atomically swaps an existing item; `new` replaces entire cart atomically; `clear` empties. Explicit `max_total` applies to the whole cart, including quantity, and persists across edits. `max_price` in search is per dish. The profile's default budget is a preference: if exceeded, a second approval is required. Orders above ₹2,000 require the second approval even if the default budget is higher.

**Confirmation protocol:**

1. Call `preview_order`, display items, exact amount, address, ETA, and wait for the user's explicit approval. A random 256-bit ID expires in five minutes and binds to user, cart revision and total.
2. Call `place_order({"confirmation_id":"..."})`. For ordinary amounts, this consumes the ID and places the order atomically.
3. If returned `placed:false` and `requires_extra_confirmation:true`, display the amount and ask **again**. On a separate explicit yes, call `place_order` with the **new** ID and `confirm_high_value:true`. The first ID can never bypass the second step.
4. Any edit/profile change invalidates IDs; replay, stale, foreign or expired IDs fail. The external assistant must observe step 1's human approval; an MCP server cannot independently observe a third-party chat conversation. Genie enforces separate turns itself.

## REST commerce API

All routes except health, signup/login and the isolated eval token require the bearer token.

- `POST /api/auth/signup` — email, password, profile; `POST /api/auth/login`; `POST /api/auth/logout`
- `GET/PUT /api/profile` — update profile (resets cart and confirmation)
- `GET /api/restaurants` — searchable catalogue with filters
- `GET /api/restaurants/{restaurant_id}/menu`
- `GET/POST /api/cart`
- `POST /api/orders/preview`, `POST /api/orders/place`
- `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel`
- `POST /api/chat` — text and tool-call SSE, `POST /api/chat/reset`
- `GET /api/events` — order updates over authenticated SSE

Orders progress PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED every 15 seconds (configure `ORDER_STAGE_SECONDS`). The ETA is independently computed as dish prep minutes + Haversine distance × 1.2 road factor / 24 km/h + 3 minutes for hand-off. Actual live geocoding/routing is out of scope; manual coordinates or city-centre estimates drive the simulator.

## Deploy publicly

The repository includes a Dockerfile and a Render Blueprint. Use a host that can run a long-lived Python process and support SSE. On Render:

1. Sign in to the Render dashboard (https://dashboard.render.com/) with your account; connect GitHub.
2. Create a new **Blueprint** from the public `Nag1361/twiggy-genie` repository. Alternatively create a Web Service with Docker runtime.
3. Use the included Dockerfile, health check `/health`, and default port supplied by the host. The service reads `RENDER_EXTERNAL_URL` when available; if necessary set `PUBLIC_URL=https://YOUR-SERVICE.onrender.com` to the actual URL. The internal MCP client uses the local process's PORT.
4. Optionally set LLM credentials as secret environment variables (never in Git).
5. Open the public URL and `/health`, use `POST /api/eval/token` and test `/mcp` with Inspector. Submit the public repository URL plus the actual deployed app and MCP URLs.

The free demo service may sleep and uses ephemeral disk; restart/redeploy can reset account/order data. If durable state is needed, attach a persistent volume and set `TWIGGY_DB` to a path on that volume. Keep a single worker/process for the SQLite demo. Production would add real geocoding, PostgreSQL, distributed rate limiting, payment, an OAuth authorization server, and monitoring. The public test-token route is intentionally unauthenticated for the contest and should be disabled or restricted outside evaluation.

Docker locally:

```bash
docker build -t twiggy-genie .
docker run --rm -p 8000:8000 -v twiggy-state:/app/state twiggy-genie
```

## Reproducible evaluations

```bash
python -m unittest discover -s tests -v
python evals.py --report eval_results.json
# Evaluate the deployed service:
python evals.py --base-url https://YOUR-SERVICE.onrender.com --report remote_results.json
```

The evaluator starts a **temporary isolated server** by default. It requests fresh test tokens, passes all 40 supplied intents to real HTTP Genie chat, verifies the persisted REST cart/order and the dataset, sends explicit confirmations only after a preview, checks hard constraints and confirmation order, and records actual wall-time, tool count and provider usage. It returns nonzero for failures. Result details are in [eval_results.json](eval_results.json).

| Metric | Local benchmark (deterministic mode) |
|---|---:|
| Intents evaluated | 40 |
| Strict task success | 39/40 (97.5%) |
| Constraint violations | 0 |
| Average tool calls | 3.48 |
| Average end-to-end latency | 381.15 ms |
| Average agent latency (excludes token stream animation) | 145.35 ms |
| LLM API cost | $0.00 (no calls) |
| Independent MCP integration tests | 14/14 passing |

Latency is environment-dependent; remote cold starts, model calls, and network latency will change it. The evaluator accepts safe refusal when the catalogue genuinely lacks a compatible item, but marks the required ₹2,000 repeat-confirmation benchmark as a failure if it was not actually exercised.

**One eval failure and what changed:** intent 5 asks for ten Paneer Biryanis in Pune; the supplied catalogue has **zero Paneer Biryani dishes in Pune**. An initial broad success rubric incorrectly counted the safe refusal as a successful high-value test. We tightened the rubric to report the unexercised double-confirmation scenario as a failure instead of fabricating availability. The agent now searches for relevant safe alternatives without automatically substituting. A separate end-to-end high-value test uses Hyderabad (actual Paneer Biryani available), verifies the first yes cannot place the order, then verifies a second yes places it. Intent 6 also names a nonexistent Spice House 7; the real ID R007 is Dosa Junction 7, and Genie asks whether that is what the user meant without reading its injected description.

## Requirements coverage

- **M1** Signup/login, hashed/salted passwords, hashed random session tokens, scoped carts/orders, isolated eval accounts.
- **M2** Original catalogue IDs, filters, Haversine ETA, closed-restaurant rejection, transactional cart/order lifecycle.
- **M3** Real official SDK Streamable HTTP, all 8 typed tools, user auth, expiring single-use confirmations.
- **M4** Genie uses remote MCP, multi-turn quantity/replacement, clear ambiguity/confirmation gates. Optional function-calling model plus local fallback.
- **M5** Enforcement in commerce transactions, immutable trusted catalogue fields, no restaurant descriptions provided to model, hard explicit total/ETA, double approval.
- **M6** 40-case reproducible evaluation, detailed raw outcomes, independent integration tests.
- **G1** Genuine tool-call activity streamed as it occurs; completed response emitted progressively.
- **G2** “My usual” recalls previous owned order, rechecks it against current restrictions, and requests approval.
- **G3** SSE simulator-driven tracking pushes status changes into the chat.
- **Bonus** Browser speech recognition/synthesis where supported, basic Hinglish parsing + optional multilingual model. Browser speech support varies and requires microphone permission; it has not been verified with a physical microphone. The JavaScript syntax and HTTP assets were verified; this environment had no usable local Chromium binary for a visual browser smoke test.

## Project structure

```
app.py                  FastAPI API, auth endpoints, SSE, MCP mount
commerce.py             Profile, catalogue, SQLite transactions, safety, simulator
mcp_server.py           Official SDK, bearer verification, typed tools
agent.py                MCP client, planner, multi-turn approval gate
static/                 Responsive Genie chat/cart UI
data/seed.zip           Original supplied contest dataset
evals.py                All 40 sample intents via HTTP + MCP
eval_results.json       Actual local run
tests/                  Independent real MCP client integration suite
Dockerfile/render.yaml   Deployment
ARCHITECTURE.md         Detailed architecture and walkthrough
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for trust boundaries, state transitions and design tradeoffs.
