"""Validate the assignment CSV through HTTP workflows in a disposable database.

Run from the project root:
    python tests/validate_dataset.py --dataset /path/to/Supermarket_dataset_PAI.csv

This standalone process sets private storage before importing Django. It never
opens the application's existing database. Its JSON evidence records the source
digest, aggregate results, software versions, response status and timings.
Credentials and individual source records are omitted.
"""

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import secrets
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXPECTED = {"records": 38765, "members": 3898, "baskets": 14963, "items": 167}


class ValidationFailure(Exception):
    """A fixed check identifier, never an uploaded value or a credential."""


def ensure(condition: bool, check_id: str) -> None:
    if not condition:
        raise ValidationFailure(check_id)


def validate(dataset: Path, output: Path, verbose: bool = False) -> int:
    started = perf_counter()
    report = {"status": "running", "isolated_sqlite": True, "csrf_enforced": True, "steps": {}}
    stage = "initialise"
    temporary = TemporaryDirectory(prefix="basket-dataset-validation-")
    test_environment_ready = False
    connections = None

    def measured(name, action):
        nonlocal stage
        stage = name
        if verbose:
            print(f"Validating {name}...", flush=True)
        step_started = perf_counter()
        result = action()
        report["steps"][name] = {"status": "passed", "seconds": round(perf_counter() - step_started, 4)}
        return result

    def response_bytes(response):
        return b"".join(response.streaming_content) if response.streaming else response.content

    try:
        ensure("django.conf" not in sys.modules, "standalone_process_required")
        ensure(dataset.is_file(), "dataset_file_exists")
        sys.path.insert(0, str(PROJECT_ROOT))
        os.environ.update(
            DJANGO_SETTINGS_MODULE="backend.settings", BASKET_STORAGE_DIR=temporary.name,
            BASKET_ENV="development", DJANGO_ALLOWED_HOSTS="testserver",
            BASKET_SECURE_LOCAL="0", BASKET_HTTPS_LOCAL="0",
            DJANGO_SECRET_KEY=secrets.token_urlsafe(56),
        )

        import django
        django.setup()
        from django.conf import settings
        from django.contrib.auth import get_user_model
        from django.core.cache import cache
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.management import call_command
        from django.db import connections as django_connections
        from django.db.migrations.recorder import MigrationRecorder
        from django.test import Client, override_settings
        from django.test.utils import setup_test_environment

        from backend.config import limit
        from backend.domain import FilterCriteria
        from database.basket_repository import BasketRepository
        from database.models import BasketItem, BasketTransaction, ImportBatch, Item, Member
        from database.queries import QUERY_CATALOG

        report["python_version"] = sys.version.split()[0]
        report["django_version"] = django.get_version()
        connections = django_connections
        database_path = Path(settings.DATABASES["default"]["NAME"]).resolve()
        ensure(database_path.is_relative_to(Path(temporary.name).resolve()), "database_is_temporary")
        setup_test_environment()
        test_environment_ready = True
        cache.clear()
        measured("migrate", lambda: call_command("migrate", verbosity=0, interactive=False, stdout=io.StringIO()))
        report["database_migrations_applied"] = list(
            MigrationRecorder.Migration.objects.filter(app="database").order_by("name").values_list("name", flat=True)
        )
        content = dataset.read_bytes()
        report["input_bytes"] = len(content)
        report["source_sha256"] = hashlib.sha256(content).hexdigest()
        username = "validation_" + secrets.token_hex(8)
        password = secrets.token_urlsafe(40)
        measured("create_temporary_account", lambda: get_user_model().objects.create_superuser(username, password=password))

        with override_settings(ALLOWED_HOSTS=["testserver"]):
            browser = Client(enforce_csrf_checks=True)
            login_page = measured("login_page", lambda: browser.get("/accounts/login/"))
            ensure(login_page.status_code == 200, "login_page_ok")
            login = measured("login", lambda: browser.post("/accounts/login/", {
                "username": username, "password": password,
                "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            }))
            ensure(login.status_code == 302, "login_success")
            del password
            preview = measured("preview", lambda: browser.post("/imports/", {
                "action": "preview", "file": SimpleUploadedFile("dataset.csv", content, content_type="text/csv"),
                "date_format": "%d-%m-%Y", "duplicate_policy": "preserve", "mode": "append",
                "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            }))
            ensure(preview.status_code == 200, "preview_ok")
            preview_result = preview.context["preview"]
            ensure(len(preview_result.records) == EXPECTED["records"], "preview_record_count")
            ensure(BasketItem.objects.count() == 0, "preview_does_not_write_business_rows")
            report["cleaning"] = {
                key: preview_result.summary[key]
                for key in ("input_rows", "accepted_rows", "rejected_rows", "duplicate_candidates", "duplicates_removed", "normalised_item_rows")
            }
            pending = browser.session["pending_import"]
            commit = measured("commit", lambda: browser.post("/imports/", {
                "action": "commit", "token": pending["token"],
                "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            }))
            ensure(commit.status_code == 302, "commit_success")
            ensure(ImportBatch.objects.count() == 1, "one_import_batch")
            counts = {
                "records": BasketItem.objects.count(), "members": Member.objects.count(),
                "baskets": BasketTransaction.objects.count(), "items": Item.objects.count(),
            }
            ensure(counts == EXPECTED, "expected_dataset_totals")
            report["counts"] = counts
            records_page = measured("records_page", lambda: browser.get("/records/"))
            ensure(records_page.status_code == 200, "records_page_ok")
            ensure(records_page.context["page_obj"].paginator.count == EXPECTED["records"], "records_page_total")

            selected = {"member_number": "1808"}
            filtered = measured("member_1808_export", lambda: browser.get("/exports/records/", selected))
            selected_rows = list(csv.DictReader(io.StringIO(filtered.content.decode("utf-8-sig"))))
            ensure(len(selected_rows) == 10, "member_1808_ten_rows")
            ensure(all(row["Member_number"] == "1808" for row in selected_rows), "scope_preserved")
            invalid_scope = {**selected, "start_date": "2015-12-01", "end_date": "2015-01-01"}
            invalid = measured("invalid_scope", lambda: browser.get("/records/", invalid_scope))
            ensure(invalid.status_code == 400 and b"/exports/" not in invalid.content, "no_unsafe_links")
            blocked = browser.get("/exports/records/", invalid_scope)
            ensure(blocked.status_code == 400 and "Content-Disposition" not in blocked, "bad_scope_blocked")
            report["filter_control"] = {
                "valid_export_rows": len(selected_rows), "invalid_scope_status": invalid.status_code,
                "invalid_export_status": blocked.status_code, "invalid_scope_download_links": 0,
            }

            report["sql_queries"] = {}
            for query_name in QUERY_CATALOG:
                response = measured("sql_" + query_name, lambda name=query_name: browser.get(
                    "/queries/", {"query_name": name, "limit": 2000},
                ))
                ensure(response.status_code == 200, "sql_report_ok")
                result = response.context["result"]
                if query_name == "overview":
                    values = dict(zip(result.columns, result.rows[0]))
                    ensure(values["record_count"] == EXPECTED["records"], "sql_record_count")
                    ensure(values["member_count"] == EXPECTED["members"], "sql_member_count")
                    ensure(values["basket_count"] == EXPECTED["baskets"], "sql_basket_count")
                    ensure(values["item_count"] == EXPECTED["items"], "sql_item_count")
                elif query_name == "item_frequency":
                    ensure(len(result.rows) == EXPECTED["items"], "sql_item_rows")
                    ensure(sum(row[1] for row in result.rows) == EXPECTED["records"], "sql_observations_sum")
                elif query_name == "monthly_activity":
                    monthly = [(r[0], r[1]) for r in result.rows]
                    ensure(len(monthly) == 24 and not result.truncated, "all_months")
                    ensure(sum(r[3] for r in result.rows) == EXPECTED["records"], "month_totals")
                elif query_name == "daily_activity":
                    ensure(sum(row[1] for row in result.rows) == EXPECTED["baskets"], "sql_daily_baskets_sum")
                    ensure(sum(row[3] for row in result.rows) == EXPECTED["records"], "sql_daily_observations_sum")
                else:
                    ensure(len(result.rows) == 2000 and result.truncated, "sql_truncation_reported")
                if query_name == "member_activity":
                    sql_ranking = [tuple(row[:3]) for row in result.rows]
                report["sql_queries"][query_name] = {
                    "http_status": response.status_code, "returned_rows": len(result.rows), "truncated": result.truncated,
                }

            analytics = measured("analytics_and_recommendations", lambda: browser.get(
                "/analytics/", {"item": "Whole Milk", "top_k": 5},
            ))
            ensure(analytics.status_code == 200, "analytics_page_ok")
            analysis = analytics.context["analysis"]
            ensure(analysis["summary"] == EXPECTED, "analytics_totals_match_database")
            graph_info = analytics.context["graph_info"]
            ensure("error" not in graph_info, "graph_budget_allows_complete_dataset")
            ensure(graph_info["nodes"] == EXPECTED["items"], "graph_contains_all_items")
            network = analytics.context["network"]
            ensure(b'<title id="net-title">' in analytics.content, "network_embedded")
            ensure(len(network["arcs"]) == 20 and len(network["nodes"]) == 28,
                   "network_selection")
            report["embedded_network"] = {
                "pairs": len(network["arcs"]), "products": len(network["nodes"]),
            }
            ensure(len(analytics.context["recommendations"]) == 5, "recommendations_complete")
            ensure(monthly == [(m["month"], m["baskets"]) for m in analysis["monthly_activity"]],
                   "all_sql_and_python_months_agree")
            top_lift = analytics.context["recommendations"][0]
            ensure((top_lift["item"], top_lift["cooccurrence"]) == ("semi-finished bread", 25),
                   "default_lift_and_threshold")
            counts_view = browser.get("/analytics/", {"item": "whole milk", "rank_by": "count"})
            top = counts_view.context["recommendations"][0]
            report["ranking_comparison"] = {"count": top, "lift": top_lift}
            report["matched_months"] = len(monthly)
            # The public interface still limits reports to 2,000 rows. Execute the
            # identical fixed SQL on the isolated test database to verify every edge.
            from django.db import connection

            from backend.services.analysis_reuse import graph_for
            from backend.views.common import analysis_records
            from database.queries import run_query

            scope = FilterCriteria()
            graph = graph_for(analysis_records(scope), None)
            query = run_query("common_pairs", scope, limit=2000)
            with connection.cursor() as cursor:
                cursor.execute(query.sql, [*query.parameters[:-1], -1])
                all_pairs = cursor.fetchall()
            ensure(len(all_pairs) == 6260 and sorted(all_pairs) == sorted(graph.edges()),
                   "all_sql_and_python_edges_agree")
            report["matched_edges"] = len(all_pairs)
            ensure((top["item"], top["cooccurrence"]) == ("other vegetables", 222), "top_pair")
            ensure(abs(top["lift"] - 222 * 14963 / (2363 * 1827)) < 1e-10, "lift_baseline")
            ranking = [
                (row["member"], row["baskets"], row["records"]) for row in analysis["member_activity"]
            ]
            ensure(sql_ranking == ranking[:2000], "sql_and_page_agree_on_all_displayed_members")
            ensure(ranking[0] == ("3737", 11, 33), "top_member_with_tie_break")
            pairs = sum(row["distinct_items"] * (row["distinct_items"] - 1) // 2 for row in analysis["basket_sizes"])
            ensure(pairs <= limit("graph_pair_operations"), "pair_operations_within_budget")
            report["graph"] = {
                "nodes": graph_info["nodes"], "edges": graph_info["edges"],
                "pair_operations": pairs, "pair_budget": limit("graph_pair_operations"),
                "recommendation_count": len(analytics.context["recommendations"]),
            }

            report["charts"] = {}
            for kind in ("items", "trend", "sizes", "ecdf", "members"):
                chart = measured("chart_" + kind, lambda name=kind: browser.get(f"/charts/{name}.svg"))
                ensure(chart.status_code == 200, "chart_ok")
                ensure(chart["Content-Type"].startswith("image/svg+xml"), "chart_content_type")
                ensure(ET.fromstring(chart.content).tag == "{http://www.w3.org/2000/svg}svg", "chart_is_well_formed_svg")
                report["charts"][kind] = {"http_status": chart.status_code, "bytes": len(chart.content)}

            exported = measured("export_records", lambda: browser.get("/exports/records/", {"mode": "raw"}))
            ensure(exported.status_code == 200, "record_export_ok")
            rows = list(csv.DictReader(io.StringIO(response_bytes(exported).decode("utf-8-sig"))))
            ensure(len(rows) == EXPECTED["records"], "export_record_count")
            exported_values = Counter((row["Member_number"], row["Date"], row["itemDescription"]) for row in rows)
            stored_values = Counter(
                (record.member_number, record.transaction_date.isoformat(), record.item_description)
                for record in BasketRepository().all_records(FilterCriteria())
            )
            ensure(exported_values == stored_values, "export_preserves_all_observations")
            report["exported_records"] = len(rows)
            report["export_matches_database"] = True
            member_csv = measured("export_members", lambda: browser.get("/exports/members/"))
            ensure(member_csv.status_code == 200, "member_csv_ok")
            members = list(csv.DictReader(io.StringIO(member_csv.content.decode("utf-8-sig"))))
            checked = [
                (row["Member_number"], int(row["baskets"]), int(row["records"])) for row in members
            ]
            ensure(checked == ranking and len(checked) == EXPECTED["members"], "all_members_ranked")
            report["exported_members"] = len(checked)
            report["matching_sql_ranks"] = len(sql_ranking)
            summary = measured("export_summary", lambda: browser.get("/exports/summary/"))
            ensure(summary.status_code == 200, "summary_export_ok")
            report["exported_summary_metrics"] = len(list(csv.DictReader(io.StringIO(response_bytes(summary).decode("utf-8-sig")))))
            rejected = measured("export_rejected", lambda: browser.get(
                "/exports/rejected/", {"source": "last", "report": pending["report_id"]}
            ))
            ensure(rejected.status_code == 200, "rejected_export_ok")
            rejected_count = len(list(csv.DictReader(io.StringIO(response_bytes(rejected).decode("utf-8-sig")))))
            ensure(rejected_count == preview_result.summary["rejected_rows"], "rejected_export_count")
            report["exported_rejected_rows"] = rejected_count
        report["status"] = "passed"
    except Exception as error:
        report["status"] = "failed"
        report["steps"].setdefault(stage, {})["status"] = "failed"
        report["failure"] = {"stage": stage, "type": type(error).__name__}
        if isinstance(error, ValidationFailure):
            report["failure"]["check"] = str(error)
    finally:
        if test_environment_ready:
            from django.test.utils import teardown_test_environment
            teardown_test_environment()
        if connections is not None:
            connections.close_all()
        logging.shutdown()
        temporary.cleanup()
        report["total_seconds"] = round(perf_counter() - started, 4)
        report["completed_utc"] = datetime.now(timezone.utc).isoformat()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Dataset integration: {report['status']} ({report['total_seconds']} seconds).")
    return 0 if report["status"] == "passed" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "deliverables" / "analysis" / "validation.json")
    parser.add_argument("--verbose", action="store_true", help="Print stage names without data values.")
    options = parser.parse_args()
    return validate(options.dataset.resolve(), options.output.resolve(), options.verbose)


if __name__ == "__main__":
    raise SystemExit(main())
