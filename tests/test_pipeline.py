import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from chainguard.client import RiskClient
from chainguard.model import Decision
from chainguard.pipeline import Orchestrator, assess, cases
from mcp_server.server import address


class RecordingClient:
    def __init__(self, fail=False):
        self.calls = []
        self.active = self.peak = 0
        self.fail = fail

    async def call(self, name, args, version):
        self.calls.append((name, args))
        self.active += 1
        self.peak = max(self.active, self.peak)
        await asyncio.sleep(0)
        self.active -= 1
        if self.fail:
            return {"error": "TimeoutError"}
        return {
            "get_pool_liquidity": {"liquidity_usd": 500000},
            "check_token_security": {"is_honeypot": False},
            "simulate_slippage_risk": {"price_impact": 0.004},
            "get_protocol_tvl": {"tvl_usd": 20000000},
        }[name]


@pytest.mark.parametrize("version,parallel", [("v1", 1), ("v2", 1), ("v3", 4)])
async def test_scheduling(version, parallel, token):
    client = RecordingClient()
    result = await Orchestrator(client, version).run(token)
    assert client.peak == parallel
    assert client.active == 0
    assert result["verdict"] == "safe"
    assert result["ground_truth_match"]
    assert len(client.calls) == 4
    assert all("expected" not in args for _, args in client.calls)


async def test_one_retry_then_stop(token, spans):
    client = RecordingClient(fail=True)
    result = await Orchestrator(client, "v3").run(token)
    assert len(client.calls) == 8
    assert result["verdict"] == "degraded"
    assert [
        s.get_attributes()["agent.judge_round"]
        for s in spans
        if s.name == "invoke_agent Risk Judge"
    ] == [1, 2]


async def test_recovery_after_disagreement(token):
    client = RecordingClient()
    model = AsyncMock()
    safe = Decision(verdict="safe")
    model.decide.side_effect = [safe, Decision(verdict="high_risk"), safe, safe]
    result = await Orchestrator(client, "v3", model).run(token)
    assert result["verdict"] == "safe"
    assert result["judge_round"] == 2
    assert model.decide.await_count == 4
    for call in model.decide.call_args_list:
        assert b"expected" not in call.args[1]


@pytest.mark.parametrize("calls,size,expected_calls", [(3, 9999, 0), (12, 1, 4), (4, 9999, 4)])
async def test_budget_stops_before_more_work(token, calls, size, expected_calls):
    client = RecordingClient(fail=True)
    result = await Orchestrator(client, "v3", max_calls=calls, max_bytes=size).run(token)
    assert result["verdict"] == "degraded"
    assert result["errors"]["budget"] == "exhausted"
    assert len(client.calls) == expected_calls


async def test_v1_has_no_budget_breaker(token):
    result = await Orchestrator(RecordingClient(), "v1", max_calls=0, max_bytes=0).run(token)
    assert result["verdict"] == "safe"


async def test_deadline_cancels_all_tools_and_finishes_spans(token, spans):
    client = RiskClient("http://localhost/mcp", timeout=0.01)
    finished = []

    async def slow(name, args, version):
        try:
            await asyncio.sleep(60)
        finally:
            finished.append(name)

    client.request = slow
    async with asyncio.timeout(1):
        result = await Orchestrator(client, "v3").run(token)
    assert len(finished) == 8
    assert result["verdict"] == "degraded"
    assert all(s.end_timestamp for s in spans)
    assert all(s.status == "error" for s in spans if s.name.startswith("execute_tool"))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"is_honeypot": "0"},
        {"is_honeypot": False, "raw": {}},
        {"is_honeypot": False, "sell_tax": 1.1},
        {"is_mintable": False},
    ],
)
async def test_v3_revalidates_untrusted_server(data, spans):
    client = RiskClient("http://localhost/mcp")
    client.request = AsyncMock(return_value=data)
    result = await client.call("check_token_security", {}, "v3")
    assert "error" in result
    assert spans[-1].status == "error"


@pytest.mark.parametrize(
    "evidence",
    [
        {"get_pool_liquidity": {"liquidity_usd": 38000}},
        {"simulate_slippage_risk": {"price_impact": 0.05}},
        {"check_token_security": {"sell_tax": 0.1}},
        {"check_token_security": {"is_honeypot": True}},
        {"check_token_security": {"cannot_sell_all": True}},
        {"check_token_security": {"non_transferable": True}},
    ],
)
def test_risk_thresholds(evidence):
    assert assess(evidence) == "high_risk"


def test_benchmark_provenance_and_label_invariants():
    rows = cases()
    assert len(rows) == len({(t["chain"], t["address"]) for t in rows}) == 30
    assert {t["chain"] for t in rows} == {"base", "ethereum", "bsc", "solana"}
    assert {t["symbol"] for t in rows if t["category"] == "historical_rug"} == {"SQUID", "BALD"}
    for t in rows:
        assert address(t["chain"], t["address"]) == t["address"]
        assert t["source"].startswith("https://")
        depth = t["dex_liquidity_usd"]
        if t["category"] == "unindexed":
            assert depth == 0 and t["expected"] == "degraded"
        elif t["category"] == "low_liquidity":
            assert 0 < depth <= 38000 and t["expected"] == "high_risk"
        elif t["category"] == "bluechip":
            assert depth > 38000 and t["expected"] == "safe"


async def test_model_cannot_clear_honeypot():
    from chainguard.pipeline import RiskJudge

    model = AsyncMock()
    safe = Decision(verdict="safe")
    model.decide.return_value = safe
    result = await RiskJudge("v3", model).review(
        {"check_token_security": {"is_honeypot": True}}, safe, 1, None
    )
    assert result.verdict == "high_risk"


@pytest.mark.parametrize("version", ["v1", "v2", "v3"])
async def test_judge_routing_and_evidence(token, version):
    model = AsyncMock()
    model.decide.return_value = Decision(verdict="safe")
    await Orchestrator(RecordingClient(), version, model).run(token)
    analyst, judge = model.decide.await_args_list
    assert b"check_token_security" in analyst.args[1]
    assert not analyst.kwargs.get("tiny")
    assert judge.kwargs["tiny"] == (version == "v3")
    assert (b"check_token_security" in judge.args[1]) == (version != "v2")
    assert b"price_impact" in judge.args[1]


@pytest.mark.parametrize("fail", [True, False])
async def test_conversation_and_replay(token, fail):
    import sentry_sdk

    from chainguard.replay import Recorder
    from mcp_server.telemetry import configure

    recorder = Recorder()
    exported = []

    def collect(span, hint):
        exported.append(span["attributes"])
        return recorder.capture(span, hint)

    configure("chainguard@v3", before_send_span=collect)
    options = sentry_sdk.get_client().options["data_collection"]
    assert options["gen_ai"] == {"inputs": True, "outputs": True}
    assert not options["user_info"]
    result = await Orchestrator(RecordingClient(fail), "v3").run(token)
    root = exported[-1]
    assert all(s["gen_ai.conversation.id"] == result["conversation_id"] for s in exported)
    assert json.loads(root["gen_ai.input.messages"]) == [
        {"role": "user", "content": "Audit token WETH (ethereum) with ChainGuard v3"}
    ]
    [assistant] = json.loads(root["gen_ai.output.messages"])
    assert assistant["role"] == "assistant"
    assert json.loads(assistant["content"]) == {
        k: result[k] for k in ("verdict", "judge_round", "errors")
    }
    replay = recorder.finish()
    assert replay["spans"][0]["name"] == "invoke_agent Orchestrator"
    assert replay["spans"][0]["start_ms"] == 0
    assert len(replay["spans"]) == len(exported)
    assert "messages" not in json.dumps(replay)
    assert not recorder.spans
