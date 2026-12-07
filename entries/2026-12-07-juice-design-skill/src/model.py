"""Driving-model adapter for the design agent.

The driving model does the small judgments — which direction to pick
from the ones Juice returned. The deciding core stays deterministic
code in ``agent.py``: the model's pick is validated to a real index,
and any invalid pick falls back to direction 0.

Default is :class:`StubModel` (deterministic, no key, no network).
When a Gemini key is present and LiteLLM is installed,
:class:`LiteLLMModel` drives instead, using ``gemini-3.5-flash-lite``.

Proxy note: only ``no_proxy``/``NO_PROXY`` are ever touched here.
``http_proxy``/``https_proxy`` are left alone — stripping them breaks
proxied Gemini requests.
"""

from __future__ import annotations

import os

from .prompts import SYSTEM_PROMPT

LITELLM_MODEL = "gemini/gemini-3.5-flash-lite"


class StubModel:
    """Deterministic stand-in. Always picks the first direction."""

    name = "stub"

    def pick_direction(self, brief: str, count: int) -> int:
        return 0


class LiteLLMModel:
    """LiteLLM-backed Gemini. Imported lazily — no LiteLLM, no cost."""

    name = "litellm:" + LITELLM_MODEL

    def __init__(self) -> None:
        # Strip only no_proxy/NO_PROXY; never touch http(s)_proxy.
        os.environ.pop("no_proxy", None)
        os.environ.pop("NO_PROXY", None)
        import litellm  # noqa: PLC0415  (lazy: only needed for live driving)

        self._litellm = litellm

    def pick_direction(self, brief: str, count: int) -> int:
        response = self._litellm.completion(
            model=LITELLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"Design brief: {brief}\n"
                        f"There are {count} design directions (numbered 0 to "
                        f"{count - 1}). Reply with a single integer only: "
                        "the number of the direction that best fits the brief."
                    ),
                },
            ],
        )
        text = response.choices[0].message.content.strip()
        try:
            return int(text)
        except ValueError:
            return 0


def get_driving_model():
    """Stub unless a Gemini key is set and LiteLLM is importable."""
    if not os.environ.get("GEMINI_API_KEY"):
        return StubModel()
    try:
        import litellm  # noqa: F401  (probe only)
    except ImportError:
        return StubModel()
    return LiteLLMModel()
