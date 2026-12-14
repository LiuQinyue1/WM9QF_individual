"""Exercise each dependency at its point of use, including errors and cache recovery."""

from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, TransactionTestCase

import manage
from backend import bootstrap
from backend.config import CONFIG
from backend.contracts import RecordImporter, RecordReader, RecordWriter
from backend.domain import BasketRecord, CleanResult, FilterCriteria
from backend.forms import RecommendationForm
from backend.services.analysis_reuse import CHART_KINDS, analyse_overview, chart_svg
from backend.services.basket_service import BasketService
from backend.services.import_service import ImportService
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService
from backend.views.common import analysis_records
from database.models import AuditEvent

ROW = BasketRecord("007", date(2015, 4, 1), "tea")


class ServiceBoundaryTests(SimpleTestCase):
    def test_analysis_needs_only_a_bounded_reader(self):
        reader = create_autospec(RecordReader, instance=True, spec_set=True)
        reader.all_records.return_value = [ROW]
        filters = FilterCriteria(member_number="007")
        with patch.dict(CONFIG["limits"], analysis_rows=12):
            self.assertEqual(analysis_records(filters, reader=reader), [ROW])
        reader.all_records.assert_called_once_with(filters, max_records=12)

    def test_factories_supply_the_selected_repository_to_each_service(self):
        writer = create_autospec(RecordWriter, instance=True, spec_set=True)
        importer = create_autospec(RecordImporter, instance=True, spec_set=True)
        with patch.object(bootstrap, "repository", side_effect=[writer, importer]) as factory:
            self.assertIs(bootstrap.basket_service().repository, writer)
            self.assertIs(bootstrap.import_service().repository, importer)
        self.assertEqual(factory.call_count, 2)

    def test_every_form_strategy_breaks_equal_lift_by_evidence_then_name(self):
        # All three candidates occur only with tea. Their lifts are equal.
        graph = ItemCooccurrenceGraph()
        graph.build([["tea", item] for item in ("z", "a", "b", "b", "z")] + [["coffee"]])
        service = RecommendationService(graph)
        expected = {"count", "confidence", "lift"}
        self.assertEqual({name for name, _ in RecommendationForm.RANKINGS}, expected)
        for name in expected:
            with self.subTest(name=name):
                rows = service.recommend("tea", rank_by=name)
                self.assertEqual([row["item"] for row in rows], ["b", "z", "a"])

    def test_runserver_lists_demo_before_the_persistent_server(self):
        with patch("sys.argv", ["manage.py", "runserver"]):
            with self.assertRaisesRegex(SystemExit, r"local_setup\.py demo.*manage\.py runhttps"):
                manage.main()


class WriteBoundaryTests(TestCase):
    def test_single_record_audit_uses_id_returned_by_writer(self):
        writer = create_autospec(RecordWriter, instance=True, spec_set=True)
        writer.add.return_value = replace(ROW, record_id=42)
        self.assertEqual(BasketService(writer).add(ROW, actor=None).record_id, 42)
        writer.add.assert_called_once_with(ROW)
        self.assertEqual(AuditEvent.objects.get(action="record_added").object_id, "42")

    def test_import_needs_only_a_batch_id_from_the_importer(self):
        importer = create_autospec(RecordImporter, instance=True, spec_set=True)
        importer.import_records.return_value = SimpleNamespace(pk=41)
        service = ImportService(importer)
        expected = CleanResult([ROW], [], {"accepted_rows": 1})
        with patch.object(service, "preview", return_value=expected):
            batch, result = service.commit(
                b"csv", date_format="%Y-%m-%d", duplicate_policy="preserve",
                mode="append", source_name="example.csv", actor=None,
            )
        self.assertIs(result, expected)
        self.assertEqual(batch.pk, 41)
        importer.import_records.assert_called_once()
        self.assertEqual(importer.import_records.call_args.args, ([ROW],))
        self.assertEqual(AuditEvent.objects.get(action="dataset_imported").object_id, "41")


class RenderBoundaryTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        bootstrap.repository().add(ROW)
        self.filters = FilterCriteria()
        self.load = Mock(wraps=analysis_records)

    def test_cached_charts_use_one_render_per_kind(self):
        render = Mock(side_effect=lambda kind, data: kind.encode("ascii"))
        analyse_overview(self.filters, self.load, render)
        for kind in CHART_KINDS:
            self.assertEqual(chart_svg(self.filters, kind, self.load, render), kind.encode("ascii"))
        self.assertEqual([c.args[0] for c in render.call_args_list], list(CHART_KINDS))
        self.load.assert_called_once_with(self.filters)

    def test_interrupted_renderer_does_not_publish_partial_bundle(self):
        broken = Mock(side_effect=[b"partial", RuntimeError("cannot finish")])
        with self.assertRaisesRegex(RuntimeError, "cannot finish"):
            analyse_overview(self.filters, self.load, broken)
        healthy = Mock(return_value=b"rebuilt")
        self.assertEqual(chart_svg(self.filters, "items", self.load, healthy), b"rebuilt")
        self.assertEqual(healthy.call_count, len(CHART_KINDS))
        self.assertEqual(self.load.call_count, 2)
