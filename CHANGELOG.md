# Changelog

All notable changes to Prefix are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions
follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-22

### Added

- Trie index with per-node top-k candidate caching and lazy rebuild
  by child-pool merging; incremental insert/remove/click updates with
  path-scoped cache invalidation.
- Token index so single-word queries match inside multi-word terms.
- Levenshtein-automaton fuzzy prefix traversal with length-based typo
  budgets (0 edits under 4 chars, 1 edit to 7, 2 edits beyond).
- Ranking blend (match quality, log-scaled decayed popularity,
  personalisation) with per-suggestion score components.
- Latency tracker with p50/p95/p99 and a configurable budget.
- Interactive web demo, local benchmarks, architecture and decision docs.
