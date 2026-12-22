"""Local benchmarks for Prefix. Synthetic catalogue, single machine.

Run: python3 benchmarks/bench.py
Numbers are indicative only - they depend on hardware and Python build.
"""

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from prefix import AutocompleteEngine  # noqa: E402

NOW = 1_700_000_000.0
WORDS_A = ["wireless", "mechanical", "portable", "ergonomic", "compact",
           "premium", "budget", "smart", "ultra", "pro"]
WORDS_B = ["keyboard", "headphones", "charger", "stand", "sleeve", "speaker",
           "mouse", "monitor", "backpack", "bottle", "lamp", "chair"]
WORDS_C = ["mini", "max", "plus", "lite", "air", "x2", "2024", "edition", "kit", "case"]


def build_catalogue(size: int, rng: random.Random) -> list[str]:
    terms = set()
    while len(terms) < size:
        terms.add(
            f"{rng.choice(WORDS_A)} {rng.choice(WORDS_B)} {rng.choice(WORDS_C)} "
            f"{rng.randint(1, 99999)}"
        )
    return sorted(terms)


def percentile(samples, pct):
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(pct / 100 * len(ordered)))]


def main() -> None:
    rng = random.Random(42)
    terms = build_catalogue(50_000, rng)

    engine = AutocompleteEngine()
    start = time.perf_counter()
    for term in terms:
        engine.add(term, popularity=rng.randint(1, 10_000), last_seen=NOW)
    build_s = time.perf_counter() - start
    print(f"index build: {len(terms):,} terms in {build_s:.2f}s "
          f"({len(terms) / build_s:,.0f} terms/s)")

    prefixes = [t[: rng.randint(3, 9)] for t in rng.sample(terms, 2_000)]
    for label, queries, fuzzy in [
        ("exact prefix", prefixes, False),
        ("with fuzzy  ", prefixes, True),
    ]:
        samples = []
        for query in queries:
            t0 = time.perf_counter()
            engine.suggest(query, k=8, now=NOW, fuzzy=fuzzy)
            samples.append((time.perf_counter() - t0) * 1000)
        print(f"{label}: p50={percentile(samples, 50):.3f}ms "
              f"p95={percentile(samples, 95):.3f}ms p99={percentile(samples, 99):.3f}ms "
              f"over {len(queries):,} queries")

    typos = []
    for term in rng.sample(terms, 500):
        word = term.split()[1]
        typos.append(word[:-2] + word[-1])  # drop a character
    samples = []
    hits = 0
    for query in typos:
        t0 = time.perf_counter()
        results = engine.suggest(query, k=8, now=NOW)
        samples.append((time.perf_counter() - t0) * 1000)
        hits += bool(results)
    print(f"typo queries: p50={percentile(samples, 50):.3f}ms "
          f"p95={percentile(samples, 95):.3f}ms, {hits}/{len(typos)} returned results")

    updates = rng.sample(terms, 5_000)
    start = time.perf_counter()
    for term in updates:
        engine.record_click(term, now=NOW)
    elapsed = time.perf_counter() - start
    print(f"click updates: {len(updates):,} in {elapsed:.3f}s "
          f"({len(updates) / elapsed:,.0f}/s, cache invalidation included)")


if __name__ == "__main__":
    main()
