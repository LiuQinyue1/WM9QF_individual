"""A single overview, its baseline and linked SVGs must agree about the data revision."""

from datetime import date
from html import unescape
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase
from django.test.html import parse_html

from backend.domain import BasketRecord
from backend.services.analysis_reuse import baseline_graph
from backend.services.recommendation import RecommendationService
from database.basket_repository import BasketRepository
from frontend.network import layout_network
from tests.test_frontend_accessibility import attr, elements


class AnalysisConsistencyTests(TransactionTestCase):
    """Interleave committed writes at deterministic points between reads."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("overview"))
        self.repo = BasketRepository()
        self.milk = self.repo.add(BasketRecord("1001", date(2015, 1, 1), "whole milk"))
        self.repo.add(BasketRecord("1001", date(2015, 1, 1), "bread"))
        self.filters = {
            "item": "whole milk", "item_description": "whole milk", "item_exact": "on",
            "min_shared_baskets": 1,
        }

    def test_committed_delete_between_reads_restarts_the_whole_analysis(self):
        def interleave(*args):
            if read.call_count == 1:
                self.repo.delete(self.milk.record_id, self.milk.version)
            return baseline_graph(*args)

        with patch("backend.views.analytics.baseline_graph", side_effect=interleave) as read:
            page = self.client.get("/analytics/", self.filters)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["analysis"]["summary"]["baskets"], 0)
        self.assertEqual(page.context["source_baskets"], 0)
        self.assertEqual(page.context["pairs"], [])
        self.assertEqual(page.context["baseline_baskets"], 1)

    def test_continuous_writes_stop_after_one_retry(self):
        def interleave(*args):
            self.repo.add(BasketRecord("1002", date(2015, 1, 2), "eggs"))
            return baseline_graph(*args)

        with patch("backend.views.analytics.baseline_graph", side_effect=interleave) as read:
            page = self.client.get("/analytics/", self.filters)
        self.assertEqual(read.call_count, 2)
        self.assertContains(page, "Refresh the overview", status_code=409)

    def test_linked_charts_verify_both_filter_scope_and_revision(self):
        for filters in (self.filters, {}):
            page = self.client.get("/analytics/", filters)
            urls = [
                unescape(attr(img, "src")) for img in elements(parse_html(page.content.decode()), "img")
                if attr(img, "src").startswith("/charts/items.svg")
            ]
            self.assertEqual(len(urls), 1)
            url = urls[0]
            self.assertIn("version=", url)
            self.assertContains(self.client.get(url), "whole milk")
            self.assertEqual(self.client.get(url + "&version=again").status_code, 400)
            self.assertEqual(self.client.get(url + "&member_number=1001").status_code, 409)
            self.repo.add(BasketRecord("1001", date(2015, 1, 1), "tea"))
            self.assertContains(self.client.get(url), "Refresh the overview", status_code=409)
            self.assertContains(self.client.get("/charts/items.svg"), "tea")

    def test_lift_near_one_preserves_the_direction_and_raw_scores(self):
        row = {
            "item": "root vegetables", "cooccurrence": 8, "support_pct": 800 / 14963,
            "confidence_pct": 800 / 115, "baseline_pct": 104100 / 14963,
            "lift": 8 * 14963 / (115 * 1041),
        }
        with patch.object(RecommendationService, "associations", return_value=[row]):
            page = self.client.get("/analytics/", self.filters)
        self.assertEqual(page.context["recommendations"], [row])
        self.assertNotIn("lift_label", row)
        for label in ("0.999908", "below baseline", "6.95652%", "6.95716%"):
            self.assertContains(page, label)
        for lift, display in [(1.00009, "1.000090"), (1.00000001, "> 1"), (1.3, "1.300")]:
            edges = [{"item_a": "a", "item_b": "b", "baskets": 2, "lift": lift}]
            network = layout_network(edges, lambda name: 2)
            self.assertEqual(network["arcs"][0]["lift_label"], display)
