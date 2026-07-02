#!/usr/bin/env python3
"""
MCP server that provides live access to Ubiquiti's help.ui.com documentation
via its public Zendesk Help Center REST API.

Tools: search_articles, get_article, list_categories, list_sections, list_section_articles
"""

import asyncio
import re
import time
import html as html_mod
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from mcp.server.fastmcp import FastMCP

# ── Configuration ────────────────────────────────────────────────────────────

BASE_URL = "https://help.ui.com/api/v2/help_center"
USER_AGENT = "unifi-docs-live-mcp/0.1"
REQUEST_TIMEOUT = 20  # seconds
CACHE_TTL = 600  # seconds (10 min)

# ── Server instance ──────────────────────────────────────────────────────────

mcp = FastMCP("unifi-docs-live", instructions="Live UniFi documentation via Zendesk Help Center API")

# ── Simple TTL cache ─────────────────────────────────────────────────────────

_cache: dict[str, tuple[float, Any]] = {}


def _cached(key: str) -> Any | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    ts, val = entry
    if time.monotonic() - ts > CACHE_TTL:
        del _cache[key]
        return None
    return val


def _set_cache(key: str, val: Any) -> None:
    _cache[key] = (time.monotonic(), val)


# ── Shared HTTP client (lazy‑initialised singleton) ──────────────────────────

_client: httpx.AsyncClient | None = None


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(REQUEST_TIMEOUT),
            headers={"User-Agent": USER_AGENT},
        )
    return _client


async def _api_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Helper: GET a Zendesk HC endpoint, return parsed JSON or error dict."""
    client = await _get_client()
    url = f"{BASE_URL}/{path.lstrip('/')}"
    try:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as exc:
        return {"error": f"HTTP {exc.response.status_code} from {url}", "status": exc.response.status_code}
    except httpx.RequestError as exc:
        return {"error": f"Request failed: {exc}"}
    except Exception as exc:
        return {"error": str(exc)}


# ── HTML → plain‑text converter (stdlib only) ────────────────────────────────


class _HTMLToText(HTMLParser):
    """Convert HTML to readable plain‑text / markdown‑ish output."""

    def __init__(self) -> None:
        super().__init__()
        self._output: list[str] = []
        self._skip = 0  # nesting depth of <script>/<style>
        self._in_li = False
        self._in_th_td = False
        self._list_counter = 0
        self._after_newline = True

    def _emit(self, text: str) -> None:
        if self._skip > 0:
            return
        self._output.append(text)

    def _maybe_newline(self) -> None:
        if self._output and not self._output[-1].endswith("\n"):
            self._emit("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_low = tag.lower()
        if tag_low in ("script", "style"):
            self._skip += 1
            return
        if self._skip > 0:
            return
        if tag_low in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._maybe_newline()
            prefix = "#" * int(tag_low[1]) + " "
            self._emit(f"\n{prefix}")
        elif tag_low == "p":
            self._maybe_newline()
            self._emit("\n")
        elif tag_low == "br":
            self._emit("\n")
        elif tag_low == "hr":
            self._maybe_newline()
            self._emit("\n---\n")
        elif tag_low == "li":
            self._maybe_newline()
            self._list_counter += 1
            self._in_li = True
            self._emit("  - ")
        elif tag_low in ("th", "td"):
            self._in_th_td = True
        elif tag_low == "tr":
            self._maybe_newline()
        elif tag_low in ("ol", "ul"):
            self._maybe_newline()
            self._list_counter = 0
        elif tag_low == "blockquote":
            self._maybe_newline()
            self._emit("\n> ")

    def handle_endtag(self, tag: str) -> None:
        tag_low = tag.lower()
        if tag_low in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip > 0:
            return
        if tag_low == "li":
            self._in_li = False
            self._emit("\n")
        elif tag_low == "p":
            self._emit("\n")
        elif tag_low in ("th", "td"):
            self._in_th_td = False
            self._emit("  ")
        elif tag_low == "tr":
            self._emit("\n")
        elif tag_low == "blockquote":
            self._emit("\n")
        elif tag_low in ("h1", "h2", "h3", "h4", "h5", "h6", "a"):
            pass  # no trailing newline needed

    def handle_data(self, data: str) -> None:
        if self._skip > 0:
            return
        text = re.sub(r"\s+", " ", data).strip()
        if text:
            self._emit(text)

    def handle_entityref(self, name: str) -> None:
        if self._skip > 0:
            return
        char = html_mod.unescape(f"&{name};")
        self._emit(char)

    def handle_charref(self, name: str) -> None:
        if self._skip > 0:
            return
        try:
            code = int(name) if name.startswith("x") is False else int(name, 16)
            # Handle x-prefixed
            if name.startswith("x") or name.startswith("X"):
                code = int(name[1:], 16) if name[1:] else int(name)
        except ValueError:
            code = ord("?")
        self._emit(chr(code))

    def get_text(self) -> str:
        raw = "".join(self._output)
        # Collapse multiple blank lines
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def html_to_text(html: str) -> str:
    """Return a readable plain‑text version of an HTML string."""
    parser = _HTMLToText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    return parser.get_text()


MAX_CONTENT_CHARS = 12000

# ── Tools ────────────────────────────────────────────────────────────────────


@mcp.tool()
async def search_articles(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search UniFi documentation articles by keyword.

    Args:
        query: Search keywords (supports Zendesk full‑text search).
        limit: Max results (default 5, max 20).
    """
    cache_key = f"search:{query}:{limit}"
    cached = _cached(cache_key)
    if cached is not None:
        return cached

    data = await _api_get("/articles/search.json", {"query": query, "per_page": min(limit, 20)})
    if "error" in data:
        return [data]

    results = data.get("results", [])
    out = []
    for r in results[:limit]:
        out.append({
            "id": r["id"],
            "title": r.get("title", r.get("name", "")),
            "url": r.get("html_url", ""),
            "snippet": r.get("snippet", ""),
            "section_id": r.get("section_id"),
            "updated_at": r.get("updated_at", ""),
        })

    _set_cache(cache_key, out)
    return out


@mcp.tool()
async def get_article(article_id: int) -> dict[str, Any]:
    """Get full content of a UniFi documentation article by its numeric ID.

    Args:
        article_id: Numeric article ID (e.g. 360043360253 for "UniFi Recovery Mode").
    """
    data = await _api_get(f"/en-us/articles/{article_id}.json")
    if "error" in data:
        return data

    article = data.get("article", data)
    body_html = article.get("body", "")
    content = html_to_text(body_html)

    truncated = False
    if len(content) > MAX_CONTENT_CHARS:
        content = content[:MAX_CONTENT_CHARS] + "\n\n[... content truncated at 12,000 characters ...]"
        truncated = True

    result = {
        "id": article.get("id", article_id),
        "title": article.get("title", article.get("name", "")),
        "url": article.get("html_url", ""),
        "updated_at": article.get("updated_at", ""),
        "content": content,
    }
    if truncated:
        result["truncated"] = True

    return result


@mcp.tool()
async def list_categories() -> list[dict[str, Any]]:
    """List all documentation categories from help.ui.com."""
    cached = _cached("categories")
    if cached is not None:
        return cached

    data = await _api_get("/en-us/categories.json", {"per_page": 50})
    if "error" in data:
        return [data]

    cats = data.get("categories", [])
    out = [
        {
            "id": c["id"],
            "name": c.get("name", ""),
            "description": c.get("description", ""),
            "url": c.get("html_url", ""),
            "position": c.get("position", 0),
            "updated_at": c.get("updated_at", ""),
        }
        for c in cats
    ]

    _set_cache("categories", out)
    return out


@mcp.tool()
async def list_sections(category_id: int = 0) -> list[dict[str, Any]]:
    """List documentation sections, optionally filtered by category.

    Args:
        category_id: Optional — only return sections belonging to this category
                     (e.g. 6583256751383 for UniFi). 0 returns all sections.
    """
    cache_key = f"sections:all"
    cached = _cached(cache_key)
    if cached is not None:
        sections = cached
    else:
        data = await _api_get("/en-us/sections.json", {"per_page": 100})
        if "error" in data:
            return [data]
        sections = data.get("sections", [])
        _set_cache(cache_key, sections)

    out = [
        {
            "id": s["id"],
            "name": s.get("name", ""),
            "category_id": s.get("category_id"),
            "url": s.get("html_url", ""),
            "position": s.get("position", 0),
            "updated_at": s.get("updated_at", ""),
            "parent_section_id": s.get("parent_section_id"),
        }
        for s in sections
        if category_id == 0 or s.get("category_id") == category_id
    ]

    return out


@mcp.tool()
async def list_section_articles(section_id: int, limit: int = 30) -> list[dict[str, Any]]:
    """List articles within a documentation section.

    Args:
        section_id: Numeric section ID (get from list_sections).
        limit: Max articles to return (default 30, max 50).
    """
    cache_key = f"section_articles:{section_id}:{limit}"
    cached = _cached(cache_key)
    if cached is not None:
        return cached

    data = await _api_get(
        f"/en-us/sections/{section_id}/articles.json",
        {"per_page": min(limit, 50)},
    )
    if "error" in data:
        # Fallback: search with section parameter
        fallback_data = await _api_get(
            "/articles/search.json",
            {"section": str(section_id), "per_page": min(limit, 50)},
        )
        if "error" in fallback_data:
            return [data]  # return original error
        articles = fallback_data.get("results", [])
        out = [
            {
                "id": a["id"],
                "title": a.get("title", a.get("name", "")),
                "url": a.get("html_url", ""),
                "snippet": a.get("snippet", ""),
                "section_id": section_id,
                "updated_at": a.get("updated_at", ""),
            }
            for a in articles[:limit]
        ]
        _set_cache(cache_key, out)
        return out

    articles = data.get("articles", [])
    out = [
        {
            "id": a["id"],
            "title": a.get("title", a.get("name", "")),
            "url": a.get("html_url", ""),
            "section_id": a.get("section_id", section_id),
            "updated_at": a.get("updated_at", ""),
        }
        for a in articles[:limit]
    ]

    _set_cache(cache_key, out)
    return out


# ── Entrypoint ───────────────────────────────────────────────────────────────

def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
