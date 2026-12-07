"""Tests for the typed tools: input validation, output validation,
and the byte-for-byte save guarantee."""

import hashlib

import pytest

from src.juice_client import StubJuiceClient
from src.tools import (
    TOOL_SCHEMAS,
    fetch_page,
    request_directions,
    save_page,
)


def test_tool_schemas_cover_the_three_tools():
    names = {schema["name"] for schema in TOOL_SCHEMAS}
    assert names == {"request_directions", "fetch_page", "save_page"}
    for schema in TOOL_SCHEMAS:
        assert schema["parameters"]["required"]


def test_request_directions_validates_inputs():
    client = StubJuiceClient()
    with pytest.raises(ValueError):
        request_directions(client, "   ")
    with pytest.raises(ValueError):
        request_directions(client, "x", count=0)
    with pytest.raises(ValueError):
        request_directions(client, "x", count=5)
    with pytest.raises(ValueError):
        request_directions(client, "x", count="2")
    assert len(request_directions(client, "A bakery page", count=2)) == 2


def test_fetch_page_returns_stub_html():
    client = StubJuiceClient()
    generation_id = request_directions(client, "A bakery page")[0]
    html = fetch_page(client, generation_id)
    assert "bakery" in html
    with pytest.raises(ValueError):
        fetch_page(client, "  ")


def test_save_page_is_byte_for_byte(tmp_path):
    html = "<html><body>café — ünïcode</body></html>"
    result = save_page(html, "page.html", out_dir=tmp_path)
    on_disk = (tmp_path / "page.html").read_bytes()
    assert on_disk == html.encode("utf-8")
    assert result["bytes"] == len(html.encode("utf-8"))
    assert result["sha256"] == hashlib.sha256(html.encode("utf-8")).hexdigest()


def test_save_page_refuses_to_escape_output_dir(tmp_path):
    with pytest.raises(ValueError):
        save_page("<html/>", "../evil.html", out_dir=tmp_path)
    with pytest.raises(ValueError):
        save_page("<html/>", "/etc/evil.html", out_dir=tmp_path)
    with pytest.raises(ValueError):
        save_page("", "page.html", out_dir=tmp_path)


def test_save_page_refuses_absolute_dotdot_path(tmp_path):
    # An absolute path with ".." must resolve first, then be checked.
    outside = str(tmp_path / ".." / "evil.html")
    with pytest.raises(ValueError):
        save_page("<html/>", outside, out_dir=tmp_path)
    assert not (tmp_path.parent / "evil.html").exists()


def test_save_page_refuses_symlink_escape(tmp_path):
    # The symlink target must genuinely be outside out_dir — a link
    # to a directory inside out_dir is not an escape.
    outside = tmp_path.parent / "symlink-escape-target"
    outside.mkdir(exist_ok=True)
    (tmp_path / "link").symlink_to(outside, target_is_directory=True)
    # Relative path through the symlink, and absolute path through it.
    with pytest.raises(ValueError):
        save_page("<html/>", "link/evil.html", out_dir=tmp_path)
    with pytest.raises(ValueError):
        save_page("<html/>", str(tmp_path / "link" / "evil.html"), out_dir=tmp_path)
    assert not (outside / "evil.html").exists()
