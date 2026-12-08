"""Tests for the driving model factory and the CLI — no key, no network."""

import json
import sys
import types

import pytest

from src import cli as cli_module
from src.model import LiteLLMModel, StubModel, get_driving_model
from src.prompts import SYSTEM_PROMPT


# -- model factory ------------------------------------------------------------

def test_factory_returns_stub_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert isinstance(get_driving_model(), StubModel)


def test_factory_returns_stub_when_litellm_missing(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setitem(sys.modules, "litellm", None)
    assert isinstance(get_driving_model(), StubModel)


def test_stub_summarize_formats_findings():
    model = StubModel()
    findings = [
        {"title": "Tool A", "url": "https://a.example", "snippet": "Does A."},
        {"title": "Tool B", "url": "https://b.example", "snippet": "Does B."},
    ]
    summary = model.summarize("find tools", findings)
    assert "Tool A (https://a.example): Does A." in summary
    assert "Tool B (https://b.example): Does B." in summary
    assert model.summarize("find tools", []) == "No results found for this task."


def test_stub_summarize_includes_fetched_pages():
    model = StubModel()
    findings = [
        {"title": "Tool A", "url": "https://a.example", "snippet": "Does A."},
    ]
    base = model.summarize("find tools", findings)
    with_pages = model.summarize(
        "find tools", findings, {"https://a.example": "Page says ALPHA."}
    )
    assert with_pages != base
    assert "ALPHA" in with_pages
    assert "https://a.example" in with_pages
    # No pages passed: output is unchanged from before.
    assert base == "- Tool A (https://a.example): Does A."


def test_litellm_model_includes_fetched_pages(monkeypatch):
    calls = []

    class FakeMessage:
        content = "Tool A — does A. (https://a.example)"

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    fake = types.ModuleType("litellm")

    def completion(model, messages):
        calls.append((model, messages))
        return FakeResponse()

    fake.completion = completion
    monkeypatch.setitem(sys.modules, "litellm", fake)

    model = LiteLLMModel()
    model.summarize(
        "find tools",
        [{"title": "Tool A", "url": "https://a.example", "snippet": "Does A."}],
        {"https://a.example": "Page says ALPHA."},
    )
    user_content = calls[0][1][1]["content"]
    assert "ALPHA" in user_content
    assert "https://a.example" in user_content


def test_litellm_model_sends_system_prompt(monkeypatch):
    calls = []

    class FakeMessage:
        content = "Tool A — does A. (https://a.example)"

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        choices = [FakeChoice()]

    fake = types.ModuleType("litellm")

    def completion(model, messages):
        calls.append((model, messages))
        return FakeResponse()

    fake.completion = completion
    monkeypatch.setitem(sys.modules, "litellm", fake)

    model = LiteLLMModel()
    summary = model.summarize(
        "find tools",
        [{"title": "Tool A", "url": "https://a.example", "snippet": "Does A."}],
    )
    assert summary.startswith("Tool A")
    sent_model, messages = calls[0]
    assert sent_model == "gemini/gemini-3.5-flash-lite"
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == SYSTEM_PROMPT


# -- CLI ----------------------------------------------------------------------

def _write_bot(bots_dir, name, job="Find tools."):
    bots_dir.mkdir(parents=True, exist_ok=True)
    profile = {
        "name": name,
        "job": job,
        "instructions": "Research only.",
        "allowed_tools": ["web_search", "fetch_page", "remember_fact"],
    }
    (bots_dir / f"{name}.json").write_text(json.dumps(profile), encoding="utf-8")
    return profile


def test_cli_list_shows_bots(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    _write_bot(bots_dir, "research-assistant")
    _write_bot(bots_dir, "news-brief", job="Brief me on AI news.")
    assert cli_module.main(["list", "--bots-dir", str(bots_dir)]) == 0
    out = capsys.readouterr().out
    assert "research-assistant: Find tools." in out
    assert "news-brief: Brief me on AI news." in out
    assert "web_search" in out


def test_cli_schedule_prints_cron_line(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    _write_bot(bots_dir, "research-assistant")
    assert cli_module.main([
        "schedule", "--bot", "research-assistant",
        "--task", "find this week's trending AI tools",
        "--hour", "8", "--minute", "30",
        "--bots-dir", str(bots_dir),
    ]) == 0
    out = capsys.readouterr().out
    assert "30 8 * * *" in out
    assert "research-assistant" in out
    # The task is shell-quoted in the cron line, so the apostrophe is
    # escaped — assert on the fragments either side of it.
    assert "find this week" in out
    assert "trending AI tools" in out
    assert "crontab -e" in out


def test_cli_schedule_quotes_bot_name_with_space(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    _write_bot(bots_dir, "my bot")
    assert cli_module.main([
        "schedule", "--bot", "my bot",
        "--task", "find tools",
        "--bots-dir", str(bots_dir),
    ]) == 0
    out = capsys.readouterr().out
    assert "--bot 'my bot'" in out


@pytest.mark.parametrize("hour,minute", [(25, 0), (8, 99)])
def test_cli_schedule_rejects_out_of_range_time(tmp_path, capsys, hour, minute):
    bots_dir = tmp_path / "bots"
    _write_bot(bots_dir, "research-assistant")
    assert cli_module.main([
        "schedule", "--bot", "research-assistant",
        "--task", "find tools",
        "--hour", str(hour), "--minute", str(minute),
        "--bots-dir", str(bots_dir),
    ]) == 1
    out = capsys.readouterr().out
    assert f"{minute} {hour} * * *" not in out


def test_cli_run_bad_memory_path_exits_cleanly(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    _write_bot(bots_dir, "research-assistant")
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    code = cli_module.main([
        "run", "--bot", "research-assistant",
        "find this week's trending AI tools",
        "--bots-dir", str(bots_dir),
        "--memory-dir", str(blocker / "memory"),
    ])
    assert code == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "Error:" in err


def test_cli_schedule_rejects_unknown_bot(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    assert cli_module.main([
        "schedule", "--bot", "nope", "--task", "x",
        "--bots-dir", str(bots_dir),
    ]) == 1


def test_cli_run_end_to_end_stub(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    memory_dir = tmp_path / "memory"
    _write_bot(bots_dir, "research-assistant")
    assert cli_module.main([
        "run", "--bot", "research-assistant",
        "find this week's trending AI tools",
        "--bots-dir", str(bots_dir),
        "--memory-dir", str(memory_dir),
    ]) == 0
    out = capsys.readouterr().out
    assert "Bot: research-assistant" in out
    assert "OpenMausBot" in out
    assert "Stub web" in out
    memory_file = memory_dir / "research-assistant.json"
    assert memory_file.exists()
    data = json.loads(memory_file.read_text(encoding="utf-8"))
    assert len(data["runs"]) == 1
    assert len(data["facts"]) == 3


def test_cli_run_scope_refusal_exit_code(tmp_path, capsys):
    bots_dir = tmp_path / "bots"
    memory_dir = tmp_path / "memory"
    _write_bot(bots_dir, "research-assistant")
    assert cli_module.main([
        "run", "--bot", "research-assistant",
        "send an email to Alice",
        "--bots-dir", str(bots_dir),
        "--memory-dir", str(memory_dir),
    ]) == 2


def test_cli_run_unknown_bot_exit_code(tmp_path):
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    assert cli_module.main([
        "run", "--bot", "nope", "find tools",
        "--bots-dir", str(bots_dir),
        "--memory-dir", str(tmp_path / "memory"),
    ]) == 1


def test_load_profile_rejects_mismatched_name(tmp_path):
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    (bots_dir / "a.json").write_text(
        json.dumps({"name": "b", "job": "x"}), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        cli_module.load_profile(bots_dir, "a")


def test_load_profile_rejects_bad_json(tmp_path):
    bots_dir = tmp_path / "bots"
    bots_dir.mkdir()
    (bots_dir / "a.json").write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError):
        cli_module.load_profile(bots_dir, "a")
