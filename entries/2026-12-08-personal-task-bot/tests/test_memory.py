"""Tests for per-bot memory — no network, temp dirs only."""

import json

import pytest

from src.memory import BotMemory


def test_fresh_memory_from_profile(tmp_path):
    path = tmp_path / "research-assistant.json"
    profile = {
        "name": "research-assistant",
        "job": "Find trending AI tools.",
        "instructions": "Research only.",
    }
    mem = BotMemory.load(path, profile)
    assert mem.name == "research-assistant"
    assert mem.job == "Find trending AI tools."
    assert mem.facts == []
    assert mem.runs == []
    assert not path.exists()  # loading a missing file creates nothing


def test_save_load_round_trip(tmp_path):
    path = tmp_path / "bot.json"
    mem = BotMemory("news-brief", job="Brief me on AI news.")
    mem.remember("OpenMausBot is Apache 2.0.")
    mem.record_run("latest AI news", "Two items found.", results=2)
    mem.save(path)

    loaded = BotMemory.load(path)
    assert loaded.name == "news-brief"
    assert loaded.job == "Brief me on AI news."
    assert loaded.facts == ["OpenMausBot is Apache 2.0."]
    assert len(loaded.runs) == 1
    assert loaded.runs[0]["task"] == "latest AI news"
    assert loaded.runs[0]["results"] == 2
    assert loaded.runs[0]["finished_at"]


def test_remember_dedups_and_validates():
    mem = BotMemory("bot")
    assert mem.remember("  spaced   fact  ") is True
    assert mem.remember("spaced fact") is False  # same fact, normalized
    assert mem.facts == ["spaced fact"]
    with pytest.raises(ValueError):
        mem.remember("   ")
    with pytest.raises(ValueError):
        mem.remember(123)


def test_record_run_appends_in_order(tmp_path):
    mem = BotMemory("bot")
    mem.record_run("task one", "summary one", results=1)
    mem.record_run("task two", "summary two", results=0)
    assert [r["task"] for r in mem.runs] == ["task one", "task two"]
    assert mem.runs[0]["summary"] == "summary one"
    with pytest.raises(ValueError):
        mem.record_run("   ", "x", results=0)


def test_corrupt_memory_file_raises(tmp_path):
    path = tmp_path / "bot.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        BotMemory.load(path)


def test_wrong_shape_memory_file_raises(tmp_path):
    path = tmp_path / "bot.json"
    path.write_text(json.dumps(["a", "list"]), encoding="utf-8")
    with pytest.raises(ValueError):
        BotMemory.load(path)


def test_recall_mentions_facts_and_recent_runs():
    mem = BotMemory("research-assistant", job="Find tools.")
    mem.remember("Juice-1 is a taste model.")
    mem.record_run("find trending tools", "Three tools found.", results=3)
    text = mem.recall()
    assert "research-assistant" in text
    assert "Juice-1 is a taste model." in text
    assert "find trending tools" in text


def test_load_rejects_facts_not_a_list(tmp_path):
    path = tmp_path / "bot.json"
    path.write_text(
        json.dumps({"name": "bot", "facts": "not a list", "runs": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        BotMemory.load(path)


def test_load_rejects_runs_not_list_of_dicts(tmp_path):
    path = tmp_path / "bot.json"
    path.write_text(
        json.dumps({"name": "bot", "facts": [], "runs": ["not a dict"]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        BotMemory.load(path)


def test_recall_tolerates_run_missing_finished_at(tmp_path):
    path = tmp_path / "bot.json"
    path.write_text(
        json.dumps(
            {
                "name": "bot",
                "facts": [],
                "runs": [
                    {"task": "find tools", "summary": "done", "results": 1}
                ],
            }
        ),
        encoding="utf-8",
    )
    mem = BotMemory.load(path)
    text = mem.recall()
    assert "find tools" in text


def test_memory_name_must_be_non_empty():
    with pytest.raises(ValueError):
        BotMemory("   ")
