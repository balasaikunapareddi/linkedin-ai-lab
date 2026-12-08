"""Tests for the typed tools — all with a fake transport, no network."""

import io
import urllib.error

import pytest

from src.tools import (
    DuckDuckGoSearch,
    SearchError,
    StubWeb,
    fetch_page,
    remember_fact,
    web_search,
)

_DDG_HTML = """<html><body>
<a class="result__a" href="https://example.com/a">First Tool</a>
<a class="result__snippet" href="#">Snippet one here</a>
<a class="result__a" href="https://example.com/b">Second Tool</a>
<a class="result__snippet" href="#">Snippet two here</a>
<a class="result__a" href="/relative">Relative Link</a>
</body></html>"""

_PAGE_HTML = """<html><head><style>.x{color:red}</style>
<script>var x = 1;</script></head>
<body><h1>Hello World</h1><p>Some text &amp; more.</p></body></html>"""


_DDG_CHALLENGE_HTML = """<html><body>
<p>Unfortunately, bots use DuckDuckGo too. Please complete the following
challenge to continue.</p>
</body></html>"""

_DDG_REDIRECT_HTML = """<html><body>
<a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.com%2Fredirected">Redirected Tool</a>
<a class="result__snippet" href="#">Snippet here</a>
</body></html>"""


class _Headers:
    def get_content_charset(self):
        return "utf-8"


class FakeResponse:
    def __init__(self, body):
        self._body = body
        self.headers = _Headers()

    def read(self):
        return self._body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Returns scripted bodies (or raises scripted errors), in order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append(req)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResponse(item)


def http_error(code):
    return urllib.error.HTTPError(
        "https://html.duckduckgo.com/html/?q=x",
        code,
        "error",
        {},
        io.BytesIO(b"blocked"),
    )


# -- stub web ---------------------------------------------------------------

def test_stub_search_returns_canned_results():
    web = StubWeb()
    results = web_search(web, "find this week's trending AI tools")
    assert len(results) == 3
    assert results[0]["title"].startswith("OpenMausBot")
    assert results[0]["url"].startswith("https://")
    assert results[0]["snippet"]


def test_stub_search_unknown_query_returns_empty():
    web = StubWeb()
    assert web_search(web, "find quantum banana peelers") == []


def test_stub_fetch_returns_offline_text():
    web = StubWeb()
    text = fetch_page(web, "https://github.com/milind-soni/OpenMausBot")
    assert "OpenMausBot" in text
    assert fetch_page(web, "https://example.com/unknown") == (
        "No offline demo text for this page."
    )


# -- live search parsing (fake transport) ------------------------------------

def test_live_search_parses_ddg_html():
    opener = FakeOpener([_DDG_HTML])
    web = DuckDuckGoSearch(urlopen=opener)
    results = web_search(web, "some tools", count=5)
    assert len(results) == 2  # the relative link is skipped
    assert results[0] == {
        "title": "First Tool",
        "url": "https://example.com/a",
        "snippet": "Snippet one here",
    }
    assert results[1]["title"] == "Second Tool"
    # The request carries a browser-shaped User-Agent, not urllib's.
    ua = opener.calls[0].get_header("User-agent")
    assert ua and not ua.startswith("Python-urllib")
    assert "task-bot" in ua


def test_live_search_challenge_page_raises_search_error():
    # A bot-challenge page looks like an empty result set without
    # this check — the search must fail loudly instead.
    opener = FakeOpener([_DDG_CHALLENGE_HTML])
    web = DuckDuckGoSearch(urlopen=opener)
    with pytest.raises(SearchError) as exc_info:
        web_search(web, "some tools")
    assert "challenge" in str(exc_info.value).lower()


def test_live_search_decodes_ddg_redirect_links():
    opener = FakeOpener([_DDG_REDIRECT_HTML])
    web = DuckDuckGoSearch(urlopen=opener)
    results = web_search(web, "some tools")
    assert len(results) == 1
    assert results[0]["url"] == "https://example.com/redirected"
    assert results[0]["title"] == "Redirected Tool"
    assert results[0]["snippet"] == "Snippet here"


def test_live_search_http_error_maps_to_search_error():
    opener = FakeOpener([http_error(403)])
    web = DuckDuckGoSearch(urlopen=opener)
    with pytest.raises(SearchError) as exc_info:
        web_search(web, "tools")
    assert "403" in str(exc_info.value)


def test_live_search_network_failure_maps_to_search_error():
    opener = FakeOpener([urllib.error.URLError("dns down")])
    web = DuckDuckGoSearch(urlopen=opener)
    with pytest.raises(SearchError):
        web_search(web, "tools")


def test_live_fetch_strips_tags_and_scripts():
    opener = FakeOpener([_PAGE_HTML])
    web = DuckDuckGoSearch(urlopen=opener)
    text = fetch_page(web, "https://example.com/page")
    assert text == "Hello World Some text & more."
    assert "<script>" not in text
    assert "var x" not in text


# -- validation ---------------------------------------------------------------

def test_tool_input_validation():
    web = StubWeb()
    with pytest.raises(ValueError):
        web_search(web, "   ")
    with pytest.raises(ValueError):
        web_search(web, "x", count=0)
    with pytest.raises(ValueError):
        web_search(web, "x", count=6)
    with pytest.raises(ValueError):
        fetch_page(web, "not a url")
    with pytest.raises(ValueError):
        fetch_page(web, "ftp://example.com/file")


def test_remember_fact_writes_through_memory(tmp_path):
    from src.memory import BotMemory

    mem = BotMemory("bot")
    assert remember_fact(mem, "A fact.") is True
    assert remember_fact(mem, "A fact.") is False
    assert mem.facts == ["A fact."]
    with pytest.raises(ValueError):
        remember_fact(mem, "  ")
