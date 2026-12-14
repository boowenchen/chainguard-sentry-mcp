"""Regenerate the live summary and the dashboard's offline data from CLI JSONL."""

import json
from decimal import Decimal
from pathlib import Path

from chainguard.model import RATES

HERE = Path(__file__).resolve().parent
DASHBOARD = HERE.parent / "docs" / "index.html"
VERSIONS = ("v1", "v2", "v3")


def key(row):
    return row["chain"], row["symbol"]


def totals(rows):
    chats = [s for r in rows for s in r["spans"] if s["name"].startswith("chat ")]
    matches = sum(r["ground_truth_match"] for r in rows)
    empty = [r for r in rows if any(s.get("agent.empty_200_response") for s in r["spans"])]
    caught = [
        r for r in empty if r["verdict"] == "degraded" and "empty_200" in r["errors"].values()
    ]
    # Never silently count a missing usage record or an unpriced chat as free.
    usd = sum(Decimal(str(s["gen_ai.cost.total_tokens"])) for s in chats)
    return {
        "cases": len(rows),
        "matches": matches,
        "accuracy_pct": round(matches * 100 / len(rows), 6),
        "empty_200_cases": len(empty),
        "empty_200_caught": len(caught),
        "tool_payload_bytes": sum(r["tool_payload_bytes"] for r in rows),
        "chat_calls": len(chats),
        **{
            f"{field}_tokens": sum(s[f"gen_ai.usage.{field}_tokens"] for s in chats)
            for field in ("input", "output", "total")
        },
        "cost_usd": float(usd),
        "cost_sources": sorted({s["agent.cost_source"] for s in chats}),
    }


def summarize(runs):
    keys = {key(row) for row in runs["v1"]}
    for version, rows in runs.items():
        if len(rows) != len({key(r) for r in rows}) or any(
            r["version"] != version for r in rows
        ):
            raise ValueError(f"Duplicate case or wrong version in {version}")
    if not keys or keys != {key(row) for row in runs["v3"]}:
        raise ValueError("v1 and v3 must cover identical cases")
    stats = {v: totals(rows) for v, rows in runs.items()}
    reductions = {}
    for field in ("tool_payload_bytes", "total_tokens", "cost_usd"):
        baseline = Decimal(str(stats["v1"][field]))
        new = Decimal(str(stats["v3"][field]))
        reductions[field] = (
            float(round((baseline - new) * 100 / baseline, 6)) if baseline else None
        )
    return {
        "date_utc": min(row["started_at"] for rows in runs.values() for row in rows)[:10],
        "chains": sorted({chain for chain, symbol in keys}),
        "rates_usd_per_million": {
            model: {"input": float(i), "output": float(o)} for model, (i, o) in RATES.items()
        },
        "versions": stats,
        "v1_to_v3_reduction_pct": reductions,
        "tkinu": {
            v: {
                "verdict": r["verdict"],
                "caught": bool(totals([r])["empty_200_caught"]),
                "errors": r["errors"],
            }
            for v, rows in runs.items()
            for r in rows
            if key(r) == ("ethereum", "TKINU")
        },
    }


def embed(html, element, data):
    marker = f'<script type="application/json" id="{element}">'
    start = html.index(marker) + len(marker)
    end = html.index("</script>", start)
    return html[:start] + data.replace("<", r"\u003c") + html[end:]


def main():
    runs = {
        v: [
            json.loads(line)
            for line in (HERE / f"results_live_llm_{v}.jsonl").read_text().splitlines()
        ]
        for v in VERSIONS
    }
    summary = json.dumps(summarize(runs), indent=2) + "\n"
    (HERE / "summary_live_llm.json").write_text(summary)
    html = embed(DASHBOARD.read_text(), "summary", summary)
    DASHBOARD.write_text(embed(html, "runs", json.dumps(runs, separators=(",", ":"))))


if __name__ == "__main__":
    main()
