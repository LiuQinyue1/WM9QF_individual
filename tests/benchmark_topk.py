"""Compare bounded heap selection and complete sorting on one real basket graph."""

import argparse
import json
import platform
import statistics
import sys
from collections import defaultdict
from heapq import nsmallest
from pathlib import Path
from timeit import timeit
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.services import recommendation
from tests.compare_scopes import build_graph, load_records


def full_sort(k, candidates, *, key):
    """Use the exact application tie-breaks with a full-sort selection step."""
    return sorted(candidates, key=key)[:k]


def measure(workload, repeats=7, loops=10):
    """Change only the selection primitive, outside the timed region."""
    strategies = (("heap", nsmallest), ("full_sort", full_sort))
    samples = {"heap": [], "full_sort": []}
    reference = workload()
    for round_no in range(repeats):
        for name, selector in strategies[::1 if round_no % 2 == 0 else -1]:
            with patch.object(recommendation, "nsmallest", selector):
                if workload() != reference:
                    raise AssertionError("The strategies returned different results.")
                milliseconds = 1000 * timeit(workload, number=loops) / loops
                samples[name].append(round(milliseconds, 6))
    return {
        "outputs_match": True,
        "workloads_per_trial": loops,
        "milliseconds_per_workload": samples,
        "median_ms": {name: statistics.median(times) for name, times in samples.items()},
    }


def benchmark(dataset):
    cleaned = load_records(dataset)
    groups = defaultdict(set)
    for row in cleaned.records:
        groups[row.member_number, row.transaction_date].add(row.item_description)
    graph = build_graph(groups.values())
    service = recommendation.RecommendationService(graph)
    items = sorted(graph.adjacency)
    return {
        "python": platform.python_version(),
        "platform": platform.system(),
        "source_sha256": cleaned.summary["source_hash"],
        "graph": {"items": len(items), "edges": graph.edge_count, "baskets": graph.basket_count},
        "method": (
            "Alternate heap and full-sort order. Compare exact ordered outputs before timing. "
            "Both use the same application code, candidate stream and tie-breaks."
        ),
        "excluded": "CSV input, cleaning, graph construction, SQL, HTTP and page rendering",
        "all_sources_lift_k5_min20": measure(
            lambda: [service.recommend(item, 5, 20, "lift") for item in items]
        ),
        "all_sources_lift_k5_min1": measure(
            lambda: [service.recommend(item, 5, 1, "lift") for item in items]
        ),
        "most_common_pairs_k10": measure(lambda: service.common_pairs(10)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or args.output.resolve() == args.dataset.resolve():
        parser.error("Choose a separate JSON output path.")
    report = benchmark(args.dataset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, run in report.items():
        if isinstance(run, dict) and "median_ms" in run:
            print(name, run["median_ms"])
