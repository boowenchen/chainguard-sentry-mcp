"""Run one benchmark version against a separate ChainGuard MCP process."""

import argparse
import asyncio
import json
import os
from dataclasses import dataclass
from importlib.resources import files
from uuid import uuid4

import sentry_sdk
import sentry_sdk.ai
from openai import OpenAIError

from mcp_server.contracts import Version, encode
from mcp_server.telemetry import configure

from .client import RiskClient
from .model import Decision, Model, Verdict
from .replay import Recorder

TRADE_USD = 1000


def cases(dataset: str = "tokens_30.json") -> list[dict]:
    return json.loads(files("benchmarks").joinpath(dataset).read_text())


def agent(name: str, **attrs):
    return sentry_sdk.start_span(
        name=f"invoke_agent {name}",
        attributes={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": name,
            **attrs,
        },
    )


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    calls_left: int
    bytes_left: int

    def reserve(self, calls=0, size=0):
        if self.calls_left < calls or self.bytes_left < size:
            raise BudgetExceeded
        self.calls_left -= calls
        self.bytes_left -= size


def assess(evidence: dict) -> Verdict:
    if any("error" in row for row in evidence.values()):
        return "degraded"
    security = evidence.get("check_token_security", {})
    blocked = any(
        security.get(key)
        for key in ("is_honeypot", "cannot_sell_all", "non_transferable", "is_blacklisted")
    )
    taxed = max(security.get("sell_tax", 0), security.get("buy_tax", 0)) >= 0.10
    shallow = evidence.get("get_pool_liquidity", {}).get("liquidity_usd", float("inf")) <= 38000
    impact = evidence.get("simulate_slippage_risk", {}).get("price_impact", 0)
    return "high_risk" if blocked or taxed or shallow or impact >= 0.05 else "safe"


class Analyst:
    def __init__(self, client: RiskClient, version: Version, model: Model | None):
        self.client, self.version, self.model = client, version, model

    async def run(self, token: dict, budget: Budget | None) -> tuple[dict, Decision]:
        with agent("Analyst") as span:
            args = {"chain": token["chain"], "token_address": token["address"]}
            tools = {
                "get_pool_liquidity": args,
                "check_token_security": args,
                "get_protocol_tvl": {"query": token["protocol"]},
                "simulate_slippage_risk": {**args, "trade_usd": TRADE_USD},
            }
            if budget:
                budget.reserve(calls=len(tools))
            if self.version == "v3":
                results = await asyncio.gather(
                    *(
                        self.client.call(name, params, self.version)
                        for name, params in tools.items()
                    ),
                    return_exceptions=True,
                )
                # Drain the whole batch before leaving the parent span, even on a client bug.
                for item in results:
                    if isinstance(item, BaseException):
                        raise item
            else:
                results = [
                    await self.client.call(name, params, self.version)
                    for name, params in tools.items()
                ]
            evidence = dict(zip(tools, results, strict=True))
            context = encode(evidence)
            span.set_attribute("agent.tool_payload_bytes", len(context))
            if budget:
                budget.reserve(size=len(context))
            if self.model and assess(evidence) != "degraded":
                if budget:
                    budget.reserve(calls=1)
                decision = await self.model.decide("Analyst", context)
            else:
                decision = Decision(verdict=assess(evidence))
            return evidence, decision


class RiskJudge:
    def __init__(self, version: Version, model: Model | None):
        self.version, self.model = version, model

    async def review(
        self, evidence: dict, proposal: Decision, round_no: int, budget: Budget | None
    ) -> Decision:
        with agent("Risk Judge", **{"agent.judge_round": round_no}) as span:
            if assess(evidence) == "degraded":
                span.status = "error"
                transient = any(
                    row.get("error") in ("TimeoutError", "ReadTimeout", "ConnectError")
                    for row in evidence.values()
                )
                return Decision(verdict="degraded", retry=transient)
            # v2's lossy judge sees just two numbers, with no security evidence.
            if self.version == "v2":
                evidence = {
                    name: {field: evidence[name][field]} if field in evidence[name] else {}
                    for name, field in [
                        ("get_pool_liquidity", "liquidity_usd"),
                        ("simulate_slippage_risk", "price_impact"),
                    ]
                }
            context = encode({"proposal": proposal.verdict, "evidence": evidence})
            span.set_attribute("agent.judge_input_bytes", len(context))
            if budget:
                budget.reserve(size=len(context), calls=int(self.model is not None))
            rule = assess(evidence)
            result = (
                await self.model.decide("Risk Judge", context, tiny=self.version == "v3")
                if self.model
                else Decision(verdict=rule)
            )
            # A model cannot clear a hard risk signal in validated evidence.
            if self.version == "v3" and rule == "high_risk":
                return Decision(verdict=rule)
            retry = result.retry or proposal.retry or result.verdict != proposal.verdict
            if retry and round_no == 2:
                return Decision(verdict="degraded")
            return Decision(verdict=result.verdict, retry=retry)


class Orchestrator:
    def __init__(
        self,
        client: RiskClient,
        version: Version,
        model: Model | None = None,
        max_calls: int = 12,
        max_bytes: int = 16384,
    ):
        self.version = version
        self.analyst = Analyst(client, version, model)
        self.judge = RiskJudge(version, model)
        self.max_calls, self.max_bytes = max_calls, max_bytes

    async def run(self, token: dict) -> dict:
        with sentry_sdk.isolation_scope():
            sentry_sdk.new_trace()
            conversation = str(uuid4())
            sentry_sdk.ai.set_conversation_id(conversation)
            title = f"Audit token {token['symbol']} ({token['chain']}) with ChainGuard {self.version}"
            with agent(
                "Orchestrator",
                **{
                    "gen_ai.conversation.id": conversation,
                    "gen_ai.input.messages": json.dumps([{"role": "user", "content": title}]),
                    "agent.version": self.version,
                    "agent.chain": token["chain"],
                    "agent.token": token["symbol"],
                },
            ) as span:
                budget = (
                    Budget(self.max_calls, self.max_bytes) if self.version == "v3" else None
                )
                verdict = "degraded"
                errors = {}
                size = 0
                for round_no in (1, 2):
                    try:
                        evidence, proposal = await self.analyst.run(token, budget)
                        size += len(encode(evidence))
                        errors = {
                            name: row["error"]
                            for name, row in evidence.items()
                            if "error" in row
                        }
                        decision = await self.judge.review(evidence, proposal, round_no, budget)
                    except BudgetExceeded:
                        errors["budget"] = "exhausted"
                        break
                    except (OpenAIError, ValueError, IndexError, TimeoutError) as exc:
                        errors["model"] = type(exc).__name__
                        break
                    if not decision.retry or round_no == 2:
                        verdict = decision.verdict
                        break
                match = verdict == token["expected"]
                outcome = {"verdict": verdict, "judge_round": round_no, "errors": errors}
                span.set_attributes(
                    {
                        "gen_ai.output.messages": json.dumps(
                            [{"role": "assistant", "content": json.dumps(outcome)}]
                        ),
                        "agent.ground_truth_match": match,
                        "agent.verdict": verdict,
                        "agent.judge_round": round_no,
                        "agent.tool_payload_bytes": size,
                        "agent.budget_exhausted": "budget" in errors,
                    }
                )
                if verdict == "degraded":
                    span.status = "error"
                return {
                    "version": self.version,
                    "conversation_id": conversation,
                    "chain": token["chain"],
                    "symbol": token["symbol"],
                    "expected": token["expected"],
                    **outcome,
                    "ground_truth_match": match,
                    "tool_payload_bytes": size,
                }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", choices=["v1", "v2", "v3"], required=True)
    parser.add_argument(
        "--llm", action="store_true", help="Enable real model calls (may incur charges)"
    )
    parser.add_argument(
        "--url", default=os.getenv("CHAINGUARD_MCP_URL", "http://127.0.0.1:8000/mcp")
    )
    parser.add_argument(
        "--max-calls", type=int, default=12, help="v3 per-case MCP and model call limit"
    )
    parser.add_argument(
        "--max-bytes", type=int, default=16384, help="v3 cumulative evidence byte limit"
    )
    parser.add_argument(
        "--interval", type=float, default=6.2, help="Pause between live cases in seconds"
    )
    parser.add_argument(
        "--dataset",
        default="tokens_30.json",
        help="Benchmark dataset filename inside benchmarks/",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="Run all cases in the dataset")
    group.add_argument("--case", type=int, default=1, help="1-based case number")
    group.add_argument("--cases", type=int, nargs="+", help="Case numbers")
    args = parser.parse_args()
    dataset = cases(args.dataset)
    if not args.all:
        indices = args.cases or [args.case]
        if any(i < 1 or i > len(dataset) for i in indices):
            parser.error(f"Case numbers must be between 1 and {len(dataset)}")
    recorder = Recorder() if args.llm else None
    configure(
        f"chainguard@{args.version}", before_send_span=recorder.capture if recorder else None
    )
    model = Model.from_env() if args.llm else None
    pipeline = Orchestrator(
        RiskClient(args.url), args.version, model, args.max_calls, args.max_bytes
    )
    selected = dataset if args.all else [dataset[i - 1] for i in args.cases or [args.case]]
    try:
        for index, token in enumerate(selected):
            if index:
                await asyncio.sleep(args.interval)
            report = await pipeline.run(token)
            if recorder:
                report.update(recorder.finish())
            print(json.dumps(report), flush=True)
    finally:
        if model:
            await model.client.close()
        await sentry_sdk.flush_async()


if __name__ == "__main__":
    asyncio.run(main())
