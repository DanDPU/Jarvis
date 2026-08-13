"""Web search tool using the Brave Search API (requires BRAVE_SEARCH_API_KEY)."""
from __future__ import annotations

from typing import Any

import requests

TOOL_SCHEMAS = [
    {
        "name": "web_search",
        "description": "Search the web for up-to-date information.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The search query."},
            },
            "required": ["query"],
        },
    },
]

BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"


class WebSearchTool:
    def __init__(self, api_key: str | None):
        self.api_key = api_key

    def dispatch(self, name: str, tool_input: dict[str, Any]) -> str:
        if name != "web_search":
            raise ValueError(f"Unknown web_search tool: {name}")

        if not self.api_key:
            return "Web search is not configured (missing BRAVE_SEARCH_API_KEY)."

        query = tool_input["query"]
        try:
            resp = requests.get(
                BRAVE_ENDPOINT,
                headers={"Accept": "application/json", "X-Subscription-Token": self.api_key},
                params={"q": query, "count": 5},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return f"Web search failed: {exc}"

        results = data.get("web", {}).get("results", [])
        if not results:
            return "No results found."

        lines = []
        for r in results[:5]:
            lines.append(f"- {r.get('title')}: {r.get('description', '')} ({r.get('url')})")
        return "\n".join(lines)
