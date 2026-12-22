"""Ranking blend: match quality, decayed popularity, personalisation.

Every suggestion carries its weighted score components so the demo (and a
debugging engineer) can answer "why did this rank here?" without re-running
the query. Components always sum to the total score; a test pins that.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .trie import Entry, normalize


@dataclass(frozen=True)
class RankingWeights:
    """Blend weights. They are normalised internally, so scale is free."""

    match: float = 0.50
    popularity: float = 0.35
    personal: float = 0.15

    def __post_init__(self) -> None:
        if min(self.match, self.popularity, self.personal) < 0:
            raise ValueError("weights must be non-negative")
        if self.match + self.popularity + self.personal == 0:
            raise ValueError("at least one weight must be positive")

    def normalized(self) -> tuple[float, float, float]:
        total = self.match + self.popularity + self.personal
        return (self.match / total, self.popularity / total, self.personal / total)


@dataclass
class UserProfile:
    """Per-user personalisation signals, updated from clicks.

    ``category_affinity`` values are clamped to [0, 1]; ``history`` holds
    normalized terms the user has chosen before. In production this state
    lives in a feature store; here it is an explicit object so tests can
    construct exact scenarios.
    """

    category_affinity: dict[str, float] = field(default_factory=dict)
    history: set[str] = field(default_factory=set)

    def record_click(self, term: str, category: str = "", step: float = 0.25) -> None:
        self.history.add(normalize(term))
        if category:
            current = self.category_affinity.get(category, 0.0)
            self.category_affinity[category] = min(1.0, current + step)

    def affinity_for(self, entry: Entry) -> float:
        """Personal score in [0, 1] for one entry."""
        category_part = 0.7 * self.category_affinity.get(entry.category, 0.0)
        history_part = 0.3 if entry.term in self.history else 0.0
        return min(1.0, category_part + history_part)


@dataclass(frozen=True)
class Suggestion:
    term: str
    display: str
    category: str
    score: float
    match_type: str  # "exact_prefix" | "token_prefix" | "fuzzy" | "popular"
    edit_distance: int
    decayed_popularity: float
    components: dict[str, float]  # weighted contributions; sum == score


def decayed_popularity(entry: Entry, now: float, half_life_seconds: float) -> float:
    """Exponential decay: popularity halves every ``half_life_seconds``.

    Future timestamps (clock skew, imported data) are clamped to age 0
    rather than amplifying the score.
    """
    if half_life_seconds <= 0:
        raise ValueError("half_life_seconds must be positive")
    age = max(0.0, now - entry.last_seen)
    return entry.popularity * (0.5 ** (age / half_life_seconds))


def match_quality(
    query: str, entry: Entry, edit_distance: int, match_len: int | None = None
) -> float:
    """How well the query matches the term, in [0, 1].

    Exact-prefix matches score by coverage: finishing the user's word
    (``len(query) / len(term)`` near 1) beats a long tail completion.
    Fuzzy matches take a multiplicative penalty per edit so a typo
    correction never outranks an equally popular exact match.
    """
    # For token matches the relevant length is the matched token, not the
    # whole multi-word term ("desk" fully covers the token in
    # "standing desk" even though it covers little of the full string).
    coverage = len(query) / max(1, match_len or len(entry.term))
    base = 0.6 + 0.4 * min(1.0, coverage)
    if edit_distance:
        base *= max(0.1, 1.0 - 0.35 * edit_distance)
    return base


def score_entry(
    entry: Entry,
    query: str,
    *,
    now: float,
    half_life_seconds: float,
    weights: RankingWeights,
    max_popularity: float,
    profile: UserProfile | None = None,
    edit_distance: int = 0,
    match_type: str = "exact_prefix",
    match_len: int | None = None,
) -> Suggestion:
    w_match, w_pop, w_personal = weights.normalized()
    decayed = decayed_popularity(entry, now, half_life_seconds)
    # Log scale: the difference between 10 and 100 searches matters more
    # than between 10,010 and 10,100. Normalised against the index max.
    pop_score = math.log1p(decayed) / math.log1p(max(1.0, max_popularity))
    pop_score = min(1.0, pop_score)
    personal_score = profile.affinity_for(entry) if profile else 0.0
    quality = match_quality(query, entry, edit_distance, match_len) if query else 0.6

    components = {
        "match": w_match * quality,
        "popularity": w_pop * pop_score,
        "personal": w_personal * personal_score,
    }
    return Suggestion(
        term=entry.term,
        display=entry.display,
        category=entry.category,
        score=sum(components.values()),
        match_type=match_type,
        edit_distance=edit_distance,
        decayed_popularity=decayed,
        components=components,
    )
