"""Prefix demo: exact, typo, decay, personalisation, incremental update.

Run: python3 demo.py   (deterministic: fixed clock, synthetic catalogue)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from prefix import AutocompleteEngine, UserProfile  # noqa: E402

NOW = 1_700_000_000.0
DAY = 86_400.0

CATALOGUE = [
    # term, popularity, category, age in days
    ("wireless earbuds", 9_400, "audio", 1),
    ("wireless headphones", 8_100, "audio", 2),
    ("wireless charger", 5_200, "accessories", 3),
    ("wireless speaker", 4_300, "audio", 5),
    ("mechanical keyboard", 7_300, "computing", 1),
    ("keyboard wrist rest", 900, "computing", 20),
    ("laptop stand", 4_600, "computing", 4),
    ("laptop sleeve", 2_100, "accessories", 40),
    ("running shoes", 8_800, "fitness", 2),
    ("yoga mat", 3_900, "fitness", 6),
    ("cafe latte beans", 1_500, "grocery", 3),
    ("standing desk", 6_700, "furniture", 2),
    ("desk lamp", 12_000, "furniture", 240),  # once huge, now stale
    ("desk organizer", 1_800, "furniture", 1),
]


def show(engine, query, profile=None, k=5):
    label = f'query={query!r}'
    if profile:
        label += "  (personalised: audio affinity)"
    print(f"\n{label}")
    print(f"  {'term':<24} {'score':>6}  {'match':>6} {'pop':>6} {'pers':>6}  type")
    for r in engine.suggest(query, k=k, now=NOW, profile=profile):
        c = r.components
        print(
            f"  {r.display:<24} {r.score:>6.3f}  {c['match']:>6.3f} "
            f"{c['popularity']:>6.3f} {c['personal']:>6.3f}  "
            f"{r.match_type}" + (f" (edits={r.edit_distance})" if r.edit_distance else "")
        )


def main() -> None:
    engine = AutocompleteEngine(half_life_days=30)
    for term, popularity, category, age_days in CATALOGUE:
        engine.add(term, popularity=popularity, category=category,
                   last_seen=NOW - age_days * DAY)
    print(f"Prefix demo - {len(engine)} synthetic terms indexed, half-life 30d")

    show(engine, "wireless")
    show(engine, "keybord")          # typo: missing 'a'
    show(engine, "desk")             # stale 'desk lamp' decayed below fresh terms
    fan = UserProfile(category_affinity={"audio": 1.0}, history={"wireless speaker"})
    show(engine, "wireless", profile=fan)

    print("\nIncremental update: indexing 'wireless earbuds case', then clicking it")
    engine.add("wireless earbuds case", popularity=40, category="audio", last_seen=NOW)
    show(engine, "wireless earbuds c", k=3)
    engine.record_click("wireless earbuds case", profile=fan, now=NOW, boost=25)
    print("  click recorded; personal history now:", sorted(fan.history))

    stats = engine.stats()
    print(f"\nstats: terms={stats['terms']} queries={stats['queries']} "
          f"fuzzy={stats['fuzzy_queries']}")
    lat = stats["latency"]
    print(f"latency: p50={lat['p50_ms']}ms p95={lat['p95_ms']}ms "
          f"budget={lat['budget_ms']}ms within_budget={lat['within_budget']}")


if __name__ == "__main__":
    main()
