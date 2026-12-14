"""Rebuild the WM9QF course evidence from a submitted CSV in a fresh SQLite database.

Run as a separate process from the source root. The destination must not exist.
    python tests/build_evidence.py --dataset ../Supermarket_dataset_PAI.csv --output ../Evidence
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
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
COURSE_COUNTS = {"records": 38765, "members": 3898, "baskets": 14963, "items": 167}
CHARTS = ("items", "trend", "sizes", "ecdf", "members")
BAR_RANKINGS = {
    "items": ("item_frequency", "item", 10),
    "members": ("member_activity", "member", 20),
}


def check(passed: bool, label: str) -> None:
    """Stop before publishing a partial result, even under python -O."""
    if not passed:
        raise ValueError(f"Evidence check failed for {label}")


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, default=str, ensure_ascii=False) + "\n", "utf-8")


def csv_rows(content: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")))


def fetch(client, url: str, **params):
    response = client.get(url, params)
    check(response.status_code == 200, f"GET {url} ({response.status_code})")
    return response


def import_course(client, source: bytes) -> dict:
    """Use the normal login, preview and confirmation forms with CSRF enabled."""
    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile

    from database.models import BasketItem, ImportBatch

    def submit(url, **params):
        token = client.cookies["csrftoken"].value
        return client.post(url, {**params, "csrfmiddlewaretoken": token})

    password = secrets.token_urlsafe(40)
    account = get_user_model().objects.create_superuser("evidence", password=password)
    fetch(client, "/accounts/login/")
    login = submit("/accounts/login/", username=account.username, password=password)
    check(login.status_code == 302, "operator login")
    preview = submit(
        "/imports/", action="preview", mode="append", duplicate_policy="preserve",
        date_format="%d-%m-%Y", file=SimpleUploadedFile("course.csv", source, "text/csv"),
    )
    check(preview.status_code == 200 and not BasketItem.objects.exists(), "read-only preview")
    summary = preview.context["preview"].summary
    check(summary["accepted_rows"] == COURSE_COUNTS["records"], "accepted rows")
    check(summary["rejected_rows"] == summary["duplicates_removed"] == 0, "retain all rows")
    commit = submit("/imports/", action="commit", token=client.session["pending_import"]["token"])
    check(commit.status_code == 302 and ImportBatch.objects.count() == 1, "single import")
    check(ImportBatch.objects.get().summary == summary, "preview and committed batch agree")
    records = fetch(client, "/records/", member_number="1808")
    check(records.context["page_obj"].paginator.count == 10, "filtered record count")
    edit = fetch(client, "/records/1/edit/")
    check(b'value="2015-07-21"' in edit.content, "stored editing date")
    return summary


def sql_evidence(client, output: Path, ranking: list[tuple]) -> list[str]:
    """Save the exact Django SQL, bound parameters and actual rows for two scopes."""
    from django.core.management import call_command
    from django.db.migrations.recorder import MigrationRecorder

    from database.queries import QUERY_CATALOG

    output.mkdir()
    migrations = list(
        MigrationRecorder.Migration.objects.filter(app="database")
        .order_by("name").values_list("name", flat=True)
    )
    blocks = [
        "-- SQLite schema generated with Django sqlmigrate for the database application.",
        "-- For a working system run python manage.py migrate in the source directory.",
        "-- Foreign keys to auth_user depend on Django authentication migrations.",
        "-- The application also requires contenttypes and sessions migrations.",
    ]
    for migration in migrations:
        sql = call_command("sqlmigrate", "database", migration, stdout=io.StringIO(), no_color=True)
        check(bool(sql.strip()), f"SQL migration {migration}")
        blocks.extend([f"-- {migration}", sql.strip()])
    (output / "schema.sql").write_text("\n\n".join(blocks) + "\n", "utf-8")
    results = {}
    text = [
        "# SQL explorer results",
        "Each query below ran through the application with a result limit of 10. "
        "The final bound parameter is 11 because the application reads one extra row to "
        "detect truncation. A truncated table shows only its first 10 results. "
        "Django binds the values separately to the `%s` placeholders.",
    ]
    for scope, filters in [("All baskets", {}), ("Member 1808", {"member_number": "1808"})]:
        results[scope] = {}
        text.append(f"## {scope}")
        for name, description in QUERY_CATALOG.items():
            response = fetch(client, "/queries/", query_name=name, limit=10, **filters)
            query = response.context["result"]
            if name == "overview":
                counts = dict(zip(query.columns, query.rows[0], strict=True))
                check(counts["record_count"] == (10 if filters else 38765), "SQL scope count")
            if name == "member_activity" and not filters:
                check(
                    [row[:3] for row in query.rows] == ranking[:10], "SQL and overview top ten"
                )
            if name == "filtered_records" and filters:
                check(len(query.rows) == 10 and not query.truncated, "member 1808 rows")
            results[scope][name] = {
                "sql": query.sql, "parameters": query.parameters, "columns": query.columns,
                "rows": query.rows, "truncated": query.truncated,
            }
            status = "the first 10 rows" if query.truncated else "all matching rows"
            table = [query.columns, ["---"] * len(query.columns), *query.rows]
            text.extend([
                f"### {name.replace('_', ' ').capitalize()}",
                f"{description} The table shows {status}.",
                f"```sql\n{query.sql}\n```",
                f"Bound values in order are `{json.dumps(query.parameters, default=str)}`.",
                "\n".join("| " + " | ".join(map(str, row)) + " |" for row in table),
            ])
    write_json(output / "queries.json", results)
    (output / "results.md").write_text("\n\n".join(text) + "\n", "utf-8")
    return migrations


def cross_check(source: bytes, output: Path, analysis: dict, recommendations: list[dict]) -> dict:
    """Recount observations and pairs with the standard library, independently of the ORM."""
    from database.models import BasketItem

    original = Counter()
    baskets = defaultdict(set)
    member_rows = Counter()
    for row in csv_rows(source):
        member = row["Member_number"].strip()
        day = datetime.strptime(row["Date"], "%d-%m-%Y").date().isoformat()
        item = " ".join(unicodedata.normalize("NFKC", row["itemDescription"]).casefold().split())
        original[member, day, item] += 1
        baskets[member, day].add(item)
        member_rows[member] += 1
    stored = Counter(
        (member, day.isoformat(), item)
        for member, day, item in BasketItem.objects.values_list(
            "transaction__member_id", "transaction__date", "item__name"
        ).iterator()
    )
    exported = Counter(
        (row["Member_number"], row["Date"], row["itemDescription"])
        for row in csv_rows((output / "cleaned_records.csv").read_bytes())
    )
    check(original == stored == exported, "normalised input, database and exported records")
    member_counts = Counter(member for member, _ in baskets)
    ranking = sorted(
        ((member, count, member_rows[member]) for member, count in member_counts.items()),
        key=lambda row: (-row[1], -row[2], row[0]),
    )
    page_members = [
        (row["member"], row["baskets"], row["records"]) for row in analysis["member_activity"]
    ]
    csv_members = [
        (row["Member_number"], int(row["baskets"]), int(row["records"]))
        for row in csv_rows((output / "member_activity.csv").read_bytes())
    ]
    check(ranking == csv_members == page_members, "all member ranks")
    check(ranking[0] == ("3737", 11, 33), "tie breaker")
    appearances = Counter()
    pairs = Counter()
    for basket in baskets.values():
        appearances.update(basket)
        pairs.update(combinations(sorted(basket), 2))
    check(len(pairs) == 6260 and pairs.total() == 37686, "distinct and weighted edge counts")
    neighbours = sorted(
        ((pair[1] if pair[0] == "whole milk" else pair[0], count)
         for pair, count in pairs.items() if "whole milk" in pair),
        key=lambda row: (-row[1], row[0]),
    )
    check(len(recommendations) == 5, "top five recommendations")
    for row, (target, count) in zip(recommendations, neighbours[:5], strict=True):
        check((row["item"], row["cooccurrence"]) == (target, count), "neighbour rank")
        confidence = count / appearances["whole milk"]
        baseline = appearances[target] / len(baskets)
        for metric, expected in {
            "support": count / len(baskets), "confidence": confidence,
            "baseline_rate": baseline, "lift": confidence / baseline,
        }.items():
            check(isclose(row[metric], expected), f"recommendation {metric}")
    return {
        "members": ranking, "weighted_pair_count": pairs.total(), "distinct_edges": len(pairs),
        "duplicate_groups": sum(n > 1 for n in original.values()),
        "excess_observations": original.total() - len(original),
        "size_counts": dict(sorted(Counter(map(len, baskets.values())).items())),
    }


def write_index(output: Path, analysis: dict, recommendations: list[dict], checks: dict) -> None:
    """Explain the measured course results alongside each exported chart."""
    total = analysis["summary"]["baskets"]
    sizes = checks["size_counts"]
    item = analysis["item_frequency"][0]
    peak = max(analysis["monthly_activity"], key=lambda row: row["baskets"])
    leaders = analysis["member_activity"]
    first = recommendations[0]
    check(item["item"] == "whole milk" and first["item"] == "other vegetables", "course example")
    tied = sum(row["baskets"] == leaders[0]["baskets"] for row in leaders)
    rows = [
        f'| {r["item"]} | {r["cooccurrence"]} | {r["support"]:.2%} | '
        f'{r["confidence"]:.2%} | {r["baseline_rate"]:.2%} | {r["lift"]:.3f} |'
        for r in recommendations
    ]
    index = f"""# BasketLab · Evidence from the course CSV

**Supermarket Basket Data Management and AI-Ready Analytics System**

The confirmed import retained 38,765 observations from 3,898 members. Grouping by member and
calendar date yields 14,963 baskets containing 167 distinct products. Multiple visits on the
same date cannot be separated. Product counts do not measure units sold or revenue.

## Reproduce the checks

From the source directory, use the project Python environment and a fresh output directory.
The command below assumes the source CSV is one directory above the project.

```shell
python tests/build_evidence.py --dataset ../Supermarket_dataset_PAI.csv --output ../Evidence_rebuilt
```

The script creates a temporary SQLite database, applies the migrations, signs in through the
Django test client with CSRF checks on, previews the file and confirms one append. The original
CSV uses DD-MM-YYYY. The exported [cleaned records](cleaned_records.csv) use ISO dates and
the original three column names. To reproduce the totals, import this export into an empty
database using YYYY-MM-DD and preserve repeats. Appending it to the source data would count
each observation twice.
The script checks every normalised triple and its multiplicity against the database and export.
There were {checks["duplicate_groups"]:,} groups with repeated triples. Exact deduplication
would remove {checks["excess_observations"]:,} rows. The selected policy retains them because
the source has no quantity or receipt identifier.

## Database and query results

The [business schema](sql/schema.sql) contains the SQL generated by Django for the application
migrations. Its foreign keys reference the Django authentication tables. Run
`python manage.py migrate` to initialise all tables, including authentication, content types
and sessions. The schema file is for inspection. It contains no user accounts. Migration
`0003_datasetrevision` also initialises a version identifier in Python. The SQL script alone
cannot perform that step.

[SQL explorer results](sql/results.md) show the eight parameterised reports, bound values
and actual result rows, both unfiltered and for member 1808. The member filter returns 10
item observations. [Machine-readable results](sql/queries.json) preserve the truncation flags.
The [complete member table](member_activity.csv) covers all 3,898 members.
The [summary](summary.csv) gives counts and descriptive statistics.

## Six charts from the same selection

![Top {checks["displayed_bars"]["items"]} products by basket count](charts/items.svg)

**Figure 1. Product reach.** Whole milk appears in {item["baskets"]:,} baskets
({item["baskets"] / total:.2%}) across {item["records"]:,} rows. Count a product once per
basket when assessing how often shoppers included it.

![Observed baskets per month](charts/trend.svg)

**Figure 2. Monthly activity.** The busiest observed month was {peak["month"]}, with
{peak["baskets"]:,} baskets. Compare trading days and data coverage before using the peak for
staffing decisions.

![Distribution of distinct items per basket](charts/sizes.svg)

**Figure 3. Basket size.** Exactly two distinct items occur in {sizes[2]:,} baskets
({sizes[2] / total:.2%}). Two-item combinations are a relevant starting point for exploring
product relationships.

![Empirical cumulative proportion by basket size](charts/ecdf.svg)

**Figure 4. Cumulative basket size.** {sum(n for k, n in sizes.items() if k <= 3) / total:.2%}
of baskets have at most three distinct items. Offers requiring four or more different
products would match only a small share of the observed baskets.

![Top {checks["displayed_bars"]["members"]} members by shopping days](charts/members.svg)

**Figure 5. Member activity.** {tied} members tie at {leaders[0]["baskets"]} baskets.
Member {leaders[0]["member"]} ranks first with {leaders[0]["records"]} item records.
The order uses descending baskets, descending records and ascending member number.
Visit frequency alone cannot establish customer spend.

## Whole milk and related items

The graph has {checks["distinct_edges"]:,} undirected edges. Each basket contributes one
unit to each distinct pair it contains. Table 1 uses all dates and members, no product
filter and a minimum of 20 shared baskets. It ranks by shared baskets, then item name.
The [recommendation output](recommendations.json) retains the raw ratios and denominators.

**Table 1. Five highest-weight neighbours of whole milk**

| Related item | Shared baskets | Support | Confidence | Baseline | Lift |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(rows)}

The leading pair occurs in {first["cooccurrence"]:,} of {total:,} baskets
({first["support"]:.2%} support). Among the {first["source_baskets"]:,} baskets with whole
milk, {first["confidence"]:.2%} contain other vegetables. The baseline is
{first["target_baskets"]:,} out of {total:,} ({first["baseline_rate"]:.2%}).
Dividing confidence by this baseline gives lift {first["lift"]:.3f}. The pair occurs less
often than independence would predict. High shared volume alone does not justify a bundle
promotion. Any effect on sales would need a separate test.

[Verification details](checks.json) include the source digest, cleaning rules and counts.

![Positive lift network](charts/network.svg)

**Figure 6. Above-baseline network.** The diagram shows the {checks["network_pairs"]} pairs
with the highest lift above one among pairs sharing at least 20 baskets.
These pairs connect {checks["network_products"]} products. Each product’s weighted degree sums
shared counts across all neighbours, including unplotted products. This favours items
in large baskets. It does not measure incremental demand.

Changing only the ranking to [lift](ranked_by_lift.json) puts semi-finished bread first
for whole milk. The pair occupies 25 baskets with lift 1.115. Only three eligible
neighbours exceed one. The last two rows are still below baseline. The 10,012 baskets
with exactly two products each supply just one edge, making the choice of population
and threshold consequential. A sensitivity check by member is reported separately.
"""
    (output / "README.md").write_text(index, "utf-8")


def build(source: bytes, output: Path) -> None:
    """Produce artifacts only after exercising the application's public views."""
    from django.core.management import call_command
    from django.template.loader import render_to_string
    from django.test import Client

    from frontend.charts import VisualisationService

    call_command("migrate", interactive=False, verbosity=0)
    client = Client(enforce_csrf_checks=True)
    cleaning = import_course(client, source)
    criteria = {"item": "Whole Milk", "top_k": 5, "min_shared_baskets": 20, "rank_by": "count"}
    page = fetch(client, "/analytics/", **criteria)
    analysis = page.context["analysis"]
    check(analysis["summary"] == COURSE_COUNTS, "course totals")
    recommendations = page.context["recommendations"]
    write_json(output / "recommendations.json", {
        "filters": {}, "query": criteria, "normalised_item": "whole milk",
        "graph": page.context["graph_info"], "results": recommendations,
    })
    for name, url, params in [
        ("cleaned_records.csv", "/exports/records/", {"mode": "raw"}),
        ("member_activity.csv", "/exports/members/", {"mode": "raw"}),
        ("summary.csv", "/exports/summary/", {}),
    ]:
        response = fetch(client, url, **params)
        check(response["Content-Type"].startswith("text/csv"), name)
        (output / name).write_bytes(response.content)
    checks = cross_check(source, output, analysis, recommendations)
    migrations = sql_evidence(client, output / "sql", checks.pop("members"))
    (output / "charts").mkdir()
    checks["displayed_bars"] = {}
    for kind in CHARTS:
        svg = fetch(client, f"/charts/{kind}.svg").content
        root = ET.fromstring(svg)
        check(root.tag == "{http://www.w3.org/2000/svg}svg", f"{kind} SVG")
        check(svg == VisualisationService().render(kind, analysis), f"{kind} matches overview")
        if kind in BAR_RANKINGS:
            table, key, limit = BAR_RANKINGS[kind]
            titles = [node.text for node in root.findall(".//{*}rect/{*}title")]
            expected = [
                f'{row[key]}: {row["baskets"]:,} baskets' for row in analysis[table][:limit]
            ]
            check(len(titles) == limit and titles == expected, f"{kind} bar ranking")
            checks["displayed_bars"][kind] = len(titles)
        (output / "charts" / f"{kind}.svg").write_bytes(svg)

    ranked_page = fetch(client, "/analytics/", item="whole milk")
    ranked = ranked_page.context
    top = ranked["recommendations"][0]
    check((top["item"], top["cooccurrence"]) == ("semi-finished bread", 25), "lift ranking")
    check(sum(r["lift"] > 1 for r in ranked["recommendations"]) == 3, "positive milk pairs")
    write_json(output / "ranked_by_lift.json", ranked["recommendations"])
    network = ranked["network"]
    rendered = render_to_string("network.svg", {"network": network})
    check(rendered in ranked_page.content.decode(ranked_page.charset), "embedded network")
    root = ET.fromstring(rendered)
    check(root.tag == "{http://www.w3.org/2000/svg}svg", "network SVG")
    checks["network_pairs"] = len(root.findall(".//{*}path"))
    checks["network_products"] = len(root.findall(".//{*}circle"))
    check(checks["network_pairs"] == len(network["arcs"]) == 20, "displayed pairs")
    check(checks["network_products"] == len(network["nodes"]) == 28, "displayed products")
    (output / "charts" / "network.svg").write_text(rendered, encoding="utf-8")
    write_index(output, analysis, recommendations, checks)
    write_json(output / "checks.json", {
        "source_sha256": hashlib.sha256(source).hexdigest(), "cleaning": cleaning,
        "totals": analysis["summary"], "application_migrations": migrations,
        "normalised_input_equals_database_and_export": True, "verified_member_ranks": 3898,
        "verified_recommendations": len(recommendations), "verified_charts": [*CHARTS, "network"],
        **checks,
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT.parent / "Evidence")
    args = parser.parse_args()
    target = args.output.resolve()
    if target.exists():
        parser.error("Choose a new output directory. Existing files will not be replaced.")
    source = args.dataset.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="basket-evidence-", dir=target.parent) as temporary:
        workspace = Path(temporary)
        storage = workspace / "private"
        output = workspace / "evidence"
        output.mkdir()
        sys.path.insert(0, str(ROOT))
        os.environ.update(
            DJANGO_SETTINGS_MODULE="backend.settings", BASKET_STORAGE_DIR=str(storage),
            BASKET_ENV="development", DJANGO_ALLOWED_HOSTS="testserver",
            BASKET_SECURE_LOCAL="0", BASKET_HTTPS_LOCAL="0",
            DJANGO_SECRET_KEY=secrets.token_urlsafe(56),
        )
        import django

        django.setup()
        from django.conf import settings
        from django.db import connections
        from django.test.utils import setup_test_environment, teardown_test_environment

        setup_test_environment()
        try:
            db = Path(settings.DATABASES["default"]["NAME"]).resolve()
            check(db.is_relative_to(storage.resolve()), "private temporary database")
            build(source, output)
        finally:
            teardown_test_environment()
            connections.close_all()
            logging.shutdown()
        output.rename(target)
    print("Verified the course exports, member ranking, SQL, six charts and recommendations.")


if __name__ == "__main__":
    main()
