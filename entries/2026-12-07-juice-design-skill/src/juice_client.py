"""REST client for Juice (tryjuice.ai) — the taste model.

Live path: ``POST /v1/generations`` with ``{"prompt": ...}`` returns an
id; poll ``GET /v1/generations/<id>?include=artifacts`` until the
generation completes, then read ``artifacts.html``. Stdlib-only HTTP
(urllib) so the entry has no heavy dependencies.

Also ships :class:`StubJuiceClient`, a deterministic in-process stand-in
with the same interface, so the demo and tests run with no key and no
network. Live mode is only used when ``JUICE_API_KEY`` is set.

The API key is never printed or logged. Error responses are mapped to
typed errors so callers can tell "out of credits" from "too many jobs
in flight" from "sign in again".
"""

from __future__ import annotations

import hashlib
import html
import json
import time
import urllib.error
import urllib.request
import uuid

API_BASE = "https://api.tryjuice.ai"
DEFAULT_MODEL = "juice-latest"
# Juice's API sits behind Cloudflare, which rejects requests carrying
# Python's default "Python-urllib/..." User-Agent with a 403 (error
# code 1010). Send a browser-shaped UA that honestly identifies this
# client instead — verified live 2026-12-07: the bare urllib UA 403s,
# this UA gets a 200.
USER_AGENT = (
    "Mozilla/5.0 (compatible; linkedin-ai-lab juice-client/1.0; "
    "+https://github.com/balasaikunapareddi/linkedin-ai-lab)"
)
MAX_DIRECTIONS = 4
# Docs cap the prompt at 32,000 chars after trimming.
MAX_PROMPT_CHARS = 32000
# Juice allows at most 12 generations in progress at once.
MAX_IN_FLIGHT = 12


class JuiceError(Exception):
    """Base error for everything Juice reports."""


class JuiceAuthError(JuiceError):
    """401 — the key is missing/expired. Reconnect OAuth / check the key."""


class JuiceInsufficientFundsError(JuiceError):
    """402 INSUFFICIENT_FUNDS — the account is out of credits."""


class JuiceRateLimitError(JuiceError):
    """429 — too many generations in flight (max 12). Wait and retry."""


class JuiceBriefRefusedError(JuiceError):
    """The brief was refused (REQUEST_NOT_ALLOWED). Reword the brief."""


class JuiceConnectionError(JuiceError):
    """Network-level failure reaching the Juice API."""


class JuiceTimeoutError(JuiceError):
    """A generation did not complete within the polling timeout."""


class JuiceGenerationFailedError(JuiceError):
    """Juice finished a generation with a failed status."""


class JuiceGenerationEndedError(JuiceError):
    """Juice ended a generation without completing it (canceled/deleted)."""


def _error_body(http_error: urllib.error.HTTPError) -> dict:
    try:
        return json.loads(http_error.read().decode("utf-8"))
    except Exception:
        return {}


class JuiceClient:
    """Thin client for the Juice REST API.

    ``urlopen`` is injectable so tests can drive the client with a fake
    transport instead of the network.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = API_BASE,
        timeout: float = 30.0,
        urlopen=None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("JUICE_API_KEY is required for live mode")
        self._api_key = api_key  # never logged or printed
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._urlopen = urlopen or urllib.request.urlopen

    def __repr__(self) -> str:  # key is never shown
        return f"JuiceClient(base_url={self.base_url!r}, key=<redacted>)"

    # -- low-level request -------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        extra_headers: dict | None = None,
    ) -> dict:
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self._api_key)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", USER_AGENT)
        for name, value in (extra_headers or {}).items():
            req.add_header(name, value)
        try:
            with self._urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = _error_body(exc)
            code = body.get("code") or body.get("error", {}).get("code", "")
            message = body.get("message") or body.get("error", {}).get("message", "")
            detail = message or f"HTTP {exc.code}"
            if exc.code == 401:
                raise JuiceAuthError(
                    "Juice rejected the key (401). Reconnect OAuth or "
                    "check JUICE_API_KEY."
                ) from exc
            if exc.code == 402 or code == "INSUFFICIENT_FUNDS":
                raise JuiceInsufficientFundsError(
                    f"Juice is out of credits (402 INSUFFICIENT_FUNDS): {detail}"
                ) from exc
            if exc.code == 429:
                raise JuiceRateLimitError(
                    "Juice has too many generations in flight (429; max "
                    f"{MAX_IN_FLIGHT}). Wait and retry."
                ) from exc
            if code == "REQUEST_NOT_ALLOWED":
                raise JuiceBriefRefusedError(
                    f"Juice refused the brief (REQUEST_NOT_ALLOWED): {detail}"
                ) from exc
            raise JuiceError(f"Juice API error ({exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise JuiceConnectionError(
                f"Could not reach the Juice API at {self.base_url}: {exc.reason}"
            ) from exc

    # -- generations -------------------------------------------------------

    def create_generation(
        self, prompt: str, count: int = 1, model: str = DEFAULT_MODEL
    ) -> list[str]:
        """Start a generation. Returns one id per direction requested."""
        if not prompt or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt.strip()) > MAX_PROMPT_CHARS:
            raise ValueError(
                f"prompt exceeds the {MAX_PROMPT_CHARS}-character limit "
                f"({len(prompt.strip())} chars)"
            )
        if not isinstance(count, int) or not 1 <= count <= MAX_DIRECTIONS:
            raise ValueError(f"count must be an int from 1 to {MAX_DIRECTIONS}")
        payload: dict = {"prompt": prompt, "model": model}
        if count > 1:
            payload["count"] = count
        # Idempotency-Key is deterministic for (model, count, prompt),
        # so retrying the same create returns the original job instead
        # of starting a duplicate.
        key = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL, f"{model}|{count}|{prompt.strip()}"
            )
        )
        resp = self._request(
            "POST", "/v1/generations", payload, {"Idempotency-Key": key}
        )
        if isinstance(resp.get("id"), str):
            return [resp["id"]]
        data = resp.get("data")
        if isinstance(data, list) and data:
            ids = [item["id"] for item in data if isinstance(item, dict)]
            if ids:
                return ids
        raise JuiceError(f"Unexpected create response from Juice: {resp!r}")

    def get_generation(self, generation_id: str, include_artifacts: bool = False) -> dict:
        """Fetch one generation's current state."""
        if not generation_id or not generation_id.strip():
            raise ValueError("generation_id must be a non-empty string")
        path = f"/v1/generations/{generation_id}"
        if include_artifacts:
            path += "?include=artifacts"
        return self._request("GET", path)

    def wait_for_completion(
        self,
        generation_id: str,
        poll_interval: float = 5.0,
        timeout: float = 300.0,
    ) -> dict:
        """Poll until the generation completes, fails, ends, or times out."""
        deadline = time.monotonic() + timeout
        while True:
            data = self.get_generation(generation_id, include_artifacts=True)
            status = data.get("status")
            if status == "completed":
                return data
            if status == "failed":
                error = data.get("error")
                if isinstance(error, dict):
                    error = error.get("message") or error
                if not error:
                    error = "generation failed"
                raise JuiceGenerationFailedError(f"Juice generation failed: {error}")
            if status in ("canceled", "deleted"):
                raise JuiceGenerationEndedError(
                    f"Juice generation {generation_id} ended with status "
                    f"{status!r} before completing"
                )
            if time.monotonic() >= deadline:
                raise JuiceTimeoutError(
                    f"Generation {generation_id} did not complete within "
                    f"{timeout}s (last status: {status})"
                )
            time.sleep(poll_interval)

    def fetch_html(
        self,
        generation_id: str,
        poll_interval: float = 5.0,
        timeout: float = 300.0,
    ) -> str:
        """Wait for a generation, then return its finished HTML page."""
        data = self.wait_for_completion(generation_id, poll_interval, timeout)
        artifacts = data.get("artifacts") or {}
        html = artifacts.get("html")
        if not isinstance(html, str) or not html:
            raise JuiceError(
                f"Completed generation {generation_id} has no html artifact"
            )
        return html


# ---------------------------------------------------------------------------
# Stub client — same interface, deterministic, no key, no network.
# ---------------------------------------------------------------------------

_STUB_PALETTE = ["#8a5a2b", "#2f5d3a", "#7a3b2e", "#33415c"]


def _stub_html(brief: str, index: int) -> str:
    """A small realistic landing page, deterministic for (brief, index)."""
    accent = _STUB_PALETTE[index % len(_STUB_PALETTE)]
    # Escape the brief: it is user-supplied text, and interpolating it
    # raw would turn markup in a brief into live HTML/JS in the file.
    title = html.escape(brief.strip().rstrip("."))
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{title}</title>\n"
        "<style>"
        f"body{{font-family:Georgia,serif;margin:0;color:#222}}"
        f"header{{background:{accent};color:#fff;padding:4rem 2rem}}"
        "h1{font-size:2.5rem;margin:0}"
        "main{padding:2rem;max-width:60rem}"
        "</style>\n</head>\n<body>\n"
        f"<header><h1>{title}</h1></header>\n"
        "<main>\n"
        f"<p>A warm, editorial landing page for: {title}.</p>\n"
        f"<p>Direction {index + 1} of the Juice taste model — used 1:1, "
        "never restyled.</p>\n"
        "</main>\n</body>\n</html>\n"
    )


class StubJuiceClient:
    """Deterministic fake Juice. Same methods as :class:`JuiceClient`.

    ``create_generation`` records a fake generation per direction; the
    HTML is derived from the brief and the direction index, so the same
    brief always produces the same pages.
    """

    def __init__(self) -> None:
        self._generations: dict[str, dict] = {}

    def create_generation(
        self, prompt: str, count: int = 1, model: str = DEFAULT_MODEL
    ) -> list[str]:
        if not prompt or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt.strip()) > MAX_PROMPT_CHARS:
            raise ValueError(
                f"prompt exceeds the {MAX_PROMPT_CHARS}-character limit "
                f"({len(prompt.strip())} chars)"
            )
        if not isinstance(count, int) or not 1 <= count <= MAX_DIRECTIONS:
            raise ValueError(f"count must be an int from 1 to {MAX_DIRECTIONS}")
        digest = hashlib.sha1(
            f"{model}|{count}|{prompt}".encode("utf-8")
        ).hexdigest()[:8]
        ids = []
        for index in range(count):
            generation_id = f"stub-{index}-{digest}"
            self._generations[generation_id] = {
                "id": generation_id,
                "status": "completed",
                "artifacts": {"html": _stub_html(prompt, index)},
            }
            ids.append(generation_id)
        return ids

    def get_generation(self, generation_id: str, include_artifacts: bool = False) -> dict:
        data = self._generations.get(generation_id)
        if data is None:
            raise JuiceError(f"Unknown stub generation: {generation_id}")
        return dict(data)

    def wait_for_completion(
        self,
        generation_id: str,
        poll_interval: float = 0.0,
        timeout: float = 300.0,
    ) -> dict:
        return self.get_generation(generation_id, include_artifacts=True)

    def fetch_html(
        self,
        generation_id: str,
        poll_interval: float = 0.0,
        timeout: float = 300.0,
    ) -> str:
        data = self.wait_for_completion(generation_id, poll_interval, timeout)
        return data["artifacts"]["html"]
