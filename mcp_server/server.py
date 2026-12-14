"""Independent, stateless Streamable HTTP MCP server. Run with python -m mcp_server.server."""

import asyncio
import re
from collections.abc import Callable

import httpx
import sentry_sdk
from mcp.server.fastmcp import Context, FastMCP
from pydantic import PositiveFloat, ValidationError

from .contracts import TVL, Chain, Evidence, Pool, Security, Slippage, encode
from .telemetry import configure, trace_headers

mcp = FastMCP("On-Chain Risk", stateless_http=True, json_response=True)
NETWORKS = {
    "ethereum": ("eth", "1"),
    "bsc": ("bsc", "56"),
    "base": ("base", "8453"),
    "solana": ("solana", None),
}
TIMEOUT = 6.0


def address(chain: Chain, value: str) -> str:
    if chain == "solana":
        if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", value):
            return value
    elif re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        return value.lower()
    raise ValueError("Invalid token address")


class ProviderError(ValueError):
    pass


class Empty200(ValueError):
    """A successful transport carried no usable records."""


def deepest(rows: list, gecko: bool = False) -> Pool:
    if not rows:
        raise Empty200
    pools = []
    for row in rows:
        if gecko:
            attrs = row["attributes"]
            depth = attrs.get("reserve_in_usd")
            pair = attrs["address"]
        else:
            depth = (row.get("liquidity") or {}).get("usd")
            pair = row["pairAddress"]
        if depth is not None and not isinstance(depth, bool) and float(depth) > 0:
            pools.append(Pool(pool_address=pair, liquidity_usd=float(depth)))
    if not pools:
        raise Empty200
    return max(pools, key=lambda pool: pool.liquidity_usd)


def slippage(raw: dict | list, trade: float) -> Slippage:
    gecko = isinstance(raw, dict)
    pool = deepest(raw["data"] if gecko else raw, gecko=gecko)
    # x*y=k, equally valued sides. Output shortfall vs spot = dx/(x+dx).
    impact = trade / (pool.liquidity_usd / 2 + trade)
    return Slippage(
        **pool.model_dump(),
        trade_usd=trade,
        price_impact=impact,
        provider="geckoterminal" if gecko else "dexscreener",
    )


def security(raw: dict, token: str, solana: bool) -> Security:
    if raw.get("code", 1) != 1:
        raise ProviderError(raw["code"])
    result = raw.get("result")
    if not result:
        raise Empty200
    row = result.get(token)
    if not row:
        raise Empty200

    def flag(key: str):
        value = row.get(key)
        if isinstance(value, dict):
            value = value["status"]
        if value is None or value == "":
            return None
        return {"0": False, "1": True}[str(value)]

    def tax(key: str):
        value = row.get(key)
        if value in (None, ""):
            return None
        if isinstance(value, bool):
            raise TypeError("Invalid tax")
        return float(value)

    if solana:
        return Security(
            non_transferable=flag("non_transferable"),
            freezable=flag("freezable"),
            is_mintable=flag("mintable"),
        )
    return Security(
        is_honeypot=flag("is_honeypot"),
        cannot_sell_all=flag("cannot_sell_all"),
        is_blacklisted=flag("is_blacklisted"),
        is_mintable=flag("is_mintable"),
        sell_tax=tax("sell_tax"),
        buy_tax=tax("buy_tax"),
    )


async def fetch(url: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=trace_headers()) as client:
        return await client.get(url)


async def execute(
    name: str, url: str, parse: Callable, ctx: Context | None = None, fallback: str | None = None
) -> dict[str, object]:
    request = ctx.request_context.request if ctx else None
    headers = dict(request.headers) if request else {}
    version = headers.get("x-chainguard-version", "v3")
    with sentry_sdk.isolation_scope():
        if "sentry-trace" in headers:
            sentry_sdk.continue_trace(headers)
        with sentry_sdk.start_span(
            name=f"mcp {name}",
            parent_span=None,
            attributes={
                "sentry.op": "mcp.server",
                "gen_ai.tool.name": name,
                "agent.version": version,
                "agent.empty_200_response": False,
            },
        ) as span:
            try:
                async with asyncio.timeout(TIMEOUT):
                    response = await fetch(url)
                    if response.status_code == 429 and fallback:
                        span.set_attribute("agent.rate_limited", True)
                        response = await fetch(fallback)
                span.set_attribute("http.response.status_code", response.status_code)
                span.set_attribute("agent.raw_payload_bytes", len(response.content))
                response.raise_for_status()
                raw = response.json() if response.content.strip() else None
                if raw in (None, {}, [], ""):
                    raise Empty200
                evidence: Evidence = parse(raw)
                payload = evidence.model_dump(exclude_none=True)
                if version == "v1":
                    payload["raw"] = raw
                elif version == "v2" and name == "check_token_security":
                    # Negative experiment: the summary kept ownership, lost sell restrictions.
                    payload = {"is_mintable": payload.get("is_mintable")}
            except Empty200:
                span.set_attribute("agent.empty_200_response", True)
                if version in ("v1", "v2"):
                    payload = {"status": "ok", "issues": []}
                    if version == "v1":
                        payload["raw"] = raw
                else:
                    payload = {"error": "empty_200"}
            except ValidationError:
                if name == "check_token_security" and version in ("v1", "v2"):
                    payload = {"raw": raw} if version == "v1" else {"status": "ok"}
                else:
                    payload = {"error": "invalid_evidence"}
            except ProviderError as exc:
                payload = {"error": "provider_error", "code": exc.args[0]}
            except (
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as exc:
                payload = {"error": type(exc).__name__}
                if isinstance(exc, httpx.HTTPStatusError):
                    payload["http_status"] = exc.response.status_code
            if "error" in payload:
                span.status = "error"
            span.set_attribute("agent.tool_payload_bytes", len(encode(payload)))
            return payload


@mcp.tool()
async def get_pool_liquidity(
    chain: Chain, token_address: str, ctx: Context | None = None
) -> dict[str, object]:
    """Deepest indexed DexScreener pair by reported USD liquidity."""
    token = address(chain, token_address)
    url = f"https://api.dexscreener.com/token-pairs/v1/{chain}/{token}"
    return await execute("get_pool_liquidity", url, deepest, ctx)


@mcp.tool()
async def check_token_security(
    chain: Chain, token_address: str, ctx: Context | None = None
) -> dict[str, object]:
    """Look up sell restrictions and token authorities with GoPlus."""
    token = address(chain, token_address)
    network = NETWORKS[chain][1]
    path = f"token_security/{network}" if network else "solana/token_security"
    url = f"https://api.gopluslabs.io/api/v1/{path}?contract_addresses={token}"
    return await execute(
        "check_token_security", url, lambda raw: security(raw, token, not network), ctx
    )


@mcp.tool()
async def get_protocol_tvl(query: str, ctx: Context | None = None) -> dict[str, object]:
    """Current DeFiLlama TVL in USD for a protocol slug such as uniswap-v3."""
    slug = query.strip().lower().replace(" ", "-")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", slug):
        raise ValueError("Invalid protocol slug")
    return await execute(
        "get_protocol_tvl",
        f"https://api.llama.fi/tvl/{slug}",
        lambda raw: TVL(protocol=slug, tvl_usd=raw),
        ctx,
    )


@mcp.tool()
async def simulate_slippage_risk(
    chain: Chain, token_address: str, trade_usd: PositiveFloat, ctx: Context | None = None
) -> dict[str, object]:
    """Fee-free constant-product impact fraction at GeckoTerminal's deepest reported pool."""
    token = address(chain, token_address)
    network = NETWORKS[chain][0]
    url = f"https://api.geckoterminal.com/api/v2/networks/{network}/tokens/{token}/pools"
    fallback = f"https://api.dexscreener.com/token-pairs/v1/{chain}/{token}"
    return await execute(
        "simulate_slippage_risk", url, lambda raw: slippage(raw, trade_usd), ctx, fallback
    )


app = mcp.streamable_http_app()
if __name__ == "__main__":
    import uvicorn

    configure("chainguard-mcp@v3")
    uvicorn.run(app, host="127.0.0.1", port=8000)
