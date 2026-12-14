"""Tests for chart data semantics and safe, standalone SVG output."""

import copy
import unittest
import xml.etree.ElementTree as ET
from datetime import date

from backend.domain import BasketRecord
from backend.exceptions import ValidationError
from backend.services.analytics import BasketAnalytics
from frontend.charts import VisualisationService


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.charts = VisualisationService()
        self.analysis = {
            "item_frequency": [
                {"item": "milk", "records": 5, "baskets": 3},
                {"item": "bread", "records": 2, "baskets": 2},
            ],
            "monthly_activity": [
                {"month": "2026-01", "baskets": 2},
                {"month": "2026-03", "baskets": 1},
            ],
            "basket_sizes": [
                {"distinct_items": 1}, {"distinct_items": 2}, {"distinct_items": 2}
            ],
            "ecdf": [{"size": 1, "proportion": 1 / 3}, {"size": 2, "proportion": 1.0}],
        }

    def test_every_chart_is_accessible_standalone_svg_and_preserves_input(self):
        before = copy.deepcopy(self.analysis)
        for kind in ("items", "trend", "sizes", "ecdf"):
            with self.subTest(kind=kind):
                root = ET.fromstring(self.charts.render(kind, self.analysis))
                self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
                self.assertEqual(root.attrib["viewBox"], "0 0 800 420")
                self.assertEqual(root.attrib["role"], "img")
                self.assertIsNotNone(root.find("{http://www.w3.org/2000/svg}title"))
                self.assertIsNotNone(root.find("{http://www.w3.org/2000/svg}desc"))
        self.assertEqual(self.analysis, before)

    def test_charts_accept_real_analytics_output(self):
        records = [
            BasketRecord("001", date(2026, 1, 1), "milk"),
            BasketRecord("001", date(2026, 1, 1), "milk"),
            BasketRecord("001", date(2026, 1, 1), "bread"),
            BasketRecord("002", date(2026, 3, 1), "milk"),
        ]
        analysis = BasketAnalytics().analyse(records)
        for kind in ("items", "trend", "sizes", "ecdf"):
            ET.fromstring(self.charts.render(kind, analysis))
        item_text = " ".join(ET.fromstring(self.charts.render("items", analysis)).itertext())
        self.assertIn("milk: 2 baskets", item_text)
        self.assertNotIn("milk: 3 baskets", item_text)

    def test_empty_data_has_explicit_message_for_each_chart(self):
        for kind in ("items", "trend", "sizes", "ecdf"):
            root = ET.fromstring(self.charts.render(kind, {}))
            self.assertIn("No data for the selected filters.", "".join(root.itertext()))

    def test_item_counts_are_basket_frequency_not_record_frequency(self):
        root = ET.fromstring(self.charts.render("items", self.analysis))
        content = " ".join(root.itertext())
        self.assertIn("milk: 3 baskets", content)
        self.assertNotIn("milk: 5 baskets", content)

    def test_untrusted_item_names_are_xml_text_not_executable_elements(self):
        item = '<script>alert(1)</script><foreignObject onload="bad()">& milk\x00'
        data = {"item_frequency": [{"item": item, "records": 1, "baskets": 1}]}
        root = ET.fromstring(self.charts.render("items", data))
        tags = {element.tag.rsplit("}", 1)[-1] for element in root.iter()}
        self.assertNotIn("script", tags)
        self.assertNotIn("foreignObject", tags)
        self.assertIn("<script>alert(1)</script>", "".join(root.itertext()))
        for element in root.iter():
            self.assertFalse(any(name.startswith("on") for name in element.attrib))

    def test_histogram_counts_complete_baskets_and_includes_zeros_in_gaps(self):
        data = {"basket_sizes": [{"distinct_items": 1}, {"distinct_items": 3}, {"distinct_items": 3}]}
        root = ET.fromstring(self.charts.render("sizes", data))
        content = " ".join(root.itertext())
        self.assertIn("1 distinct items: 1 baskets", content)
        self.assertIn("2 distinct items: 0 baskets", content)
        self.assertIn("3 distinct items: 2 baskets", content)
        self.assertIn("n = 3", content)

    def test_histogram_wide_range_retains_all_observations(self):
        data = {"basket_sizes": [{"distinct_items": value} for value in range(1, 101)]}
        root = ET.fromstring(self.charts.render("sizes", data))
        content = " ".join(root.itertext())
        self.assertIn("All 100 baskets retained", content)
        self.assertIn("integer-aligned bins", content)
        bar_titles = [
            child.find("{http://www.w3.org/2000/svg}title").text
            for child in root.findall("{http://www.w3.org/2000/svg}rect")
            if child.find("{http://www.w3.org/2000/svg}title") is not None
        ]
        count_sum = sum(int(title.rsplit(": ", 1)[1].split(" ", 1)[0]) for title in bar_titles)
        self.assertEqual(count_sum, 100)

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.charts.render("<script>", self.analysis)

    def test_invalid_counts_and_nonmonotonic_ecdf_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.charts.render("items", {"item_frequency": [{"item": "milk", "baskets": "<bad>"}]})
        with self.assertRaises(ValidationError):
            self.charts.render("ecdf", {"ecdf": [{"size": 1, "proportion": 0.8}, {"size": 2, "proportion": 0.5}]})

    def test_single_month_and_constant_size_are_renderable(self):
        data = {
            "monthly_activity": [{"month": "2026-01", "baskets": 1}],
            "basket_sizes": [{"distinct_items": 1}],
            "ecdf": [{"size": 1, "proportion": 1.0}],
        }
        for kind in ("trend", "sizes", "ecdf"):
            ET.fromstring(self.charts.render(kind, data))


if __name__ == "__main__":
    unittest.main()
