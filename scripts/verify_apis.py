"""Exercise the four real provider paths without model credentials or a running server."""

import asyncio
import json
import time
from importlib.resources import files

import httpx

from mcp_server import server


async def region() -> str:
    try:
        async with httpx.AsyncClient(timeout=1, trust_env=False) as http:
            response = await http.get(
                "http://169.254.169.254/opc/v2/instance/region",
                headers={"Authorization": "Bearer Oracle"},
            )
            return response.raise_for_status().text.strip()
    except httpx.HTTPError:
        return "unavailable"


async def main() -> int:
    token = json.loads(files("benchmarks").joinpath("tokens_30.json").read_text())[0]
    args = token["chain"], token["address"]
    print(f"OCI region={await region()} token={token['symbol']} address={args[1]}")
    checks = [
        ("DexScreener", server.get_pool_liquidity, args),
        ("GoPlus", server.check_token_security, args),
        ("DeFiLlama", server.get_protocol_tvl, (token["protocol"],)),
        ("GeckoTerminal", server.simulate_slippage_risk, (*args, 1000)),
    ]
    failures = 0
    for provider, tool, params in checks:
        start = time.monotonic()
        result = await tool(*params)
        if (
            result.get("provider") == "dexscreener"
            or result.get("http_status") == 429
            or result.get("code") == 4029
        ):
            print(f"{provider} rate limited, retrying the direct check once after 20s", flush=True)
            await asyncio.sleep(20)
            result = await tool(*params)
        failed = "error" in result or result.get("provider") == "dexscreener"
        failures += failed
        status = "FAIL" if failed else "PASS"
        print(f"{provider} {status} {time.monotonic() - start:.3f}s {json.dumps(result)}")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
