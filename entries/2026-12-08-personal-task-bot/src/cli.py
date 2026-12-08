"""One-command demo for the personal task-bot entry.

Usage (from this entry's directory)::

    python -m src.cli run --bot research-assistant "find this week's trending AI tools"
    python -m src.cli run                     # default bot, default task
    python -m src.cli list
    python -m src.cli schedule --bot research-assistant --task "find this week's trending AI tools"

Two modes, chosen by flags — no key needed either way:

- STUB web (default): no network. Deterministic fake search results,
  so the demo runs with zero setup. The driving model is also the
  stub unless ``GEMINI_API_KEY`` is set and LiteLLM is installed.
- LIVE web (``--live``): real DuckDuckGo search and page fetches.
  Needs network; no API key. The driving model is still the stub
  unless ``GEMINI_API_KEY`` is set and LiteLLM is installed.

A bot's memory lives in ``memory/<bot-name>.json`` next to this
entry (override with ``--memory-dir``). Bots are profiles in
``bots/*.json`` (override with ``--bots-dir``).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from .agent import ScopeRefusal, TaskBot
from .memory import BotMemory
from .model import get_driving_model
from .tools import DuckDuckGoSearch, SearchError, StubWeb

DEFAULT_TASK = "find this week's trending AI tools"
DEFAULT_BOT = "research-assistant"


def _entry_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def load_profile(bots_dir: Path, name: str) -> dict:
    """Load ``bots/<name>.json``. Raises ValueError when it is missing."""
    path = bots_dir / f"{name}.json"
    if not path.exists():
        available = sorted(p.stem for p in bots_dir.glob("*.json"))
        raise ValueError(
            f"no bot named {name!r} in {bots_dir}"
            + (f" (available: {', '.join(available)})" if available else "")
        )
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"bot profile is not valid JSON: {path}") from exc
    if not isinstance(profile, dict) or profile.get("name") != name:
        raise ValueError(f"bot profile {path} must be a dict named {name!r}")
    return profile


def list_bots(bots_dir: Path) -> list[dict]:
    profiles = []
    for path in sorted(bots_dir.glob("*.json")):
        try:
            profiles.append(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return [p for p in profiles if isinstance(p, dict) and p.get("name")]


def build_bot(args) -> TaskBot:
    entry = _entry_dir()
    bots_dir = Path(args.bots_dir) if args.bots_dir else entry / "bots"
    memory_dir = Path(args.memory_dir) if args.memory_dir else entry / "memory"
    profile = load_profile(bots_dir, args.bot)
    memory_path = memory_dir / f"{args.bot}.json"
    memory = BotMemory.load(memory_path, profile)
    web = DuckDuckGoSearch() if args.live else StubWeb()
    model = get_driving_model()
    return TaskBot(profile, memory, web, model, memory_path=memory_path)


def cmd_run(args) -> int:
    try:
        bot = build_bot(args)
        report = bot.run(args.task)
    except ScopeRefusal as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    except (SearchError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Bot: {report['bot']}")
    print(f"Task: {report['task']}")
    print(f"Web: {report['web_backend']}")
    print(f"Driving model: {report['driving_model']}")
    print(f"Results: {len(report['results'])} "
          f"({report['pages_fetched']} pages fetched)")
    print()
    print(report["summary"])
    print()
    print(f"Memory: {report['memory_path']} "
          f"({report['facts_added']} new facts, "
          f"{report['runs_total']} runs total)")
    if report["web_backend"] == "stub":
        print(
            "Stub web — deterministic offline demo data, not a live "
            "search. Run with --live for the real web."
        )
    return 0


def cmd_list(args) -> int:
    entry = _entry_dir()
    bots_dir = Path(args.bots_dir) if args.bots_dir else entry / "bots"
    profiles = list_bots(bots_dir)
    if not profiles:
        print(f"No bots found in {bots_dir}")
        return 1
    for profile in profiles:
        tools = ", ".join(profile.get("allowed_tools", []))
        print(f"{profile['name']}: {profile.get('job', '')}")
        print(f"  tools: {tools}")
    return 0


def cmd_schedule(args) -> int:
    entry = _entry_dir()
    bots_dir = Path(args.bots_dir) if args.bots_dir else entry / "bots"
    try:
        load_profile(bots_dir, args.bot)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not 0 <= args.hour <= 23:
        print("Error: --hour must be 0-23", file=sys.stderr)
        return 1
    if not 0 <= args.minute <= 59:
        print("Error: --minute must be 0-59", file=sys.stderr)
        return 1
    if not args.task.strip():
        print("Error: task must be a non-empty string", file=sys.stderr)
        return 1
    # Quote the task for the shell: single-quote it, escaping any
    # single quotes inside. Quote the bot name and the cd path too —
    # a bot named "my bot" must not split the cron line in two.
    quoted = "'" + args.task.replace("'", "'\\''") + "'"
    line = (
        f"{args.minute} {args.hour} * * * "
        f"cd {shlex.quote(str(entry))} && python3 -m src.cli run "
        f"--bot {shlex.quote(args.bot)} {quoted} >> runs.log 2>&1"
    )
    print("Add this line with `crontab -e` to run the bot on a schedule:")
    print(line)
    print()
    print(
        "It runs in STUB web mode by default; add --live after `run` "
        "for the real web, and set GEMINI_API_KEY in the crontab "
        "environment for live driving."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Personal task-bot: one bot per job, with memory."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run a bot on a task.")
    run_p.add_argument("--bot", default=DEFAULT_BOT)
    run_p.add_argument("task", nargs="?", default=DEFAULT_TASK)
    run_p.add_argument("--live", action="store_true",
                       help="Use the real web instead of stub data.")
    run_p.add_argument("--bots-dir", default=None)
    run_p.add_argument("--memory-dir", default=None)
    run_p.set_defaults(func=cmd_run)

    list_p = sub.add_parser("list", help="List configured bots.")
    list_p.add_argument("--bots-dir", default=None)
    list_p.set_defaults(func=cmd_list)

    sched_p = sub.add_parser(
        "schedule", help="Print a cron line for running a bot on a schedule."
    )
    sched_p.add_argument("--bot", default=DEFAULT_BOT)
    sched_p.add_argument("--task", default=DEFAULT_TASK)
    sched_p.add_argument("--hour", type=int, default=8)
    sched_p.add_argument("--minute", type=int, default=0)
    sched_p.add_argument("--bots-dir", default=None)
    sched_p.set_defaults(func=cmd_schedule)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
