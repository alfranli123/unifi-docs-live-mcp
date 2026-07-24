# unifi-docs-live-mcp

An MCP (Model Context Protocol) server that queries Ubiquiti's official documentation at [help.ui.com](https://help.ui.com) **live** — no scraping, no pre-baked snapshots, no headless browser, no API key.

Every tool call hits Ubiquiti's public Zendesk Help Center REST API at request time, so answers always reflect the current docs (articles are updated by Ubiquiti weekly, sometimes daily).

## Why

- The UniFi Help Center hides article URLs behind opaque numeric IDs, so you can't guess links — but its underlying Zendesk API is open and searchable.
- Existing UniFi MCP servers manage *controllers* (devices, clients, firewalls). This one serves the *documentation*: manuals, how-tos, troubleshooting guides — 440+ articles covering UniFi Network, Gateways, Protect, Access, Talk, and more.
- Docs-scraping approaches go stale. Live queries don't.

## Tools

| Tool | Description | Parameters |
|---|---|---|
| `search_articles` | Full-text search across all articles | `query` (str), `limit` (int, default 5) |
| `get_article` | Full plain-text content of one article | `article_id` (int), optional `offset` (int) for 12,000-character continuation pages |
| `list_categories` | List documentation categories | — |
| `list_sections` | List sections, optionally filtered by category | `category_id` (int, 0 = all) |
| `list_section_articles` | List articles in a section | `section_id` (int), `limit` (int, default 30) |

Useful IDs: the **UniFi** category is `6583256751383`. Example article: `360043360253` ("UniFi Recovery Mode").

## Install

Requires Python 3.10+.

```bash
git clone https://github.com/alfranli123/unifi-docs-live-mcp.git
cd unifi-docs-live-mcp
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Use

### Claude Desktop

Add to `claude_desktop_config.json` (`~/Library/Application Support/Claude/` on macOS, `~/.config/Claude/` on Linux):

```json
{
  "mcpServers": {
    "unifi-docs": {
      "command": "/path/to/unifi-docs-live-mcp/.venv/bin/python",
      "args": ["/path/to/unifi-docs-live-mcp/server.py"]
    }
  }
}
```

### Claude Code / other MCP clients

Any client that speaks MCP over stdio works the same way — point it at the venv Python and `server.py`:

```json
{
  "mcpServers": {
    "unifi-docs": {
      "type": "stdio",
      "command": "/path/to/unifi-docs-live-mcp/.venv/bin/python",
      "args": ["/path/to/unifi-docs-live-mcp/server.py"]
    }
  }
}
```

### Verify

```bash
.venv/bin/python test_live.py
```

Spawns the server over stdio, calls all five tools against the live API, and asserts on real content. Expect `ALL CHECKS PASSED`.

## Example

> "How do I put a Dream Router into recovery mode?"

The client calls `search_articles("recovery mode")`, gets the article ID, calls `get_article(360043360253)`, and answers from the current official procedure — including details that change between firmware generations.

## Architecture

- **FastMCP** (official `mcp` Python SDK), stdio transport
- **httpx** for async HTTP
- **stdlib `html.parser`** for HTML → readable text (no heavy dependencies)
- stdlib `html.parser` preserves HTTP links as Markdown and renders article tables as Markdown tables
- 10-minute in-memory TTL cache; 20s request timeout; default content truncated at 12,000 chars with a marker; pass `offset` to retrieve continuation pages with remaining-character notes
- category and section listings follow Zendesk pagination (up to 10 pages)
- Errors return structured `{"error": ..., "status": ...}` objects instead of raising

## API endpoints used

All anonymous, all verified returning HTTP 200:

```
https://help.ui.com/api/v2/help_center/articles/search.json
https://help.ui.com/api/v2/help_center/en-us/articles/{id}.json
https://help.ui.com/api/v2/help_center/en-us/categories.json
https://help.ui.com/api/v2/help_center/en-us/sections.json
https://help.ui.com/api/v2/help_center/en-us/sections/{id}/articles.json
```

## Scope and limitations

- Covers **help.ui.com** (manuals, guides, troubleshooting). It does **not** cover developer.ui.com API references — that site is a Next.js RSC app with no public JSON endpoints.
- Ubiquiti can disable or restrict the anonymous Zendesk API at any time; if calls start returning 403, that's what happened.
- The same pattern works for any Zendesk-backed help center: change `BASE_URL` in `server.py`.

## Disclaimer

Not affiliated with, endorsed by, or sponsored by Ubiquiti Inc. Documentation content belongs to Ubiquiti Inc. and is served from their public help center. "UniFi" is a trademark of Ubiquiti Inc.

## License

MIT
