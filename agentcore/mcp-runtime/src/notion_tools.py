"""Read-only personal MCP tools with delegated OAuth."""
import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import Context
from agentcore_oauth import OAuthHelper, call_with_oauth_retry

logger = logging.getLogger(__name__)

# Notion API configuration
NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# OAuth helper for Notion
_notion_oauth = OAuthHelper(
    provider_name="notion-oauth-provider",
    scopes=[],  # Notion uses page picker instead of scopes
)


# ── Notion API Callers ─────────────────────────────────────────────────

# Shared HTTP client for connection pooling
try:
    import httpx
    _http_client: Optional[httpx.AsyncClient] = None

    async def _get_http_client() -> httpx.AsyncClient:
        """Get or create shared HTTP client for connection reuse."""
        global _http_client
        if _http_client is None or _http_client.is_closed:
            _http_client = httpx.AsyncClient(timeout=30.0)
        return _http_client

    def _get_headers(access_token: str) -> Dict[str, str]:
        """Get standard Notion API headers."""
        return {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Notion-Version": NOTION_VERSION,
        }

    async def call_notion_api_get(
        access_token: str, endpoint: str, params: Optional[Dict] = None
    ) -> Dict:
        """Notion REST API GET caller."""
        url = f"{NOTION_API_BASE}/{endpoint}"
        headers = _get_headers(access_token)
        client = await _get_http_client()
        response = await client.get(url, headers=headers, params=params)
        response.raise_for_status()
        return response.json()

    async def call_notion_api_post(
        access_token: str, endpoint: str, data: Optional[Dict] = None
    ) -> Dict:
        """Notion REST API POST caller."""
        url = f"{NOTION_API_BASE}/{endpoint}"
        headers = _get_headers(access_token)
        client = await _get_http_client()
        response = await client.post(url, headers=headers, json=data or {})
        response.raise_for_status()
        return response.json()


except ImportError:
    pass


# ── Helper Functions ─────────────────────────────────────────────────


def _extract_title(properties: Dict) -> str:
    """Extract title from page/database properties."""
    for key in ["title", "Title", "Name", "name"]:
        if key in properties:
            prop = properties[key]
            if prop.get("type") == "title":
                title_array = prop.get("title", [])
                if title_array:
                    return "".join(t.get("plain_text", "") for t in title_array)
    return "(Untitled)"


def _format_page_summary(page: Dict) -> Dict:
    """Format page data as a compact summary (for search/query results)."""
    properties = page.get("properties", {})
    return {
        "id": page.get("id", ""),
        "title": _extract_title(properties),
        "url": page.get("url", ""),
        "last_edited_time": page.get("last_edited_time", ""),
        "parent": page.get("parent", {}),
        "properties": {k: {"type": v.get("type"), "value": _extract_property_value(v)}
                       for k, v in properties.items()},
    }


def _extract_property_value(prop: Dict) -> Any:
    """Extract a human-readable value from a Notion property."""
    prop_type = prop.get("type", "")
    if prop_type == "title":
        return "".join(t.get("plain_text", "") for t in prop.get("title", []))
    elif prop_type == "rich_text":
        return "".join(t.get("plain_text", "") for t in prop.get("rich_text", []))
    elif prop_type == "select":
        sel = prop.get("select")
        return sel.get("name") if sel else None
    elif prop_type == "multi_select":
        return [s.get("name") for s in prop.get("multi_select", [])]
    elif prop_type == "status":
        st = prop.get("status")
        return st.get("name") if st else None
    elif prop_type == "checkbox":
        return prop.get("checkbox")
    elif prop_type == "date":
        d = prop.get("date")
        return d.get("start") if d else None
    elif prop_type == "number":
        return prop.get("number")
    elif prop_type == "url":
        return prop.get("url")
    elif prop_type == "email":
        return prop.get("email")
    elif prop_type == "phone_number":
        return prop.get("phone_number")
    elif prop_type == "people":
        return [p.get("name") for p in prop.get("people", [])]
    elif prop_type == "relation":
        return [r.get("id") for r in prop.get("relation", [])]
    return None


def _format_database_summary(database: Dict) -> Dict:
    """Format database data as a compact summary."""
    title = database.get("title", [])
    title_text = "".join(t.get("plain_text", "") for t in title) if title else "(Untitled)"
    return {
        "id": database.get("id", ""),
        "title": title_text,
        "url": database.get("url", ""),
        "last_edited_time": database.get("last_edited_time", ""),
        "properties": {k: v.get("type") for k, v in database.get("properties", {}).items()},
    }


def _blocks_to_markdown(blocks: List[Dict], depth: int = 0, include_ids: bool = False) -> str:
    """Convert Notion block list to readable markdown text.

    Args:
        blocks: List of Notion block objects.
        depth: Indentation depth for nested blocks.
        include_ids: If True, appends block ID as a comment on each line.
    """
    lines = []
    indent = "  " * depth

    for block in blocks:
        block_type = block.get("type", "")
        block_id = block.get("id", "")
        content = block.get(block_type, {})

        # Extract plain text from rich_text
        rich_text = content.get("rich_text", content.get("text", []))
        text = "".join(t.get("plain_text", "") for t in rich_text)

        id_suffix = f"  <!-- id:{block_id} -->" if include_ids and block_id else ""

        if block_type == "heading_1":
            lines.append(f"{indent}# {text}{id_suffix}")
        elif block_type == "heading_2":
            lines.append(f"{indent}## {text}{id_suffix}")
        elif block_type == "heading_3":
            lines.append(f"{indent}### {text}{id_suffix}")
        elif block_type == "paragraph":
            lines.append(f"{indent}{text}{id_suffix}" if text else "")
        elif block_type == "bulleted_list_item":
            lines.append(f"{indent}- {text}{id_suffix}")
        elif block_type == "numbered_list_item":
            lines.append(f"{indent}1. {text}{id_suffix}")
        elif block_type == "to_do":
            checked = content.get("checked", False)
            box = "[x]" if checked else "[ ]"
            lines.append(f"{indent}- {box} {text}{id_suffix}")
        elif block_type == "code":
            language = content.get("language", "plain text")
            lines.append(f"```{language}{id_suffix}")
            lines.append(text)
            lines.append("```")
        elif block_type == "quote":
            lines.append(f"{indent}> {text}{id_suffix}")
        elif block_type == "callout":
            icon = content.get("icon", {}).get("emoji", "")
            lines.append(f"{indent}> {icon} {text}{id_suffix}".strip())
        elif block_type == "toggle":
            lines.append(f"{indent}**{text}**{id_suffix}")
        elif block_type == "divider":
            lines.append(f"---{id_suffix}")
        elif block_type in ("child_page", "child_database"):
            child_title = content.get("title", "")
            lines.append(f"{indent}- [{child_title}]{id_suffix}")
        elif block_type == "image":
            img_url = (content.get("external", {}).get("url")
                       or content.get("file", {}).get("url", ""))
            caption_texts = content.get("caption", [])
            caption = "".join(t.get("plain_text", "") for t in caption_texts)
            lines.append(f"{indent}![{caption or 'image'}]({img_url}){id_suffix}")
        elif block_type == "table_of_contents":
            lines.append(f"{indent}*[Table of Contents]*{id_suffix}")
        elif block_type == "breadcrumb":
            lines.append(f"{indent}*[Breadcrumb]*{id_suffix}")
        # Skip unsupported block types silently

    return "\n".join(lines)


# ── Tool Registration ───────────────────────────────────────────────────


def register_notion_tools(mcp):
    """Register Notion tools to a FastMCP instance.

    """

    @mcp.tool()
    async def notion_search(
        query: str = "",
        filter_type: Optional[str] = None,
        page_size: int = 10,
        ctx: Context = None,
    ) -> str:
        """Search Notion pages and databases.

        Args:
            query: Search query text. Empty string returns all accessible pages.
            filter_type: Filter results by type: "page" or "database". Optional.
            page_size: Number of results (1-100, default 10).
        """
        page_size = max(1, min(100, page_size))

        body: Dict[str, Any] = {"page_size": page_size}
        if query:
            body["query"] = query
        if filter_type in ("page", "database"):
            body["filter"] = {"value": filter_type, "property": "object"}

        async def _do(access_token):
            data = await call_notion_api_post(access_token, "search", body)
            results = []
            for item in data.get("results", []):
                if item.get("object") == "page":
                    results.append(_format_page_summary(item))
                elif item.get("object") == "database":
                    results.append(_format_database_summary(item))
            return json.dumps({
                "results": results,
                "total_count": len(results),
                "has_more": data.get("has_more", False),
            }, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _notion_oauth, "Notion", _do)
        except Exception as e:
            logger.error(f"[Tool] Error searching Notion: {e}")
            return f"Error searching Notion: {str(e)}"

    @mcp.tool()
    async def notion_fetch(
        page_id: str,
        include_block_ids: bool = False,
        ctx: Context = None,
    ) -> str:
        """Fetch a Notion page with its full content as readable markdown.

        Retrieves page metadata and all content blocks in a single call,
        returning them as a formatted document. Use this to read any page
        or database entry.

        Args:
            page_id: The page ID to fetch (UUID format, with or without hyphens).
            include_block_ids: If True, appends each block's ID as a comment
                               (e.g. <!-- id:abc-123 -->) so you can target
                               specific blocks with notion_update_block. Default False.
        """
        async def _do(access_token):
            page, blocks_data = await asyncio.gather(
                call_notion_api_get(access_token, f"pages/{page_id}"),
                call_notion_api_get(access_token, f"blocks/{page_id}/children",
                                    params={"page_size": 100}),
            )

            summary = _format_page_summary(page)
            title = summary["title"]
            url = summary["url"]
            last_edited = summary["last_edited_time"]

            blocks = blocks_data.get("results", [])
            has_more = blocks_data.get("has_more", False)

            content_md = _blocks_to_markdown(blocks, include_ids=include_block_ids)

            lines = [
                f"# {title}",
                "",
                f"**URL**: {url}",
                f"**Last edited**: {last_edited}",
                "",
                "---",
                "",
            ]
            lines.append(content_md if content_md else "*(empty page)*")
            if has_more:
                lines.append("\n\n*(content truncated — page has additional blocks)*")
            return "\n".join(lines)

        try:
            return await call_with_oauth_retry(ctx, _notion_oauth, "Notion", _do)
        except Exception as e:
            logger.error(f"[Tool] Error fetching page: {e}")
            return f"Error fetching page: {str(e)}"
