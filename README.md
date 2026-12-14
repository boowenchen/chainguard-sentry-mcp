# ChainGuard

ChainGuard asks whether a $1,000 trade has enough evidence to clear a small set of risk checks. An Orchestrator runs an Analyst and a skeptical Risk Judge against an independent Streamable HTTP MCP server. All four data providers work without API keys. No wallets or trades are involved.

## Run locally

Use Python 3.12+ and uv. The first terminal runs the providers' smoke test and starts the MCP server on loopback.

```sh
uv sync --locked
uv run pytest
uv run scripts/verify_apis.py
uv run python -m mcp_server.server
```

In a second terminal, compare WETH across releases, then try the unindexed TKINU case and the full benchmark.

```sh
for version in v1 v2 v3; do
  uv run python -m chainguard.pipeline --version "$version"
done
uv run python -m chainguard.pipeline --version v1 --case 27
uv run python -m chainguard.pipeline --version v3 --case 27
uv run python -m chainguard.pipeline --version v3 --all > results.jsonl
```

Each output line contains the conversation ID, chain, symbol, expected and actual verdicts, match, round count, evidence bytes and failures. Cases are numbered 1–30. The default case is WETH. Set `--url` to select another MCP endpoint. The default pause between live cases is 6.2 seconds. Increase `--interval` if the providers throttle requests. The smoke test reads only the OCI region from instance metadata when available and retries rate limits once after 20 seconds. It fails if a direct provider check still fails, even if a fallback succeeds.

## Trace live model calls

Copy `.env.example` to a local, ignored `.env`. Set `SENTRY_DSN` for both processes. For OpenRouter, set `OPENROUTER_API_KEY`. For another OpenAI-compatible endpoint, set `OPENAI_BASE_URL`, `OPENAI_API_KEY` and the two model names. The endpoint must support JSON chat completions. Restart the server in one terminal and run the second command in another.

```sh
uv run --env-file .env python -m mcp_server.server
uv run --env-file .env python -m chainguard.pipeline --version v3 --llm
```

By default the agents use deterministic rules. Only `--llm` sends evidence to a model and may incur charges. The default models are GPT-OSS 120B and, for the v2 judge, GPT-OSS 20B. The client disables automatic model retries. Each chat span records the requested and returned models and actual input/output token counts. When [OpenRouter returns usage.cost](https://learn.openrouter.ai/courses/first-request/read-the-response), ChainGuard records it as [gen_ai.cost.total_tokens](https://docs.sentry.io/api/explore/retrieve-an-organizations-ai-conversation/). Missing cost stays absent. Dashboard pricing for other providers depends on Sentry model support.

Sentry samples 100% of benchmark traces. Prompts, model outputs and application logs are excluded from SDK collection. The client and server propagate `sentry-trace` and `baggage` through to public data requests. Use a benchmark project and avoid sensitive baggage. With no DSN the SDK runs locally. Compare the Orchestrator spans for releases `chainguard@v1`, `chainguard@v2` and `chainguard@v3`. Group by `agent.ground_truth_match` and `agent.verdict`. Drill into `agent.judge_round`, `agent.tool_payload_bytes` and `agent.empty_200_response`. The separate server release is `chainguard-mcp@v3`. Each request carries its experiment in `x-chainguard-version`, defaulting to v3.

## What changes between experiments

| Release | Analyst evidence | Judge and failure behavior |
| --- | --- | --- |
| v1 | Sequential calls with full raw JSON, including pool arrays | Empty HTTP 200 becomes ok. No budget breaker. |
| v2 | Sequential calls with a summary retaining only mintability from security | Judge sees the proposal, liquidity and impact. With a model it has a 32-token output cap. Sell restrictions can disappear. |
| v3 | Concurrent calls, strict typed data and a second validation at the client | Empty evidence marks the span as an error and yields degraded. Hard risk signals override model clearance. |

The judge can request one additional Analyst round for transient failures or disagreement. Persistent uncertainty degrades. v3 bounds provider work to six seconds and each MCP call to nine seconds. Its per-case budget covers up to 12 tool/model calls and 16,384 cumulative evidence bytes across Analyst and Judge inputs. Try `--max-calls 3` to force the breaker before dispatch. This is a deterministic work limit, independent of provider billing. The Orchestrator's payload measure sums compact UTF-8 tool evidence across Analyst rounds. It excludes protocol framing and judge prompts. Raw sizes vary with pool coverage. No padding is added.

## Benchmark and limits

[The benchmark](benchmarks/tokens_30.json) records a dated DexScreener observation and a provenance link for each address. The 18 liquid controls span Ethereum, BSC, Base and Solana. Two historical incidents cover [SQUID's sell restriction](https://specs.blockchainssc.org/tis/examples/evaluations-v2/TISv2-SQUID.html) and [BALD's liquidity withdrawal](https://www.theblock.co/news/ecosystems/2023-07-31-bald-memecoin-developer-liquidity-pull-242225). Six cases have shallow pools. Four real token addresses had no DexScreener pairs at sampling time. Other providers may still index them. Expected labels, categories and historical depth never enter the model prompts.

DexScreener supplies the deepest returned pair. GeckoTerminal independently supplies pool reserves for the simulation, with a DexScreener fallback on HTTP 429. These providers can disagree. Under a balanced, fee-free constant-product model, the input reserve is half the USD liquidity and impact is `trade / (reserve + trade)`. At $1,000, $38,000 of total liquidity implies 5% impact. Concentrated liquidity, routing, fees and changing reserves can materially change execution. DeFiLlama TVL is context for a reference protocol on each chain, never a substitute for token liquidity.

The benchmark marks 5% impact, a pool at or below $38,000, blocked transfers or sales, blacklisting, a honeypot flag, or buy/sell tax of at least 10% as high risk. Missing required signals and provider errors degrade v3. A safe label means only that the checks cleared. Historical labels can disagree with current API responses. The offline suite pins behavior using fixtures and an in-process MCP exchange. Live runs depend on market data and rate limits.

## Phoenix run on 2026-12-14

The [live v3 output](benchmarks/phoenix_v3.jsonl) records all 30 cases in dataset order with local rules and no model or Sentry credentials. It matched 26 labels. All four unindexed cases degraded. Solana RAY and USDC returned provider errors, and GoPlus lacked the required security assessment for SQUID and CPERON. These four mismatches also degraded. The concurrent provider probes shared this host's rate limits. Treat these numbers as a snapshot.

In separate live WETH runs the analyst received 70,045 bytes in v1 and 503 in v3. On case 27, TKINU, v1 returned safe despite missing pools. The v3 record shows the empty responses and a degraded verdict. The v2 regression is tested with a controlled honeypot fixture so a changing external flag cannot silently alter the experiment.
