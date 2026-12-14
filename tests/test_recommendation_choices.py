"""Recommendation suggestions use the unconditioned graph and never choose by guess."""

from datetime import date
from html import unescape
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test.html import parse_html

from backend.domain import BasketRecord
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.views.analytics import _item_choices
from database.basket_repository import BasketRepository
from tests.test_frontend_accessibility import attr, elements


class RecommendationChoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_superuser("suggestions")
        repo = BasketRepository()
        for member, day, names in [
            ("01", 1, ["whole milk", "whole milk", "bread"]),
            ("01", 2, ["whole milk", "bread"]),
            ("01", 3, ["uht-milk", "bread"]),
            ("01", 4, ["oats"]),
            ("02", 4, ["butter milk", "tea"]),
        ]:
            for name in names:
                repo.add(BasketRecord(member, date(2026, 1, day), name))

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.viewer)

    def view(self, **params):
        response = self.client.get("/analytics/", params)
        self.assertEqual(response.status_code, 200)
        return response

    def test_choices_retain_member_and_date_but_ignore_overview_item_filter(self):
        page = self.view(
            item_description="oats", member_number="01", start_date="2026-01-01",
            end_date="2026-01-03", item="milk",
        )
        self.assertEqual(page.context["analysis"]["summary"]["baskets"], 0)
        self.assertEqual(page.context["baseline_baskets"], 3)
        self.assertEqual(
            page.context["item_choices"], [("bread", 3), ("whole milk", 2), ("uht-milk", 1)]
        )
        self.assertContains(page, '<option value="uht-milk" label="1 basket"></option>')
        self.assertNotContains(page, 'value="butter milk"')

    def test_partial_name_returns_links_preserving_filters_without_choosing_a_product(self):
        params = {
            "item": "  ＭＩＬＫ  ", "member_number": "01", "rank_by": "count",
            "item_description": "bread", "min_shared_baskets": "1", "max_basket_size": "2",
        }
        page = self.view(**params)
        self.assertEqual(page.context["source_baskets"], 0)
        self.assertEqual(page.context["recommendations"], [])
        self.assertEqual(page.context["item_matches"], [("whole milk", 2), ("uht-milk", 1)])
        self.assertNotContains(page, "appears in 0 of")
        parsed = parse_html(page.content.decode())
        options = next(el for el in elements(parsed, "ul") if attr(el, "class") == "item-matches")
        links = [urlsplit(unescape(attr(link, "href"))) for link in elements(options, "a")]
        self.assertEqual(len(links), 2)
        target = links[0]
        self.assertEqual(target.fragment, "relationships")
        self.assertEqual(
            parse_qs(target.query),
            {name: [value] for name, value in {**params, "item": "whole milk"}.items()},
        )
        selected = self.client.get("/analytics/?" + target.query)
        self.assertEqual(selected.context["recommendations"][0]["item"], "bread")

    def test_missing_filtered_isolated_and_below_minimum_have_distinct_explanations(self):
        for item, message in [
            ("tea", "in the current selection"),
            ("oats", "No other items share a basket"),
            ("whole milk", "No related items meet the minimum of 20"),
        ]:
            with self.subTest(item=item):
                page = self.view(item=item, member_number="01")
                self.assertContains(page, message)
                self.assertNotContains(page, 'class="item-matches"')

    def test_suggestions_and_fallback_links_escape_names_and_preserve_symbols(self):
        name = 'tea & <em>"citrus"</em>'
        BasketRepository().add(BasketRecord("02", date(2026, 1, 5), name))
        page = self.view(item="citrus")
        self.assertNotContains(page, name)
        self.assertContains(page, "tea &amp; &lt;em&gt;&quot;citrus&quot;&lt;/em&gt;")
        self.assertContains(page, "item=tea+%26+%3Cem%3E%22citrus%22%3C%2Fem%3E")

    def test_bounded_list_and_full_graph_search_need_no_database_queries(self):
        graph = ItemCooccurrenceGraph()
        graph.build([[f"item {n:04d}"] for n in range(501)])
        with self.assertNumQueries(0):
            initial = _item_choices(graph)
            self.assertEqual(len(initial), 500)
            self.assertNotIn(("item 0500", 1), initial)
            self.assertEqual(_item_choices(graph, "0500"), [("item 0500", 1)])
            self.assertEqual(len(_item_choices(graph, "item")), 8)
