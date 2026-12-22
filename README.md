# Prefix

A typo-tolerant search autocomplete engine: trie with top-k caching,
edit-distance fuzzy matching, popularity decay, personalisation blend,
and an explicit latency budget.

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB)
![Tests](https://img.shields.io/badge/tests-30%20unittest-2ea44f)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-lightgrey)
![License](https://img.shields.io/badge/license-MIT-blue)

## Why this exists

Autocomplete looks trivial — "show things starting with what I typed" —
until it meets production. The catalogue has multi-word terms, so
`desk` must find `standing desk`. Users typo, so `keybord` must find
`mechanical keyboard`, but a 3-letter query must not fuzzy-match half
the dictionary. Popularity goes stale, so last year's hit must decay
below this week's. And all of it has to answer inside a keystroke:
a suggestion that arrives after the next character is typed is noise.

Prefix implements that suggestion layer in dependency-free Python so
the policies are readable and testable: a character trie with cached
top-k pools, a token index for multi-word terms, Levenshtein-automaton
fuzzy traversal, exponential popularity decay, a personalisation
blend, incremental index updates, and p50/p95/p99 latency tracking
against a budget. Every suggestion carries its score components, so
"why did this rank here?" is answerable from the result object.

## Features

| Capability | What it does | Where |
|---|---|---|
| Trie + top-k caching | Per-node cached candidate pools; prefix query is O(len(prefix) + pool), never a subtree scan | `trie.py` |
| Token index | Single-word queries match inside multi-word terms (`desk` → `standing desk`) | `engine.py` |
| Typo tolerance | Levenshtein DP row down the trie with branch pruning; length-based edit budget (0/1/2) | `trie.py` |
| Popularity decay | Exponential half-life applied at query time; clicks refresh recency | `ranking.py` |
| Personalisation | Category affinity + history blend from an explicit `UserProfile` | `ranking.py` |
| Incremental updates | Insert/remove/click invalidate only the trie path they touch | `engine.py`, `trie.py` |
| Score explanations | Weighted components on every suggestion; they sum to the total | `ranking.py` |
| Latency budgets | Bounded samples, nearest-rank p50/p95/p99, violation counting | `latency.py` |
| Normalization | Case/diacritic/whitespace folding shared by indexing and querying | `trie.py` |

## Architecture

```mermaid
flowchart LR
    Q[Query] --> N[Normalize]
    N --> T[Term trie<br/>cached top pools]
    N --> K[Token trie<br/>multi-word terms]
    N --> F[Fuzzy traversal<br/>Levenshtein automaton]
    T --> M[Candidate merge<br/>exact beats fuzzy]
    K --> M
    F --> M
    M --> R[Ranking blend<br/>match + decayed popularity + personal]
    R --> S[Suggestions with<br/>score components]
    C[Clicks / new terms] -->|path-scoped<br/>cache invalidation| T
    C --> K
    R --> L[Latency tracker<br/>p95 vs budget]
```

### Query flow

```mermaid
sequenceDiagram
    participant U as User
    participant E as Engine
    participant T as Term + token tries
    participant R as Ranking
    U->>E: suggest("keybord", profile)
    E->>T: exact prefix pool for "keybord"
    T-->>E: (empty)
    E->>T: fuzzy traversal, budget 1 edit
    T-->>E: keyboard tokens, distance 1
    E->>R: candidates + weights + half-life
    R-->>E: scored, components attached
    E-->>U: mechanical keyboard (fuzzy, edits=1)
    U->>E: record_click("mechanical keyboard")
    E->>T: popularity up, invalidate path caches
```

## Quickstart

No installs, no API keys. Python 3.11+ standard library only.

```bash
python3 demo.py                                  # end-to-end demo
python3 -m unittest discover -s tests -v         # full test suite (30 tests)
python3 benchmarks/bench.py                      # local benchmarks
```

Open `web/index.html` in a browser for the interactive product demo
(self-contained, no build step): type-to-search console with scoring
breakdown, weight/half-life sliders, personalisation profiles, and a
decay chart. The JS mirrors the Python core.

### Library use

```python
import sys
sys.path.insert(0, "src")
from prefix import AutocompleteEngine, UserProfile

engine = AutocompleteEngine(half_life_days=30, latency_budget_ms=50)
engine.add("wireless earbuds", popularity=9400, category="audio")
engine.add("mechanical keyboard", popularity=7300, category="computing")

for s in engine.suggest("keybord"):        # typo tolerated
    print(s.display, round(s.score, 3), s.match_type, s.components)

fan = UserProfile(category_affinity={"audio": 1.0})
engine.suggest("wireless", profile=fan)    # personalised re-ranking
engine.record_click("wireless earbuds", profile=fan)
print(engine.stats()["latency"])           # p50/p95/p99 vs budget
```

## Demo output

Real output of `python3 demo.py` (synthetic catalogue, fixed clock, so
it is reproducible):

```text
Prefix demo - 14 synthetic terms indexed, half-life 30d

query='wireless'
  term                      score   match    pop   pers  type
  wireless earbuds          0.740   0.400  0.340  0.000  exact_prefix
  wireless headphones       0.718   0.384  0.334  0.000  exact_prefix
  wireless charger          0.716   0.400  0.316  0.000  exact_prefix
  wireless speaker          0.707   0.400  0.307  0.000  exact_prefix

query='keybord'
  term                      score   match    pop   pers  type
  mechanical keyboard       0.639   0.309  0.331  0.000  fuzzy (edits=1)
  keyboard wrist rest       0.479   0.243  0.236  0.000  fuzzy (edits=1)

query='desk'
  term                      score   match    pop   pers  type
  standing desk             0.827   0.500  0.327  0.000  token_prefix
  desk organizer            0.636   0.357  0.278  0.000  exact_prefix
  desk lamp                 0.533   0.389  0.144  0.000  exact_prefix

query='wireless'  (personalised: audio affinity)
  term                      score   match    pop   pers  type
  wireless speaker          0.857   0.400  0.307  0.150  exact_prefix
  wireless earbuds          0.845   0.400  0.340  0.105  exact_prefix
  wireless headphones       0.823   0.384  0.334  0.105  exact_prefix
  wireless charger          0.716   0.400  0.316  0.000  exact_prefix

Incremental update: indexing 'wireless earbuds case', then clicking it

query='wireless earbuds c'
  term                      score   match    pop   pers  type
  wireless earbuds case     0.610   0.471  0.138  0.000  exact_prefix
  click recorded; personal history now: ['wireless earbuds case', 'wireless speaker']

stats: terms=15 queries=5 fuzzy=5
latency: p50=0.518ms p95=0.729ms budget=50.0ms within_budget=True
```

Note `desk lamp`: raw popularity 12,000, the highest in the catalogue,
but 240 days old at a 30-day half-life — decay drops it below a fresh
term with 1,800. That is the behaviour a search team actually wants,
and it falls out of the scoring formula rather than a cleanup job.

## How the hard parts work

**Top-k caching without subtree scans.** Each trie node caches the
highest-popularity completions beneath it. The pool is larger than k
(default 64) because decay and personalisation are query-time signals:
the engine re-ranks the pool per request. Pool rebuilds merge
children's pools — the top-K of a subtree is always a subset of the
union of the children's top-K — so a rebuild costs
O(branching × cache_size), not a scan of every descendant.

**Fuzzy matching that prunes.** Instead of computing edit distance
against every term, a Levenshtein DP row travels down the trie. When
every cell in a node's row exceeds the edit budget, no descendant can
come back within budget and the branch is pruned. A node whose path is
within budget of the query contributes its cached pool. The typo
budget grows with query length (0 edits under 4 chars, 1 for 4–7,
2 from 8), mirroring Lucene/Elasticsearch policy, and fuzzy candidates
take a 35% match-quality penalty per edit so a correction never
outranks an equally popular exact match.

**Incremental updates.** Insert, remove, and click invalidate only the
caches on the path from root to term. The next query rebuilds exactly
the pools it touches. A test with `cache_size=2` proves a click can
promote a term into a full pool on the very next query.

**Ranking blend.** `score = w_match·quality + w_pop·log-popularity +
w_pers·affinity`, weights normalized internally. Log scaling means the
gap between 10 and 100 searches matters more than between 10,010 and
10,100. Match quality rewards coverage — finishing the user's word —
measured against the matched token for token matches.

## Tradeoffs and honest limitations

- **Pool recall.** A term outside a node's cached pool cannot be
  rescued by personalisation alone. `cache_size` trades memory and
  re-rank cost against recall; there is no free lunch here.
- **In-memory, single process.** No persistence, replication, or
  sharding. Restarting loses the index; a deployment would rebuild
  from a catalogue snapshot plus a click stream.
- **Fuzzy scope.** Typo tolerance applies to the whole query (and to
  single tokens). A typo in the last word of a long multi-word query
  is not corrected; production systems usually correct per-token.
- **No learning-to-rank.** Weights are hand-set policy. Click logs
  would normally feed a learned model; the component breakdown is
  designed so those features could be logged as training data.
- **Python speed.** See benchmarks: exact queries are sub-millisecond
  at 50k terms, fuzzy p95 is ~11 ms. A production hot path would use
  a compiled engine; the algorithms here are the portable part.

## Production mapping

| Prefix component | Production counterpart |
|---|---|
| Trie + cached pools | Elasticsearch completion suggester / Lucene FST, Redis sorted sets per prefix |
| Token index | Edge-ngram tokenization in a search index |
| Fuzzy traversal | Lucene `FuzzyQuery` Levenshtein automaton |
| Decay + click updates | Streaming aggregation (Kafka/Flink) into the index |
| `UserProfile` | Feature store lookup at query time |
| Latency tracker | Service-level p95 dashboards and budget alerts |

## Benchmarks

Local, single machine, Python 3.12, synthetic 50,000-term catalogue.
Indicative only — rerun `python3 benchmarks/bench.py` on your hardware.

```text
index build: 50,000 terms in 2.88s (17,351 terms/s)
exact prefix: p50=0.418ms p95=0.673ms p99=1.300ms over 2,000 queries
with fuzzy  : p50=1.559ms p95=10.934ms p99=12.088ms over 2,000 queries
typo queries: p50=0.726ms p95=4.847ms, 446/500 returned results
click updates: 5,000 in 0.167s (29,900/s, cache invalidation included)
```

Fuzzy queries cost roughly an order of magnitude more than exact ones;
that gap is why the typo budget is length-gated and why exact
candidates are always merged first.

## Testing

30 `unittest` tests, including two property-style checks:

- **Oracle test:** exact-prefix results must equal a brute-force
  `startswith` scan over 600 randomized terms × 200 prefixes.
- **Fuzzy invariant:** every fuzzy result is within the edit budget of
  some prefix of its term, with the reported distance equal to the
  true minimum.

Plus decay arithmetic, personalisation reordering, cache invalidation
under a tiny pool, token-index removal, and latency percentiles.

## Security notes

- No network, no file I/O, no third-party code in the core.
- Clicks on unknown terms are rejected, so arbitrary user input cannot
  inject terms into the index; admission is an explicit `add()` call.
- Query length is not capped by the engine — a deployment wrapper
  should cap it, since fuzzy traversal cost grows with query length.
- Personalisation state is passed in explicitly; the engine stores no
  per-user data.

## Roadmap

- Per-token typo correction for multi-word queries.
- Snapshot save/load of the index (JSON) for warm restarts.
- Prefix sharding sketch: partition by first two characters.
- Click-log export in the component format for offline weight tuning.

## Interview Q&A

**Why cache a pool instead of the final top-k?**
Because decay is time-dependent and personalisation is per-user; the
final order cannot be precomputed. Caching a bounded pool sorted by
raw popularity and re-ranking per query keeps the query path fast
while letting query-time signals decide. The accepted cost is recall:
terms outside the pool are invisible to personalisation.

**How does fuzzy search avoid scanning the whole dictionary?**
A Levenshtein DP row travels down the trie; each node knows the edit
distance between the query and its path prefix. If the row's minimum
exceeds the budget, every descendant is also out of budget, so the
branch is pruned. Matched nodes contribute their cached pools, so
completions come for free.

**Why does the typo budget depend on query length?**
The 1-edit neighbourhood of a short query is enormous and mostly
noise; precision matters more than recall when the user is one
keystroke from a longer query. This mirrors Lucene's policy: no edits
under 4 chars, one edit to 7, two beyond.

**How do updates stay cheap with cached pools everywhere?**
Invalidation is path-scoped: touching a term clears caches only on
the root-to-term path. Rebuilds merge children's pools rather than
scanning subtrees, because a subtree's top-K is contained in the union
of its children's top-K pools.

**Where would this break first at scale?**
Fuzzy p95 latency and memory. The trie stores a dict per node, and
fuzzy traversal explores many branches on long queries. Production
answers are FSTs for memory, compiled automata for speed, and
sharding by prefix — the ranking and decay policies carry over
unchanged.

## License

MIT — see `LICENSE`. Copyright (c) 2026 Om Durdi.
