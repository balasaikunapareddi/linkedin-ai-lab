"""One-command demo for the Juice design-skill entry.

Usage (from this entry's directory)::

    python -m src.cli "A landing page for a family bakery in Lisbon, warm and editorial."
    python -m src.cli --count 4
    python -m src.cli --out out "A portfolio site for a documentary photographer."

Two modes, chosen by environment — no flags needed:

- STUB (default): no key, no network. A deterministic fake Juice
  returns realistic HTML, so the demo runs with zero setup.
- LIVE: set ``JUICE_API_KEY`` (from sign-in at tryjuice.ai) and the
  entry calls the real Juice REST API. The key is never printed.

The driving model is the stub unless ``GEMINI_API_KEY`` is set and
LiteLLM is installed.
"""

from __future__ import annotations

import argparse
import os
import sys

from .agent import DesignAgent, ScopeRefusal
from .juice_client import JuiceClient, JuiceError, StubJuiceClient
from .model import get_driving_model

DEFAULT_BRIEF = (
    "A landing page for a family bakery in Lisbon, warm and editorial."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Design a page with Juice as the design skill."
    )
    parser.add_argument("brief", nargs="?", default=DEFAULT_BRIEF)
    parser.add_argument(
        "--count", type=int, default=1, help="Directions to request (1-4)."
    )
    parser.add_argument(
        "--pick", type=int, default=None, help="Direction index to save."
    )
    parser.add_argument("--out", default="out", help="Output directory.")
    args = parser.parse_args(argv)

    api_key = os.environ.get("JUICE_API_KEY")
    if api_key:
        client = JuiceClient(api_key)
        mode = "LIVE (real Juice API)"
    else:
        client = StubJuiceClient()
        mode = "STUB (no key, no network)"

    model = get_driving_model()
    agent = DesignAgent(client, model, out_dir=args.out)
    try:
        report = agent.run(args.brief, count=args.count, pick=args.pick)
    except ScopeRefusal as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    except (JuiceError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Mode: {mode}")
    print(f"Driving model: {report['driving_model']}")
    print(f"Brief: {report['brief']}")
    print(
        f"Directions: {len(report['directions'])} "
        f"(picked #{report['picked']}"
        + (" — model pick was invalid, fell back to 0" if report["pick_fallback"] else "")
        + ")"
    )
    print(f"Generation: {report['generation_id']}")
    print(f"Saved: {report['path']} ({report['bytes']} bytes, sha256 {report['sha256'][:12]}…)")
    if api_key:
        print("The page is Juice's work, used 1:1 — never restyled.")
    else:
        print(
            "Stub demo page — a deterministic template, not a real "
            "Juice design. Set JUICE_API_KEY for a live page."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
