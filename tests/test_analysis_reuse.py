"""Exercise overview reuse against committed changes, rollbacks and distinct filters."""

from datetime import date
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.db import transaction
from django.test import TransactionTestCase

from backend.config import CONFIG
from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ResourceLimitError
from backend.services.analysis_reuse import (
    CHART_KINDS,
    analyse_overview,
    chart_svg,
    summary_analysis,
)
from backend.views.common import analysis_records
from database.basket_repository import BasketRepository
from frontend.charts import VisualisationService


class AnalysisReuseTests(TransactionTestCase):
    """Exercise on-commit behaviour without Django TestCase's enclosing transaction."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.repository = BasketRepository()
        self.filters = FilterCriteria()
        self.first = self.repository.add(BasketRecord("1001", date(2015, 1, 1), "milk"))
        self.second = self.repository.add(BasketRecord("1002", date(2015, 1, 2), "coffee"))
        self.load = Mock(wraps=analysis_records)
        self.render = VisualisationService().render

    def test_overview_charts_and_summary_reuse_one_analysis_with_identical_values(self):
        _, analysis, _ = analyse_overview(self.filters, self.load, self.render)
        renderer = VisualisationService()
        for kind in CHART_KINDS:
            with self.subTest(kind=kind):
                expected = renderer.render(kind, analysis)
                self.assertEqual(chart_svg(self.filters, kind, self.load, self.render), expected)
        exported = summary_analysis(self.filters, self.load, self.render)
        self.assertEqual(exported["summary"], analysis["summary"])
        self.assertEqual(exported["size_statistics"], analysis["size_statistics"])
        self.load.assert_called_once_with(self.filters)

    def test_direct_request_respects_scope_and_eviction(self):
        first = FilterCriteria(member_number="1001")
        second = FilterCriteria(start_date=date(2015, 1, 2), item_description="coffee")
        self.assertIn(b"milk", chart_svg(first, "items", self.load, self.render))
        self.assertNotIn(b"coffee", chart_svg(first, "items", self.load, self.render))
        self.assertIn(b"coffee", chart_svg(second, "items", self.load, self.render))
        self.assertNotIn(b"milk", chart_svg(second, "items", self.load, self.render))
        self.assertEqual(self.load.call_count, 2)
        cache.clear()
        self.assertIn(b"milk", chart_svg(first, "items", self.load, self.render))
        self.assertEqual(self.load.call_count, 3)

    def test_warm_cache_cannot_bypass_a_lower_analysis_budget(self):
        analyse_overview(self.filters, self.load, self.render)
        with patch.dict(CONFIG["limits"], {"analysis_rows": 1}):
            with self.assertRaises(ResourceLimitError):
                chart_svg(self.filters, "items", self.load, self.render)

    def test_all_crud_changes_refresh_the_next_chart(self):
        def items():
            return chart_svg(self.filters, "items", self.load, self.render)

        self.assertNotIn(b"eggs", items())
        added = self.repository.add(BasketRecord("1002", date(2015, 1, 2), "eggs"))
        self.assertIn(b"eggs", items())
        changed = self.repository.update(
            added.record_id, BasketRecord("1002", date(2015, 1, 2), "tea"), added.version
        )
        self.assertIn(b"tea", items())
        self.assertNotIn(b"eggs", items())
        self.repository.delete(changed.record_id, changed.version)
        self.assertNotIn(b"tea", items())
        self.assertEqual(self.load.call_count, 4)

    def test_append_then_replace_refreshes_summary_and_chart(self):
        def total():
            return summary_analysis(self.filters, self.load, self.render)["summary"]["records"]

        self.assertEqual(total(), 2)
        for mode, expected in [("append", 3), ("replace", 1)]:
            self.repository.import_records(
                [BasketRecord("1234", date(2015, 2, 1), "tea")],
                fingerprint="a" * 64,
                source_hash="b" * 64,
                source_name="fixture.csv",
                duplicate_policy="preserve",
                date_format="%d-%m-%Y",
                summary={"accepted_rows": 1},
                mode=mode,
            )
            self.assertEqual(total(), expected)
            self.assertIn(b"tea", chart_svg(self.filters, "items", self.load, self.render))
        self.assertNotIn(b"milk", chart_svg(self.filters, "items", self.load, self.render))
        self.assertEqual(self.load.call_count, 3)

    def test_outer_rollback_keeps_prior_chart_and_never_publishes_uncommitted_values(self):
        original = chart_svg(self.filters, "items", self.load, self.render)
        with patch("backend.services.analysis_reuse.cache", wraps=cache) as observed:
            with transaction.atomic():
                self.repository.delete(self.first.record_id, self.first.version)
                self.assertNotIn(b"milk", chart_svg(self.filters, "items", self.load, self.render))
                transaction.set_rollback(True)
            observed.set.assert_not_called()
        self.assertEqual(chart_svg(self.filters, "items", self.load, self.render), original)
        self.assertEqual(self.load.call_count, 2)
