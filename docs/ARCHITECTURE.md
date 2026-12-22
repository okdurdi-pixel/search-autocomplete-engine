# Prefix architecture

Prefix is a dependency-free Python autocomplete core. This document
describes how the pieces fit; `DECISIONS.md` records why they are shaped
this way.

## Components

| Module | Responsibility |
|---|---|
| `src/prefix/trie.py` | Normalization, the character trie, per-node top-pool caching, Levenshtein-automaton fuzzy traversal |
| `src/prefix/ranking.py` | Ranking weights, user profiles, popularity decay, score components |
| `src/prefix/engine.py` | Term + token indexes, incremental updates, candidate merging, query orchestration |
| `src/prefix/latency.py` | Bounded latency samples, nearest-rank percentiles, budget tracking |

## Query path

1. The raw query is normalized (lowercase, diacritics stripped,
   whitespace collapsed) — the same function used at index time, so the
   two sides cannot disagree.
2. Exact-prefix candidates come from the trie node's cached top pool:
   an O(len(prefix)) walk plus a bounded pool, never a subtree scan.
3. For single-word queries, token-prefix candidates are added from the
   token trie, so `desk` finds `standing desk`. Each token expands to
   at most 32 of its most popular terms (cached per token).
4. If the query is long enough to earn a typo budget (see
   `default_max_edits`), a Levenshtein DP row is run down both tries.
   Branches whose entire row exceeds the budget are pruned. Matched
   nodes contribute their cached pools as fuzzy candidates.
5. Candidates are de-duplicated keeping the best explanation (exact
   beats fuzzy, fewer edits beats more), then scored by the ranking
   blend and sorted deterministically: score, decayed popularity, term.
6. Elapsed time is recorded against the latency budget.

## Index updates

`add`, `remove`, and `record_click` invalidate only the caches on the
path from the root to the affected term — O(len(term)) clears. Pools
rebuild lazily on next read by merging children's pools: the top-K of a
subtree is always a subset of the union of the children's top-K pools
plus the node's own entry, so a rebuild costs
O(branching × cache_size log) instead of a subtree scan.

Re-adding an existing term merges signals (popularity accumulates,
`last_seen` refreshes). Clicks on unknown terms are rejected: index
admission is a policy decision, not something arbitrary user input
should trigger.

## Ranking

```
score = w_match · match_quality
      + w_pop   · log1p(decayed_popularity) / log1p(max_popularity)
      + w_pers  · personal_affinity
```

- Match quality rewards coverage (finishing the user's word) and
  penalizes fuzzy matches by 35% per edit. For token matches, coverage
  is measured against the matched token, not the whole term.
- Decayed popularity halves every `half_life_days` (default 30).
  Future timestamps are clamped to age zero.
- Personal affinity combines category affinity (0.7 weight) and exact
  history membership (0.3), from an explicit `UserProfile` object.

Every `Suggestion` carries its weighted components, which sum to the
total score. "Why did this rank here?" is answerable from the result
object alone.

## Invariants the tests pin

- Exact-prefix results equal a brute-force `startswith` oracle over
  randomized term sets (property test, seeded).
- Fuzzy results are within the edit budget of some prefix of the term,
  with the reported distance equal to the true minimum.
- Score components sum to the total.
- A click that changes pool membership is visible to the very next
  query (cache invalidation), even with a tiny cache.
- Decay halves exactly at the half-life and never amplifies.

## What this is not

There is no persistence, replication, sharding, or HTTP layer; the
engine is an in-process library. `README.md` maps each component to
the production system it stands in for (Elasticsearch completion
suggester, Redis sorted sets, feature stores, and so on) and states
plainly where the simplification bites.
