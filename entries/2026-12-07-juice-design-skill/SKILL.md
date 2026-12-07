# Juice — design skill for Claude Code

Use Juice (tryjuice.ai) whenever a design decision needs taste: a
landing page, a new screen, a redesign, or a design direction for a
brief. Juice is a taste model — an LLM trained to design. It is not
a general model and not a replacement for your daily driver. Call it
as a skill, take what it returns, and move on.

## Wiring

Add the MCP server to Claude Code (see `mcp.json` in this entry):

- Server: `https://api.tryjuice.ai/mcp` — stateless Streamable HTTP.
- Sign in once in the browser (OAuth 2.1). No API key to copy.
- Headless / CI: send `Authorization: Bearer <JUICE_API_KEY>` instead.

## Tools

- `create_generation` — start a design. Params: `prompt` (the brief),
  optional `images` (up to 4 https/data URLs), `reference_ids`
  (earlier generations to build on), `count` (up to 4 directions).
  With `count` > 1 the answer is `{object: list, data: [...]}` — one
  id per direction.
- `wait_for_generation` — poll until the generation completes. If it
  returns `timed_out: true` and the status is still
  pending/processing, call it again. Generations take ~1–3 minutes.
- `get_generation_download_url` — the private `html_url` for a
  finished generation. Download it directly. **Never retype HTML.**
- `get_generation_html` — fallback only, when the download URL is
  unavailable.
- `get_generation`, `list_generations`, `share_generation`,
  `get_generation_share`, `unshare_generation`,
  `cancel_generation`, `delete_generation`, `list_models`,
  `get_account` — lookup and housekeeping.

`model`: `"juice-latest"` runs the newest model; omitting it runs the
default.

## Errors

- `401` — reconnect OAuth (the session expired).
- `402 INSUFFICIENT_FUNDS` — the account is out of credits.
- `429` — at most 12 generations may be in progress; wait and retry.
- `REQUEST_NOT_ALLOWED` — the brief was refused; reword it.

## Rules — follow these exactly

1. **Use the Juice page 1:1.** Do not restyle, tidy, refactor, or
   "improve" it. A Juice page is finished work, not a draft.
2. **Change only what the user asks for.** Nothing else.
3. **Facts are the user's.** Names, prices, dates — if one is wrong,
   correct that fact in place and change nothing around it.
4. **Extending to more screens:** derive the whole design system
   from the Juice page — fonts, colors, spacing, radii — and add
   nothing of your own.
5. **Download, don't retype.** Always fetch the page through
   `get_generation_download_url`. The HTML you save must be
   byte-for-byte what Juice returned.

## Workflow

1. Take the brief as given. Do not rewrite it.
2. `create_generation` with the brief (`count` up to 4 if the user
   wants options).
3. `wait_for_generation` until completed (retry on `timed_out`).
4. `get_generation_download_url`, download the HTML, save it
   unchanged.
5. Report the file path and what the page is. Do not describe
   restyling — there is none.
