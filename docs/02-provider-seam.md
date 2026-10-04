# Provider Seam

Goal: swap one OpenAI-compatible endpoint for another without reshaping either graph.  
*Requirements: `src/providers/` (`contract.py`, `openai_compat.py`, `registry.py`, `limits.py`, `pricing.py`, `lookup.py`), `src/settings.py`, `pricing/*.json`.*  

---

## I. The abstraction

Structural typing, not an ABC: a fake adapter (`src/providers/fake.py`) and the real one satisfy the same `Protocol` with no shared base to keep in sync.

**The adapter surface (`src/providers/contract.py`):**  

```python
# schematic
@runtime_checkable
class ModelProvider(Protocol):
    name: str
    model: str
    caps: Capabilities
    authority_role: AuthorityRole        # system | developer | user

    async def complete(self, req: Request) -> Response: ...
    async def embed(self, texts, *, routing=None) -> Embeddings: ...
    async def decide(self, state, questions) -> Decisions: ...
    # one estimate_notional* per call, priced before the call happens
```

* **`complete`:** chat, optional output schema, optional tools. `Response` carries text or a parsed payload, tool calls, `Usage`, `finish_reason`, `degraded_capabilities`, and `upstream` (the host a router served the call from).
* **`embed`:** one `/embeddings` batch for dense retrieval.
* **`decide`:** a decision model returns typed answers keyed as asked, never free text (`D173`). Used by the ingest screen.
* **No `stream()`:** nothing consumes a stream, so `caps.streaming` is unused by the graphs and the method does not exist (`D14`). A wrapper around `complete()` would make a capability gap look like a fast provider.
* **One adapter class:** `OpenAICompatProvider` (`openai_compat.py`) serves every binding. `registry.build_provider` assembles it from a `Binding` (provider, model, base URL, caps, authority role, `rpm`/`tpm`/`rpd`, `metered`, `bills_reservation`, optional routing object).

---

## II. Capabilities

**Declared per binding (`Capabilities`):**  

```python
# schematic
@dataclass(frozen=True)
class Capabilities:
    structured_output: Literal["native", "emulated", "none"]
    tool_calling: Literal["native", "none"]
    streaming: bool
    max_context_tokens: int
    max_output_tokens: int
    rate_limit_signal: Literal["retry_after", "reset_header", "none"]
```

* **`emulated` is the load-bearing value.** A provider with no native JSON mode may be driven by schema-in-prompt plus parse-and-repair, but the emulation is declared and stamped, and reported separately. Pooling native and emulated failure rates hides the only thing the number is for.
* **The authority role is a binding field, not a capability.** `tier_*_authority_role` (`system`, `developer`, `user`) is the wire role of each tier's instruction turn, because the same endpoint follows `system` differently per model and a model swap must restate it. `user` folds the instruction into the first user turn and stamps `no_system_role`. Untrusted paper text sits in a data role and the instruction in an authority role (`03-security-model.md` §III), so a fold changes what that boundary is made of.
* **Caps and limits live in `registry.py`:** `BASETEN_CAPS`/`BASETEN_LIMITS`, `OPENROUTER_CAPS`/`OPENROUTER_LIMITS`, per-model `(rpm, tpm)`. A model absent from a limits table cannot be bound (`CapabilityMismatch`); limits are stated per binding, never guessed.
* **Router caps are read from the router's catalogue,** never copied from the first-party vendor's list.

**Shipped bindings (`env.baseten.example.sh`, `env.openrouter.example.sh`):**  

| setting | Baseten | OpenRouter |
|---|---|---|
| `CHRISTINA_PROVIDER` | `baseten` | `openrouter` |
| deep model | `openai/gpt-oss-120b`, role `developer` | `anthropic/claude-sonnet-5`, role `system` |
| cheap model | `deepseek-ai/DeepSeek-V4-Flash-0731`, role `system` | `anthropic/claude-sonnet-5`, role `system` |
| `CHRISTINA_PROVIDER_ROUTING` | empty (not routed) | `{"order": ["google-vertex/global"], "allow_fallbacks": false, "zdr": true}` |
| `CHRISTINA_REASONING_EFFORT` | empty | `medium` |
| `CHRISTINA_RETRIEVER` | `fts5` | `fts5` |

Both columns bind the same embedding model (`qwen/qwen3-embedding-8b`, pinned to DeepInfra, ZDR, no fallback, `D169`) and the same screen model (`typesafe/jev-1.13`, ZDR-pinned). The Sonnet route returns billing equal to the rate card on 9 of 9 probe calls ([E225](EVIDENCE.md#E225)), and a 5-consult probe matched the key delta ([E226](EVIDENCE.md#E226)).

*Note: `Settings` refuses a model slug ending in `:online` and any routing key outside `{order, allow_fallbacks, zdr, only}`, so no provider-side tool or search can be switched on from config (`D200`).*

---

## III. Tier routing

Nodes name a tier, never a model. The executor resolves `(tier, node) -> adapter` from the capability table `CAPABILITIES` in `src/mediation/executor.py`; the model never picks from a global pool.

| tier | model setting | used by | fallback |
|---|---|---|---|
| `cheap` | `CHRISTINA_TIER_CHEAP_MODEL` | `summarize`, `plan`, `worker`, `judge`, `audit.llm`, `screen.second` | none |
| `deep` | `CHRISTINA_TIER_DEEP_MODEL` | `extract` (`D39`), `consolidate`, `synthesize`, `propose`, `pick` | `synthesize` only, retried on `cheap` after a non-fatal deep failure (`CHEAP_SYNTH`, `05-failure-and-recovery.md` §II) |
| `embed` | `CHRISTINA_EMBED_MODEL` | `retrieve.embed` (dense and `low` mode), `ingest.embed` (the new paper's rows, `D217`) | none; fails closed at query time, partial run at ingest |
| `decide` | `CHRISTINA_SCREEN_MODEL` | `screen`, `audit.jev` | none; the ingest stops at `screen` |

`extract` sits on the deep tier because the cheap model produced no valid strict-schema JSON under the extract prompt (`D39`).

**Build-time check.** A node's `Needs` (structured output, tool calling, authority turn, minimum context) is checked against its bound adapter by `registry.check_needs` before any work starts. An unmet need raises `CapabilityMismatch` naming the node, the missing capability and the bound model id; a degradable need (emulated structured output, `no_system_role`) is returned as a stamp instead. A third tier is added when a measurement shows two are insufficient.

---

## IV. Capability mismatch at runtime

Build-time checking does not cover a provider degrading mid-run (a model retired, a `finish_reason` vocabulary change). Runtime policy, in order:

1. Requirement is `structured_output: native`, adapter reports `emulated`: run emulated, stamp the degradation on the step's trace row.
2. Requirement cannot be emulated (`tool_calling: none` for a node needing tools): the node fails hard for that unit of work, a marked hole for an ingest section, a `Deny` for a consult worker. Never a silently lesser result.
3. A tier may declare a fallback adapter. Falling back is a degradation rung, recorded as such (`05-failure-and-recovery.md` §II), never a silent substitution.

A binding with authority role `user` degrades rather than failing startup: the instruction rides in the first user turn ahead of the delimited untrusted data, stamped `no_system_role`. Refusing to boot against common endpoints that fold `system` was judged a usability cost the threat model does not earn. The weakening is never hidden, and attack-success is reported separately for degraded and non-degraded bindings.

---

## V. Cost, tokens and rate limits

### 1. Cost

`Usage` carries `prompt_tokens`, `completion_tokens`, `model`, `cache_hit`, `estimated`, and a `Cost`.

| field | meaning |
|---|---|
| `usd_actual` | what the key is billed; `0.0` on a free or unmetered binding |
| `usd_notional` | cost at the rate card; `[computed]`, quotable only with its `rate_card` id |
| `metered` | whether the provider bills the call at all |
| `rate_card` | id of the card that produced `usd_notional` |

* `None` means unpriced (no rate-card row); `0.0` means a real zero. `FREE` and `UNPRICED` are distinct constants.
* **Roll-up (`total_cost`):** any unpriced stage poisons the notional total; any unmetered stage still lets the actual total be a real zero. The two never collapse.
* **Tokens are the primary unit** for any comparison across runs, arms or time; USD is derived reporting.
* **Rate cards** are dated, hand-maintained `pricing/<date>.json` tables of `(provider, model, usd_per_1k_prompt, usd_per_1k_completion, source_url)` selected by `CHRISTINA_RATE_CARD_PATH` (`D20`). A stale card warns, a missing row is `UNPRICED`, neither refuses. The shipped env files point at `pricing/2026-09-30.json`, the card with the `typesafe/jev-1.13` row; an unpriced screen call under the process ceiling trips it.

### 2. Rate limits

* **One `RateLimiter` per quota scope per process** (`registry._limiter_for`, `D174`). The scope is `quota_scope(provider, model)`, or `("lookup", host)` for lookup. Every build of a scope shares one window; a rebind with different `(rpm, tpm, rpd, bills_reservation)` raises `CapabilityMismatch`.
* **`rpm`, `tpm`, `rpd` are required, no defaults** (`D37`). A convenient default on a shared limiter is how one caller silently spends another's quota. `rpm`/`tpm` come per model from `registry.py`; `rpd` comes from required env.
* **`rpd` on a paid key is a spend ceiling wearing a request count.** There is no 429 to stop a runaway loop, so `rpd` is set from what the operator intends to spend. `requests_today` resets on the UTC date of an injectable `day_clock` (`D175`).
* **Reserve before the call, settle after.** `acquire()` reserves input tokens plus the output ceiling and returns the window entry; `true_up(entry, actual)` settles that entry only, so fan-out cannot settle another caller's reservation. Where the provider bills `prompt + max_tokens` (`bills_reservation=True`, Groq) true-up may only raise the entry (`D43`, [E53](EVIDENCE.md#E53)); where it bills actual usage (Baseten) it settles down.
* **429 handling.** A 429 raises `TransportError` carrying `retry_after` when the provider sends one. The adapter honors that number over its own backoff, falls back to a 10 s wait when none is sent, and raises `QuotaExhausted` when the wait would exceed 60 s. Retries are bounded by `MAX_ATTEMPTS = 3` (`src/mediation/wiring.py`), and only a 429 is retried (`D43`). Without 429 retry, 15 of 34 sections in a corpus pass were lost to held holes ([E54](EVIDENCE.md#E54)); with the local limiter, 12 sweep runs saw 0 429s ([E91](EVIDENCE.md#E91)).
* **Properties under test:** 15 limiter and budget properties, each with a passing test ([E251](EVIDENCE.md#E251)).

**Limit knobs (`src/settings.py`, required on every process unless noted):**  

| setting | scope |
|---|---|
| `CHRISTINA_RPD_CHEAP`, `CHRISTINA_RPD_DEEP` | requests/day for the cheap and deep scopes; one scope when both tiers share a model, so the two values must then be equal (`D174`) |
| `CHRISTINA_DECIDE_RPD` | the screen model's scope |
| `CHRISTINA_EMBED_RPD` | the embed scope; required when a bound retriever or default mode needs dense; ingest embeds only when the embed settings are all set (`D217`) |
| `CHRISTINA_LOOKUP_RPD_OPENALEX`, `CHRISTINA_LOOKUP_RPD_ARXIV` | per lookup host; required only when `CHRISTINA_PAPER_LOOKUP=on` (`D208`) |

Operator-chosen values are `[estimate]`: 2,000 rpd per model scope on the operator shell ([E252](EVIDENCE.md#E252)).

### 3. Budgets and the spend ceiling

* **`TrajectoryBudget`** (`src/mediation/budget.py`) bounds one run: `max_steps`, `max_wall_s`, `max_tokens`, `max_usd`, all required. `BudgetLedger.reserve` checks every ceiling and reserves atomically under one lock; a trip is stamped by its effect (`budget:steps`, `wall_s`, `tokens`, `usd`, `unpriced`), not by value. `max_usd` is enforced on `usd_notional` (`D12`), and an unpriced call under a `max_usd` ceiling trips `unpriced`.
* **Ceiling knobs:** `CHRISTINA_CONSULT_MAX_{STEPS,WALL_S,TOKENS,USD}`, the `_LOW` token and wall pair for `low` mode, and `CHRISTINA_INGEST_MAX_{STEPS,WALL_S,TOKENS,USD}`. An empty `*_MAX_USD` means no dollar ceiling.
* **`CHRISTINA_PROCESS_MAX_USD`** builds one `SpendCeiling` per process, charged inside `BudgetLedger.reserve` on `usd_notional` across every ledger in it (`D176`). Trip is `deny:budget:process_usd`; nothing resets it but a restart, and cross-process spend is not pooled. It is required: a `serve` without it refuses consults with a config error and still answers `hub_status`. A spawned ingest inherits the `approve` shell's value. Shipped process ceilings are $0.25 on the operator shell and $1.00 on `serve` ([E252](EVIDENCE.md#E252)).

---

## VI. Retrieval seam

Retrieval sits behind a `Retriever` Protocol (`src/hub/retriever.py`) so the choice is measured, not argued: `search(query, kind, limit, paper_id) -> list[Hit]`. `retriever` is answer-affecting and stamped on the run.

| retriever | where | what | availability |
|---|---|---|---|
| `Fts5Retriever` | `src/hub/retriever.py` | FTS5 over `spine_fts` in `hub.db`; no embeddings, no extra dependency | default; the `serve` and `medium` path |
| `DenseRetriever` | `src/hub/retriever.py`, `src/hub/embed.py` | stdlib cosine over `embedding` rows cached at construction; no extension on the shared connection (`D157`) | `low` mode and a `dense` retriever binding |
| `HybridRetriever` | `src/hub/retriever.py` | rank-based RRF over both halves (`rrf_k`, `hybrid_pool`), ties by `(kind, ref_id)`, held papers excluded before fusion (`D183`, `D187`) | eval only; no mode binds it |
| `VecRetriever` | `src/hub/retriever.py` | `sqlite-vec` KNN over a prebuilt index file; queries pre-embedded | eval only (bakeoff) |

* **Dense is the only retriever that makes a model call.** The query embedding is a separate executor-issued `model.embed` call with its own provider slot, never through the tier lookup `model.complete` uses (`D155`). `model.embed` is not an egress tool, same as `model.complete`.
* **Dense fails closed.** Coverage is checked per `search_hub` call: any missing or hash-mismatched `content_sha256` row raises `hub_unavailable: embedding coverage n/m`, and an embed-provider failure is `embed_unavailable`. Neither falls back to FTS5 (`D157`, `D183`).
* **Embedding table key** is `(model, kind, paper_id, ref_id)`; `ref_id` alone collides across papers for `prose`.
* **FTS5 stays the default** because dense lost the citation-validity term: 0.8865 vs 0.9335 valid-citation rate over 66 citations ([E244](EVIDENCE.md#E244)). The embedding fill is in `05-failure-and-recovery.md` §VII.
* **Why not a vector database:** hub scale is roughly two orders of magnitude below where an index earns its keep, and shipping every span's embedding to a third-party API is an egress channel `03-security-model.md` already spends a section constraining.

Retriever and consult mode are bound through `MODES` in `src/settings.py` (`D211`); see `08-consult.md`.

---

## VII. Lookup client

`src/providers/lookup.py` resolves paper metadata for the consult's propose tail. It is not a model adapter and makes no model call. Egress classification and the approval gate are in `03-security-model.md` §IV.

| aspect | behavior |
|---|---|
| hosts | `OPENALEX_HOST` (`api.openalex.org`) and `ARXIV_HOST` (`export.arxiv.org`), constants in code, HTTPS only |
| request | query is one URL-encoded parameter, printable ASCII, 3 to 120 characters; non-conforming queries are denied before any network call |
| transport | hand-built `OpenerDirector`: no redirects (a 3xx is refused), environment proxies ignored, 512 KiB response cap, required timeout, default TLS context (`D193`) |
| parsing | JSON for OpenAlex, hardened Atom (DTD refused) for arXiv, into a pydantic `Candidate`; every `arxiv_id` re-validated |
| engine | `CHRISTINA_LOOKUP_ENGINE` (`openalex` or `arxiv`, answer-affecting) selects free-text search; `by_id` is always arXiv `id_list`, code-issued (`D204`, `D205`) |
| failover | a transport or quota failure on OpenAlex (timeout, 5xx, 429) fails over at once to arXiv search; an empty result never does. Each lookup row stamps the engine that answered and a failover flag |
| pacing | per-host minimum interval 3.0 s and 20 requests/minute (`MIN_INTERVAL_S`, `RPM`); OpenAlex searches 1 s apart drew 429s with credits left ([E286](EVIDENCE.md#E286)) |
| keys and quota | keyless (`D208`); `X-RateLimit-Remaining` logged per call, a 429 or 0 maps to `error=quota`; scopes `("lookup", host)` take the per-host `rpd` above |
| consult knobs | `CHRISTINA_PAPER_LOOKUP`, `CHRISTINA_CONSULT_MAX_LOOKUPS`, `CHRISTINA_LOOKUP_RESULTS_PER_QUERY` |

---

## VIII. Non-goals

No provider fair-share, no multi-tenancy, no spend-rate circuit breaker across processes. One operator, one bill: the per-run `TrajectoryBudget` and the per-process `SpendCeiling` are the spend controls.

**Verify:** at process start, every `(tier, node)` binding resolves to an adapter whose `caps` satisfy that node's `Needs`; a failing bind names the node, the missing capability and the bound model id.
