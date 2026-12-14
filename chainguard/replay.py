"""Export the CLI's completed client spans without prompts or SDK metadata."""

from datetime import UTC, datetime

FIELDS = (
    "agent.empty_200_response",
    "agent.tool_payload_bytes",
    "agent.judge_input_bytes",
    "gen_ai.request.model",
    "gen_ai.response.model",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.total_tokens",
    "gen_ai.cost.input_tokens",
    "gen_ai.cost.output_tokens",
    "gen_ai.cost.total_tokens",
    "agent.cost_source",
)


class Recorder:
    def __init__(self):
        self.spans = []

    def capture(self, span, hint):
        attrs = span["attributes"]
        if attrs.get("sentry.op", "").startswith("gen_ai."):
            self.spans.append(
                {
                    "name": span["name"],
                    "status": span["status"],
                    "trace_id": span["trace_id"],
                    "start": span["start_timestamp"],
                    "duration_ms": round(
                        (span["end_timestamp"] - span["start_timestamp"]) * 1000, 3
                    ),
                    **{k: attrs[k] for k in FIELDS if k in attrs},
                }
            )
        return span

    def finish(self):
        # The CLI runs one conversation at a time. Parallel tools finish out of order.
        spans, self.spans = self.spans, []
        spans.sort(key=lambda s: s["start"])
        root = spans[0]
        start = root["start"]
        trace_id = root["trace_id"]
        for span in spans:
            span.pop("trace_id")
            span["start_ms"] = round((span.pop("start") - start) * 1000, 3)
        return {
            "trace_id": trace_id,
            "started_at": datetime.fromtimestamp(start, UTC).isoformat(),
            "spans": spans,
        }
