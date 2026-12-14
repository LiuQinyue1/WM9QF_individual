"""Check the network, choice of ranking and data revision together."""

from datetime import date
from unittest.mock import patch
from xml.etree import ElementTree

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.template.loader import render_to_string
from django.test import TransactionTestCase

from backend.config import CONFIG
from backend.domain import BasketRecord
from backend.services.item_graph import ItemCooccurrenceGraph
from database.basket_repository import BasketRepository
from frontend.network import layout_network


class NetworkViewTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("analyst"))
        self.repo = BasketRepository()
        for day, items in enumerate([
            ("a", "popular", "rare"), ("a", "popular"), ("a",),
            ("popular",), ("popular",), ("popular",),
        ], 1):
            for name in items:
                self.repo.add(BasketRecord("102", date(2015, 4, day), name))

    def view(self, **params):
        result = self.client.get("/analytics/", {"item": "a", "min_shared_baskets": 1, **params})
        self.assertEqual(result.status_code, 200)
        return result

    def test_lift_default_and_explicit_count_include_their_denominators(self):
        default = self.client.get("/analytics/", {"item": "a"})
        self.assertEqual(default.context["minimum"], 20)
        self.assertEqual(default.context["recommendations"], [])
        self.assertEqual(default.context["network"], {})
        lift = self.view()
        self.assertEqual(lift.context["recommendations"][0]["item"], "rare")
        self.assertEqual(lift.context["source_degree"], 3)
        for rank in ("count", "confidence"):
            row = self.view(rank_by=rank).context["recommendations"][0]
            self.assertEqual((row["item"], row["total_baskets"]), ("popular", 6))
            self.assertLess(row["lift"], 1)
        self.assertEqual(self.client.get("/analytics/", {"rank_by": "price"}).status_code, 400)

    def test_hidden_fields_and_baseline_follow_size_and_frequency(self):
        page = self.view(item_description="a", item_exact="on", min_basket_size=1,
                         max_basket_size=2, min_item_frequency=2)
        self.assertEqual(page.context["analysis"]["summary"]["baskets"], 2)
        self.assertEqual(page.context["baseline_baskets"], 5)
        for name in ("min_basket_size", "max_basket_size", "min_item_frequency", "item_exact"):
            self.assertContains(page, f'type="hidden" name="{name}"')

    def test_new_ranking_reuses_graph_but_a_committed_record_rebuilds_it(self):
        self.view()
        with patch.object(ItemCooccurrenceGraph, "build", side_effect=AssertionError("cache miss")):
            self.view(rank_by="confidence")
        self.repo.add(BasketRecord("102", date(2015, 4, 7), "a"))
        self.assertEqual(self.view().context["source_baskets"], 4)
        with patch.dict(CONFIG["limits"], {"graph_pair_operations": 1}):
            self.assertIn("error", self.view().context["graph_info"])

    def test_rollback_cannot_publish_the_uncommitted_graph(self):
        original = self.view().context["network"]
        with transaction.atomic():
            self.repo.add(BasketRecord("102", date(2015, 4, 1), "new"))
            self.assertNotEqual(self.view().context["network"], original)
            transaction.set_rollback(True)
        self.assertEqual(self.view().context["network"], original)

    def test_arc_svg_has_one_node_per_product_and_escaped_labels(self):
        edges = [
            {"item_a": "<tag>&", "item_b": "B", "baskets": 24, "lift": 1.5},
            {"item_a": "C", "item_b": "B", "baskets": 22, "lift": 1.2},
        ]
        network = layout_network(edges, lambda item: 46 if item == "B" else 24)
        xml = render_to_string("network.svg", {"network": network})
        tree = ElementTree.fromstring(xml)
        self.assertEqual(len(tree.findall(".//{*}circle")), 3)
        self.assertEqual(len(tree.findall(".//{*}path")), 2)
        self.assertNotIn("<tag>", xml)
        self.assertIn("&lt;tag&gt;&amp;", xml)
