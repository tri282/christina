# Provider Seam

Provider-agnostic is a hard requirement: swapping Google for OpenRouter for a local OpenAI-compatible
endpoint must not reshape either graph.

## I. The abstraction

Structural typing, not an ABC — a fake adapter and a real adapter satisfy the same `Protocol` with no
shared base class to keep in sync.

```python
# schematic
@runtime_checkable
class ModelProvider(Protocol):
    name: str
    model: str
    caps: Capabilities

    async def complete(self, req: Request) -> Response: ...
```

`Request` carries messages, an optional output schema, an optional tool list, and `max_output_tokens`.
`Response` carries text or a parsed structured payload, tool calls if any, a `Usage`, and a
`finish_reason`. **No `stream()` method** until something in the system consumes a stream — every P0-P5
consumer (an MCP tool, a CLI) returns a whole result, so `caps.streaming` is `False` on every adapter and
the method does not exist yet. When it arrives it will be a separate method, not a one-chunk iterator
wrapped around `complete()` — a wrapper would make a capability gap look like a fast provider and hide it
from the trace.

## II. Capabilities

Providers differ in ways that change node behavior, not just latency:

```python
# schematic
@dataclass(frozen=True)
class Capabilities:
    structured_output: Literal["native", "emulated", "none"]
    tool_calling: Literal["native", "none"]
    streaming: bool
    max_context_tokens: int
    max_output_tokens: int
    supports_system_role: bool     # some endpoints fold system into the first user turn
    rate_limit_signal: Literal["retry_after", "reset_header", "none"]
```

`"emulated"` is the load-bearing value: when a provider has no native JSON mode, the seam may emulate it
with a schema-in-prompt plus parse-and-repair — but the emulation is **declared**, recorded on every
`Usage`, and reported separately in the evidence log. Pooling native and emulated failure rates into one
number hides the only thing the number is for.

`supports_system_role` matters because untrusted paper text is placed in a data role and the extraction
instruction in an authority role (`03-security-model.md` §III). A provider with no system role changes
what that boundary is made of, and a node must be able to react — see §IV below.

## III. Tier routing

Nodes name a **tier**, never a model. Two tiers, fixed:

* `TIER_CHEAP` — extraction, section summary, planning, sufficiency judging. High volume, low stakes
  per call.
* `TIER_DEEP` — synthesis only, and the gap proposal's rationale.

Resolution is `(tier, capability requirement) -> adapter`, from config, at process start. A node's
`Needs` (a `Capabilities` subset) is checked against the bound adapter's `caps` **at graph build time,
before any work starts** — a capability mismatch discovered on the fourth section of the twelfth paper
has already spent money. Fail at startup with the node name, missing capability, and bound model id.
A third tier is added when a measurement shows two are insufficient, not before.

## IV. Capability mismatch at runtime

Startup checking does not cover a provider degrading mid-run (a model retired, a `finish_reason`
vocabulary change). Runtime policy, in order:

1. Requirement is `structured_output: native`, adapter reports `emulated` -> run emulated, stamp
   `degraded_capability` on the step's trace row.
2. Requirement cannot be emulated (`tool_calling: none` for a node needing tools) -> the node fails
   **hard** for that unit of work — a marked hole for an ingest section, a `Deny` for a consult worker.
   Never a silently lesser result.
3. A tier may declare a fallback adapter. Falling back is a degradation rung, recorded as such
   (`05-failure-and-recovery.md` §II), never a silent substitution.

A provider with `supports_system_role: false` similarly **degrades rather than fails startup**: the node
runs with the instruction in the first user turn ahead of the delimited untrusted data, stamped
`degraded_capability='no_system_role'`. Refusing to boot against common OpenAI-compatible endpoints that
fold `system` was judged a usability cost the threat model does not earn; the weakening is never hidden,
and attack-success is reported separately for degraded and non-degraded bindings, never pooled.

## V. Cost, tokens and rate limits

* `Usage` carries `prompt_tokens`, `completion_tokens`, `model`, `cache_hit`, and a `Cost`.
* `Cost` splits the figure in two, because every key on hand today is free-tier and a billed `0.0` is
  true but uninformative:

  ```python
  # schematic
  @dataclass(frozen=True)
  class Cost:
      usd_actual: float | None    # what this run is billed. 0.0 on a free tier.
      usd_notional: float | None  # what it would cost at the published rate card.
      metered: bool               # did the provider bill this call at all?
      rate_card: str | None       # rate-card version id that produced usd_notional
  ```

  `None` means genuinely unpriced (no rate-card row); `0.0` means a real zero. `FREE` (a priced,
  unmetered zero: `usd_actual=0.0`, `usd_notional>0`) and `UNPRICED` (`usd_notional=None`) stay distinct
  constants — "this cost nothing" and "we could not work out what this cost" must never render the same.
* Notional cost is `[computed]`, never `[measured]`, and is only quotable with its rate-card version. A
  rate card is a dated `(provider, model, usd_per_1k_prompt, usd_per_1k_completion)` table with a read
  date and source URL, hand-maintained at `pricing/<date>.json`, refreshed on demand — a stale card warns
  past a configured age, it never silently refuses.
* Roll-up is per column: any stage with `usd_notional is None` poisons the notional total; any stage
  with `metered=False` still makes the actual total a real zero rather than `None`.
* **Tokens are the primary unit** everywhere a comparison crosses runs, arms, or time. USD is derived
  reporting — this is what makes a concurrency sweep meaningful on free-tier keys where every dollar
  figure is a real zero.
* One rate limiter per `(provider, model)`, with `rpm`/`tpm`/`rpd` **all required, no defaults** — a
  convenient default on a shared limiter is how one caller silently spends another's quota.
* `429`s raise a `TransportError` carrying `retry_after` when the provider sends one. The caller honors
  the provider's own number over its own backoff.
* Reserve before the call (input tokens plus the output ceiling, not input alone), settle after. Never
  reconcile a budget after spending — mediation holds the ceiling, the seam only reports the actual.

## VI. Retrieval seam

Retrieval sits behind a `Retriever` Protocol for the same reason models do — so the choice is measured,
not argued:

```python
# schematic
class Retriever(Protocol):
    name: str
    def search(self, query: str, kind: str | None, limit: int) -> list[Hit]: ...
```

P0-P5 bind one implementation, FTS5 in `hub.db`, no embeddings, no extra dependency. P6 is a **bakeoff**,
not a migration: same labeled query set, same hub snapshot, one arm per retriever (FTS5, `sqlite-vec`,
optionally one external store), reporting recall@k, MRR and latency per arm with `n`. `retriever` is
answer-affecting and stamped on the run, so arms are never pooled. "FTS5 was enough" is a publishable
outcome, not a failure to migrate.

Why not a vector database by default: hub scale (~50k spans) is roughly two orders of magnitude below
where an index earns its keep; none of the capabilities those stores exist for (billion-scale, GPU
indexing, multi-tenant isolation) apply; shipping every span's embedding to a third-party API is an
egress channel the security model spends a section constraining; and vector-store operation is a skill
the sibling project already covers.

## VII. Non-goals

No provider fair-share, no multi-tenancy, no spend-rate circuit breaker across trajectories. One
operator, one bill — the per-trajectory budget (`05-failure-and-recovery.md`) is the only spend control.

**Verify:** at process start, every `(tier, node)` binding in the config resolves to an adapter whose
`caps` satisfies that node's declared `Needs`; a failing bind must name the node, the missing
capability, and the bound model id in its error message.
