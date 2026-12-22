"""The autocomplete engine: index updates in, ranked suggestions out.

Two indexes are maintained:

* a term trie over full normalized terms (``"wireless earbuds"``), and
* a token trie over the individual words inside multi-word terms, so a
  query for ``"desk"`` or a typo'd ``"keybord"`` still finds
  ``"standing desk"`` and ``"mechanical keyboard"``. Token matching is
  what real autocomplete systems do; prefix-only matching over full
  strings misses most of a catalogue.
"""

from __future__ import annotations

import heapq
import time

from .latency import LatencyTracker
from .ranking import RankingWeights, Suggestion, UserProfile, score_entry
from .trie import Entry, Trie, default_max_edits, normalize

SECONDS_PER_DAY = 86_400.0
# Per-token candidate cap during expansion: a token like "wireless" can
# belong to thousands of terms; only its most popular ones can win.
TOKEN_EXPANSION_CAP = 32


class AutocompleteEngine:
    """Typo-tolerant autocomplete over incrementally updated tries.

    Parameters mirror the knobs a production search team actually tunes:
    pool size (recall vs latency), popularity half-life (freshness), blend
    weights (relevance policy), and the p95 latency budget.
    """

    def __init__(
        self,
        *,
        cache_size: int = 64,
        half_life_days: float = 30.0,
        weights: RankingWeights | None = None,
        latency_budget_ms: float = 50.0,
    ) -> None:
        if half_life_days <= 0:
            raise ValueError("half_life_days must be positive")
        self._trie = Trie(cache_size=cache_size)
        self._token_trie = Trie(cache_size=max(cache_size, 128))
        self._token_terms: dict[str, dict[str, float]] = {}  # token -> term -> pop
        self._token_top: dict[str, list[Entry]] = {}  # cached expansion per token
        self._half_life_seconds = half_life_days * SECONDS_PER_DAY
        self._weights = weights or RankingWeights()
        self.latency = LatencyTracker(budget_ms=latency_budget_ms)
        self._max_popularity = 1.0
        self._queries = 0
        self._fuzzy_queries = 0

    def __len__(self) -> int:
        return len(self._trie)

    # -- index updates ----------------------------------------------------

    def add(
        self,
        term: str,
        *,
        popularity: float = 1.0,
        category: str = "",
        last_seen: float | None = None,
        display: str = "",
    ) -> Entry:
        """Insert a term, or merge signals into the existing entry.

        Re-adding an existing term accumulates popularity and refreshes
        ``last_seen`` — that is how a streaming indexer would apply a
        repeated observation without a read-modify-write at the caller.
        """
        normalized = normalize(term)
        if not normalized:
            raise ValueError("term must not be empty after normalization")
        if popularity < 0:
            raise ValueError("popularity must be non-negative")
        seen = time.time() if last_seen is None else last_seen
        existing = self._trie.get(normalized)
        if existing is not None:
            existing.popularity += popularity
            existing.last_seen = max(existing.last_seen, seen)
            if category:
                existing.category = category
            self._trie.touch(normalized)
            entry = existing
        else:
            entry = self._trie.insert(
                Entry(
                    term=normalized,
                    display=display or term.strip(),
                    popularity=popularity,
                    last_seen=seen,
                    category=category,
                )
            )
        self._index_tokens(entry)
        self._max_popularity = max(self._max_popularity, entry.popularity)
        return entry

    def _index_tokens(self, entry: Entry) -> None:
        for token in set(entry.term.split()):
            if token == entry.term:
                continue  # single-word term: the term trie already covers it
            terms = self._token_terms.setdefault(token, {})
            terms[entry.term] = entry.popularity
            self._token_top.pop(token, None)  # expansion order may change
            token_entry = self._token_trie.get(token)
            if token_entry is None:
                self._token_trie.insert(
                    Entry(term=token, popularity=entry.popularity,
                          last_seen=entry.last_seen)
                )
            elif entry.popularity > token_entry.popularity:
                token_entry.popularity = entry.popularity
                self._token_trie.touch(token)

    def bulk_load(self, rows: list[dict]) -> int:
        """Load ``[{term, popularity, category, last_seen}, ...]``."""
        for row in rows:
            self.add(
                row["term"],
                popularity=row.get("popularity", 1.0),
                category=row.get("category", ""),
                last_seen=row.get("last_seen"),
                display=row.get("display", ""),
            )
        return len(rows)

    def remove(self, term: str) -> bool:
        normalized = normalize(term)
        if not self._trie.remove(normalized):
            return False
        for token in set(normalized.split()):
            terms = self._token_terms.get(token)
            if terms and normalized in terms:
                del terms[normalized]
                self._token_top.pop(token, None)
                if not terms:
                    del self._token_terms[token]
                    self._token_trie.remove(token)
        return True

    def record_click(
        self,
        term: str,
        *,
        profile: UserProfile | None = None,
        now: float | None = None,
        boost: float = 1.0,
    ) -> bool:
        """Apply a click: global popularity up, personal signals updated.

        Returns False for unknown terms instead of silently indexing
        arbitrary user input — index admission is a policy decision.
        """
        entry = self._trie.get(term)
        if entry is None:
            return False
        entry.popularity += boost
        entry.last_seen = time.time() if now is None else now
        self._max_popularity = max(self._max_popularity, entry.popularity)
        self._trie.touch(entry.term)
        self._index_tokens(entry)
        if profile is not None:
            profile.record_click(entry.term, entry.category)
        return True

    # -- querying ---------------------------------------------------------

    def _expand_token(self, token: str) -> list[Entry]:
        cached = self._token_top.get(token)
        if cached is not None:
            return cached
        terms = self._token_terms.get(token, {})
        top = heapq.nlargest(TOKEN_EXPANSION_CAP, terms.items(), key=lambda kv: kv[1])
        entries = []
        for term, _ in top:
            entry = self._trie.get(term)
            if entry is not None:
                entries.append(entry)
        self._token_top[token] = entries
        return entries

    def suggest(
        self,
        query: str,
        *,
        k: int = 8,
        profile: UserProfile | None = None,
        now: float | None = None,
        fuzzy: bool = True,
        max_edits: int | None = None,
    ) -> list[Suggestion]:
        """Return up to ``k`` ranked suggestions for ``query``.

        Candidates come from three sources, merged and re-ranked by the
        blend in ``ranking.py``: exact term-prefix matches, token-prefix
        matches (single-word queries), and typo variants from the
        Levenshtein trie traversal with an edit-distance penalty. An
        empty query returns the currently most popular terms (the
        "trending" state a search box shows on focus).
        """
        if k < 1:
            raise ValueError("k must be >= 1")
        started = time.perf_counter()
        moment = time.time() if now is None else now
        normalized = normalize(query)
        self._queries += 1
        single_token = " " not in normalized

        # term -> (entry, edit_distance, match_type, match_len)
        candidates: dict[str, tuple[Entry, int, str, int | None]] = {}

        def offer(entry: Entry, distance: int, match_type: str,
                  match_len: int | None = None) -> None:
            current = candidates.get(entry.term)
            # Prefer the better explanation: exact beats fuzzy, fewer
            # edits beats more.
            rank = (distance, match_type == "fuzzy")
            if current is None or rank < (current[1], current[2] == "fuzzy"):
                candidates[entry.term] = (entry, distance, match_type, match_len)

        if not normalized:
            for entry in self._trie.top_pool(""):
                offer(entry, 0, "popular")
        else:
            for entry in self._trie.top_pool(normalized):
                offer(entry, 0, "exact_prefix")
            if single_token:
                for token_entry in self._token_trie.top_pool(normalized):
                    for entry in self._expand_token(token_entry.term):
                        offer(entry, 0, "token_prefix", len(token_entry.term))
            edits = default_max_edits(len(normalized)) if max_edits is None else max_edits
            if fuzzy and edits > 0:
                self._fuzzy_queries += 1
                for term, distance in self._trie.fuzzy_prefix_matches(
                    normalized, edits
                ).items():
                    # A term that is a proper prefix of the query is not a
                    # typo correction; the user has typed past it.
                    if len(term) < len(normalized) and normalized.startswith(term):
                        continue
                    entry = self._trie.get(term)
                    if entry is not None:
                        offer(entry, distance, "fuzzy")
                if single_token:
                    for token, distance in self._token_trie.fuzzy_prefix_matches(
                        normalized, edits
                    ).items():
                        for entry in self._expand_token(token):
                            offer(entry, distance, "fuzzy", len(token))

        scored = [
            score_entry(
                entry,
                normalized,
                now=moment,
                half_life_seconds=self._half_life_seconds,
                weights=self._weights,
                max_popularity=self._max_popularity,
                profile=profile,
                edit_distance=distance,
                match_type=match_type,
                match_len=match_len,
            )
            for entry, distance, match_type, match_len in candidates.values()
        ]
        # Deterministic ordering: score, then decayed popularity, then term.
        scored.sort(key=lambda s: (-s.score, -s.decayed_popularity, s.term))
        result = scored[:k]
        self.latency.record((time.perf_counter() - started) * 1000.0)
        return result

    def stats(self) -> dict:
        return {
            "terms": len(self._trie),
            "tokens": len(self._token_terms),
            "queries": self._queries,
            "fuzzy_queries": self._fuzzy_queries,
            "max_popularity": self._max_popularity,
            "latency": self.latency.summary(),
        }
