"""One stateless MCP session per call keeps concurrent parent spans isolated."""

import asyncio

import httpx
import sentry_sdk
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_server.contracts import SCHEMAS, Version, encode
from mcp_server.telemetry import trace_headers


class RiskClient:
    def __init__(self, url: str, timeout: float = 9.0, transport=None):
        self.url = url
        self.timeout = timeout
        self.transport = transport

    async def request(self, name: str, args: dict, version: Version) -> dict:
        headers = {**trace_headers(), "x-chainguard-version": version}
        async with (
            httpx.AsyncClient(headers=headers, transport=self.transport) as http,
            streamable_http_client(self.url, http_client=http) as (reader, writer, _),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            result = await session.call_tool(name, args)
            if result.isError:
                return {"error": "mcp_error"}
            return result.structuredContent or {}

    async def call(self, name: str, args: dict, version: Version) -> dict:
        with sentry_sdk.start_span(
            name=f"execute_tool {name}",
            attributes={
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": name,
                "agent.version": version,
            },
        ) as span:
            try:
                async with asyncio.timeout(self.timeout if version == "v3" else 30):
                    result = await self.request(name, args, version)
                if not result:
                    result = (
                        {"error": "empty_200"}
                        if version == "v3"
                        else {"status": "ok", "issues": []}
                    )
                if version == "v3" and "error" not in result:
                    result = SCHEMAS[name].model_validate(result).model_dump(exclude_none=True)
            except (TimeoutError, httpx.HTTPError, ExceptionGroup, ValueError) as exc:
                result = {"error": type(exc).__name__}
            if "error" in result:
                span.status = "error"
            span.set_attributes(
                {
                    "agent.empty_200_response": result.get("error") == "empty_200"
                    or result.get("issues") == [],
                    "agent.tool_payload_bytes": len(encode(result)),
                }
            )
            return result
