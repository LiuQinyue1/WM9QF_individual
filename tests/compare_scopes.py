"""Compare same-day associations with items ever bought by the same member."""

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService
from data_processing.cleaner import DataCleaner
from data_processing.loader import DataLoader


def load_records(dataset):
    """Use the same strict validation and default duplicate policy as the web import."""
    with dataset.open("rb") as stream:
        raw = DataLoader().load(stream)
    cleaned = DataCleaner().clean(raw)
    if cleaned.rejected or not cleaned.records:
        raise ValueError("Expected nonempty, fully valid course data.")
    return cleaned


def build_graph(groups):
    graph = ItemCooccurrenceGraph()
    graph.build(groups)
    return graph


def profile(groups):
    """Recalculate the denominator, item frequencies and lift at the selected unit."""
    graph = build_graph(groups)
    service = RecommendationService(graph)
    sizes = [len(items) for items in groups]
    edges = []
    for left, right, weight in graph.edges():
        lift = weight * graph.basket_count / (graph.item_baskets(left) * graph.item_baskets(right))
        edges.append({
            "item_a": left, "item_b": right, "groups": weight, "lift": lift,
        })
    strongest = sorted(
        edges, key=lambda p: (-p["groups"], p["item_a"], p["item_b"])
    )[:10]
    expected = [(r["item_a"], r["item_b"], r["groups"]) for r in strongest]
    actual = [(p["item_a"], p["item_b"], p["baskets"]) for p in service.common_pairs()]
    if expected != actual:
        raise AssertionError("Count ranking disagrees with full sorting.")
    thresholds = []
    for minimum in (1, 10, 20, 30, 50):
        eligible = [edge for edge in edges if edge["groups"] >= minimum]
        positive = [edge for edge in eligible if edge["lift"] > 1]
        thresholds.append({
            "minimum_shared_groups": minimum, "eligible_pairs": len(eligible),
            "above_baseline": len(positive),
        })
    hubs = sorted(graph.adjacency, key=lambda item: (-graph.weighted_degree(item), item))
    stats = {
        "groups": graph.basket_count,
        "distinct_items_per_group": {
            "mean": statistics.mean(sizes), "median": statistics.median(sizes),
            "minimum": min(sizes), "maximum": max(sizes),
            "histogram": dict(sorted(Counter(sizes).items())),
        },
        "nodes": graph.node_count, "edges": graph.edge_count,
        "pair_contributions": graph.pair_operations,
        "top_weighted_degrees": {item: graph.weighted_degree(item) for item in hubs[:5]},
        "thresholds": thresholds,
        "top_ten_by_count": strongest,
        "top_ten_above_baseline_at_30": [
            {"item_a": r["item_a"], "item_b": r["item_b"], "groups": r["baskets"], "lift": r["lift"]}
            for r in service.network_edges(30, 10)
        ],
    }
    if graph.item_baskets("whole milk"):
        stats["whole_milk_top_five_at_20"] = {
            rank: [
                {"item": r["item"], "groups": r["cooccurrence"],
                 "confidence": r["confidence"], "lift": r["lift"]}
                for r in service.associations("whole milk", 5, 20, rank)
            ]
            for rank in ("count", "lift")
        }
    return stats, {(p["item_a"], p["item_b"]): p for p in edges}


def compare(dataset):
    cleaned = load_records(dataset)
    daily, members = defaultdict(set), defaultdict(set)
    for record in cleaned.records:
        daily[record.member_number, record.transaction_date].add(record.item_description)
        members[record.member_number].add(record.item_description)
    day, day_edges = profile(daily.values())
    member, member_edges = profile(members.values())
    shared = [key for key in day_edges if day_edges[key]["groups"] >= 20]
    positive = [key for key in shared if day_edges[key]["lift"] > 1]
    agreement = [key for key in positive if member_edges[key]["lift"] > 1]
    focus = [("other vegetables", "whole milk"), ("curd", "sausage"),
             ("brown bread", "canned beer"), ("frozen vegetables", "sausage")]
    return {
        "cleaning": cleaned.summary,
        "duplicate_rows_beyond_first": len(cleaned.records) - sum(map(len, daily.values())),
        "unit": "One presence per distinct item in each member-day or entire member history.",
        "member_day": day, "member_history": member,
        "sensitivity": {
            "rule": "Select pairs with at least 20 member-days, then compare both lifts on these same pairs.",
            "eligible": len(shared),
            "daily_lift_above_one": len(positive),
            "both_lifts_above_one": len(agreement),
            "history_lift_above_one": sum(member_edges[k]["lift"] > 1 for k in shared),
            "examples": [
                {"member_day": day_edges[k], "member_history": member_edges[k]}
                for k in focus if k in day_edges
            ],
        },
        "interpretation": (
            "Member histories can link purchases on different dates. A rise in history lift "
            "need not imply same-day demand. Neither measure establishes causality."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or args.output.resolve() == args.dataset.resolve():
        parser.error("Choose a separate JSON output path.")
    report = compare(args.dataset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["sensitivity"], indent=2))
