"""Typed tools the bot calls. Each tool validates its inputs and its
outputs — the agent never touches the network or the memory file
directly.

Two web backends share one interface:

- :class:`DuckDuckGoSearch` — the live backend. DuckDuckGo's lite
  HTML endpoint, stdlib ``urllib`` only, no API key. A browser-shaped
  User-Agent is sent: many endpoints (and the CDNs in front of them)
  reject Python's default urllib UA with a 403.
- :class:`StubWeb` — a deterministic fake with the same interface,
  so the demo and tests run with no network and no key. It returns
  canned results for the demo task and a generic honest answer
  ("no results in offline demo data") for anything else — it never
  pretends to have searched the real web.

``remember_fact`` writes to the bot's memory through the typed tool,
so every fact the bot keeps goes through validation and dedup.
"""

from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request

# Tool schemas, in the shape a model-facing tool registry expects.
TOOL_SCHEMAS = [
    {
        "name": "web_search",
        "description": (
            "Search the web for a query. Returns a list of results, "
            "each with a title, url, and snippet."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The search query."},
                "count": {
                    "type": "integer",
                    "description": "How many results (1-5).",
                    "minimum": 1,
                    "maximum": 5,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_page",
        "description": (
            "Fetch a URL from a search result and return its readable "
            "text, truncated to a few thousand characters."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The page URL."},
            },
            "required": ["url"],
        },
    },
    {
        "name": "remember_fact",
        "description": (
            "Record a fact in the bot's memory so later runs remember "
            "it. Returns True when the fact was new."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "fact": {"type": "string", "description": "The fact to remember."},
            },
            "required": ["fact"],
        },
    },
]

# Honest identifier: browser-shaped, but it says what it is.
USER_AGENT = (
    "Mozilla/5.0 (compatible; linkedin-ai-lab task-bot/1.0; "
    "+https://github.com/balasaikunapareddi/linkedin-ai-lab)"
)
SEARCH_URL = "https://html.duckduckgo.com/html/?q="
MAX_FETCH_CHARS = 4000
MAX_RESULTS = 5

# Canned offline results, keyed by a word in the demo task. The stub
# never claims these came from the live web — the CLI labels them.
_STUB_RESULTS = {
    "trending": [
        {
            "title": "OpenMausBot — open-source Grok Bot alternative",
            "url": "https://github.com/milind-soni/OpenMausBot",
            "snippet": "A team of AI bots in a chat app, local-first, Apache 2.0.",
        },
        {
            "title": "Juice-1 — a taste model for design",
            "url": "https://tryjuice.ai",
            "snippet": "An LLM trained to behave as a designer, callable as a skill.",
        },
        {
            "title": "Claude Code — agentic coding in the terminal",
            "url": "https://code.claude.com",
            "snippet": "Anthropic's CLI agent for code, now with plugins and hooks.",
        },
    ],
    "news": [
        {
            "title": "Anthropic Partner Network welcomes Optum",
            "url": "https://www.anthropic.com",
            "snippet": "Optum joins the Anthropic Partner Network.",
        },
        {
            "title": "MCP 2.0 — stateless transport lands",
            "url": "https://modelcontextprotocol.io",
            "snippet": "The 2026-07-28 spec revision makes stateless servers the default.",
        },
    ],
}

_STUB_PAGES = {
    "https://github.com/milind-soni/OpenMausBot": (
        "OpenMausBot — the open-source Grok Bot alternative: your own "
        "team of AI bots, in a chat app. Bring your own agents, "
        "local-first, Apache 2.0."
    ),
    "https://tryjuice.ai": (
        "Juice-1 is a taste model: an LLM trained to behave and reason "
        "as a designer, callable as a skill other models use."
    ),
    "https://code.claude.com": (
        "Claude Code is an agentic coding tool in the terminal, with "
        "plugins, hooks, and managed settings for teams."
    ),
    "https://www.anthropic.com": (
        "Anthropic's Partner Network includes UnitedHealth Group's "
        "Optum, announced on the Q3 2026 earnings call."
    ),
    "https://modelcontextprotocol.io": (
        "The Model Context Protocol 2026-07-28 revision makes the "
        "stateless Streamable HTTP transport the default."
    ),
}


class SearchError(Exception):
    """The web search (or a page fetch) failed."""


def _validate_query(query) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    return query.strip()


def _validate_count(count) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise ValueError("count must be an integer")
    if not 1 <= count <= MAX_RESULTS:
        raise ValueError(f"count must be between 1 and {MAX_RESULTS}")
    return count


def _validate_url(url) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url must be a non-empty string")
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"not a fetchable http(s) URL: {url}")
    return url


def _validate_result(result) -> dict:
    if not isinstance(result, dict):
        raise ValueError("search result must be a dict")
    title = result.get("title")
    url = result.get("url")
    snippet = result.get("snippet", "")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("search result needs a non-empty title")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("search result needs a non-empty url")
    if not isinstance(snippet, str):
        raise ValueError("search result snippet must be a string")
    return {"title": title.strip(), "url": url.strip(), "snippet": snippet.strip()}


def _strip_tags(raw: str) -> str:
    text = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return " ".join(text.split())


class DuckDuckGoSearch:
    """Live web backend: DuckDuckGo lite HTML + plain page fetches.

    ``urlopen`` is injectable so tests can drive it with a fake
    transport instead of the network.
    """

    name = "live"

    def __init__(self, urlopen=None, timeout: float = 20.0) -> None:
        self._urlopen = urlopen or urllib.request.urlopen
        self.timeout = timeout

    def _get(self, url: str) -> str:
        req = urllib.request.Request(url, method="GET")
        req.add_header("User-Agent", USER_AGENT)
        try:
            with self._urlopen(req, timeout=self.timeout) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                return resp.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as exc:
            raise SearchError(f"web request failed (HTTP {exc.code}): {url}") from exc
        except urllib.error.URLError as exc:
            raise SearchError(f"could not reach the web: {exc.reason}") from exc

    def search(self, query: str, count: int = 3) -> list[dict]:
        query = _validate_query(query)
        count = _validate_count(count)
        url = SEARCH_URL + urllib.parse.quote_plus(query)
        page = self._get(url)
        # BLOCKER: DuckDuckGo serves a bot-challenge page (HTTP 202)
        # when it decides the requester is a bot. It looks like a
        # normal page with no results, so without this check the bot
        # would misreport a block as an empty result set. The block
        # is IP-based — no header fix helps — so fail loudly instead.
        # Whitespace is collapsed first: the phrase may be split
        # across lines or tags in the challenge markup.
        if "complete the following challenge" in " ".join(page.lower().split()):
            raise SearchError(
                "DuckDuckGo served its bot-challenge page instead of "
                "results — the search was blocked, not empty. "
                "Try again later or from another network."
            )
        results = []
        for match in re.finditer(
            r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, flags=re.S
        ):
            href, title = match.group(1), _strip_tags(match.group(2))
            # Real DDG links are either absolute http(s) URLs or
            # /l/?uddg= redirects to the real URL (URL-encoded in the
            # query string). Anything else is not a result link.
            if href.startswith("/l/?") or "uddg=" in href:
                uddg = urllib.parse.parse_qs(
                    urllib.parse.urlparse(href).query
                ).get("uddg", [None])[0]
                if uddg:
                    href = uddg
            if not href.startswith("http"):
                continue
            snippet_match = re.search(
                r'class="result__snippet"[^>]*>(.*?)</a>',
                page[match.end(): match.end() + 2000],
                flags=re.S,
            )
            snippet = _strip_tags(snippet_match.group(1)) if snippet_match else ""
            try:
                results.append(_validate_result({"title": title, "url": href, "snippet": snippet}))
            except ValueError:
                continue
            if len(results) >= count:
                break
        return results

    def fetch(self, url: str) -> str:
        url = _validate_url(url)
        text = _strip_tags(self._get(url))
        return text[:MAX_FETCH_CHARS]


class StubWeb:
    """Deterministic fake web. Same interface, no network."""

    name = "stub"

    def search(self, query: str, count: int = 3) -> list[dict]:
        query = _validate_query(query)
        count = _validate_count(count)
        lowered = query.lower()
        for keyword, results in _STUB_RESULTS.items():
            if keyword in lowered:
                return [_validate_result(r) for r in results[:count]]
        return []

    def fetch(self, url: str) -> str:
        url = _validate_url(url)
        return _STUB_PAGES.get(url, "No offline demo text for this page.")


def web_search(web, query: str, count: int = 3) -> list[dict]:
    """Typed web_search tool: search through the given web backend."""
    query = _validate_query(query)
    count = _validate_count(count)
    results = web.search(query, count=count)
    if not isinstance(results, list):
        raise ValueError("web backend returned a non-list of results")
    return [_validate_result(r) for r in results]


def fetch_page(web, url: str) -> str:
    """Typed fetch_page tool: fetch one URL's readable text."""
    url = _validate_url(url)
    text = web.fetch(url)
    if not isinstance(text, str):
        raise ValueError("web backend returned a non-string page")
    return text[:MAX_FETCH_CHARS]


def remember_fact(memory, fact: str) -> bool:
    """Typed remember_fact tool: record a fact in the bot's memory."""
    return memory.remember(fact)
