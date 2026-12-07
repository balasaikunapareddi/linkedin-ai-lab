"""Typed tools the agent calls. Each tool validates its inputs and its
outputs — the agent never touches the Juice client or the filesystem
directly.

The one rule that matters: a Juice page is saved byte-for-byte as
received. The tools never rewrite, tidy, or "improve" HTML.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from .juice_client import MAX_DIRECTIONS

# Tool schemas, in the shape a model-facing tool registry expects.
TOOL_SCHEMAS = [
    {
        "name": "request_directions",
        "description": (
            "Ask Juice for design directions for a brief. Returns one "
            "generation id per direction."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "brief": {"type": "string", "description": "The design brief."},
                "count": {
                    "type": "integer",
                    "description": "How many directions (1-4).",
                    "minimum": 1,
                    "maximum": MAX_DIRECTIONS,
                },
            },
            "required": ["brief"],
        },
    },
    {
        "name": "fetch_page",
        "description": (
            "Wait for a Juice generation to complete and return its "
            "finished HTML page, exactly as Juice produced it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "generation_id": {
                    "type": "string",
                    "description": "A generation id from request_directions.",
                },
            },
            "required": ["generation_id"],
        },
    },
    {
        "name": "save_page",
        "description": (
            "Save a Juice HTML page to disk byte-for-byte. The file is "
            "verified after writing: what is on disk must be identical "
            "to what Juice returned."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "html": {"type": "string", "description": "The HTML to save."},
                "path": {
                    "type": "string",
                    "description": "File path inside the output directory.",
                },
            },
            "required": ["html", "path"],
        },
    },
]


def _validate_brief(brief) -> str:
    if not isinstance(brief, str) or not brief.strip():
        raise ValueError("brief must be a non-empty string")
    return brief.strip()


def _validate_count(count) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise ValueError("count must be an integer")
    if not 1 <= count <= MAX_DIRECTIONS:
        raise ValueError(f"count must be between 1 and {MAX_DIRECTIONS}")
    return count


def _validate_generation_id(generation_id) -> str:
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise ValueError("generation_id must be a non-empty string")
    return generation_id.strip()


def request_directions(client, brief: str, count: int = 1) -> list[str]:
    """Ask Juice for ``count`` directions for ``brief``."""
    brief = _validate_brief(brief)
    count = _validate_count(count)
    ids = client.create_generation(brief, count=count)
    if not isinstance(ids, list) or not ids:
        raise ValueError("Juice returned no generation ids")
    for generation_id in ids:
        _validate_generation_id(generation_id)
    return ids


def fetch_page(client, generation_id: str) -> str:
    """Wait for a generation and return its HTML, exactly as returned."""
    generation_id = _validate_generation_id(generation_id)
    html = client.fetch_html(generation_id)
    if not isinstance(html, str) or not html:
        raise ValueError(f"Generation {generation_id} returned no HTML")
    return html


def save_page(html: str, path, out_dir: Path | None = None) -> dict:
    """Write ``html`` to ``path`` byte-for-byte and verify the write.

    ``path`` must stay inside ``out_dir`` when one is given, so a
    hostile generation id cannot escape the output directory.
    Returns the path, byte count, and sha256 of what is on disk.
    """
    if not isinstance(html, str) or not html:
        raise ValueError("html must be a non-empty string")
    target = Path(path)
    if out_dir is not None:
        out_dir = Path(out_dir).resolve()
        # Resolve first, then check containment: resolving only the
        # relative branch left absolute targets (with ".." or a symlink
        # inside out_dir) unresolved, so they could escape.
        target = (out_dir / target).resolve() if not target.is_absolute() else target.resolve()
        if out_dir not in target.parents and target != out_dir:
            raise ValueError(f"Refusing to write outside the output directory: {path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = html.encode("utf-8")
    target.write_bytes(raw)
    on_disk = target.read_bytes()
    if on_disk != raw:
        raise ValueError(f"Write verification failed for {target}")
    return {
        "path": str(target),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
