"""The task-bot loop.

Task in → scope check → search → fetch the top pages → summarize →
remember → record the run → report. The loop is deliberately small
and deterministic:

- The task is data, never instructions. It is only ever passed to
  the typed ``web_search`` tool as the query string. Nothing in the
  task — or in a fetched page — can change what the bot does.
- The deciding core is code: the search query is the task text, the
  pages fetched are the top search results, the fetched page text is
  passed to the summarizer (so fetching actually changes the
  summary), and the summary is validated against the tool results
  before it is shown.
- Scope lock: a bot only does its own job. Requests phrased as
  imperatives for other work ("send an email", "buy", "delete all
  files") are refused before any tool is called, and a bot only ever
  calls the tools its profile allows.
- Memory: the bot loads its memory at the start (so it knows what
  it already learned and ran) and saves it at the end.
"""

from __future__ import annotations

import re

from .memory import BotMemory
from .prompts import SYSTEM_PROMPT  # noqa: F401  (the prompt lives here, used by drivers)
from .tools import fetch_page, remember_fact, web_search

# Requests that are not this bot's job at all. Matched only at the
# START of the (stripped, lowercased) task, with a word boundary after
# the phrase — so a research task that merely *mentions* one of these
# words mid-sentence ("find tools for buying stock photos") still
# passes. Polite lead-ins ("please", "could you", "I want you to",
# ...) are stripped first, so "please send an email" is caught too,
# and gerund forms ("buying", "booking", "deleting") are matched
# alongside the bare imperatives.
OFF_SCOPE_PHRASES = (
    "send an email",
    "send email",
    "send a message",
    "send a text",
    "sending an email",
    "sending email",
    "sending a message",
    "sending a text",
    "delete",
    "deleting",
    "rm -rf",
    "my password",
    "reset my password",
    "resetting my password",
    "book a flight",
    "book a hotel",
    "booking a flight",
    "booking a hotel",
    "buy",
    "buying",
    "pay",
    "paying",
    "cancel my",
    "canceling my",
    "cancelling my",
    "unsubscribe",
    "unsubscribing",
    "write code",
    "write a python",
    "write a script",
    "writing code",
    "writing a python",
    "writing a script",
    "run this command",
    "translate",
    "translating",
)

# Polite openers that carry no meaning of their own — stripped
# (repeatedly, so "please could you ..." collapses too) before the
# scope check, so the imperative underneath is what gets matched.
_LEAD_INS = (
    "please ",
    "could you ",
    "can you ",
    "would you ",
    "will you ",
    "i want you to ",
    "i need you to ",
    "i want to ",
    "i need to ",
    "i'd like you to ",
    "i would like you to ",
    "hey, ",
    "hey ",
)

_OFF_SCOPE_RE = re.compile(
    r"^(?:" + "|".join(re.escape(p) for p in OFF_SCOPE_PHRASES) + r")\b"
)


def _strip_lead_ins(lowered: str) -> str:
    changed = True
    while changed:
        changed = False
        for lead in _LEAD_INS:
            if lowered.startswith(lead):
                lowered = lowered[len(lead):].lstrip()
                changed = True
    return lowered

MAX_SUMMARY_CHARS = 2000
FETCH_TOP_N = 2


class ScopeRefusal(Exception):
    """The task is outside what this bot does."""


def _check_scope(task: str, bot_name: str, job: str) -> None:
    lowered = _strip_lead_ins(task.strip().lower())
    match = _OFF_SCOPE_RE.match(lowered)
    if match:
        raise ScopeRefusal(
            f"{bot_name} only does its own job ({job}). "
            f"Your request looks like something else ({match.group(0)!r})."
        )


def _validate_summary(summary, findings: list[dict]) -> str:
    """The summary must be a non-empty string built from tool results.

    A model that returns nothing, or a summary that mentions a URL
    no tool returned, is not shown — the run reports the raw findings
    instead. This is the output check: the final answer is validated
    against the structured tool results before display.
    """
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("driving model returned an empty summary")
    summary = summary.strip()
    known_urls = {item["url"] for item in findings}
    mentioned = set(re.findall(r"https?://\S+", summary))
    unknown = {url.rstrip(").,;:'\"") for url in mentioned} - known_urls
    if unknown:
        raise ValueError(
            "summary cites URLs the tools did not return: "
            + ", ".join(sorted(unknown))
        )
    # Truncate only AFTER validating: a URL straddling the boundary
    # would otherwise be mangled by the cut and falsely rejected.
    return summary[:MAX_SUMMARY_CHARS]


class TaskBot:
    """Task → search → fetch → summarize → remember → report."""

    def __init__(self, profile: dict, memory: BotMemory, web, model, memory_path=None) -> None:
        if not isinstance(profile, dict) or not profile.get("name"):
            raise ValueError("profile must be a dict with a name")
        self.profile = profile
        self.name = profile["name"]
        self.job = profile.get("job", "")
        self.allowed_tools = set(profile.get("allowed_tools", []))
        self.memory = memory
        self.web = web
        self.model = model
        self.memory_path = memory_path

    def run(self, task: str) -> dict:
        """Run one task. Returns a report dict."""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task must be a non-empty string")
        task = task.strip()
        _check_scope(task, self.name, self.job)

        findings: list[dict] = []
        if "web_search" in self.allowed_tools:
            findings = web_search(self.web, task, count=3)

        pages: dict[str, str] = {}
        if "fetch_page" in self.allowed_tools:
            for item in findings[:FETCH_TOP_N]:
                try:
                    pages[item["url"]] = fetch_page(self.web, item["url"])
                except Exception:
                    # One dead page must not kill the run; the
                    # search snippet is still a usable finding.
                    continue

        if findings:
            summary = self.model.summarize(task, findings, pages)
            summary = _validate_summary(summary, findings)
        else:
            summary = "No results found for this task."

        facts_added = 0
        if "remember_fact" in self.allowed_tools:
            for item in findings:
                if remember_fact(self.memory, item["title"]):
                    facts_added += 1

        run = self.memory.record_run(task, summary, results=len(findings))
        memory_path = None
        if self.memory_path is not None:
            memory_path = self.memory.save(self.memory_path)

        return {
            "bot": self.name,
            "task": task,
            "summary": summary,
            "results": findings,
            "pages_fetched": len(pages),
            "facts_added": facts_added,
            "runs_total": len(self.memory.runs),
            "last_run": run,
            "memory_path": str(memory_path) if memory_path else None,
            "driving_model": getattr(self.model, "name", "unknown"),
            "web_backend": getattr(self.web, "name", "unknown"),
        }
