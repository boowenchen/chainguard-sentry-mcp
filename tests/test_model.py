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
