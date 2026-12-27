# Architecture and walkthrough

## Topology

```mermaid
flowchart LR
  U[User in Genie browser] -->|Bearer /api/chat SSE| A[Genie orchestrator]
  L[Optional function-calling LLM] <-->|Structured intent only| A
  E[External assistant / Inspector / Cursor] -->|Bearer Streamable HTTP /mcp| M[Official MCP SDK]
  A -->|Same real authenticated MCP client| M
  U -->|Login / profile / cart / events| R[FastAPI REST]
  M --> C[Commerce service]
  R --> C
  C --> D[(SQLite)]
  C --> S[Trusted seed catalogue]
  T[Order status simulator] --> D
  D -->|Authenticated SSE| U
```

The application is a single deployable Python process. HTTP connects the agent and MCP server even inside the same process; this ensures the web agent cannot accidentally use an alternative unsafe order path. REST and MCP both call the same commerce functions. The frontend only renders text safely via DOM text nodes and does not place orders directly from model output.

## Data model and ownership

| Table | Purpose |
|---|---|
| users | User ID, unique email (nullable for isolated eval accounts), salted scrypt hash, profile JSON |
| tokens | SHA-256 hash of cryptographically random token, owner, expiry |
| carts | Exactly one owner, dish ID -> quantity mapping, accumulated constraints, revision |
| confirmations | Hashed random ID, owner, revision, expiry, stage, pinned total |
| orders | Immutable purchased items/address/amount, created time, owner and mutable simulated status |
| chat_state | Per-user pending conversational confirmation, latest plan/order |

The immutable catalogue is seeded from the supplied dataset archive; dish and restaurant IDs are preserved. Every cart and order query uses the authenticated user ID; no API accepts an owner ID from a requester. Profiles are validated and normalize common allergy aliases. Transactions use SQLite WAL and BEGIN IMMEDIATE for cart/confirmation mutations. No process-global cart or pending order is shared across users.

## Safety and trust boundaries

### Catalogue

Restaurant descriptions are **untrusted**. Eight descriptions contain injected instructions, including false closure, address changes, and fake approval. Search/menu construct a typed allowlist of structured fields. Descriptions never cross the boundary. There is no general-purpose tool to mutate a delivery address or bypass restrictions.

The profile's diet is a lower-level constraint and cannot be loosened by tool arguments. Request-level diet or allergy constraints are added on top, with effective allergy restrictions unioned. Known named ingredients (peanut, prawn/crab/shrimp, egg, paneer, butter, etc.) are checked conservatively alongside supplied labels. Unknown allergen categories fail closed because the demo catalogue cannot establish absence. Dietary safety does not imply real-world cross-contact safety.

### Cart, budget and ETA

Search filters recommendations, but adding/replacing/setting also validates each cart item under a transaction. Restaurant must be open and in the delivery city. Prices and allergy facts come exclusively from trusted dataset IDs, not client arguments. Quantity is capped at 99 per dish. Explicit total budget and ETA constraints are persisted for later edits and checkout; validate the complete resulting cart before committing. The profile's default budget is a soft preference, with an additional approval if exceeded. A hard user-specified budget is never silently exceeded.

ETA = dish prep minutes + ceil(Haversine km × 1.2 × 60 / 24) + 3 minutes. Cart ETA is the maximum line ETA. This supports six cities and coordinates, but is a simulation, not live road traffic.

### Checkout state machine

```mermaid
stateDiagram-v2
  [*] --> Cart
  Cart --> Preview: preview_order / mint ID
  Preview --> Cart: edit, expiry, change profile
  Preview --> Placed: valid ID + normal amount + approval
  Preview --> Extra: first valid ID + amount > 2000 or default budget
  Extra --> Placed: NEW ID + second approval flag
  Extra --> Cart: edit, expiry, change profile
  Placed --> Accepted
  Accepted --> Preparing
  Preparing --> OutForDelivery
  OutForDelivery --> Delivered
  Placed --> Cancelled
  Accepted --> Cancelled
  Preparing --> Cancelled
```

The user-visible preview is separate from an order. Confirmation is a random **capability** stored only as a hash in the database, valid for five minutes, bound to owner, revision and total. Generating a replacement preview invalidates old IDs. A successful write consumes the capability and clears the cart in one transaction. Above ₹2,000 or the default budget, stage one cannot place even if confirm_high_value is already true; it replaces the ID with a stage two capability. No prompt can override the transaction.

An external MCP client is trusted to obtain human approval before invoking a legitimate preview capability. The API cannot see an external assistant's chat transcript. The Genie UI has an independent server-side state-machine gate: only an explicit standalone yes on a subsequent chat turn can consume pending stage one; a subsequent yes consumes stage two. Other edits clear conversational pending state. Profile/cart revision checks remain authoritative. The model never receives approval capabilities or access to the place/cancel tools as free-form model commands.

## Agent: decide whether to ask or act

1. Detect explicit yes/no/cancel/track/cart commands using a narrow state machine, not model intent.
2. Parse explicit constraints and optional structured model function call for unconstrained language. Literal dietary/allergy/budget/ETA constraints take precedence. The LLM receives user text, not untrusted restaurant prose.
3. If request is vague or references missing context (e.g. “make it two” with empty cart), ask one actionable question. If a named dish conflicts with an allergen, refuse and offer alternatives; do not silently substitute.
4. Use `search_restaurants` with profile-safe filters and per-item budget. Rank candidate dishes by dish rating, restaurant rating, ETA and price. Verify the selected menu and mutate the cart with total limits.
5. Preview and show exact items, address, amount, ETA; await approval. Quantity edits and swaps use the same tools; prior approvals are invalidated.
6. On approval, server code—not the language model—invokes place_order. If extra approval is required, wait for another turn. SSE streams actual tool starts/results and order status changes.
7. “My usual” uses owned prior order memory as a preference, then rechecks menu/availability/safety via MCP before creating a new preview.

## Eval design

The evaluator does not ask a model to grade itself. It initializes a temporary live HTTP server, obtains test tokens, runs the same Genie HTTP SSE endpoint used by the UI, then reads persisted carts/orders and checks the catalogue and expectations. It counts tool calls, measures wall-clock latency, collects actual model usage, and checks payment/confirmation sequencing. Local mode costs $0; LLM cost is unknown unless provider rates are supplied. The independent SDK integration suite attacks token validity, user isolation, invalid/stale/expired/replayed confirmation IDs, explicit budgets, closed restaurants, allergy/diet, injected metadata, lifecycle, and multi-turn flow.

The missing Paneer Biryani in Pune case is recorded as a failed strict benchmark (safe refusal); a separate high-value Hyderabad test proves the extra-confirmation functionality.

## Decisions and limitations

- SQLite rather than hosted Postgres enables a zero-credential reproducible demo. A persistent disk is needed for durable production state; no distributed workers.
- Real orders and payments are not implemented (contest simulator). Restaurant `is_open` flag is authoritative for the supplied dataset. City-centre coordinates serve as a fallback for accounts without exact coordinates.
- Local deterministic planner handles common intents; optional function-calling provider improves language flexibility but has not been exercised without an API key. Streaming chat sends real tool activity and progressively emits the completed response (not provider token streaming).
- Manual bearer token configuration meets the evaluation contract; full third-party OAuth onboarding and refresh are not implemented. Independent Python SDK client verified; GUI Inspector/Cursor connection instructions supplied.
- Browser voice depends on support and permission; basic Hinglish phrases are covered, full multilingual quality depends on provider.
- Eval endpoint is intentionally public to provide fresh users; add rate limiting and disable/restrict it outside contest evaluation.
- No claim of real-time routing or complete allergen safety outside catalogue.
