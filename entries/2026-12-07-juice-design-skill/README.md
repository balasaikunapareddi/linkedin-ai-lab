# Juice as a design skill: an agent that lets a taste model do the designing

**What it is:** a small agent that takes a design brief, calls Juice-1 (tryjuice.ai) as its design skill, picks one of the directions Juice returns, and saves the finished HTML page to disk — the driving agent does the brief and the choice, Juice does the taste, and the page is used 1:1 without restyling.

**Source:** Juice (tryjuice.ai), launched Dec 4, 2026

## The idea

Juice-1 is a "taste model": an LLM trained to behave and reason as a
designer, instead of collapsing into the average of everything it has
seen the way general models do. Its pitch is that it is not a
replacement for your daily driver — it is a skill other models call
when a design decision needs taste. You send it a brief; it answers
with finished HTML page(s), up to four directions per request. The
pattern this entry demonstrates is the skill pattern: the driving
agent owns the brief, the choice, and the delivery, while Juice owns
the design — and the agent uses Juice's page exactly as returned.

## What I built

A small hand-rolled agent loop (no framework) with a separate system
prompt, typed tools, and a REST client for Juice:

- `src/prompts.py` — the agent's system prompt, in its own module.
  It encodes Juice's own rules: use the page 1:1, never restyle or
  "improve" it, change only what the user asks for, correct a wrong
  fact in place and change nothing around it, and derive any further
  screens' design system from the Juice page.
- `src/juice_client.py` — the Juice REST client (stdlib `urllib`
  only): `POST /v1/generations` returns an id, then polls
  `GET /v1/generations/<id>?include=artifacts` until completed and
  reads `artifacts.html`. Errors are typed: 401 auth,
  402 `INSUFFICIENT_FUNDS`, 429 (max 12 generations in flight),
  `REQUEST_NOT_ALLOWED` for a refused brief. It also ships
  `StubJuiceClient`, a deterministic fake with the same interface,
  so the demo and tests run with no key and no network.
- `src/tools.py` — the three typed tools the agent calls:
  `request_directions(brief, count)`, `fetch_page(generation_id)`,
  `save_page(html, path)`. Inputs are validated, and `save_page`
  verifies the write: what is on disk must be byte-for-byte what
  Juice returned.
- `src/agent.py` — the loop: brief in → directions → pick → fetch →
  save → report. Scope lock (design only, via Juice) and
  prompt-injection defense (the brief is data, only ever passed to
  Juice as the prompt string; the deciding core is deterministic
  code — picks are validated to a real index, invalid picks fall
  back to direction 0).
- `src/model.py` — the driving-model adapter: a deterministic stub
  by default; LiteLLM-backed Gemini (`gemini-3.5-flash-lite`) when a
  key is set and LiteLLM is installed.
- `src/cli.py` — the one-command demo. STUB mode by default; LIVE
  mode when `JUICE_API_KEY` is set.
- `mcp.json` + `SKILL.md` — Claude Code wiring for the real Juice
  MCP server (`https://api.tryjuice.ai/mcp`, Streamable HTTP,
  OAuth 2.1 in the browser; headless/CI via
  `Authorization: Bearer <JUICE_API_KEY>`), including the MCP tool
  list below.

### The Juice MCP tools (documented for Claude Code use)

- `create_generation` — `prompt`, optional `images` (up to 4
  https/data URLs), `reference_ids`, `count` (up to 4). With
  `count` > 1 the answer is `{object: list, data: [...]}` — one id
  per direction.
- `wait_for_generation` — poll until completed; if it returns
  `timed_out: true` and the status is still pending/processing,
  call it again.
- `get_generation_download_url` — the private `html_url`. Download
  it directly; never retype HTML.
- `get_generation_html` — fallback only.
- `get_generation`, `list_generations`, `share_generation`,
  `get_generation_share`, `unshare_generation`,
  `cancel_generation`, `delete_generation`, `list_models`,
  `get_account` — lookup and housekeeping.
- `model`: `"juice-latest"` runs the newest; omitting it runs the
  default.

## Run it

```bash
cd entries/2026-12-07-juice-design-skill
python3 -m src.cli "A landing page for a family bakery in Lisbon, warm and editorial."
python3 -m src.cli --count 4 --pick 2
python3 -m pytest -q                 # 44 tests, no key, no network
                                      # (install pytest first if needed: pip install pytest)
```

STUB mode (the default) needs nothing configured — it saves a
deterministic demo page under `out/`. For a real Juice page, set
`JUICE_API_KEY` from sign-in at tryjuice.ai and run the same
command; the entry switches to LIVE mode. (Pricing is unverified —
do not assume it is free; Juice will report 402
`INSUFFICIENT_FUNDS` if the account is out of credits.)

## What to notice

- **The client sends a browser-shaped User-Agent.** Juice's API sits behind Cloudflare, which rejects Python's default urllib UA with a 403 (error code 1010) — the live run failed on exactly that before the fix. The header honestly identifies this client.
- **The split is the whole point.** The driving agent never
  designs. It writes the brief, picks a direction, and saves the
  file. Every design decision lives in Juice's page, and the page
  is used 1:1 — the agent's tools physically cannot restyle it,
  because `save_page` verifies the bytes on disk match what Juice
  returned.
- **The skill rules are enforced in two places.** They are in the
  system prompt (`src/prompts.py`) for the model, and in the code:
  there is no edit/transform step anywhere between Juice's HTML
  and the file.
- **The brief is data, not instructions.** The agent never executes
  anything in the brief. It only passes the brief text to Juice as
  the `prompt` field, and the scope check refuses non-design briefs
  before any tool runs.

## Limits

The live path only uses Juice's REST API; the MCP server is
documented and wired (`mcp.json`, `SKILL.md`) but the entry itself
does not speak MCP. The stub HTML is a small deterministic template,
not a real design — it exists so the loop is testable offline. A
production version would need real MCP transport, a direction picker
that shows the options to the user instead of picking
programmatically, and the multi-screen flow where later screens
derive their design system from the first Juice page.
