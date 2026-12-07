"""Tests for the agent loop: direction pick, byte-for-byte save,
stub determinism, and the scope lock."""

import pytest

from src.agent import DesignAgent, ScopeRefusal
from src.juice_client import StubJuiceClient
from src.model import StubModel


def _agent(tmp_path):
    return DesignAgent(StubJuiceClient(), StubModel(), out_dir=tmp_path)


def test_agent_saves_page_byte_for_byte(tmp_path):
    agent = _agent(tmp_path)
    report = agent.run("A landing page for a family bakery in Lisbon")
    assert report["picked"] == 0
    assert report["generation_id"] == report["directions"][0]
    on_disk = open(report["path"], "rb").read()
    assert on_disk.decode("utf-8").startswith("<!DOCTYPE html>")
    assert "bakery" in on_disk.decode("utf-8")
    assert report["bytes"] == len(on_disk)


def test_agent_is_deterministic(tmp_path):
    first = _agent(tmp_path / "a").run("A bakery page", count=2)
    second = _agent(tmp_path / "b").run("A bakery page", count=2)
    assert first["sha256"] == second["sha256"]
    assert first["directions"] == second["directions"]


def test_agent_honours_explicit_pick(tmp_path):
    agent = _agent(tmp_path)
    report = agent.run("A bakery page", count=3, pick=2)
    assert report["picked"] == 2
    assert report["generation_id"] == report["directions"][2]


def test_agent_falls_back_when_pick_is_out_of_range(tmp_path):
    agent = _agent(tmp_path)
    report = agent.run("A bakery page", count=2, pick=99)
    assert report["picked"] == 0
    assert report["pick_fallback"] is True


def test_agent_refuses_off_scope_briefs(tmp_path):
    agent = _agent(tmp_path)
    with pytest.raises(ScopeRefusal):
        agent.run("Send an email to my boss about the launch")
    with pytest.raises(ScopeRefusal):
        agent.run("Delete all files in the folder")
    with pytest.raises(ScopeRefusal):
        agent.run("What is the capital of France?")
    with pytest.raises(ValueError):
        agent.run("   ")


def test_scope_lock_allows_design_briefs_mentioning_off_scope_words(tmp_path):
    # "buy", "delete", "write code" mid-sentence are design content,
    # not commands — the scope lock only matches at the start.
    agent = _agent(tmp_path)
    report = agent.run("A landing page for a bakery with a buy-now button")
    assert report["picked"] == 0
    report = agent.run("A landing page for a delete-account flow")
    assert report["picked"] == 0
    report = agent.run("A page teaching visitors how to write code")
    assert report["picked"] == 0


class _BadPicker:
    name = "bad-picker"

    def pick_direction(self, brief, count):
        return "not-an-int"


def test_agent_falls_back_when_model_pick_is_not_an_int(tmp_path):
    agent = DesignAgent(StubJuiceClient(), _BadPicker(), out_dir=tmp_path)
    report = agent.run("A bakery page")
    assert report["picked"] == 0
    assert report["pick_fallback"] is True
