"""Recompute the dataset figures quoted in the report directly from the course CSV.

The script does not import the application. It covers the join without DISTINCT (Table 1),
the threshold sensitivity (Table E2), the two-year comparison (Table E3) and the two chance
baselines (Table G1), plus the totals and rates quoted in sections 4 to 6.

Usage: python dataset_checks.py <course CSV>
"""

import json
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations

from common import build_graph, csv_path, group_baskets, load_rows, neighbours

SOURCE = "whole milk"
VEGETABLES = "other vegetables"
BREAD = "semi-finished bread"
MIN_SHARED = 20
THRESHOLDS = (1, 10, 20, 30, 50)
LARGE_BASKET = 5


def join_without_distinct(baskets: dict, pairs: Counter) -> dict:
    """Count pairs as a self-join on raw rows would, then compare with de-duplicated counts."""
    raw: Counter = Counter()
    for items in baskets.values():
        rows = Counter(items)
        for left, right in combinations(sorted(rows), 2):
            raw[(left, right)] += rows[left] * rows[right]
    return {
        "raw_total": sum(raw.values()),
        "dedup_total": sum(pairs.values()),
        "raw_milk_vegetables": raw[(VEGETABLES, SOURCE)],
        "dedup_milk_vegetables": pairs[(VEGETABLES, SOURCE)],
        "raw_pairs_at_threshold": sum(count >= MIN_SHARED for count in raw.values()),
        "dedup_pairs_at_threshold": sum(count >= MIN_SHARED for count in pairs.values()),
        "edges": len(raw),
        "inflated_edges": sum(raw[pair] > pairs[pair] for pair in raw),
        "wrongly_pass_threshold": sum(
            raw[pair] >= MIN_SHARED > pairs[pair] for pair in raw
        ),
    }


def threshold_row(minimum: int, coverage: Counter, pairs: Counter, basket_count: int) -> dict:
    """Describe what every source item can return at one shared-basket threshold."""
    adjacency = neighbours(pairs)

    def lift(left: str, right: str) -> float:
        return adjacency[left][right] * basket_count / (coverage[left] * coverage[right])

    eligible = [pair for pair, count in pairs.items() if count >= minimum]
    row = {
        "minimum": minimum,
        "pairs": len(eligible),
        "pairs_above_one": sum(lift(left, right) > 1 for left, right in eligible),
        "sources_without_candidates": 0,
        "sources_with_candidates": 0,
        "sources_returning_five": 0,
        "sources_five_above_one": 0,
        "sources_milk_first_by_count": 0,
        "sources_at_most_five": 0,
    }
    for source in sorted(coverage):
        candidates = [(item, n) for item, n in adjacency[source].items() if n >= minimum]
        if not candidates:
            row["sources_without_candidates"] += 1
        else:
            row["sources_with_candidates"] += 1
            first = min(candidates, key=lambda entry: (-entry[1], entry[0]))[0]
            row["sources_milk_first_by_count"] += first == SOURCE
        row["sources_at_most_five"] += len(candidates) <= 5
        if len(candidates) >= 5:
            row["sources_returning_five"] += 1
            ranked = sorted(
                candidates, key=lambda entry: (-lift(source, entry[0]), -entry[1], entry[0])
            )
            row["sources_five_above_one"] += all(lift(source, item) > 1 for item, _ in ranked[:5])
    return row


def whole_milk(coverage: Counter, pairs: Counter, basket_count: int) -> dict:
    """Rank whole milk's neighbours by count and by lift at the default threshold."""
    adjacency = neighbours(pairs)

    def lift(item: str) -> float:
        return adjacency[SOURCE][item] * basket_count / (coverage[SOURCE] * coverage[item])

    candidates = [(item, n) for item, n in adjacency[SOURCE].items() if n >= MIN_SHARED]
    by_lift = sorted(candidates, key=lambda entry: (-lift(entry[0]), -entry[1], entry[0]))
    by_count = [item for item, _ in sorted(candidates, key=lambda entry: (-entry[1], entry[0]))]
    return {
        "candidates": len(candidates),
        "candidates_above_one": sum(lift(item) > 1 for item, _ in candidates),
        "top_five_by_lift": [(item, n, round(lift(item), 3)) for item, n in by_lift[:5]],
        "count_rank_of_lift_leader": by_count.index(by_lift[0][0]) + 1,
        "vegetables_rate_percent": round(100 * coverage[VEGETABLES] / basket_count, 3),
        "vegetables_rate_with_milk_percent": round(
            100 * adjacency[SOURCE][VEGETABLES] / coverage[SOURCE], 3
        ),
        "bread_rate_percent": round(100 * coverage[BREAD] / basket_count, 3),
        "bread_rate_with_milk_percent": round(100 * adjacency[SOURCE][BREAD] / coverage[SOURCE], 3),
    }


def yearly(baskets: dict) -> dict:
    """Compare baskets, large baskets and pair work between the two years."""
    result = {}
    months: Counter = Counter((day.year, day.month) for _, day in baskets)
    for year in sorted({day.year for _, day in baskets}):
        sizes = [len(set(items)) for (_, day), items in baskets.items() if day.year == year]
        large = [size for size in sizes if size >= LARGE_BASKET]
        result[str(year)] = {
            "baskets": len(sizes),
            "large_baskets": len(large),
            "pairs": sum(size * (size - 1) // 2 for size in sizes),
            "pairs_from_large_baskets": sum(size * (size - 1) // 2 for size in large),
            "single_item_baskets": sum(size == 1 for size in sizes),
            "days": len({day for _, day in baskets if day.year == year}),
            "baskets_by_month": [months[(year, month)] for month in range(1, 13)],
        }
    return result


def members(rows: list, baskets: dict) -> dict:
    """Summarise member activity and repeat purchases."""
    days = Counter(member for member, _ in baskets)
    most = max(days.values())
    item_days: dict = defaultdict(lambda: defaultdict(set))
    for member, day, item in rows:
        item_days[member][item].add(day)
    shared = {
        member for (member, _), items in baskets.items() if SOURCE in items and VEGETABLES in items
    }
    return {
        "members": len(days),
        "most_shopping_days": most,
        "members_with_most_days": sorted(member for member, n in days.items() if n == most),
        "repeat_purchase_members": sum(
            any(len(dates) > 1 for dates in per_item.values()) for per_item in item_days.values()
        ),
        "members_behind_milk_vegetable_baskets": len(shared),
        "example_basket_rows": dict(Counter(baskets[("1994", date(2015, 3, 11))])),
    }


def chance_baselines(baskets: dict, coverage: Counter, pairs: Counter) -> dict:
    """Compare the independence expectation with the configuration-model approximation."""
    basket_count = len(baskets)
    incidences = sum(len(set(items)) for items in baskets.values())
    pair_total = sum(pairs.values())

    def configuration(left: str, right: str) -> float:
        return 2 * pair_total * coverage[left] * coverage[right] / incidences**2

    def independent(left: str, right: str) -> float:
        return coverage[left] * coverage[right] / basket_count

    adjacency = neighbours(pairs)
    top_ten = sorted(pairs.items(), key=lambda entry: (-entry[1], entry[0]))[:10]
    eligible = [(pair, count) for pair, count in pairs.items() if count >= MIN_SHARED]
    return {
        "incidences": incidences,
        "pair_total": pair_total,
        "ratio_to_lift": round(incidences**2 / (2 * pair_total * basket_count), 4),
        "milk_pairs": {
            item: {
                "observed": adjacency[SOURCE][item],
                "independent": round(independent(SOURCE, item), 2),
                "configuration": round(configuration(SOURCE, item), 2),
            }
            for item in (VEGETABLES, BREAD)
        },
        "top_ten_above_configuration": sum(count > configuration(*pair) for pair, count in top_ten),
        "eligible_above_independent": sum(count > independent(*pair) for pair, count in eligible),
        "eligible_above_configuration": sum(
            count > configuration(*pair) for pair, count in eligible
        ),
    }


def main() -> None:
    """Print every check as one JSON document and save it next to the script."""
    rows = load_rows(csv_path())
    baskets = group_baskets(rows)
    coverage, pairs = build_graph(baskets)
    report = {
        "totals": {
            "rows": len(rows),
            "baskets": len(baskets),
            "items": len(coverage),
            "edges": len(pairs),
            "pair_total": sum(pairs.values()),
            "items_in_one_basket": sorted(item for item, n in coverage.items() if n == 1),
        },
        "join_without_distinct": join_without_distinct(baskets, pairs),
        "thresholds": [threshold_row(t, coverage, pairs, len(baskets)) for t in THRESHOLDS],
        "whole_milk": whole_milk(coverage, pairs, len(baskets)),
        "years": yearly(baskets),
        "members": members(rows, baskets),
        "chance_baselines": chance_baselines(baskets, coverage, pairs),
    }
    print(json.dumps(report, indent=1))
    with open("dataset_checks.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)


if __name__ == "__main__":
    main()
