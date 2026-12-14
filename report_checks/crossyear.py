"""Cross-year retrieval of same-basket items: build on 2014, query with 2015 baskets.

Each 2015 basket with at least two distinct items gives one query per item. The other items
in the basket are the targets, and a query is a hit when any target is in the top-five list.

Usage: python crossyear.py <course CSV>
"""

import json
from collections import Counter
from collections.abc import Callable

from common import build_graph, csv_path, group_baskets, load_rows, neighbours

TRAIN_YEAR = 2014
TEST_YEAR = 2015
TOP_K = 5
MIN_SHARED = 20


class Recommender:
    """Candidate lists built from the training baskets only."""

    def __init__(self, train: dict) -> None:
        self.coverage, pairs = build_graph(train)
        self.basket_count = len(train)
        self.adjacency = neighbours(pairs)
        ranked = sorted(self.coverage.items(), key=lambda entry: (-entry[1], entry[0]))
        self.popular = [item for item, _ in ranked]

    def lift(self, source: str, target: str) -> float:
        """Return the lift of a pair seen in the training baskets."""
        shared = self.adjacency[source][target]
        return shared * self.basket_count / (self.coverage[source] * self.coverage[target])

    def by_count(self, source: str, minimum: int) -> list[str]:
        """Rank neighbours by shared baskets, then by name."""
        ranked = sorted(self.adjacency[source].items(), key=lambda entry: (-entry[1], entry[0]))
        return [item for item, shared in ranked if shared >= minimum][:TOP_K]

    def by_lift(self, source: str, minimum: int) -> list[str]:
        """Rank neighbours by lift, then by shared baskets, then by name."""
        ranked = sorted(
            self.adjacency[source].items(),
            key=lambda entry: (-self.lift(source, entry[0]), -entry[1], entry[0]),
        )
        return [item for item, shared in ranked if shared >= minimum][:TOP_K]

    def most_popular(self, source: str, length: int = TOP_K, skip: tuple | list = ()) -> list[str]:
        """Return the most frequent training items, excluding the source and listed items."""
        return [item for item in self.popular if item != source and item not in skip][:length]

    def filled(self, source: str, ranked: list[str]) -> list[str]:
        """Pad a short list to five items with popular items not already listed."""
        return ranked + self.most_popular(source, TOP_K - len(ranked), skip=ranked)


def strategies(model: Recommender) -> dict[str, Callable[[str], list[str]]]:
    """Name the seven candidate-generation strategies compared in the report."""
    return {
        "popular": model.most_popular,
        "count_min1": lambda item: model.by_count(item, 1),
        "count_min20": lambda item: model.by_count(item, MIN_SHARED),
        "popular_same_length": lambda item: model.most_popular(
            item, len(model.by_count(item, MIN_SHARED))
        ),
        "count_min20_fill": lambda item: model.filled(item, model.by_count(item, MIN_SHARED)),
        "lift_min20": lambda item: model.by_lift(item, MIN_SHARED),
        "lift_min20_fill": lambda item: model.filled(item, model.by_lift(item, MIN_SHARED)),
    }


def main() -> None:
    """Evaluate every strategy on the same queries and write the results."""
    baskets = group_baskets(load_rows(csv_path()))
    train = {key: items for key, items in baskets.items() if key[1].year == TRAIN_YEAR}
    test = {key: items for key, items in baskets.items() if key[1].year == TEST_YEAR}
    rules = strategies(Recommender(train))

    cache: dict[str, dict[str, list[str]]] = {name: {} for name in rules}
    totals = {name: {"nonempty": 0, "hits": 0, "items": set()} for name in rules}
    extra: Counter[str] = Counter()
    queries = singletons = 0
    for items in test.values():
        distinct = sorted(set(items))
        if len(distinct) < 2:
            singletons += 1
            continue
        for source in distinct:
            queries += 1
            targets = set(distinct) - {source}
            lists = {}
            for name, rule in rules.items():
                if source not in cache[name]:
                    cache[name][source] = rule(source)
                lists[name] = cache[name][source]
                if lists[name]:
                    totals[name]["nonempty"] += 1
                    totals[name]["items"].update(lists[name])
                    totals[name]["hits"] += bool(targets & set(lists[name]))
            popular_hit = bool(targets & set(lists["popular"]))
            if not lists["count_min20"]:
                extra["empty_min20"] += 1
                extra["empty_min20_popular_hits"] += popular_hit
            if len(lists["count_min20"]) == TOP_K:
                extra["full5"] += 1
                extra["full5_popular_hits"] += popular_hit
                extra["full5_count_hits"] += bool(targets & set(lists["count_min20"]))

    summary = {
        name: {
            "nonempty": total["nonempty"],
            "hits": total["hits"],
            "rate": round(100 * total["hits"] / queries, 2),
            "items": len(total["items"]),
        }
        for name, total in totals.items()
    }
    output = {
        "train_baskets": len(train),
        "test_baskets": len(test),
        "singletons": singletons,
        "queries": queries,
        "strategies": summary,
        "extra": dict(extra),
    }
    print(json.dumps(output, indent=1))
    with open("crossyear.json", "w", encoding="utf-8") as handle:
        json.dump(output, handle, indent=1)


if __name__ == "__main__":
    main()
