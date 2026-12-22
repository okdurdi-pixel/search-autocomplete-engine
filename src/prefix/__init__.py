"""Prefix: typo-tolerant search autocomplete engine (stdlib only)."""

from .engine import AutocompleteEngine
from .latency import LatencyTracker
from .ranking import RankingWeights, Suggestion, UserProfile
from .trie import Entry, Trie, edit_distance, normalize

__all__ = [
    "AutocompleteEngine",
    "Entry",
    "LatencyTracker",
    "RankingWeights",
    "Suggestion",
    "Trie",
    "UserProfile",
    "edit_distance",
    "normalize",
]

__version__ = "0.1.0"
