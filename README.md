# ChainGuard

ChainGuard asks whether a $1,000 trade has enough evidence to clear a small set of risk checks. An Orchestrator runs an Analyst and a skeptical Risk Judge against an independent Streamable HTTP MCP server. All four data providers work without API keys. No wallets or trades are involved.

## Live Open-Weight Benchmark (26 Tokens, 4 Chains) · 2026-12-18

Open the [interactive trace replay](docs/index.html) locally or on [GitHub Pages](https://boowenchen.github.io/chainguard-sentry-mcp/). The dashboard embeds both the **26-token Open-Weight cohort (78 traces)** and the **12-token Closed-Weight Gemini Flash cohort (36 traces)**—**114 live Sentry traces total**—with zero network requests or API keys required.

Across **26 live tokens on Ethereum, BSC, Base, and Solana** (`benchmarks/tokens_26_openweight.json`) evaluated with tiered open-weight NVIDIA Nemotron models via OpenRouter (`nvidia/nemotron-3-ultra-550b-a55b:free` for Analyst and v1/v2 Judge; `nvidia/nemotron-3.5-lightning:free` for v3 Risk Judge), **v3 cut tool payload bytes by `99.12%`, model tokens by `98.86%`, and median end-to-end trace latency by `49.35%`** relative to v1, while lifting ground-truth accuracy from **`84.62%` (`22/26`) → `100.0%` (`26/26`)** and upgrading real cross-chain `empty_200` detection from **`0/4` → `4/4`**:

| Live Open-Weight Run | Evidence bytes | Chats | Input tokens | Output tokens | Total tokens | Median trace | Provider USD | Label matches | Cross-chain `empty_200` caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [v1](benchmarks/results_openweight_v1.jsonl) | 1,427,747 | 52 | 1,583,024 | 764 | 1,583,788 | 6.39s | $0.00 | 22/26 (84.62%) | 0/4 |
| [v2](benchmarks/results_openweight_v2.jsonl) | 11,645 | 56 | 14,714 | 824 | 15,538 | 4.47s | $0.00 | 24/26 (92.31%) | 0/4 |
| [v3](benchmarks/results_openweight_v3.jsonl) | **12,630** | **44** | **17,356** | **726** | **18,082** | **3.24s** | **$0.00** | **26/26 (100%)** | **4/4** |

**Four real cross-chain `empty_200` silent failures caught (`4/4`):** `ANY` (Ethereum), `WOM` (BSC), `LESTER` (Base), and `MVLLX` (Solana) all returned `HTTP 200 OK` with empty liquidity pool arrays (`[]`). In `v1`, **`WOM` (`bsc`, trace `4e9f81621453460bb7989916c27bbfa1`) suffered a live false-safe verdict**—the 550B model stamped a zero-liquidity token as `safe` while Sentry logged zero errors! In `v2`, `LESTER` and `MVLLX` triggered 2-round retry loops (4 LLM calls each) without reporting `empty_200`. In `v3`, all four short-circuited in `0.76s–1.20s` with explicit `empty_200` span errors and **0 LLM tokens burned**.

### Open-Weight vs. Closed-Weight Comparison (Live in Sentry `Models`)

On the **9 identical matched tokens** (`WETH`, `USDC`, `UNI`, `WBNB`, `CAKE`, `AERO`, `WSOL`, `WEALTH`, `KOKO`) run through `v3`:

| Tiered Model Pair (`v3`) | Cohort | Matched-9 Accuracy | Matched-9 Median Trace | Matched-9 Median Chat | Matched-9 Cost (USD) | Full Cohort Accuracy | Full Cohort `empty_200` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Open-Weight**: `nemotron-3-ultra-550b-a55b:free` + `nemotron-3.5-lightning:free` | 26 tokens (78 traces) | `9/9 (100%)` | **`3.82s` (`3.28×` faster)** | **`1.13s` (`5.13×` faster)** | **`$0.00` (provider)** | `26/26 (100%)` | **`4/4`** |
| **Closed-Weight**: `gemini-3.8-flash` + `gemini-3.6-flash` (Vertex) | 12 tokens (36 traces) | `9/9 (100%)` | `12.56s` | `5.78s` | `$0.00086` (est.) | `12/12 (100%)` | `1/1` (`TKINU`) |

> **Open-weight tracing catch:** By default, OpenRouter's `nvidia/nemotron-3.5-lightning:free` spent `586` hidden reasoning tokens (`5.26s`) to emit a 14-token JSON verdict. Disabling reasoning (`reasoning: {"effort": "none"}`) in `chainguard/model.py` dropped single-call latency to **`0.48s` (`11×` faster)** and output to `14–18` tokens with `100%` schema compliance.

## Live Gemini Flash Benchmark (12 Tokens, 4 Chains) · 2026-12-14

Open the [interactive trace replay](docs/index.html) locally or serve `docs/` with GitHub Pages. The file embeds the [summary](benchmarks/summary_live_llm.json) and recorded client spans. Select WETH, WEALTH or TKINU, play both versions on a shared time scale, and use **Tools only** to see the four MCP calls. Selecting a span shows its measurements. The dashboard needs no network connection or keys.

Across 12 matched cases on Ethereum, BSC, Solana and Base, **v3 reduced evidence bytes by 99.028964%, model tokens by 98.766058% and estimated USD cost by 98.962601%** relative to v1. Totals include all rounds and cases where a tool failure stopped inference. The gateway reported token usage. The prices below use the configured rate estimates.

| Live run | Evidence bytes | Chats | Input tokens | Output tokens | Total tokens | Estimated USD | Label matches | TKINU caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [v1](benchmarks/results_live_llm_v1.jsonl) | 611,409 | 24 | 666,182 | 543 | 666,725 | $0.1002531 | 11/12 (91.67%) | 0/1 |
| [v2](benchmarks/results_live_llm_v2.jsonl) | 5,565 | 26 | 6,315 | 1,875 | 8,190 | $0.00207225 | 12/12 (100%) | 0/1 |
| [v3](benchmarks/results_live_llm_v3.jsonl) | 5,937 | 22 | 7,913 | 314 | 8,227 | $0.001040025 | 12/12 (100%) | 1/1 |

**TKINU exposed a silent failure.** The liquidity lookup succeeded over HTTP but returned no usable pool. v1 treated that response as OK and returned `high_risk`. v2 reached `degraded` after two rounds without reporting the empty response. v3 explicitly recorded `get_pool_liquidity: empty_200`, returned `degraded` in one round and skipped both model calls. A catch requires both the error and the degraded verdict. The 100% catch rate represents one observed case.

WETH and WEALTH kept their respective `safe` and `high_risk` verdicts. For WETH alone the payload fell from 70,484 to 504 bytes and total tokens from 78,071 to 751. Gateway latency varied. WETH took 13.57 seconds in v1 and 14.59 seconds in v3.

The 12-case v1 and v3 runs took 4m01s and 4m13s, exceeding the three-minute threshold for expanding to 30. The runs overlapped, and GeckoTerminal sometimes returned 429, triggering the DexScreener fallback. Two v2 requests hit the original 25-second timeout. The table uses complete reruns of TKINU and WBNB with a 60-second timeout. The [two original attempts](benchmarks/timeouts_live_llm_v2.jsonl) are preserved separately and excluded from the totals. Actual billed spend may include those attempts.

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

Copy `.env.example` to a local, ignored `.env`. Set `SENTRY_DSN` for both processes. Set `OPENAI_BASE_URL` and `OPENAI_API_KEY` for an OpenAI-compatible gateway with JSON chat completions. The Vertex run used `CHAINGUARD_MODEL=gemini-3.8-flash` for every Analyst and the v1/v2 Judge, and `CHAINGUARD_SMALL_MODEL=gemini-3.6-flash` for the v3 Judge. Gemini uses minimal reasoning and a 2,048-token completion ceiling because reasoning consumes output tokens. The model client has no automatic retries. Without `--llm`, all decisions use local rules.

Run these commands in separate terminals. The second block replaces the local live snapshot and may incur charges.

```sh
uv run --env-file .env python -m mcp_server.server
```

```sh
for version in v1 v2 v3; do
  uv run --env-file .env python -m chainguard.pipeline --llm --version "$version" \
    --cases 1 2 26 27 8 12 15 21 23 25 3 11 > "benchmarks/results_live_llm_${version}.jsonl"
done
uv run python -m benchmarks.summarize
```

The CLI adds the trace ID, UTC start time and client span timings to each `--llm` row. The summary command checks that v1 and v3 cover the same cases. It requires usage and cost for every chat and refreshes the embedded dashboard data. For OpenRouter, use `https://openrouter.ai/api/v1`, `OPENROUTER_API_KEY` and the appropriate model IDs.

### Cost attribution

A finite, nonnegative provider `usage.cost` wins, including zero. Otherwise, [the model client](chainguard/model.py) tags Gemini estimates with `agent.cost_source=estimated_published_rate_usd`. These are fixed benchmark assumptions in USD per million tokens. Other models without provider pricing have no cost estimate.

| Model | Input | Output |
| --- | ---: | ---: |
| `gemini-3.8-flash` | $0.15 | $0.60 |
| `gemini-3.6-flash` | $0.075 | $0.30 |

Each estimated chat records input and output USD separately under `gen_ai.cost.input_tokens` and `gen_ai.cost.output_tokens`, and their sum under `gen_ai.cost.total_tokens`. Usage attributes hold the gateway's token counts. These estimates exclude cache adjustments, discounts and gateway fees.

### Sentry Explore → Agents

Sentry samples all benchmark traces. SDK 3.1 rejects the legacy `send_default_pii=True` argument. [Telemetry configuration](mcp_server/telemetry.py) enables GenAI inputs and outputs with `data_collection` and disables user info, HTTP body collection and frame variables. The Orchestrator records a user title, conversation ID and structured assistant verdict. Each chat records [JSON messages, model identifiers, usage and cost](https://docs.sentry.io/api/explore/retrieve-an-organizations-ai-conversation/). A degraded case can end before inference, leaving zero chat calls and no chat cost.

Use public benchmark data only. Prompts include tool evidence, including raw public provider responses in v1. A configured DSN sends these messages to Sentry. With `--llm`, the gateway also receives prompts. The committed replay omits message bodies. Logs are off. The client and server propagate `sentry-trace` and `baggage` through public data requests. Avoid sensitive baggage. With no DSN the SDK runs locally.

Compare releases `chainguard@v1`, `chainguard@v2` and `chainguard@v3`. Group by `agent.ground_truth_match` and `agent.verdict`. Inspect `agent.judge_round`, `agent.tool_payload_bytes` and `agent.empty_200_response`. The separate server release is `chainguard-mcp@v3`. Each request carries the experiment in `x-chainguard-version`, defaulting to v3.

## What changes between experiments

| Release | Analyst evidence | Judge and failure behavior |
| --- | --- | --- |
| v1 | Sequential calls with full raw JSON, including pool arrays | Empty HTTP 200 becomes ok. No budget breaker. |
| v2 | Sequential calls with a summary retaining only mintability from security | Judge sees the proposal, liquidity and impact. Sell restrictions can disappear. |
| v3 | Concurrent calls, strict typed data and a second validation at the client | Empty evidence marks the span as an error and yields degraded. Hard risk signals override model clearance. |

The judge can request one additional Analyst round for transient failures or disagreement. Persistent uncertainty degrades. v3 bounds provider work to six seconds and each MCP call to nine seconds. Its per-case budget covers up to 12 tool/model calls and 16,384 cumulative evidence bytes across Analyst and Judge inputs. Try `--max-calls 3` to force the breaker before dispatch. This is a deterministic work limit, independent of provider billing. The Orchestrator's payload measure sums compact UTF-8 tool evidence across Analyst rounds. It excludes protocol framing and judge prompts. Raw sizes vary with pool coverage. No padding is added.

## Benchmark and limits

[The benchmark](benchmarks/tokens_30.json) records a dated DexScreener observation and a provenance link for each address. The 18 liquid controls span Ethereum, BSC, Base and Solana. Two historical incidents cover [SQUID's sell restriction](https://specs.blockchainssc.org/tis/examples/evaluations-v2/TISv2-SQUID.html) and [BALD's liquidity withdrawal](https://www.theblock.co/news/ecosystems/2023-07-31-bald-memecoin-developer-liquidity-pull-242225). Six cases have shallow pools. Four real token addresses had no DexScreener pairs at sampling time. Other providers may still index them. Expected labels, categories and historical depth never enter the model prompts.

DexScreener supplies the deepest returned pair. GeckoTerminal independently supplies pool reserves for the simulation, with a DexScreener fallback on HTTP 429. These providers can disagree. Under a balanced, fee-free constant-product model, the input reserve is half the USD liquidity and impact is `trade / (reserve + trade)`. At $1,000, $38,000 of total liquidity implies 5% impact. Concentrated liquidity, routing, fees and changing reserves can materially change execution. DeFiLlama TVL is context for a reference protocol on each chain, never a substitute for token liquidity.

The benchmark marks 5% impact, a pool at or below $38,000, blocked transfers or sales, blacklisting, a honeypot flag, or buy/sell tax of at least 10% as high risk. Missing required signals and provider errors degrade v3. A safe label means only that the checks cleared. Historical labels can disagree with current API responses. The offline suite pins behavior using fixtures and an in-process MCP exchange. Live runs depend on market data and rate limits.

## Earlier rules-only Phoenix run on 2026-12-14

The [live v3 output](benchmarks/phoenix_v3.jsonl) records all 30 cases in dataset order with local rules and no model or Sentry credentials. It matched 26 labels. All four unindexed cases degraded. Solana RAY and USDC returned provider errors, and GoPlus lacked the required security assessment for SQUID and CPERON. These four mismatches also degraded. The concurrent provider probes shared this host's rate limits. Treat these numbers as a snapshot.

In separate rules-only WETH runs the analyst received 70,045 bytes in v1 and 503 in v3. On case 27, TKINU, v1 returned safe despite missing pools. The v3 record shows the empty responses and a degraded verdict. The v2 regression is tested with a controlled honeypot fixture so a changing external flag cannot silently alter the experiment.
