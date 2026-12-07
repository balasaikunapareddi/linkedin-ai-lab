"""Tests for the Juice REST client — all with a fake transport.

No key, no network: ``urlopen`` is injected, so the client is driven
entirely by scripted responses.
"""

import io
import json
import urllib.error

import pytest

from src.juice_client import (
    JuiceAuthError,
    JuiceBriefRefusedError,
    JuiceClient,
    JuiceConnectionError,
    JuiceError,
    JuiceGenerationEndedError,
    JuiceGenerationFailedError,
    JuiceInsufficientFundsError,
    JuiceRateLimitError,
    JuiceTimeoutError,
    StubJuiceClient,
)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Returns scripted responses (or raises scripted errors), in order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append((req.get_method(), req.full_url))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResponse(item)


def http_error(code, body):
    return urllib.error.HTTPError(
        "https://api.tryjuice.ai/v1/generations",
        code,
        "error",
        {},
        io.BytesIO(json.dumps(body).encode("utf-8")),
    )


def client_with(script):
    return JuiceClient("test-key", urlopen=FakeOpener(script))


# -- create ---------------------------------------------------------------

def test_create_returns_single_id():
    client = client_with([{"id": "gen-1", "status": "pending"}])
    assert client.create_generation("A bakery page") == ["gen-1"]


def test_create_count_returns_one_id_per_direction():
    client = client_with(
        [
            {
                "object": "list",
                "data": [{"id": "gen-a"}, {"id": "gen-b"}, {"id": "gen-c"}],
            }
        ]
    )
    assert client.create_generation("A bakery page", count=3) == [
        "gen-a",
        "gen-b",
        "gen-c",
    ]


def test_create_rejects_empty_prompt_and_bad_count():
    client = client_with([])
    with pytest.raises(ValueError):
        client.create_generation("   ")
    with pytest.raises(ValueError):
        client.create_generation("x", count=0)
    with pytest.raises(ValueError):
        client.create_generation("x", count=5)


def test_client_requires_key_and_redacts_it():
    with pytest.raises(ValueError):
        JuiceClient("")
    client = JuiceClient("secret-key")
    assert "secret-key" not in repr(client)


# -- polling ---------------------------------------------------------------

def _completed(generation_id="gen-1"):
    return {
        "id": generation_id,
        "status": "completed",
        "artifacts": {"html": "<html>bakery</html>"},
    }


def test_poll_pending_then_completed():
    client = client_with(
        [
            {"id": "gen-1", "status": "pending"},
            {"id": "gen-1", "status": "processing"},
            _completed(),
        ]
    )
    data = client.wait_for_completion("gen-1", poll_interval=0, timeout=60)
    assert data["status"] == "completed"


def test_fetch_html_returns_page_exactly():
    client = client_with([_completed()])
    assert client.fetch_html("gen-1", poll_interval=0) == "<html>bakery</html>"


def test_failed_generation_raises():
    client = client_with([{"id": "gen-1", "status": "failed", "error": "boom"}])
    with pytest.raises(JuiceGenerationFailedError):
        client.wait_for_completion("gen-1", poll_interval=0)


def test_failed_generation_uses_error_message_not_dict():
    client = client_with(
        [
            {
                "id": "gen-1",
                "status": "failed",
                "error": {"message": "out of memory", "code": "OOM"},
            }
        ]
    )
    with pytest.raises(JuiceGenerationFailedError) as exc_info:
        client.wait_for_completion("gen-1", poll_interval=0)
    assert "out of memory" in str(exc_info.value)
    assert "{'message'" not in str(exc_info.value)


def test_canceled_generation_raises_distinct_error():
    client = client_with([{"id": "gen-1", "status": "canceled"}])
    with pytest.raises(JuiceGenerationEndedError):
        client.wait_for_completion("gen-1", poll_interval=0)


def test_deleted_generation_raises_distinct_error():
    client = client_with([{"id": "gen-1", "status": "deleted"}])
    with pytest.raises(JuiceGenerationEndedError):
        client.wait_for_completion("gen-1", poll_interval=0)


def test_poll_timeout_raises():
    # Several pending responses, small positive timeout, poll_interval
    # small: the loop must time out on the deadline, not on the
    # instant (timeout=0) path, and must not run out of scripted
    # responses first.
    client = client_with([{"id": "gen-1", "status": "pending"}] * 100)
    with pytest.raises(JuiceTimeoutError):
        client.wait_for_completion("gen-1", poll_interval=0.01, timeout=0.05)


# -- error mapping ---------------------------------------------------------

def test_401_maps_to_auth_error():
    client = client_with([http_error(401, {"message": "bad key"})])
    with pytest.raises(JuiceAuthError):
        client.create_generation("x")


def test_402_maps_to_insufficient_funds():
    client = client_with(
        [http_error(402, {"code": "INSUFFICIENT_FUNDS", "message": "no credits"})]
    )
    with pytest.raises(JuiceInsufficientFundsError):
        client.create_generation("x")


def test_429_maps_to_rate_limit():
    client = client_with([http_error(429, {"message": "too many"})])
    with pytest.raises(JuiceRateLimitError):
        client.create_generation("x")


def test_refused_brief_maps_to_brief_error():
    # Docs put REQUEST_NOT_ALLOWED at 403, not 400.
    client = client_with(
        [http_error(403, {"code": "REQUEST_NOT_ALLOWED", "message": "nope"})]
    )
    with pytest.raises(JuiceBriefRefusedError):
        client.create_generation("x")


def test_network_failure_maps_to_connection_error():
    opener = FakeOpener([urllib.error.URLError("dns down")])
    client = JuiceClient("test-key", urlopen=opener)
    with pytest.raises(JuiceConnectionError):
        client.create_generation("x")


# -- stub client ------------------------------------------------------------

def test_stub_is_deterministic():
    stub = StubJuiceClient()
    first = stub.create_generation("A bakery page", count=2)
    second = stub.create_generation("A bakery page", count=2)
    assert first == second
    assert stub.fetch_html(first[0]) == stub.fetch_html(second[0])
    assert "bakery" in stub.fetch_html(first[0])
    assert stub.fetch_html(first[0]) != stub.fetch_html(first[1])


def test_stub_rejects_unknown_generation():
    with pytest.raises(JuiceError):
        StubJuiceClient().fetch_html("nope")


def test_stub_html_escapes_brief_markup():
    stub = StubJuiceClient()
    generation_id = stub.create_generation(
        "A page <script>alert(1)</script> for a bakery", count=1
    )[0]
    page = stub.fetch_html(generation_id)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_create_sends_stable_idempotency_key():
    captured = []
    opener = FakeOpener(
        [
            {"id": "gen-1", "status": "pending"},
            {"id": "gen-2", "status": "pending"},
            {"id": "gen-3", "status": "pending"},
        ]
    )

    def capturing(req, timeout=None):
        captured.append(req)
        return opener(req, timeout=timeout)

    client = JuiceClient("test-key", urlopen=capturing)
    client.create_generation("A bakery page")
    client.create_generation("A bakery page")
    client.create_generation("A different page")
    keys = [req.get_header("Idempotency-key") for req in captured]
    assert all(keys)
    assert keys[0] == keys[1]  # same prompt retried → same job
    assert keys[0] != keys[2]  # different prompt → different job


def test_requests_carry_browser_shaped_user_agent():
    # Juice's API sits behind Cloudflare, which rejects Python's
    # default urllib User-Agent with a 403 (error code 1010).
    captured = []
    opener = FakeOpener([{"id": "gen-1", "status": "pending"}])

    def capturing(req, timeout=None):
        captured.append(req)
        return opener(req, timeout=timeout)

    client = JuiceClient("test-key", urlopen=capturing)
    client.create_generation("A bakery page")
    ua = captured[0].get_header("User-agent")
    assert ua
    assert not ua.startswith("Python-urllib")
    assert "juice-client" in ua


def test_create_rejects_overlong_prompt():
    client = client_with([])
    with pytest.raises(ValueError):
        client.create_generation("x" * 32001)
    with pytest.raises(ValueError):
        StubJuiceClient().create_generation("x" * 32001)
    # Exactly at the cap is fine.
    assert StubJuiceClient().create_generation("x" * 32000)
