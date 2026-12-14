"""Reshuffle the basket-item matrix with fixed margins (Curveball, Strona et al., 2014).

Every kept matrix preserves each item's basket coverage and each basket's number of distinct
items. For each one the script records whole milk's shared baskets with two named items and the
highest lift among neighbours that reach the shared-basket threshold.

Usage: python curveball.py <course CSV>
"""

import json
import random
import statistics

from common import csv_path, group_baskets, load_rows

SOURCE = "whole milk"
VEGETABLES = "other vegetables"
BREAD = "semi-finished bread"
MIN_SHARED = 20
SEEDS = (9101, 9102, 9103, 9104)
KEPT_PER_SEED = 100
BURN_IN_FACTOR = 30
GAP_FACTOR = 5

Matrix = dict[str, set[int]]


def item_columns(path: str) -> tuple[Matrix, list[int]]:
    """Return the basket ids of every item and the number of distinct items in each basket."""
    baskets = group_baskets(load_rows(path))
    keys = sorted(baskets)
    columns: Matrix = {}
    for index, key in enumerate(keys):
        for item in set(baskets[key]):
            columns.setdefault(item, set()).add(index)
    sizes = [len(set(baskets[key])) for key in keys]
    return columns, sizes


def summarise(matrix: Matrix, coverage: dict[str, int], basket_count: int) -> dict:
    """Measure the two named pairs and the best lift for the source item."""
    source = matrix[SOURCE]
    best_lift, best_item = 0.0, None
    for item in sorted(matrix):
        if item == SOURCE:
            continue
        shared = len(source & matrix[item])
        if shared >= MIN_SHARED:
            lift = shared * basket_count / (coverage[SOURCE] * coverage[item])
            if lift > best_lift:
                best_lift, best_item = lift, item
    return {
        "veg": len(source & matrix[VEGETABLES]),
        "sfb": len(source & matrix[BREAD]),
        "top_lift": best_lift,
        "top_item": best_item,
    }


def trade(matrix: Matrix, items: list[str], rng: random.Random) -> None:
    """Swap the baskets that only one of two random items holds, keeping both totals."""
    first, second = rng.sample(items, 2)
    only_first = matrix[first] - matrix[second]
    only_second = matrix[second] - matrix[first]
    if not only_first or not only_second:
        return
    pool = sorted(only_first | only_second)
    rng.shuffle(pool)
    shared = matrix[first] & matrix[second]
    matrix[first] = shared | set(pool[:len(only_first)])
    matrix[second] = shared | set(pool[len(only_first):])


def check_margins(matrix: Matrix, coverage: dict[str, int], sizes: list[int]) -> None:
    """Stop if a reshuffled matrix changed an item total or a basket size."""
    assert all(len(matrix[item]) == coverage[item] for item in matrix)
    totals = [0] * len(sizes)
    for baskets in matrix.values():
        for index in baskets:
            totals[index] += 1
    assert totals == sizes


def main() -> None:
    """Run the reshuffle for every seed and write the summary and raw samples."""
    original, sizes = item_columns(csv_path())
    items = sorted(original)
    coverage = {item: len(original[item]) for item in items}
    observed = summarise(original, coverage, len(sizes))
    burn_in = BURN_IN_FACTOR * len(items)
    gap = GAP_FACTOR * len(items)

    samples = []
    for seed in SEEDS:
        rng = random.Random(seed)
        matrix = {item: set(baskets) for item, baskets in original.items()}
        for _ in range(burn_in):
            trade(matrix, items, rng)
        for _ in range(KEPT_PER_SEED):
            for _ in range(gap):
                trade(matrix, items, rng)
            check_margins(matrix, coverage, sizes)
            samples.append(summarise(matrix, coverage, len(sizes)))

    bread = [sample["sfb"] for sample in samples]
    vegetables = [sample["veg"] for sample in samples]
    top_lift = [sample["top_lift"] for sample in samples]
    result = {
        "samples": len(samples),
        "seeds": SEEDS,
        "burn_in_trades": burn_in,
        "trades_between_samples": gap,
        "observed": observed,
        "veg_mean": round(statistics.mean(vegetables), 2),
        "sfb_mean": round(statistics.mean(bread), 2),
        "sfb_median": statistics.median(bread),
        "sfb_at_least_observed": sum(value >= observed["sfb"] for value in bread),
        "sfb_below_threshold": sum(value < MIN_SHARED for value in bread),
        "top_lift_median": round(statistics.median(top_lift), 3),
        "top_lift_at_least_observed": sum(value >= observed["top_lift"] for value in top_lift),
        "top_item_is_sfb": sum(sample["top_item"] == BREAD for sample in samples),
    }
    print(json.dumps(result, indent=1))
    output = {
        "result": result,
        "top_lift": [round(value, 4) for value in top_lift],
        "sfb": bread,
        "veg": vegetables,
    }
    with open("curveball.json", "w", encoding="utf-8") as handle:
        json.dump(output, handle)


if __name__ == "__main__":
    main()
