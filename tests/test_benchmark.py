"""Verify the offline dashboard against the captured evidence."""

import json

import pytest

from benchmarks.summarize import DASHBOARD, HERE, VERSIONS, summarize, totals


def test_standalone_snapshot():
    html = DASHBOARD.read_text()

    def embedded(name):
        raw = html.split(f'<script type="application/json" id="{name}">')[1]
        return json.loads(raw.split("</script>")[0])

    runs = {
        v: list(
            map(json.loads, (HERE / f"results_live_llm_{v}.jsonl").read_text().splitlines())
        )
        for v in VERSIONS
    }
    assert embedded("runs") == runs
    assert embedded("summary") == json.loads((HERE / "summary_live_llm.json").read_text())
    assert embedded("summary") == summarize(runs)
    for rows in runs.values():
        assert len(rows) >= 12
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
                    assert s["gen_ai.cost.total_tokens"] == pytest.approx(
                        s["gen_ai.cost.input_tokens"] + s["gen_ai.cost.output_tokens"]
                    )


def test_unpriced_chat_cannot_be_summarized_as_free():
    with pytest.raises(KeyError, match="gen_ai.cost.total_tokens"):
        totals([{"ground_truth_match": False, "spans": [{"name": "chat unknown"}]}])
