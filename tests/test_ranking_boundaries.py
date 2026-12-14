"""Check the boundaries of graph construction and ranked selection."""

import unittest
from datetime import date

from backend.domain import BasketRecord
from backend.exceptions import ResourceLimitError, ValidationError
from backend.services.analytics import BasketAnalytics
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService


class PairBudgetTests(unittest.TestCase):
    def test_pair_budget_requires_a_nonnegative_integer(self):
        for budget in (-1, True, False, 1.5, "2", None):
            with self.subTest(budget=budget), self.assertRaises(ValidationError):
                ItemCooccurrenceGraph(max_pair_operations=budget)

    def test_zero_budget_accepts_singletons_but_rejects_the_first_pair(self):
        graph = ItemCooccurrenceGraph(max_pair_operations=0)
        graph.build([[], ["tea", "tea"], ["milk"]])
        self.assertEqual(graph.adjacency, {"tea": {}, "milk": {}})
        self.assertEqual((graph.basket_count, graph.pair_operations), (2, 0))
        with self.assertRaises(ResourceLimitError):
            graph.build([["tea", "milk"]])

    def test_budget_counts_repeated_pair_contributions_across_baskets(self):
        # Three pairs in the first basket and one more in the second.
        baskets = [("a", "a", "b", "c"), ("a", "b")]
        graph = ItemCooccurrenceGraph(max_pair_operations=4)
        graph.build(iter(baskets))
        self.assertEqual((graph.pair_operations, graph.edge_count), (4, 3))
        self.assertEqual(graph.neighbours("a"), {"b": 2, "c": 1})
        with self.assertRaises(ResourceLimitError):
            graph.build([*baskets, ("b", "c")])
        self.assertEqual(graph.adjacency, {})
        self.assertEqual(graph.basket_count, 0)

    def test_invalid_item_leaves_neither_old_nor_partial_results(self):
        graph = ItemCooccurrenceGraph()
        for bad in ("", 7, None):
            with self.subTest(item=bad):
                graph.build([["tea", "milk"]])
                with self.assertRaises(ValidationError):
                    graph.build([["jam", "bread"], ["milk", bad]])
                self.assertEqual(graph.adjacency, {})
                self.assertEqual(graph.item_baskets("tea"), 0)
                self.assertEqual(graph.item_baskets("jam"), 0)
                self.assertEqual((graph.basket_count, graph.pair_operations), (0, 0))


class RankingBoundaryTests(unittest.TestCase):
    def test_item_ranking_uses_record_count_only_to_break_basket_ties(self):
        # Jam has the most rows but appears in just one basket.
        records = [
            BasketRecord(member, date(2026, 1, 1), item)
            for member, items in [
                ("01", ("jam", "jam", "jam", "jam", "tea", "tea", "bread")),
                ("02", ("tea", "bread")),
            ]
            for item in items
        ]
        analysis = BasketAnalytics().analyse(records)
        self.assertEqual([r["item"] for r in analysis["item_frequency"]], ["tea", "bread", "jam"])
        self.assertEqual([r["item"] for r in analysis["least_items"]], ["jam", "bread", "tea"])

    def test_ties_at_the_maximum_top_k_use_names_instead_of_input_order(self):
        names = [f"item-{i:02}" for i in range(51)]
        graph = ItemCooccurrenceGraph()
        graph.build(("anchor", name) for name in reversed(names))
        service = RecommendationService(graph)
        for k in (1, 2, 49, 50):
            with self.subTest(k=k):
                ranked = service.recommend("anchor", top_k=k, rank_by="lift")
                self.assertEqual([row["item"] for row in ranked], names[:k])
                pairs = service.common_pairs(top_k=k)
                self.assertEqual([row["item_b"] for row in pairs], names[:k])
        for k in (0, 51):
            with self.subTest(k=k), self.assertRaises(ValidationError):
                service.common_pairs(top_k=k)

    def test_network_default_excludes_19_and_ranks_20_ahead_of_21_by_lift(self):
        # Each item occurs only with its partner. Across 60 baskets, lift is
        # 60 / shared, so the highest lift belongs to the ineligible pair.
        graph = ItemCooccurrenceGraph()
        graph.build([("a", "b")] * 19 + [("c", "d")] * 20 + [("e", "f")] * 21)
        service = RecommendationService(graph)
        self.assertEqual(
            service.network_edges(),
            [
                {"item_a": "c", "item_b": "d", "baskets": 20, "lift": 3.0},
                {"item_a": "e", "item_b": "f", "baskets": 21, "lift": 60 / 21},
            ],
        )
        self.assertEqual(
            service.network_edges(top_k=1),
            [{"item_a": "c", "item_b": "d", "baskets": 20, "lift": 3.0}],
        )
