"""Time the same overview statistics and five SVGs with and without chart reuse.

Run in a fresh process. Database setup, CSV preparation, graph recommendations,
HTTP transport, template rendering and browser layout are outside the timed region.
"""

import argparse
import hashlib
import json
import logging
import os
import platform
import statistics
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter


def benchmark(dataset: Path) -> dict:
    """Use a new local SQLite file and a clean application cache for each trial."""
    if "django.conf" in sys.modules:
        raise RuntimeError("Run this benchmark as a standalone process.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with TemporaryDirectory(prefix="wm9qf-chart-reuse-") as staging:
        os.environ["BASKET_STORAGE_DIR"] = staging
        os.environ["DJANGO_SETTINGS_MODULE"] = "backend.settings"
        os.environ["BASKET_ENV"] = "development"
        import django

        django.setup()
        from django.conf import settings
        from django.core.cache import cache
        from django.core.management import call_command
        from django.db import connections

        from backend.bootstrap import import_service
        from backend.domain import FilterCriteria
        from backend.services.analysis_reuse import CHART_KINDS, analyse_overview, chart_svg
        from backend.services.analytics import BasketAnalytics
        from backend.views.common import analysis_records
        from frontend.charts import VisualisationService

        try:
            if not Path(settings.DATABASES["default"]["NAME"]).resolve().is_relative_to(staging):
                raise RuntimeError("The database must be isolated.")
            call_command("migrate", verbosity=0, interactive=False)
            data = dataset.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            _, cleaned = import_service().commit(
                data,
                source_name=dataset.name,
                date_format="%d-%m-%Y",
                duplicate_policy="preserve",
                mode="append",
                actor=None,
            )
            if not cleaned.records or cleaned.rejected:
                raise ValueError("Expected an entirely valid assignment CSV.")
            scope = FilterCriteria()
            renderer = VisualisationService()

            def independent():
                # Counterfactual, using the current renderer and all five charts for parity.
                summary = BasketAnalytics().analyse(analysis_records(scope))["summary"]
                images = {
                    kind: renderer.render(kind, BasketAnalytics().analyse(analysis_records(scope)))
                    for kind in CHART_KINDS
                }
                return summary, images

            def reused():
                summary = analyse_overview(scope, analysis_records, renderer.render)[1]["summary"]
                images = {
                    kind: chart_svg(scope, kind, analysis_records, renderer.render)
                    for kind in CHART_KINDS
                }
                return summary, images

            samples = []
            for index in range(3):
                order = (independent, reused) if index % 2 == 0 else (reused, independent)
                results = {}
                timings = {}
                for run in order:
                    cache.clear()
                    start = perf_counter()
                    results[run] = run()
                    timings[run.__name__] = round(perf_counter() - start, 6)
                if results[independent] != results[reused]:
                    raise RuntimeError("Summary counts or rendered SVG bytes disagree.")
                samples.append({"order": list(timings), "seconds": timings})
            summary, images = results[reused]
            return {
                "python": platform.python_version(),
                "platform": platform.system(),
                "django": django.get_version(),
                "source_sha256": digest,
                "scope": "All records, preserve repeated observations, day-month-year",
                "summary": summary,
                "method": (
                    "Each timed run produces overview statistics and the same five charts "
                    "sequentially. Independent recomputes statistics per image. Reused prepares "
                    "images once and reads them from the local cache. Both use current code. "
                    "Django's cache is cleared before each run. OS caches are not reset."
                ),
                "excluded": "Import, graph, HTTP, templates, browser layout and concurrency",
                "all_summaries_and_svg_bytes_equal": True,
                "svg_bytes": {name: len(image) for name, image in images.items()},
                "trials": samples,
                "median_seconds": {
                    name: statistics.median(trial["seconds"][name] for trial in samples)
                    for name in ("independent", "reused")
                },
            }
        finally:
            connections.close_all()
            logging.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or args.output.resolve() == args.dataset.resolve():
        parser.error("Choose a separate JSON output path.")
    report = benchmark(args.dataset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["median_seconds"]))
