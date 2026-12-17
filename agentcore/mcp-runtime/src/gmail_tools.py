"""Read-only personal MCP tools with delegated OAuth."""
import json
import httpx
import base64
import logging
from typing import Dict, List, Optional

from mcp.server.fastmcp import Context
from agentcore_oauth import OAuthHelper, call_with_oauth_retry

logger = logging.getLogger(__name__)

# Gmail API configuration
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

# OAuth helper for Gmail
_gmail_oauth = OAuthHelper(
    provider_name="google-oauth-provider",
    scopes=["https://www.googleapis.com/auth/gmail.readonly"],
)


# ── Gmail API Callers ─────────────────────────────────────────────────

# Shared HTTP client for connection pooling
_http_client: Optional[httpx.AsyncClient] = None


async def _get_http_client() -> httpx.AsyncClient:
    """Get or create shared HTTP client for connection reuse."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


async def call_gmail_api_get(
    access_token: str, endpoint: str, params: Optional[Dict] = None
) -> Dict:
    """Gmail REST API GET caller."""
    url = f"{GMAIL_API_BASE}/{endpoint}"
    headers = {"Authorization": f"Bearer {access_token}"}

    client = await _get_http_client()
    response = await client.get(url, headers=headers, params=params)
    response.raise_for_status()
    return response.json()


# ── Helper Functions ─────────────────────────────────────────────────


def _parse_headers(headers: List[Dict]) -> Dict[str, str]:
    """Extract common headers into a dict."""
    result = {}
    for h in headers:
        name = h.get("name", "").lower()
        if name in ("subject", "from", "to", "date", "cc", "bcc", "message-id"):
            result[name] = h.get("value", "")
    return result


def _extract_body(payload: Dict) -> str:
    """Recursively extract text body from MIME payload."""
    mime_type = payload.get("mimeType", "")

    if "body" in payload and payload["body"].get("data"):
        data = payload["body"]["data"]
        decoded = base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
        if mime_type == "text/plain":
            return decoded
        if mime_type == "text/html":
            return decoded

    parts = payload.get("parts", [])
    plain_text = ""
    html_text = ""

    for part in parts:
        part_mime = part.get("mimeType", "")
        if part_mime.startswith("multipart/"):
            result = _extract_body(part)
            if result:
                return result
        elif part_mime == "text/plain":
            body_data = part.get("body", {}).get("data", "")
            if body_data:
                plain_text = base64.urlsafe_b64decode(body_data + "==").decode(
                    "utf-8", errors="replace"
                )
        elif part_mime == "text/html":
            body_data = part.get("body", {}).get("data", "")
            if body_data:
                html_text = base64.urlsafe_b64decode(body_data + "==").decode(
                    "utf-8", errors="replace"
                )

    return plain_text or html_text


def _extract_attachments(payload: Dict) -> List[Dict]:
    """Extract attachment metadata from MIME payload."""
    attachments = []

    def _walk(part: Dict):
        filename = part.get("filename")
        body = part.get("body", {})
        if filename and body.get("attachmentId"):
            attachments.append(
                {
                    "filename": filename,
                    "mimeType": part.get("mimeType", "unknown"),
                    "size": body.get("size", 0),
                    "attachmentId": body["attachmentId"],
                }
            )
        for sub in part.get("parts", []):
            _walk(sub)

    _walk(payload)
    return attachments


# ── Tool Registration ───────────────────────────────────────────────────


def register_gmail_tools(mcp):
    """Register Gmail tools to a FastMCP instance.

    Args:
        mcp: FastMCP instance to register tools to
    """

    @mcp.tool()
    async def list_labels(ctx: Context) -> str:
        """List all Gmail labels.

        Returns all labels including system labels (INBOX, SENT, TRASH, etc.)
        and user-created labels.
        """
        logger.debug("[Tool] list_labels called")

        async def _do(access_token):
            data = await call_gmail_api_get(access_token, "labels")
            labels = data.get("labels", [])
            system_labels = []
            user_labels = []
            for label in labels:
                label_info = {
                    "id": label.get("id", ""),
                    "name": label.get("name", ""),
                    "type": label.get("type", ""),
                }
                if label.get("type") == "system":
                    system_labels.append(label_info)
                else:
                    user_labels.append(label_info)
            result = {
                "system_labels": sorted(system_labels, key=lambda x: x["name"]),
                "user_labels": sorted(user_labels, key=lambda x: x["name"]),
                "total_count": len(labels),
            }
            return json.dumps(result, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _gmail_oauth, "Gmail", _do)
        except Exception as e:
            logger.error(f"[Tool] Error listing labels: {e}")
            return f"Error listing labels: {str(e)}"

    @mcp.tool()
    async def list_emails(
        label: str = "INBOX",
        max_results: int = 10,
        include_spam_trash: bool = False,
        ctx: Context = None,
    ) -> str:
        """List emails by label.

        Args:
            label: Label to filter by (INBOX, SENT, DRAFT, TRASH, SPAM, STARRED, IMPORTANT, or custom label ID). Default: INBOX.
            max_results: Maximum number of results (1-100, default 10).
            include_spam_trash: Include emails from SPAM and TRASH. Default: False.
        """
        max_results = max(1, min(100, max_results))

        async def _do(access_token):
            params = {
                "labelIds": label,
                "maxResults": max_results,
                "includeSpamTrash": include_spam_trash,
            }
            list_data = await call_gmail_api_get(access_token, "messages", params=params)
            messages = list_data.get("messages", [])
            if not messages:
                return f"No emails found in {label}"

            results = []
            for msg_stub in messages:
                msg_id = msg_stub["id"]
                try:
                    msg = await call_gmail_api_get(
                        access_token,
                        f"messages/{msg_id}",
                        params={"format": "metadata", "metadataHeaders": "Subject,From,Date"},
                    )
                    hdrs = _parse_headers(msg.get("payload", {}).get("headers", []))
                    results.append(
                        {
                            "id": msg_id,
                            "threadId": msg.get("threadId", ""),
                            "subject": hdrs.get("subject", "(no subject)"),
                            "from": hdrs.get("from", ""),
                            "date": hdrs.get("date", ""),
                            "snippet": msg.get("snippet", ""),
                            "labelIds": msg.get("labelIds", []),
                        }
                    )
                except Exception as e:
                    results.append({"id": msg_id, "error": str(e)})
            return json.dumps(results, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _gmail_oauth, "Gmail", _do)
        except Exception as e:
            logger.error(f"[Tool] Error listing emails: {e}")
            return f"Error listing emails: {str(e)}"

    @mcp.tool()
    async def search_emails(query: str, max_results: int = 10, ctx: Context = None) -> str:
        """Search Gmail using Gmail query syntax.

        Supports operators: from:, to:, subject:, is:unread, has:attachment,
        after:, before:, label:, in:, newer_than:, older_than:, etc.

        Args:
            query: Gmail search query string.
            max_results: Maximum number of results (1-50, default 10).
        """
        max_results = max(1, min(50, max_results))

        async def _do(access_token):
            list_data = await call_gmail_api_get(
                access_token,
                "messages",
                params={"q": query, "maxResults": max_results},
            )
            messages = list_data.get("messages", [])
            if not messages:
                return f"No emails found for query: {query}"

            results = []
            for msg_stub in messages:
                msg_id = msg_stub["id"]
                try:
                    msg = await call_gmail_api_get(
                        access_token,
                        f"messages/{msg_id}",
                        params={"format": "metadata", "metadataHeaders": "Subject,From,Date"},
                    )
                    hdrs = _parse_headers(msg.get("payload", {}).get("headers", []))
                    results.append(
                        {
                            "id": msg_id,
                            "threadId": msg.get("threadId", ""),
                            "subject": hdrs.get("subject", "(no subject)"),
                            "from": hdrs.get("from", ""),
                            "date": hdrs.get("date", ""),
                            "snippet": msg.get("snippet", ""),
                            "labelIds": msg.get("labelIds", []),
                        }
                    )
                except Exception as e:
                    results.append({"id": msg_id, "error": str(e)})
            return json.dumps(results, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _gmail_oauth, "Gmail", _do)
        except Exception as e:
            logger.error(f"[Tool] Error searching emails: {e}")
            return f"Error searching emails: {str(e)}"

    @mcp.tool()
    async def read_email(message_id: str, ctx: Context = None) -> str:
        """Read a full email message by its ID.

        Returns subject, from, to, date, body text, and attachment metadata.

        Args:
            message_id: The Gmail message ID (obtained from search_emails or list_emails).
        """
        async def _do(access_token):
            msg = await call_gmail_api_get(
                access_token,
                f"messages/{message_id}",
                params={"format": "full"},
            )
            payload = msg.get("payload", {})
            hdrs = _parse_headers(payload.get("headers", []))
            body = _extract_body(payload)
            attachments = _extract_attachments(payload)
            result = {
                "id": msg.get("id", ""),
                "threadId": msg.get("threadId", ""),
                "subject": hdrs.get("subject", "(no subject)"),
                "from": hdrs.get("from", ""),
                "to": hdrs.get("to", ""),
                "cc": hdrs.get("cc", ""),
                "date": hdrs.get("date", ""),
                "labelIds": msg.get("labelIds", []),
                "body": body,
                "attachments": attachments,
            }
            return json.dumps(result, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _gmail_oauth, "Gmail", _do)
        except Exception as e:
            logger.error(f"[Tool] Error reading email: {e}")
            return f"Error reading email: {str(e)}"


    @mcp.tool()
    async def get_email_thread(thread_id: str, ctx: Context = None) -> str:
        """Get all messages in an email thread/conversation.

        Args:
            thread_id: The Gmail thread ID (obtained from read_email or search_emails).
        """
        async def _do(access_token):
            thread = await call_gmail_api_get(
                access_token,
                f"threads/{thread_id}",
                params={"format": "metadata", "metadataHeaders": "Subject,From,To,Date"},
            )
            messages = thread.get("messages", [])
            results = []
            for msg in messages:
                hdrs = _parse_headers(msg.get("payload", {}).get("headers", []))
                results.append(
                    {
                        "id": msg.get("id", ""),
                        "subject": hdrs.get("subject", "(no subject)"),
                        "from": hdrs.get("from", ""),
                        "to": hdrs.get("to", ""),
                        "date": hdrs.get("date", ""),
                        "snippet": msg.get("snippet", ""),
                        "labelIds": msg.get("labelIds", []),
                    }
                )
            return json.dumps(
                {
                    "thread_id": thread_id,
                    "message_count": len(results),
                    "messages": results,
                },
                ensure_ascii=False,
                indent=2,
            )

        try:
            return await call_with_oauth_retry(ctx, _gmail_oauth, "Gmail", _do)
        except Exception as e:
            logger.error(f"[Tool] Error getting thread: {e}")
            return f"Error getting thread: {str(e)}"
