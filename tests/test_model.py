import json

import httpx
import pytest
from openai import AsyncOpenAI

from chainguard.model import Model


@pytest.mark.parametrize("tiny,cost", [(True, 0.00031), (False, None), (False, 0)])
async def test_model_usage_and_cost(tiny, cost, spans):
    def completion(request):
        body = json.loads(request.content)
        assert body["model"] == ("small" if tiny else "large")
        assert body["max_tokens"] == (32 if tiny else 512)
        usage = {"prompt_tokens": 24, "completion_tokens": 7, "total_tokens": 31}
        if cost is not None:
            usage["cost"] = cost
        return httpx.Response(
            200,
            json={
                "id": "completion",
                "object": "chat.completion",
                "created": 100,
                "model": body["model"],
                "usage": usage,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"verdict":"safe"}'},
                    }
                ],
            },
        )

    transport = httpx.MockTransport(completion)
    async with AsyncOpenAI(
        api_key="unused",
        base_url="https://openrouter.ai/api/v1",
        http_client=httpx.AsyncClient(transport=transport),
    ) as client:
        decision = await Model(client, "large", "small").decide("Risk Judge", b"{}", tiny=tiny)
    assert decision.verdict == "safe"
    chats = [span for span in spans if span.name.startswith("chat ")]
    assert len(chats) == 1
    attrs = chats[0].get_attributes()
    assert attrs["gen_ai.provider.name"] == "openrouter"
    assert attrs["gen_ai.usage.total_tokens"] == 31
    if cost is None:
        assert "gen_ai.cost.total_tokens" not in attrs
    else:
        assert attrs["gen_ai.cost.total_tokens"] == cost


@pytest.mark.parametrize("tiny,rate", [(False, 0.15), (True, 0.075)])
async def test_gemini_messages_usage_and_estimates(tiny, rate, spans):
    model = "gemini-3.6-flash" if tiny else "gemini-3.8-flash"
    sent = {}
    reply = {"role": "assistant", "content": '{"verdict":"high_risk","retry":false}'}

    def completion(request):
        sent.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "completion",
                "object": "chat.completion",
                "created": 100,
                "model": model,
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                "choices": [{"index": 0, "finish_reason": "stop", "message": reply}],
            },
        )

    async with AsyncOpenAI(
        api_key="unused",
        base_url="https://example.org/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(completion)),
    ) as client:
        await Model(client, "gemini-3.8-flash", "gemini-3.6-flash").decide(
            "Risk Judge", b'{"sell_tax":0.2}', tiny=tiny
        )
    attrs = spans[-1].get_attributes()
    assert sent["reasoning_effort"] == "minimal"
    assert attrs["gen_ai.system"] == attrs["gen_ai.provider.name"] == "google_gemini"
    assert attrs["gen_ai.request.model"] == attrs["gen_ai.response.model"] == model
    assert json.loads(attrs["gen_ai.input.messages"]) == sent["messages"]
    assert json.loads(attrs["gen_ai.output.messages"]) == [reply]
    assert attrs["agent.cost_source"] == "estimated_published_rate_usd"
    for field, tokens, dollars in [
        ("input", 100, 100 * rate),
        ("output", 20, 20 * rate * 4),
        ("total", 120, 180 * rate),
    ]:
        assert attrs[f"gen_ai.usage.{field}_tokens"] == tokens
        assert attrs[f"gen_ai.cost.{field}_tokens"] == pytest.approx(dollars / 1_000_000)


@pytest.mark.parametrize("cost", [0, 0.000123])
def test_reported_cost_wins_over_gemini_estimate(cost):
    from types import SimpleNamespace

    from chainguard.model import cost_attributes

    assert cost_attributes("gemini-3.8-flash", SimpleNamespace(cost=cost)) == {
        "gen_ai.cost.total_tokens": cost,
        "agent.cost_source": "provider",
    }


async def test_openweight_nemotron_disables_reasoning_and_strips_fences(spans):
    sent = {}

    def completion(request):
        sent.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "or-free-1",
                "object": "chat.completion",
                "created": 100,
                "model": "nvidia/nemotron-3.5-lightning:free",
                "usage": {"prompt_tokens": 80, "completion_tokens": 16, "total_tokens": 96, "cost": 0},
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '```json\n{"verdict":"high_risk","retry":false}\n```',
                        },
                    }
                ],
            },
        )

    async with AsyncOpenAI(
        api_key="unused",
        base_url="https://openrouter.ai/api/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(completion)),
    ) as client:
        decision = await Model(
            client,
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3.5-lightning:free",
        ).decide("Risk Judge", b'{"sell_tax":0.2}', tiny=True)
    assert decision.verdict == "high_risk"
    assert sent["reasoning"] == {"effort": "none"}
    assert sent["max_tokens"] == 256
    attrs = spans[-1].get_attributes()
    assert attrs["gen_ai.provider.name"] == "openrouter"
    assert attrs["gen_ai.cost.total_tokens"] == 0.0
    assert attrs["agent.cost_source"] == "provider"
