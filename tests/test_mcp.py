import httpx
import pytest

from chainguard.client import RiskClient
from chainguard.pipeline import Orchestrator, cases
from mcp_server import server
from mcp_server.contracts import SCHEMAS, encode


async def test_real_mcp_transport_versions_and_trace_tree(token, providers, spans):
    data, requests = providers
    client = RiskClient("http://127.0.0.1:8000/mcp", transport=httpx.ASGITransport(app=server.app))
    tools = {t.name: t for t in await server.mcp.list_tools()}
    assert tools.keys() == SCHEMAS.keys()
    assert all(t.outputSchema and "ctx" not in t.inputSchema["properties"] for t in tools.values())
    async with server.app.router.lifespan_context(server.app):
        results = [await Orchestrator(client, version).run(token) for version in ("v1", "v2", "v3")]
        assert [r["verdict"] for r in results] == ["high_risk", "safe", "high_risk"]
        assert results[0]["tool_payload_bytes"] > 40000
        assert results[2]["tool_payload_bytes"] < results[0]["tool_payload_bytes"] * 0.2
        assert len({r["conversation_id"] for r in results}) == 3

        data["api.gopluslabs.io"] = {}
        baseline = await Orchestrator(client, "v1").run(token)
        fixed = await Orchestrator(client, "v3").run(token)
        assert baseline["verdict"] == "safe"
        assert fixed["verdict"] == "degraded"
        assert fixed["errors"] == {"check_token_security": "empty_200"}

    roots = [s for s in spans if s.name == "invoke_agent Orchestrator"]
    assert len({s.trace_id for s in roots}) == 5
    assert roots[-1].get_attributes()["gen_ai.conversation.id"] == fixed["conversation_id"]
    assert roots[-1].get_attributes()["agent.ground_truth_match"] is False
    remote = [s for s in spans if s.name.startswith("mcp ")]
    clients = [s for s in spans if s.name.startswith("execute_tool ")]
    assert len(remote) == len(clients) == len(requests) == 20
    assert all(s.end_timestamp for s in spans)
    for s in remote:
        parent = next(c for c in clients if c.span_id == s._to_json()["parent_span_id"])
        assert parent.trace_id == s.trace_id
        assert s.get_attributes()["agent.tool_payload_bytes"] > 0
        assert any(
            req.headers["sentry-trace"].startswith(f"{s.trace_id}-{s.span_id}-")
            and f"sentry-trace_id={s.trace_id}" in req.headers["baggage"]
            for req in requests
        )
    empty = [s for s in remote if s.get_attributes()["agent.empty_200_response"]]
    assert [s.status for s in empty] == ["ok", "error"]


async def test_pool_selection_and_price_math(token, providers):
    args = ("ethereum", token["address"])
    assert await server.get_pool_liquidity(*args) == {
        "pool_address": "large",
        "liquidity_usd": 2000000,
    }
    result = await server.simulate_slippage_risk(*args, 1000)
    assert result["price_impact"] == pytest.approx(1 / 1001)
    assert result["provider"] == "geckoterminal"
    assert await server.get_protocol_tvl("Uniswap V3") == {
        "protocol": "uniswap-v3",
        "tvl_usd": 120000,
    }
    assert providers[1][-1].url.path == "/tvl/uniswap-v3"


async def test_rate_limit_fallback(token, providers, spans):
    providers[0]["api.geckoterminal.com"] = httpx.Response(429)
    result = await server.simulate_slippage_risk("bsc", token["address"], 1000)
    assert result["provider"] == "dexscreener"
    assert result["price_impact"] == pytest.approx(1 / 1001)
    assert spans[-1].get_attributes()["agent.rate_limited"]


@pytest.mark.parametrize("chain,path", [("ethereum", "1"), ("bsc", "56"), ("base", "8453")])
async def test_security_network_and_types(chain, path, providers, token):
    row = await server.check_token_security(chain, token["address"])
    assert row == {"is_honeypot": True, "is_mintable": False, "sell_tax": 0.9}
    assert providers[1][0].url.path.endswith("/token_security/" + path)


async def test_solana_preserves_case_and_authorities(providers):
    mint = next(t["address"] for t in cases() if t["symbol"] == "WSOL")
    providers[0]["api.gopluslabs.io"] = {
        "code": 1,
        "result": {
            mint: {
                "non_transferable": "0",
                "freezable": {"status": "1"},
                "mintable": {"status": "0"},
            }
        },
    }
    assert await server.check_token_security("solana", mint) == {
        "non_transferable": False,
        "freezable": True,
        "is_mintable": False,
    }
    request = providers[1][0]
    assert "/solana/token_security" in request.url.path
    assert request.url.params["contract_addresses"] == mint


@pytest.mark.parametrize(
    "raw", [{}, None, {"result": {}}, {"result": {"other": {}}}, httpx.Response(200)]
)
async def test_empty_200(raw, providers, token, spans):
    providers[0]["api.gopluslabs.io"] = raw
    payload = await server.check_token_security("ethereum", token["address"])
    assert payload == {"error": "empty_200"}
    assert spans[-1].status == "error"
    attrs = spans[-1].get_attributes()
    assert attrs["agent.empty_200_response"] is True
    assert attrs["agent.tool_payload_bytes"] == len(encode(payload))


@pytest.mark.parametrize(
    "raw", [{"code": 4029}, httpx.Response(503), httpx.Response(200, text="invalid")]
)
async def test_provider_errors_are_not_empty_200(raw, providers, token, spans):
    providers[0]["api.gopluslabs.io"] = raw
    payload = await server.check_token_security("base", token["address"])
    assert "error" in payload
    assert spans[-1].status == "error"
    assert spans[-1].get_attributes()["agent.empty_200_response"] is False


async def test_invalid_arguments_never_reach_provider(providers):
    with pytest.raises(ValueError):
        await server.get_protocol_tvl("../protocols")
    with pytest.raises(ValueError):
        await server.get_pool_liquidity("bsc", "invalid")
    assert not providers[1]
