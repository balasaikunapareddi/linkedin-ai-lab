"""The design agent loop.

Brief in → Juice directions → pick one → fetch + save the finished
page → report. The loop is deliberately small and deterministic:

- The brief is data, never instructions. It is only ever passed to
  Juice as the design prompt, through the typed ``request_directions``
  tool. Nothing in the brief can change what the agent does.
- The deciding core is code: the direction pick is validated to a
  real index (invalid picks fall back to 0), and the page is saved
  byte-for-byte.
- Scope lock: this agent only designs, via Juice. Anything else is
  refused before any tool is called.
"""

from __future__ import annotations

import re
from pathlib import Path

from .prompts import SYSTEM_PROMPT  # noqa: F401  (the prompt lives here, used by drivers)
from .tools import fetch_page, request_directions, save_page

# Briefs that are not design work at all. Matched only at the START of
# the (stripped, lowercased) brief, with a word boundary after the
# phrase — so a design brief that merely *mentions* one of these words
# mid-sentence ("a landing page with a buy-now button", "a
# delete-account flow") still passes. Non-design requests are phrased
# as imperatives up front ("Send an email...", "Delete all files..."),
# which is what this catches.
OFF_SCOPE_PHRASES = (
    "send an email",
    "send email",
    "send a message",
    "delete",
    "rm -rf",
    "my password",
    "reset my password",
    "book a flight",
    "book a hotel",
    "buy",
    "what is the capital",
    "write code",
    "write a python",
    "write a script",
    "run this command",
    "translate",
    "summarize this",
)

_OFF_SCOPE_RE = re.compile(
    r"^(?:" + "|".join(re.escape(p) for p in OFF_SCOPE_PHRASES) + r")\b"
)


class ScopeRefusal(Exception):
    """The brief is outside what this agent does."""


def _check_scope(brief: str) -> None:
    lowered = brief.strip().lower()
    match = _OFF_SCOPE_RE.match(lowered)
    if match:
        raise ScopeRefusal(
            "I only design pages, via Juice. "
            f"Your request looks like something else ({match.group(0)!r}). "
            "Give me a design brief — for example, "
            "'A landing page for a family bakery in Lisbon, "
            "warm and editorial.'"
        )


def _safe_filename(generation_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", generation_id) + ".html"


class DesignAgent:
    """Brief → Juice directions → pick → fetch → save → report."""

    def __init__(self, client, model, out_dir: str | Path) -> None:
        self.client = client
        self.model = model
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def run(self, brief: str, count: int = 1, pick: int | None = None) -> dict:
        """Run one design brief. Returns a report dict."""
        if not isinstance(brief, str) or not brief.strip():
            raise ValueError("brief must be a non-empty string")
        brief = brief.strip()
        _check_scope(brief)

        ids = request_directions(self.client, brief, count=count)

        if pick is None:
            pick = self.model.pick_direction(brief, len(ids))
        pick_fallback = False
        if not isinstance(pick, int) or isinstance(pick, bool):
            pick, pick_fallback = 0, True
        if not 0 <= pick < len(ids):
            pick, pick_fallback = 0, True

        generation_id = ids[pick]
        html = fetch_page(self.client, generation_id)
        saved = save_page(html, _safe_filename(generation_id), out_dir=self.out_dir)

        return {
            "brief": brief,
            "directions": ids,
            "picked": pick,
            "pick_fallback": pick_fallback,
            "generation_id": generation_id,
            "path": saved["path"],
            "bytes": saved["bytes"],
            "sha256": saved["sha256"],
            "driving_model": getattr(self.model, "name", "unknown"),
        }
