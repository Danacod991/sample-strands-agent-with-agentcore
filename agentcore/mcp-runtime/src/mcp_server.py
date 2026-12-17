#!/usr/bin/env python3
"""
MCP Server with AgentCore Identity 3LO Integration

Main entry point that registers Gmail, Calendar, and Notion tools to a single FastMCP instance.
- Google services (Gmail, Calendar) use google-oauth-provider
- Notion uses notion-oauth-provider

Runs as a FastMCP server on AgentCore Runtime.
"""
import os
import sys
import asyncio
import logging
import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse
from starlette.routing import Route

from agentcore_context_middleware import AgentCoreContextMiddleware
from gmail_tools import register_gmail_tools
from calendar_tools import register_calendar_tools
from notion_tools import register_notion_tools
from github_tools import register_github_tools

# Setup logger
logger = logging.getLogger(__name__)

# Set UTF-8 encoding for stdout
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='ignore')
elif hasattr(sys.stdout, 'buffer'):
    import codecs
    sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'ignore')


# ── FastMCP Server ─────────────────────────────────────────────────────

mcp = FastMCP(host="0.0.0.0", port=8000, stateless_http=False)

register_gmail_tools(mcp)

register_calendar_tools(mcp)

register_notion_tools(mcp)

register_github_tools(mcp)


# ── Entrypoint ─────────────────────────────────────────────────────


async def main():
    # Set logging level
    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    # Set our logger to always show warnings
    logger.setLevel(logging.WARNING)

    # Suppress noisy MCP SDK logs (PingRequest, Terminating session, etc.)
    logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.WARNING)
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.WARNING)

    # Keep identity and bearer-token diagnostics out of normal logs
    logging.getLogger("bedrock_agentcore").setLevel(logging.WARNING)
    logging.getLogger("bedrock_agentcore.identity").setLevel(logging.WARNING)

    if log_level == "WARNING":
        logging.getLogger("mcp").setLevel(logging.WARNING)
        logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    logger.warning("MCP Server (Gmail + Calendar + Notion + GitHub) with 3LO starting...")

    # Build Starlette app from FastMCP with health check
    app = mcp.streamable_http_app()
    app.routes.insert(0, Route("/ping", lambda r: JSONResponse({"status": "ok"}), methods=["GET"]))

    # Add AgentCore context middleware to extract WorkloadAccessToken from headers
    # This is REQUIRED for OAuth token retrieval to work on AgentCore Runtime
    app.add_middleware(AgentCoreContextMiddleware)

    config = uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
