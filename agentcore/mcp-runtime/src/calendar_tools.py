"""Read-only personal MCP tools with delegated OAuth."""
import json
import httpx
import logging
from datetime import datetime
from typing import Dict, List, Optional

from mcp.server.fastmcp import Context
from agentcore_oauth import OAuthHelper, call_with_oauth_retry

logger = logging.getLogger(__name__)

# Google Calendar API configuration
CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"

# OAuth helper for Calendar (same provider as Gmail, different scopes)
_calendar_oauth = OAuthHelper(
    provider_name="google-oauth-provider",
    scopes=["https://www.googleapis.com/auth/calendar.readonly"],
)


# ── Calendar API Callers ─────────────────────────────────────────────────

# Shared HTTP client for connection pooling
_http_client: Optional[httpx.AsyncClient] = None


async def _get_http_client() -> httpx.AsyncClient:
    """Get or create shared HTTP client for connection reuse."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


async def call_calendar_api_get(
    access_token: str, endpoint: str, params: Optional[Dict] = None
) -> Dict:
    """Calendar REST API GET caller."""
    url = f"{CALENDAR_API_BASE}/{endpoint}"
    headers = {"Authorization": f"Bearer {access_token}"}

    client = await _get_http_client()
    response = await client.get(url, headers=headers, params=params)
    response.raise_for_status()
    return response.json()


async def call_calendar_api_post(
    access_token: str, endpoint: str, data: Optional[Dict] = None, params: Optional[Dict] = None
) -> Dict:
    """Calendar REST API POST caller."""
    url = f"{CALENDAR_API_BASE}/{endpoint}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    client = await _get_http_client()
    response = await client.post(url, headers=headers, json=data, params=params)
    response.raise_for_status()

    if not response.content:
        return {}
    return response.json()


# ── Helper Functions ─────────────────────────────────────────────────


def _format_event_response(event: Dict) -> Dict:
    """Format event data for response."""
    start = event.get("start", {})
    end = event.get("end", {})

    return {
        "id": event.get("id", ""),
        "summary": event.get("summary", "(no title)"),
        "description": event.get("description", ""),
        "location": event.get("location", ""),
        "start": start.get("dateTime") or start.get("date", ""),
        "end": end.get("dateTime") or end.get("date", ""),
        "timeZone": start.get("timeZone", ""),
        "status": event.get("status", ""),
        "htmlLink": event.get("htmlLink", ""),
        "created": event.get("created", ""),
        "updated": event.get("updated", ""),
        "creator": event.get("creator", {}),
        "organizer": event.get("organizer", {}),
        "attendees": event.get("attendees", []),
        "reminders": event.get("reminders", {}),
        "recurrence": event.get("recurrence", []),
    }


# ── Tool Registration ───────────────────────────────────────────────────


def register_calendar_tools(mcp):
    """Register Google Calendar tools to a FastMCP instance.

    Args:
        mcp: FastMCP instance to register tools to
    """

    @mcp.tool()
    async def list_calendars(ctx: Context) -> str:
        """List all calendars accessible to the user.

        Returns calendars from the user's calendar list including
        primary calendar, subscribed calendars, and shared calendars.
        """
        logger.debug("[Tool] list_calendars called")

        async def _do(access_token):
            data = await call_calendar_api_get(access_token, "users/me/calendarList")
            calendars = data.get("items", [])
            results = []
            for cal in calendars:
                results.append({
                    "id": cal.get("id", ""),
                    "summary": cal.get("summary", ""),
                    "description": cal.get("description", ""),
                    "primary": cal.get("primary", False),
                    "accessRole": cal.get("accessRole", ""),
                    "backgroundColor": cal.get("backgroundColor", ""),
                    "timeZone": cal.get("timeZone", ""),
                })
            return json.dumps({
                "calendars": results,
                "total_count": len(results),
            }, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _calendar_oauth, "Google Calendar", _do)
        except Exception as e:
            logger.error(f"[Tool] Error listing calendars: {e}")
            return f"Error listing calendars: {str(e)}"

    @mcp.tool()
    async def list_events(
        calendar_id: str = "primary",
        max_results: int = 10,
        time_min: Optional[str] = None,
        time_max: Optional[str] = None,
        query: Optional[str] = None,
        show_deleted: bool = False,
        ctx: Context = None,
    ) -> str:
        """List events from a calendar.

        Args:
            calendar_id: Calendar ID (use "primary" for user's primary calendar). Default: primary.
            max_results: Maximum number of events (1-100, default 10).
            time_min: Start time filter in RFC3339 format (e.g., 2024-01-01T00:00:00Z). Defaults to now.
            time_max: End time filter in RFC3339 format (e.g., 2024-12-31T23:59:59Z).
            query: Free text search terms to find events.
            show_deleted: Include deleted events. Default: False.
        """
        max_results = max(1, min(100, max_results))

        async def _do(access_token):
            params = {
                "maxResults": max_results,
                "singleEvents": True,
                "orderBy": "startTime",
                "showDeleted": show_deleted,
            }
            if time_min:
                params["timeMin"] = time_min
            else:
                params["timeMin"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            if time_max:
                params["timeMax"] = time_max
            if query:
                params["q"] = query

            data = await call_calendar_api_get(
                access_token,
                f"calendars/{calendar_id}/events",
                params=params
            )
            events = data.get("items", [])
            results = [_format_event_response(event) for event in events]
            return json.dumps({
                "calendar_id": calendar_id,
                "events": results,
                "total_count": len(results),
            }, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _calendar_oauth, "Google Calendar", _do)
        except Exception as e:
            logger.error(f"[Tool] Error listing events: {e}")
            return f"Error listing events: {str(e)}"

    @mcp.tool()
    async def get_event(
        event_id: str,
        calendar_id: str = "primary",
        ctx: Context = None,
    ) -> str:
        """Get detailed information about a specific event.

        Args:
            event_id: The event ID (obtained from list_events).
            calendar_id: Calendar ID containing the event. Default: primary.
        """
        async def _do(access_token):
            event = await call_calendar_api_get(
                access_token,
                f"calendars/{calendar_id}/events/{event_id}"
            )
            return json.dumps(_format_event_response(event), ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _calendar_oauth, "Google Calendar", _do)
        except Exception as e:
            logger.error(f"[Tool] Error getting event: {e}")
            return f"Error getting event: {str(e)}"


    @mcp.tool()
    async def check_availability(
        time_min: str,
        time_max: str,
        calendars: Optional[str] = None,
        timezone: str = "UTC",
        ctx: Context = None,
    ) -> str:
        """Check free/busy status for calendars.

        Returns busy time slots within the specified time range.
        Useful for finding available meeting times.

        Args:
            time_min: Start of time range in RFC3339 format (e.g., 2024-01-15T09:00:00Z).
            time_max: End of time range in RFC3339 format (e.g., 2024-01-15T18:00:00Z).
            calendars: Comma-separated calendar IDs to check. Default: primary calendar.
            timezone: Timezone for the query. Default: UTC.
        """
        calendar_ids = ["primary"]
        if calendars:
            calendar_ids = [c.strip() for c in calendars.split(",") if c.strip()]

        request_body = {
            "timeMin": time_min,
            "timeMax": time_max,
            "timeZone": timezone,
            "items": [{"id": cal_id} for cal_id in calendar_ids],
        }

        async def _do(access_token):
            data = await call_calendar_api_post(
                access_token,
                "freeBusy",
                data=request_body
            )
            calendars_result = {}
            for cal_id, cal_data in data.get("calendars", {}).items():
                busy_slots = cal_data.get("busy", [])
                errors = cal_data.get("errors", [])
                calendars_result[cal_id] = {
                    "busy_slots": [
                        {"start": slot.get("start"), "end": slot.get("end")}
                        for slot in busy_slots
                    ],
                    "busy_count": len(busy_slots),
                    "errors": errors,
                }
            return json.dumps({
                "time_range": {
                    "start": time_min,
                    "end": time_max,
                    "timezone": timezone,
                },
                "calendars": calendars_result,
            }, ensure_ascii=False, indent=2)

        try:
            return await call_with_oauth_retry(ctx, _calendar_oauth, "Google Calendar", _do)
        except Exception as e:
            logger.error(f"[Tool] Error checking availability: {e}")
            return f"Error checking availability: {str(e)}"
