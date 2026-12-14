"""Independently checked directional rates and co-occurrence constraints."""

import unittest
from random import Random

from backend.exceptions import ResourceLimitError, ValidationError
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService


class AssociationTests(unittest.TestCase):
    def setUp(self):
        self.graph = ItemCooccurrenceGraph()
        self.graph.build([
            ["milk", "bread", "milk"],
            ["bread", "milk", "bread"],
            ["milk", "jam"],
            ["bread"],
            ["bread"],
            ["coffee"],
            [],
        ])
        self.service = RecommendationService(self.graph)

    def test_rates_use_all_nonempty_baskets_and_count_presence_once(self):
        self.assertEqual(self.graph.basket_count, 6)
        rule = self.service.associations("milk")[0]
        self.assertEqual(rule["item"], "bread")
        self.assertEqual(rule["cooccurrence"], 2)
        self.assertEqual(rule["total_baskets"], 6)
        self.assertEqual(rule["source_baskets"], 3)
        self.assertEqual(rule["target_baskets"], 4)
        self.assertAlmostEqual(rule["support"], 2 / 6)
        self.assertAlmostEqual(rule["confidence"], 2 / 3)
        self.assertAlmostEqual(rule["baseline_rate"], 4 / 6)
        self.assertAlmostEqual(rule["lift"], 1.0)
        self.assertAlmostEqual(rule["support_pct"], 100 / 3)
        self.assertAlmostEqual(rule["confidence_pct"], 200 / 3)
        self.assertAlmostEqual(rule["baseline_pct"], 200 / 3)

    def test_reversing_a_rule_changes_confidence_but_not_support_or_lift(self):
        forward = self.service.associations("milk")[0]
        reverse = self.service.associations("bread")[0]
        self.assertEqual(reverse["confidence"], 0.5)
        self.assertNotEqual(forward["confidence"], reverse["confidence"])
        self.assertEqual(forward["support"], reverse["support"])
        self.assertEqual(forward["lift"], reverse["lift"])

    def test_threshold_is_inclusive_and_does_not_change_the_population(self):
        all_rules = self.service.associations("milk")
        self.assertEqual([row["item"] for row in all_rules], ["bread", "jam"])
        self.assertEqual(all_rules[1]["lift"], 2.0)
        self.assertEqual(self.service.associations("milk", top_k=1), all_rules[:1])
        self.assertEqual(self.service.associations("milk", min_shared_baskets=2), all_rules[:1])
        self.assertEqual(self.service.associations("milk", min_shared_baskets=3), [])
        self.assertEqual(self.service.associations("coffee"), [])
        self.assertEqual(self.service.associations("unknown"), [])
        for value in [True, 0, -1, 1.5, "2", None]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.service.associations("milk", min_shared_baskets=value)

    def test_failed_rebuild_clears_both_populations_and_edges(self):
        graph = ItemCooccurrenceGraph(max_pair_operations=1)
        graph.build([["milk", "bread"], ["milk"]])
        with self.assertRaises(ResourceLimitError):
            graph.build([["milk", "bread", "jam"]])
        self.assertEqual(graph.basket_count, 0)
        self.assertEqual(graph.item_baskets("milk"), 0)
        self.assertEqual(RecommendationService(graph).associations("milk"), [])

    def test_a_frequent_pair_can_have_below_average_confidence(self):
        self.graph.build([
            ["a", "b"], ["a", "b"], ["a"], ["a"], ["b"], ["b"], ["b"], ["c"]
        ])
        rule = self.service.associations("a")[0]
        self.assertEqual(rule["confidence"], 0.5)
        self.assertEqual(rule["baseline_rate"], 0.625)
        self.assertEqual(rule["lift"], 0.8)
        self.graph.build([])
        self.assertEqual(self.graph.basket_count, 0)
        self.assertEqual(self.service.associations("a"), [])

    def test_lift_displaces_a_popular_but_below_baseline_item_before_top_k(self):
        self.graph.build([
            ["a", "b"], ["a", "b"], ["a", "c"], ["a"],
            ["b"], ["b"], ["b"], ["b"], ["d"], ["d"],
        ])
        by_count = self.service.associations("a", top_k=1, rank_by="count")
        self.assertEqual(by_count[0]["item"], "b")
        self.assertLess(by_count[0]["lift"], 1)
        self.assertEqual(self.service.associations("a", 1, rank_by="confidence"), by_count)
        by_lift = self.service.associations("a", top_k=1, rank_by="lift")
        self.assertEqual(by_lift[0]["item"], "c")
        self.assertEqual(by_lift[0]["lift"], 2.5)
        self.assertEqual(self.service.associations("a", 1, 2, "lift"), by_count)
        self.assertEqual(self.service.network_edges(1), [
            {"item_a": "a", "item_b": "c", "baskets": 1, "lift": 2.5},
        ])

    def test_equal_lift_prefers_more_observations_then_name(self):
        self.graph.build([["a", "z"], ["a", "z"], ["a", "c"], ["a", "b"], ["x"]])
        rows = self.service.associations("a", rank_by="lift")
        self.assertEqual([row["item"] for row in rows], ["z", "b", "c"])
        self.assertEqual([row["lift"] for row in rows], [1.25] * 3)
        self.assertEqual([p["item_b"] for p in self.service.network_edges(1, 2)], ["z", "b"])
        self.assertEqual(self.service.network_edges(), [])

    def test_degree_counts_each_neighbour_per_basket_and_edges_are_unique(self):
        self.graph.build([["a", "a", "b", "c"], ["b", "a"], ["a"], ["d"]])
        self.assertEqual(sorted(self.graph.edges()), [
            ("a", "b", 2), ("a", "c", 1), ("b", "c", 1),
        ])
        self.assertEqual(self.graph.weighted_degree("a"), 3)
        self.assertEqual(self.graph.weighted_degree("d"), 0)
        self.assertEqual(self.graph.weighted_degree("unknown"), 0)
        total = sum(self.graph.weighted_degree(item) for item in self.graph.adjacency)
        self.assertEqual(total, 2 * self.graph.pair_operations)

    def test_network_excludes_exact_independence(self):
        self.assertEqual(self.service.network_edges(1), [
            {"item_a": "jam", "item_b": "milk", "baskets": 1, "lift": 2.0},
        ])
        self.assertEqual(self.service.network_edges(2), [])

    def test_invalid_ranking_and_network_limits_are_rejected_even_for_unknown_items(self):
        for bad in ("", "popular", True, 1, None, []):
            with self.subTest(rank=bad), self.assertRaises(ValidationError):
                self.service.associations("unknown", rank_by=bad)
        for minimum, k in ((0, 10), (-1, 5), (True, 1), (20, 0), (1, 51)):
            with self.subTest(minimum=minimum, k=k), self.assertRaises(ValidationError):
                self.service.network_edges(minimum, k)

    def test_heap_matches_independent_sort_from_distinct_baskets(self):
        rng = Random(734)
        labels = [str(i) for i in range(26)]
        groups = [set(rng.sample(labels, rng.randint(1, 6))) for _ in range(300)]
        self.graph.build(groups)
        source = "9"
        source_groups = [group for group in groups if source in group]
        for ranking in ("count", "confidence", "lift"):
            candidates = []
            for name in labels:
                count = sum(name in g for g in source_groups)
                if name == source or count < 2:
                    continue
                score = {
                    "count": count,
                    "confidence": count / len(source_groups),
                    "lift": count * len(groups) / (len(source_groups) * sum(name in g for g in groups)),
                }[ranking]
                candidates.append((-score, -count, name))
            for k in (1, 3, 5, 10, 50):
                actual = self.service.recommend(source, k, 2, ranking)
                expected = [{"item": name, "cooccurrence": -neg_count}
                            for _, neg_count, name in sorted(candidates)[:k]]
                self.assertEqual(actual, expected)
