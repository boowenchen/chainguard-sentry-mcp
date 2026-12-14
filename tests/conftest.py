import httpx
import pytest
import sentry_sdk

from chainguard.pipeline import cases
from mcp_server.telemetry import configure


@pytest.fixture
def token():
    return cases()[0]


@pytest.fixture(autouse=True)
def spans(monkeypatch):
    # Exercise the real SDK and collect finished spans without an external DSN.
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    configure("chainguard@v3")
    captured = []
    start = sentry_sdk.start_span

    def record(*args, **kwargs):
        span = start(*args, **kwargs)
        captured.append(span)
        return span

    monkeypatch.setattr(sentry_sdk, "start_span", record)
    return captured


@pytest.fixture
def providers(token, monkeypatch):
    data = {
        "api.dexscreener.com": [
            {"pairAddress": "small", "liquidity": {"usd": 1}},
            {"pairAddress": "large", "liquidity": {"usd": 2000000}, "history": "x" * 42000},
        ],
        "api.gopluslabs.io": {
            "code": 1,
            "result": {
                token["address"]: {"is_honeypot": "1", "is_mintable": "0", "sell_tax": "0.90"}
            },
        },
        "api.llama.fi": 120000,
        "api.geckoterminal.com": {
            "data": [
                {"attributes": {"address": "pair", "reserve_in_usd": "2000000"}},
            ]
        },
    }
    requests = []

    async def get(self, url, **kwargs):
        request = self.build_request("GET", url)
        requests.append(request)
        value = data[request.url.host]
        if isinstance(value, httpx.Response):
            value.request = request
            return value
        return httpx.Response(200, json=value, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return data, requests
