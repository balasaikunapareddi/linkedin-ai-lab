"""Per-bot persistent memory.

Each bot keeps one small, human-readable JSON file at
``memory/<bot-name>.json`` holding its profile (name, job,
instructions), the facts it has learned, and a history of past runs
(task, short summary, when it ran, how many results it found). The
file is the bot's memory: it is loaded at the start of a run and
saved at the end, so the next run picks up where the last one left
off and the user never has to re-explain.

The file is plain JSON on purpose — the user can open it, read it,
and edit it by hand.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

MAX_FACTS = 100
MAX_RUNS = 50


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BotMemory:
    """One bot's memory, backed by a JSON file."""

    def __init__(
        self,
        name: str,
        job: str = "",
        instructions: str = "",
        facts: list[str] | None = None,
        runs: list[dict] | None = None,
    ) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("memory name must be a non-empty string")
        self.name = name.strip()
        self.job = job
        self.instructions = instructions
        self.facts: list[str] = list(facts or [])
        self.runs: list[dict] = list(runs or [])

    @classmethod
    def load(cls, path: str | Path, profile: dict | None = None) -> "BotMemory":
        """Load a memory file; start fresh from the profile if missing.

        A corrupt file raises ValueError — silently discarding a
        bot's memory would be worse than refusing to run.
        """
        path = Path(path)
        if not path.exists():
            profile = profile or {}
            return cls(
                name=profile.get("name") or path.stem,
                job=profile.get("job", ""),
                instructions=profile.get("instructions", ""),
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"Memory file is not valid JSON: {path}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            raise ValueError(f"Memory file has an unexpected shape: {path}")
        # Validate the inner types: a string in "facts" would otherwise
        # load as a list of single characters (silent corruption), and
        # a non-dict run record would break recall() later.
        facts = data.get("facts") or []
        runs = data.get("runs") or []
        if not isinstance(facts, list) or not all(
            isinstance(f, str) for f in facts
        ):
            raise ValueError(f"Memory file facts must be a list of strings: {path}")
        if not isinstance(runs, list) or not all(
            isinstance(r, dict) for r in runs
        ):
            raise ValueError(f"Memory file runs must be a list of dicts: {path}")
        return cls(
            name=data["name"],
            job=data.get("job", ""),
            instructions=data.get("instructions", ""),
            facts=facts,
            runs=runs,
        )

    def save(self, path: str | Path) -> Path:
        """Write the memory file (creating parent dirs as needed)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "name": self.name,
            "job": self.job,
            "instructions": self.instructions,
            "facts": self.facts[-MAX_FACTS:],
            "runs": self.runs[-MAX_RUNS:],
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return path

    def remember(self, fact: str) -> bool:
        """Record a fact. Returns True if it was new, False if known."""
        if not isinstance(fact, str) or not fact.strip():
            raise ValueError("fact must be a non-empty string")
        fact = " ".join(fact.strip().split())
        if fact in self.facts:
            return False
        self.facts.append(fact)
        return True

    def record_run(self, task: str, summary: str, results: int) -> dict:
        """Append one run to the history. Returns the run record."""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task must be a non-empty string")
        run = {
            "task": task.strip(),
            "summary": summary,
            "results": results,
            "finished_at": _utcnow_iso(),
        }
        self.runs.append(run)
        return run

    def recall(self) -> str:
        """A short text version of the memory, for the agent's context."""
        lines = [f"Bot: {self.name} — {self.job}"]
        if self.facts:
            lines.append("Facts learned:")
            lines.extend(f"- {fact}" for fact in self.facts[-10:])
        if self.runs:
            lines.append("Past runs:")
            for run in self.runs[-3:]:
                # Tolerate run records missing fields (e.g. hand-edited
                # files): fall back instead of raising KeyError.
                finished = run.get("finished_at", "unknown time")
                task = run.get("task", "")
                summary = run.get("summary", "")
                lines.append(f"- {finished}: {task} → {summary}")
        return "\n".join(lines)
