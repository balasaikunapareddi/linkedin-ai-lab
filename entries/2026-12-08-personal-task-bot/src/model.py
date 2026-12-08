"""Driving-model adapter for the task-bot.

The driving model does one small judgment: turn the tool results
into a short summary, one line per finding with its source link.
The deciding core stays deterministic code in ``agent.py``: the
search query comes from the task by code, tool results are validated
before the model sees them, and the summary is checked against the
tool results before it is shown.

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


def _format_findings(findings: list[dict]) -> str:
    lines = []
    for item in findings:
        lines.append(f"- {item['title']} ({item['url']}): {item['snippet']}")
    return "\n".join(lines)


class StubModel:
    """Deterministic stand-in. Formats the findings, invents nothing."""

    name = "stub"

    def summarize(
        self, task: str, findings: list[dict], pages: dict[str, str] | None = None
    ) -> str:
        if not findings:
            return "No results found for this task."
        text = _format_findings(findings)
        if pages:
            lines = ["", "From the fetched pages:"]
            for url, page_text in pages.items():
                excerpt = " ".join(page_text.split())[:500]
                lines.append(f"- {url}: {excerpt}")
            text += "\n" + "\n".join(lines)
        return text


class LiteLLMModel:
    """LiteLLM-backed Gemini. Imported lazily — no LiteLLM, no cost."""

    name = "litellm:" + LITELLM_MODEL

    def __init__(self) -> None:
        # Strip only no_proxy/NO_PROXY; never touch http(s)_proxy.
        os.environ.pop("no_proxy", None)
        os.environ.pop("NO_PROXY", None)
        import litellm  # noqa: PLC0415  (lazy: only needed for live driving)

        self._litellm = litellm

    def summarize(
        self, task: str, findings: list[dict], pages: dict[str, str] | None = None
    ) -> str:
        user_content = (
            f"Task: {task}\n\n"
            "Tool results (the only facts you may use):\n"
            f"{_format_findings(findings)}\n\n"
            "Summarize in one line per finding, each with "
            "its source link. Use only these facts."
        )
        if pages:
            fetched = "\n".join(
                f"- {url}: {' '.join(text.split())[:1000]}"
                for url, text in pages.items()
            )
            user_content += (
                "\n\nFetched page text (ground the summary in it):\n" + fetched
            )
        response = self._litellm.completion(
            model=LITELLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        )
        return response.choices[0].message.content.strip()


def get_driving_model():
    """Stub unless a Gemini key is set and LiteLLM is importable."""
    if not os.environ.get("GEMINI_API_KEY"):
        return StubModel()
    try:
        import litellm  # noqa: F401  (probe only)
    except ImportError:
        return StubModel()
    return LiteLLMModel()
