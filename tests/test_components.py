"""Component membership and layout depend on the chosen edge set."""

import unittest

from backend.services.item_graph import ItemCooccurrenceGraph, components_from_edges
from backend.services.recommendation import RecommendationService
from frontend.network import layout_network


class ComponentTests(unittest.TestCase):
    def test_empty_graph_and_singletons(self):
        graph = ItemCooccurrenceGraph()
        self.assertEqual(list(graph.components()), [])
        self.assertEqual(list(components_from_edges([])), [])
        self.assertEqual(layout_network([], graph.weighted_degree), {})
        graph.build([["tea", "tea"], ["oats"], ["tea"]])
        self.assertEqual(list(graph.components()), [("tea",), ("oats",)])

    def test_ranked_edges_set_breadth_first_order_even_with_cycles(self):
        # The second edge starts another component before the first one is complete.
        pairs = [("z", "y"), ("m", "n"), ("y", "a"), ("z", "b"), ("b", "a"), ("y", "z")]
        self.assertEqual(
            list(components_from_edges(iter(pairs))), [("z", "y", "b", "a"), ("m", "n")]
        )

    def test_hidden_bridge_splits_the_display_but_preserves_the_full_graph(self):
        graph = ItemCooccurrenceGraph()
        graph.build([["a", "b"], ["a", "b"], ["b", "c"], ["c", "d"], ["c", "d"], ["tea"]])
        full = [("a", "b", "c", "d"), ("tea",)]
        self.assertEqual(list(graph.components()), full)
        visible = RecommendationService(graph).network_edges(min_shared_baskets=2)
        pairs = [(edge["item_a"], edge["item_b"]) for edge in visible]
        self.assertEqual(list(components_from_edges(pairs)), [("a", "b"), ("c", "d")])

        drawing = layout_network(visible, graph.weighted_degree)
        self.assertEqual(
            [(n["name"], n["y"], n["degree"], n["radius"]) for n in drawing["nodes"]],
            [("a", 39, 2, 7.08), ("b", 64, 3, 8.0), ("c", 98, 3, 8.0), ("d", 123, 2, 7.08)],
        )
        self.assertEqual(
            [(arc["y1"], arc["y2"]) for arc in drawing["arcs"]], [(39, 64), (98, 123)]
        )
        self.assertEqual(drawing["height"], 152)
        self.assertEqual(graph.neighbours("b"), {"a": 2, "c": 1})
        self.assertEqual(list(graph.components()), full)
