"""Tests for the driving-model adapter and the CLI.

The CLI is exercised in stub mode only — no key, no network.
"""

import os
import sys

import pytest

from src.cli import DEFAULT_BRIEF, main
from src.model import LiteLLMModel, StubModel, get_driving_model


def test_stub_model_always_picks_first():
    assert StubModel().pick_direction("anything", 4) == 0


def test_factory_returns_stub_without_gemini_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert isinstance(get_driving_model(), StubModel)


def test_factory_returns_stub_when_litellm_missing(monkeypatch):
    # Block the import outright (sys.modules entry of None makes
    # `import litellm` raise ImportError), so the test passes whether
    # or not LiteLLM happens to be installed in this environment.
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setitem(sys.modules, "litellm", None)
    assert isinstance(get_driving_model(), StubModel)


def test_litellm_model_fails_cleanly_without_litellm():
    with pytest.raises(ImportError):
        LiteLLMModel()


def test_litellm_model_sends_system_prompt(monkeypatch):
    from src.prompts import SYSTEM_PROMPT

    class FakeMessage:
        content = "1"

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    calls = {}

    class FakeLiteLLM:
        @staticmethod
        def completion(model, messages):
            calls["model"] = model
            calls["messages"] = messages
            return FakeResponse()

    monkeypatch.setitem(sys.modules, "litellm", FakeLiteLLM)
    model = LiteLLMModel()
    assert model.pick_direction("A bakery page", 3) == 1
    assert calls["messages"][0]["role"] == "system"
    assert calls["messages"][0]["content"] == SYSTEM_PROMPT


def test_cli_stub_run_saves_a_page(tmp_path, monkeypatch):
    monkeypatch.delenv("JUICE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["--out", "out"]) == 0
    page = tmp_path / "out"
    files = list(page.glob("*.html"))
    assert len(files) == 1
    assert DEFAULT_BRIEF.split(" for ")[0] in files[0].read_text()


def test_cli_refuses_off_scope_brief(tmp_path, monkeypatch):
    monkeypatch.delenv("JUICE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["Send an email to my boss"]) == 2


def test_cli_multiple_directions(tmp_path, monkeypatch):
    monkeypatch.delenv("JUICE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["--count", "3", "--pick", "2", "--out", "out"]) == 0
    assert len(list((tmp_path / "out").glob("*.html"))) == 1
