"""Graph invariants and independently calculated recommendation outputs."""

import unittest

from backend.exceptions import ResourceLimitError, ValidationError
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService


class ItemGraphTests(unittest.TestCase):
    def setUp(self):
        self.baskets = [["milk", "bread"], ["milk", "bread", "eggs"], ["milk"], ["tea"]]

    def test_weights_are_symmetric_and_isolated_vertices_survive(self):
        graph = ItemCooccurrenceGraph()
        graph.build(self.baskets)
        self.assertEqual(graph.node_count, 4)
        self.assertEqual(graph.edge_count, 3)
        self.assertEqual(graph.pair_operations, 4)
        self.assertEqual(graph.neighbours("milk"), {"bread": 2, "eggs": 1})
        self.assertEqual(graph.neighbours("bread")["milk"], 2)
        self.assertEqual(graph.neighbours("tea"), {})
        self.assertIn("tea", graph.adjacency)
        self.assertEqual(graph.neighbours("unknown"), {})
        neighbours = graph.neighbours("milk")
        neighbours["bread"] = 99
        self.assertEqual(graph.neighbours("milk")["bread"], 2)

    def test_duplicate_observations_do_not_change_edges_or_recommendations(self):
        original = ItemCooccurrenceGraph()
        duplicate = ItemCooccurrenceGraph()
        original.build(self.baskets)
        duplicate.build([[*basket, *basket] for basket in self.baskets])
        self.assertEqual(original.adjacency, duplicate.adjacency)
        self.assertEqual(
            RecommendationService(original).recommend("milk"),
            RecommendationService(duplicate).recommend("milk"),
        )

    def test_recommendations_and_pairs_are_hand_calculated(self):
        graph = ItemCooccurrenceGraph()
        graph.build(self.baskets)
        recommendations = RecommendationService(graph)
        self.assertEqual(recommendations.recommend("milk"), [
            {"item": "bread", "cooccurrence": 2}, {"item": "eggs", "cooccurrence": 1}
        ])
        self.assertEqual(recommendations.common_pairs(), [
            {"item_a": "bread", "item_b": "milk", "baskets": 2},
            {"item_a": "bread", "item_b": "eggs", "baskets": 1},
            {"item_a": "eggs", "item_b": "milk", "baskets": 1},
        ])
        self.assertEqual(recommendations.recommend("unknown"), [])
        for invalid in [0, -1, 51, True, "5", 2.5]:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                recommendations.recommend("milk", invalid)

    def test_budget_fails_without_partial_or_stale_graph(self):
        graph = ItemCooccurrenceGraph(max_pair_operations=2)
        graph.build([["a", "b"]])
        with self.assertRaises(ResourceLimitError):
            graph.build([["a", "b", "c"]])
        self.assertEqual(graph.adjacency, {})
        self.assertEqual(graph.pair_operations, 0)

    def test_rebuild_replaces_old_graph_and_empty_input_is_valid(self):
        graph = ItemCooccurrenceGraph()
        graph.build(self.baskets)
        graph.build([["coffee"]])
        self.assertEqual(graph.adjacency, {"coffee": {}})
        graph.build([])
        self.assertEqual((graph.node_count, graph.edge_count), (0, 0))
