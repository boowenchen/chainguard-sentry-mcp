"""Verify the offline dashboard against captured Gemini and Open-Weight evidence."""

import json

import pytest

from benchmarks.summarize import DASHBOARD, HERE, VERSIONS, load_runs, summarize, totals
from chainguard.pipeline import cases
from mcp_server.server import address


def _embedded(html: str, name: str):
    raw = html.split(f'<script type="application/json" id="{name}">')[1]
    return json.loads(raw.split("</script>")[0])


def _assert_runs_valid(runs: dict, *, min_cases: int) -> None:
    for rows in runs.values():
        assert len(rows) >= min_cases
        for row in rows:
            assert row["ground_truth_match"] == (row["verdict"] == row["expected"])
            assert "model" not in row["errors"]
            spans = row["spans"]
            assert spans[0]["name"] == "invoke_agent Orchestrator"
            assert spans[0]["start_ms"] == 0
            assert row["tool_payload_bytes"] == sum(
                s["agent.tool_payload_bytes"]
                for s in spans
                if s["name"] == "invoke_agent Analyst"
            )
            for s in spans:
                if s["name"].startswith("chat "):
                    assert s["gen_ai.usage.total_tokens"] == (
                        s["gen_ai.usage.input_tokens"] + s["gen_ai.usage.output_tokens"]
                    )
                    if s["agent.cost_source"] == "estimated_published_rate_usd":
                        assert s["gen_ai.cost.total_tokens"] == pytest.approx(
                            s["gen_ai.cost.input_tokens"] + s["gen_ai.cost.output_tokens"]
                        )
                    else:
                        assert s["gen_ai.cost.total_tokens"] >= 0


def test_standalone_snapshot():
    html = DASHBOARD.read_text(encoding="utf-8")
    runs = load_runs("results_live_llm")
    assert _embedded(html, "runs") == runs
    assert _embedded(html, "summary") == json.loads(
        (HERE / "summary_live_llm.json").read_text(encoding="utf-8")
    )
    assert _embedded(html, "summary") == summarize(runs, include_tkinu=True)
    _assert_runs_valid(runs, min_cases=12)


def test_openweight_26_token_snapshot():
    html = DASHBOARD.read_text(encoding="utf-8")
    runs = load_runs("results_openweight")
    summary = summarize(runs, include_tkinu=False)
    assert _embedded(html, "runs-openweight") == runs
    assert _embedded(html, "summary-openweight") == json.loads(
        (HERE / "summary_openweight.json").read_text(encoding="utf-8")
    )
    assert _embedded(html, "summary-openweight") == summary
    _assert_runs_valid(runs, min_cases=26)
    assert summary["versions"]["v1"]["empty_200_cases"] == 4
    assert summary["versions"]["v1"]["empty_200_caught"] == 0
    assert summary["versions"]["v3"]["empty_200_cases"] == 4
    assert summary["versions"]["v3"]["empty_200_caught"] == 4
    assert summary["versions"]["v3"]["accuracy_pct"] == 100.0
    assert summary["versions"]["v3"]["cost_usd"] == 0.0
    assert summary["versions"]["v3"]["cost_sources"] == ["provider"]


def test_openweight_dataset_provenance():
    rows = cases("tokens_26_openweight.json")
    assert len(rows) == len({(t["chain"], t["address"]) for t in rows}) == 26
    assert {t["chain"] for t in rows} == {"base", "ethereum", "bsc", "solana"}
    unindexed = [t for t in rows if t["category"] == "unindexed"]
    assert len(unindexed) == 4
    assert {t["chain"] for t in unindexed} == {"base", "ethereum", "bsc", "solana"}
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


def test_unpriced_chat_cannot_be_summarized_as_free():
    with pytest.raises(KeyError, match="gen_ai.cost.total_tokens"):
        totals([{"ground_truth_match": False, "spans": [{"name": "chat unknown"}]}])
    assert VERSIONS == ("v1", "v2", "v3")
