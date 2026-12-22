"""Trie with per-node top-k candidate caching and fuzzy prefix traversal.

Design notes
------------
Autocomplete has a hard latency budget (a suggestion that arrives after the
next keystroke is useless), so the index pre-computes, for every trie node,
the highest-popularity completions in its subtree. A prefix query then costs
O(len(prefix)) to walk to the node plus O(pool) to re-rank a bounded pool,
instead of scanning the whole subtree on every keystroke.

The cache is deliberately a *pool* (``cache_size`` entries, default 64), not
the final top-k: popularity decay and personalisation are query-time signals,
so the engine re-ranks the pool per request. The tradeoff is documented in
``docs/DECISIONS.md`` (ADR-2): a low-popularity term outside the pool cannot
be rescued by personalisation alone.

Incremental updates invalidate only the caches on the path from the root to
the updated term, so a click or a new term costs O(len(term)) cache clears
plus one lazy pool rebuild on the next query that touches each node.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field


def normalize(text: str) -> str:
    """Lowercase, strip diacritics, and collapse whitespace.

    ``"  Café   Latte "`` -> ``"cafe latte"``. Indexing and querying both go
    through this function, so the two sides can never disagree.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(ascii_only.lower().split())


@dataclass
class Entry:
    """One indexed term and the signals attached to it."""

    term: str  # normalized form; also the trie path
    display: str = ""  # original casing for presentation
    popularity: float = 1.0  # raw accumulated count (clicks / searches)
    last_seen: float = 0.0  # epoch seconds of the most recent signal
    category: str = ""

    def __post_init__(self) -> None:
        if not self.display:
            self.display = self.term


class _Node:
    __slots__ = ("children", "entry", "cache")

    def __init__(self) -> None:
        self.children: dict[str, _Node] = {}
        self.entry: Entry | None = None
        # Cached top-pool for this subtree, sorted by raw popularity.
        # None means "dirty, rebuild lazily on next read".
        self.cache: list[Entry] | None = None


@dataclass
class Trie:
    """A character trie over normalized terms with top-pool caching."""

    cache_size: int = 64
    _root: _Node = field(default_factory=_Node, repr=False)
    _size: int = 0

    def __post_init__(self) -> None:
        if self.cache_size < 1:
            raise ValueError("cache_size must be >= 1")

    def __len__(self) -> int:
        return self._size

    def __contains__(self, term: str) -> bool:
        return self.get(term) is not None

    # -- mutation ---------------------------------------------------------

    def insert(self, entry: Entry) -> Entry:
        """Insert or replace ``entry``; invalidates caches along its path."""
        node = self._root
        node.cache = None
        for ch in entry.term:
            node = node.children.setdefault(ch, _Node())
            node.cache = None
        if node.entry is None:
            self._size += 1
        node.entry = entry
        return entry

    def remove(self, term: str) -> bool:
        """Remove ``term`` if present. Returns True when something changed."""
        term = normalize(term)
        path: list[_Node] = [self._root]
        node = self._root
        for ch in term:
            nxt = node.children.get(ch)
            if nxt is None:
                return False
            node = nxt
            path.append(node)
        if node.entry is None:
            return False
        node.entry = None
        self._size -= 1
        for ancestor in path:
            ancestor.cache = None
        return True

    def touch(self, term: str) -> bool:
        """Invalidate caches along ``term``'s path after an in-place update.

        Used when an entry's popularity changed without re-insertion
        (e.g. a click), so cached pools re-sort on the next query.
        """
        node = self._root
        node.cache = None
        for ch in normalize(term):
            nxt = node.children.get(ch)
            if nxt is None:
                return False
            node = nxt
            node.cache = None
        return node.entry is not None

    # -- lookup -----------------------------------------------------------

    def get(self, term: str) -> Entry | None:
        node = self._node_for(normalize(term))
        return node.entry if node else None

    def _node_for(self, prefix: str) -> _Node | None:
        node = self._root
        for ch in prefix:
            nxt = node.children.get(ch)
            if nxt is None:
                return None
            node = nxt
        return node

    def top_pool(self, prefix: str) -> list[Entry]:
        """Highest-popularity entries under ``prefix`` (bounded, cached).

        Sorted by raw popularity descending, term ascending as tie-break so
        results are deterministic. Returns a copy; callers may re-rank.
        """
        node = self._node_for(normalize(prefix))
        if node is None:
            return []
        return list(self._pool_of(node))

    def entries(self) -> list[Entry]:
        """Every indexed entry (unordered). Used by tests and stats."""
        out: list[Entry] = []
        stack = [self._root]
        while stack:
            node = stack.pop()
            if node.entry is not None:
                out.append(node.entry)
            stack.extend(node.children.values())
        return out

    # -- fuzzy search -----------------------------------------------------

    def fuzzy_prefix_matches(self, query: str, max_edits: int) -> dict[str, int]:
        """Terms whose prefix is within ``max_edits`` of ``query``.

        Runs a Levenshtein DP row down the trie (the classic automaton
        traversal): each node carries the edit-distance row between the
        query and the path string. Branches are pruned when every cell in
        the row exceeds ``max_edits``, because no extension of that path
        can come back within budget. A node whose path is within budget
        of the full query contributes its cached top-pool as candidates.

        Returns ``{term: edit_distance}`` keeping the smallest distance
        seen for each term.
        """
        query = normalize(query)
        if not query or max_edits < 1:
            return {}
        results: dict[str, int] = {}
        initial_row = list(range(len(query) + 1))
        # Stack items: (node, path, row). Children of the root first.
        stack: list[tuple[_Node, str, list[int]]] = [
            (child, ch, self._next_row(initial_row, query, ch))
            for ch, child in self._root.children.items()
        ]
        while stack:
            node, path, row = stack.pop()
            distance = row[-1]
            # A match needs the path to be roughly query-length: much
            # shorter paths are prefixes of the query, not typo variants.
            if len(path) >= len(query) - max_edits and distance <= max_edits:
                for entry in self._pool_of(node):
                    if entry.term not in results or distance < results[entry.term]:
                        results[entry.term] = distance
            if min(row) > max_edits:
                continue  # prune: no descendant can recover
            if len(path) >= len(query) + max_edits:
                continue  # longer paths only drift further from the query
            for ch, child in node.children.items():
                stack.append((child, path + ch, self._next_row(row, query, ch)))
        return results

    @staticmethod
    def _next_row(row: list[int], query: str, ch: str) -> list[int]:
        new_row = [row[0] + 1]
        for j in range(1, len(query) + 1):
            cost = 0 if query[j - 1] == ch else 1
            new_row.append(
                min(
                    new_row[j - 1] + 1,  # insertion
                    row[j] + 1,  # deletion
                    row[j - 1] + cost,  # substitution / match
                )
            )
        return new_row

    def _pool_of(self, node: _Node) -> list[Entry]:
        """Build a node's pool by merging its children's pools.

        The top-K of a subtree is always a subset of the union of the
        children's top-K pools plus the node's own entry, so a rebuild
        costs O(branching * cache_size log) instead of a subtree scan.
        Recursion depth is bounded by the longest term.
        """
        if node.cache is None:
            candidates: list[Entry] = [node.entry] if node.entry else []
            for child in node.children.values():
                candidates.extend(self._pool_of(child))
            candidates.sort(key=lambda e: (-e.popularity, e.term))
            node.cache = candidates[: self.cache_size]
        return node.cache


def edit_distance(a: str, b: str) -> int:
    """Plain Levenshtein distance. Exposed for tests and explanations."""
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(
                min(current[j - 1] + 1, previous[j] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def default_max_edits(query_length: int) -> int:
    """Typo budget by query length, mirroring common search-engine policy.

    Short queries get no fuzzy expansion (a 1-edit neighbourhood of a
    3-letter query is mostly noise); long queries tolerate two edits.
    """
    if query_length < 4:
        return 0
    if query_length < 8:
        return 1
    return 2
