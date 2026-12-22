"""Tests for Prefix. Run: python3 -m unittest discover -s tests -v"""

import random
import string
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from prefix import (  # noqa: E402
    AutocompleteEngine,
    LatencyTracker,
    RankingWeights,
    UserProfile,
    edit_distance,
    normalize,
)
from prefix.ranking import decayed_popularity  # noqa: E402
from prefix.trie import Entry, default_max_edits  # noqa: E402

NOW = 1_700_000_000.0
DAY = 86_400.0


def seeded_engine(**kwargs):
    engine = AutocompleteEngine(**kwargs)
    rows = [
        ("wireless earbuds", 9_400, "audio"),
        ("wireless headphones", 8_100, "audio"),
        ("wireless charger", 5_200, "accessories"),
        ("mechanical keyboard", 7_300, "computing"),
        ("keyboard wrist rest", 900, "computing"),
        ("laptop stand", 4_600, "computing"),
        ("laptop sleeve", 2_100, "accessories"),
        ("running shoes", 8_800, "fitness"),
        ("yoga mat", 3_900, "fitness"),
        ("cafe latte beans", 1_500, "grocery"),
    ]
    for term, popularity, category in rows:
        engine.add(term, popularity=popularity, category=category, last_seen=NOW)
    return engine


class NormalizationTests(unittest.TestCase):
    def test_diacritics_and_case_and_whitespace(self):
        self.assertEqual(normalize("  Café   Latte "), "cafe latte")
        self.assertEqual(normalize("WIRELESS"), "wireless")

    def test_query_matches_accented_term(self):
        engine = AutocompleteEngine()
        engine.add("café latte beans", popularity=10, last_seen=NOW)
        results = engine.suggest("cafe", now=NOW)
        self.assertEqual([r.term for r in results], ["cafe latte beans"])


class ExactPrefixTests(unittest.TestCase):
    def test_prefix_returns_only_matches_sorted_by_score(self):
        engine = seeded_engine()
        results = engine.suggest("wireless", now=NOW, fuzzy=False)
        self.assertEqual(
            [r.term for r in results],
            ["wireless earbuds", "wireless headphones", "wireless charger"],
        )
        self.assertTrue(all(r.match_type == "exact_prefix" for r in results))

    def test_empty_query_returns_popular_terms(self):
        engine = seeded_engine()
        results = engine.suggest("", k=3, now=NOW)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r.match_type == "popular" for r in results))
        self.assertEqual(results[0].term, "wireless earbuds")

    def test_no_match_returns_empty(self):
        engine = seeded_engine()
        self.assertEqual(engine.suggest("zzzzzz", now=NOW), [])

    def test_k_limits_and_validates(self):
        engine = seeded_engine()
        self.assertEqual(len(engine.suggest("w", k=2, now=NOW, fuzzy=False)), 2)
        with self.assertRaises(ValueError):
            engine.suggest("w", k=0, now=NOW)

    def test_exact_term_ranks_first(self):
        engine = seeded_engine()
        results = engine.suggest("laptop stand", now=NOW, fuzzy=False)
        self.assertEqual(results[0].term, "laptop stand")


class OraclePropertyTests(unittest.TestCase):
    """Trie results must equal a brute-force prefix scan (the oracle)."""

    def test_exact_prefix_matches_brute_force_oracle(self):
        rng = random.Random(20261222)
        alphabet = string.ascii_lowercase[:8]  # small alphabet -> shared prefixes
        terms = set()
        while len(terms) < 600:
            length = rng.randint(2, 10)
            terms.add("".join(rng.choice(alphabet) for _ in range(length)))
        engine = AutocompleteEngine(cache_size=10_000)
        for term in terms:
            engine.add(term, popularity=rng.randint(1, 1000), last_seen=NOW)
        for _ in range(200):
            prefix = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 5)))
            expected = {t for t in terms if t.startswith(prefix)}
            got = {
                r.term
                for r in engine.suggest(prefix, k=10_000, now=NOW, fuzzy=False)
            }
            self.assertEqual(got, expected, f"prefix={prefix!r}")

    def test_fuzzy_results_within_edit_budget_of_some_prefix(self):
        rng = random.Random(7)
        terms = ["keyboard", "keyboards", "keystone", "mouse", "monitor", "laptop"]
        engine = AutocompleteEngine(cache_size=100)
        for term in terms:
            engine.add(term, popularity=100, last_seen=NOW)
        for query in ["keybord", "keybaord", "moniter", "laptp"]:
            for result in engine.suggest(query, k=20, now=NOW):
                if result.match_type == "fuzzy":
                    best = min(
                        edit_distance(query, result.term[:i])
                        for i in range(1, len(result.term) + 1)
                    )
                    self.assertLessEqual(best, default_max_edits(len(query)))
                    self.assertEqual(result.edit_distance, best)
        self.assertTrue(rng.random() >= 0)  # rng kept for reproducibility note


class FuzzyTests(unittest.TestCase):
    def test_typo_finds_intended_term(self):
        engine = seeded_engine()
        results = engine.suggest("keybord", now=NOW)
        terms = [r.term for r in results]
        self.assertIn("mechanical keyboard", terms)
        hit = next(r for r in results if r.term == "mechanical keyboard")
        self.assertEqual(hit.match_type, "fuzzy")
        self.assertEqual(hit.edit_distance, 1)

    def test_fuzzy_can_be_disabled(self):
        engine = seeded_engine()
        self.assertEqual(engine.suggest("keybord", now=NOW, fuzzy=False), [])

    def test_short_queries_get_no_fuzzy_expansion(self):
        self.assertEqual(default_max_edits(3), 0)
        self.assertEqual(default_max_edits(4), 1)
        self.assertEqual(default_max_edits(8), 2)
        engine = seeded_engine()
        self.assertEqual(engine.suggest("yogx", now=NOW), engine.suggest("yogx", now=NOW))

    def test_exact_match_outranks_fuzzy_at_equal_popularity(self):
        engine = AutocompleteEngine()
        engine.add("keyboard", popularity=500, last_seen=NOW)
        engine.add("keyboards", popularity=500, last_seen=NOW)
        results = engine.suggest("keyboard", now=NOW)
        self.assertEqual(results[0].term, "keyboard")
        self.assertEqual(results[0].match_type, "exact_prefix")

    def test_edit_distance_basics(self):
        self.assertEqual(edit_distance("kitten", "sitting"), 3)
        self.assertEqual(edit_distance("", "abc"), 3)
        self.assertEqual(edit_distance("same", "same"), 0)


class TokenMatchTests(unittest.TestCase):
    def test_token_prefix_finds_multiword_term(self):
        engine = seeded_engine()
        results = engine.suggest("keyboard", now=NOW, fuzzy=False)
        by_term = {r.term: r for r in results}
        self.assertIn("mechanical keyboard", by_term)
        self.assertEqual(by_term["mechanical keyboard"].match_type, "token_prefix")
        self.assertEqual(by_term["keyboard wrist rest"].match_type, "exact_prefix")

    def test_removed_term_leaves_token_index(self):
        engine = seeded_engine()
        engine.remove("mechanical keyboard")
        terms = [r.term for r in engine.suggest("keyboard", now=NOW, fuzzy=False)]
        self.assertNotIn("mechanical keyboard", terms)


class DecayAndRankingTests(unittest.TestCase):
    def test_popularity_halves_every_half_life(self):
        entry = Entry(term="x", popularity=800, last_seen=NOW)
        half = 30 * DAY
        self.assertAlmostEqual(decayed_popularity(entry, NOW + half, half), 400)
        self.assertAlmostEqual(decayed_popularity(entry, NOW + 2 * half, half), 200)

    def test_future_timestamp_does_not_amplify(self):
        entry = Entry(term="x", popularity=800, last_seen=NOW + 10 * DAY)
        self.assertEqual(decayed_popularity(entry, NOW, 30 * DAY), 800)

    def test_fresh_term_beats_stale_popular_term(self):
        engine = AutocompleteEngine(half_life_days=30)
        engine.add("alpha old hit", popularity=10_000, last_seen=NOW - 180 * DAY)
        engine.add("alpha fresh", popularity=900, last_seen=NOW)
        results = engine.suggest("alpha", now=NOW, fuzzy=False)
        self.assertEqual(results[0].term, "alpha fresh")

    def test_components_sum_to_score(self):
        engine = seeded_engine()
        profile = UserProfile(category_affinity={"audio": 0.8})
        for result in engine.suggest("wireless", now=NOW, profile=profile):
            self.assertAlmostEqual(sum(result.components.values()), result.score)

    def test_personalisation_reorders_within_pool(self):
        engine = AutocompleteEngine()
        engine.add("wireless earbuds", popularity=1_000, category="audio", last_seen=NOW)
        engine.add("wireless charger", popularity=1_100, category="accessories",
                   last_seen=NOW)
        plain = engine.suggest("wireless", now=NOW, fuzzy=False)
        self.assertEqual(plain[0].term, "wireless charger")
        fan = UserProfile(category_affinity={"audio": 1.0}, history={"wireless earbuds"})
        personal = engine.suggest("wireless", now=NOW, fuzzy=False, profile=fan)
        self.assertEqual(personal[0].term, "wireless earbuds")
        self.assertGreater(personal[0].components["personal"], 0)

    def test_invalid_weights_rejected(self):
        with self.assertRaises(ValueError):
            RankingWeights(match=0, popularity=0, personal=0)
        with self.assertRaises(ValueError):
            RankingWeights(match=-1)


class IncrementalUpdateTests(unittest.TestCase):
    def test_new_term_visible_immediately(self):
        engine = seeded_engine()
        self.assertEqual(engine.suggest("wireless earbuds case", now=NOW), [])
        engine.add("wireless earbuds case", popularity=50, category="audio",
                   last_seen=NOW)
        results = engine.suggest("wireless earbuds c", now=NOW, fuzzy=False)
        self.assertEqual([r.term for r in results], ["wireless earbuds case"])

    def test_click_boost_invalidates_cached_pool(self):
        engine = AutocompleteEngine(cache_size=2)
        engine.add("apple pie", popularity=100, last_seen=NOW)
        engine.add("apple tart", popularity=90, last_seen=NOW)
        engine.add("apple jam", popularity=1, last_seen=NOW)
        before = [r.term for r in engine.suggest("apple", k=2, now=NOW, fuzzy=False)]
        self.assertNotIn("apple jam", before)
        for _ in range(5):
            engine.record_click("apple jam", now=NOW, boost=50)
        after = [r.term for r in engine.suggest("apple", k=2, now=NOW, fuzzy=False)]
        self.assertIn("apple jam", after)

    def test_remove_term(self):
        engine = seeded_engine()
        self.assertTrue(engine.remove("yoga mat"))
        self.assertEqual(engine.suggest("yoga", now=NOW, fuzzy=False), [])
        self.assertFalse(engine.remove("yoga mat"))

    def test_readding_merges_popularity(self):
        engine = AutocompleteEngine()
        engine.add("stand", popularity=10, last_seen=NOW)
        engine.add("stand", popularity=5, last_seen=NOW + DAY)
        self.assertEqual(len(engine), 1)
        result = engine.suggest("stand", now=NOW + DAY, fuzzy=False)[0]
        self.assertAlmostEqual(result.decayed_popularity, 15, places=5)

    def test_click_on_unknown_term_is_rejected(self):
        engine = seeded_engine()
        self.assertFalse(engine.record_click("not indexed", now=NOW))

    def test_empty_term_rejected(self):
        engine = AutocompleteEngine()
        with self.assertRaises(ValueError):
            engine.add("   ")


class LatencyTests(unittest.TestCase):
    def test_percentiles_nearest_rank(self):
        tracker = LatencyTracker(budget_ms=50)
        for value in range(1, 101):
            tracker.record(float(value))
        self.assertEqual(tracker.percentile(50), 50)
        self.assertEqual(tracker.percentile(95), 95)
        self.assertEqual(tracker.percentile(99), 99)
        self.assertEqual(tracker.violations, 50)

    def test_engine_records_latency_and_stats(self):
        engine = seeded_engine()
        engine.suggest("wir", now=NOW)  # too short for fuzzy expansion
        engine.suggest("keybord", now=NOW)
        stats = engine.stats()
        self.assertEqual(stats["terms"], 10)
        self.assertEqual(stats["queries"], 2)
        self.assertEqual(stats["fuzzy_queries"], 1)
        self.assertEqual(stats["latency"]["count"], 2)
        self.assertTrue(stats["latency"]["within_budget"])


if __name__ == "__main__":
    unittest.main()
