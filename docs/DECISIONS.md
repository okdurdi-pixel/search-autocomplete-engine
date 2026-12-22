# Decision records

Short ADRs for the choices that shape Prefix. Each states the context,
the decision, and the consequence that was accepted knowingly.

## ADR-1: Trie with cached top pools, not a sorted list or FST

**Context.** Autocomplete needs prefix lookup under a tight latency
budget with frequent incremental updates (clicks, new terms).

**Decision.** A character trie where every node caches the
highest-popularity completions in its subtree (bounded pool, default
64). Pools rebuild lazily by merging children's pools.

**Consequences.** Prefix queries are O(len(prefix) + pool). Updates
invalidate O(len(term)) caches. Memory is higher than an FST (finite
state transducer), which would be the production choice for a static
dictionary; the trie wins here because updates are first-class and the
structure stays readable.

## ADR-2: Cache a pool, re-rank per query

**Context.** Popularity decay is time-dependent and personalisation is
per-user, so the final top-k cannot be fully precomputed.

**Decision.** Cache a pool larger than k (64 by default), sorted by raw
popularity, and re-rank the pool at query time with decay and
personalisation applied.

**Consequences.** A term outside the pool cannot be rescued by
personalisation alone, however strong the affinity. This is the
standard recall/latency tradeoff; `cache_size` is the knob, and the
limitation is documented rather than hidden.

## ADR-3: Token index alongside the term index

**Context.** Prefix matching over full strings misses most of a
catalogue: `desk` should find `standing desk`, and the typo `keybord`
should find `mechanical keyboard`.

**Decision.** Maintain a second trie over the individual words inside
multi-word terms, mapping each token to its terms. Single-word queries
consult both indexes; multi-word queries use the term trie.

**Consequences.** Recall improves substantially at the cost of a
second index to keep consistent on updates and removals (both handled
in `engine.py`, both covered by tests). Token expansion is capped at
32 terms per token so a common token cannot flood the candidate set.

## ADR-4: Length-based typo budget with per-edit penalty

**Context.** Fuzzy expansion on short queries is mostly noise (the
1-edit neighbourhood of a 3-letter query is huge); on long queries,
two edits is reasonable. Fuzzy matches must not outrank exact ones.

**Decision.** 0 edits under 4 characters, 1 edit for 4–7, 2 edits from
8 — the policy popularised by Lucene/Elasticsearch — plus a 35%
match-quality penalty per edit. Traversal runs a Levenshtein DP row
down the trie and prunes branches that cannot recover.

**Consequences.** Some real typos in short queries are not corrected.
That is deliberate: precision on short queries matters more, because
the user is one keystroke from a longer, correctable query.

## ADR-5: Exponential decay at query time, not stored scores

**Context.** Popularity must reflect recency, but rewriting every
term's score on a schedule is wasteful and racy.

**Decision.** Store raw popularity and `last_seen`; compute
`popularity · 0.5^(age / half_life)` during scoring. Clicks refresh
`last_seen`, which is what "revives" a stale term.

**Consequences.** Scoring does a `pow` per candidate — bounded by the
pool size, so negligible. The half-life becomes a pure ranking knob
that can be tuned (or A/B tested) without reindexing.

## ADR-6: Explicit UserProfile object, no hidden state

**Context.** Personalisation signals in production come from a feature
store; embedding them in the engine would couple ranking to storage.

**Decision.** `suggest()` takes an optional `UserProfile`
(category affinity + history). `record_click` updates it when passed.

**Consequences.** Tests construct exact personalisation scenarios, and
the demo can show the same query with and without a profile. The
engine itself stays stateless per user.
