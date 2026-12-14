"""Reuse bounded graphs, rendered charts and summary statistics for one data revision.

The application's view permission covers the same basket dataset for every viewer.
Authorisation remains in the views, before any lookup. If per-user data scopes are
introduced, the authorised scope must also form part of the cache key.
"""

import json
from collections.abc import Callable
from dataclasses import asdict
from hashlib import sha256

from django.core.cache import cache
from django.db import connection, transaction

from backend.config import limit
from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ConflictError
from backend.services.analytics import BasketAnalytics
from backend.services.item_graph import ItemCooccurrenceGraph
from database.models import DatasetRevision

RecordLoader = Callable[[FilterCriteria], list[BasketRecord]]
ChartRenderer = Callable[[str, dict], bytes]
CHART_KINDS = ("items", "trend", "sizes", "ecdf", "members")
TTL_SECONDS = 60
MAX_SVG_BYTES = 128 * 1024
MAX_CACHED_VERTICES = 500
MAX_CACHED_EDGES = 10_000


def _cache_key(criteria: FilterCriteria, expected_version: str | None = None) -> str | None:
    """Scope each key to the database, committed data version, filters and row budget."""
    revision = DatasetRevision.objects.filter(pk=1).values_list("token", flat=True).first()
    scope = [connection.settings_dict["NAME"], revision, asdict(criteria), limit("analysis_rows")]
    encoded = json.dumps(scope, sort_keys=True, default=str).encode("utf-8")
    version = sha256(encoded).hexdigest()
    if expected_version is not None and version != expected_version:
        raise ConflictError("The data changed. Refresh the overview to reload its charts.")
    # A flushed test database may have no version until its first repository write.
    return "basket:v4:" + version if revision is not None else None


def overview_is_current(criteria: FilterCriteria, key: str | None) -> bool:
    """Check that an independently loaded baseline still belongs to this overview."""
    return _cache_key(criteria) == key


def _calculate(
    criteria: FilterCriteria, load: RecordLoader, render_chart: ChartRenderer,
    expected_version: str | None = None,
) -> tuple[list[BasketRecord], dict, dict, str | None]:
    """Read one SQLite snapshot, then release the read lock before computing the visuals."""
    with transaction.atomic():
        key = _cache_key(criteria, expected_version)
        records = load(criteria)
    analysis = BasketAnalytics().analyse(records)
    charts = {kind: render_chart(kind, analysis) for kind in CHART_KINDS}
    outputs = {
        "charts": charts,
        "summary": analysis["summary"],
        "size_statistics": analysis["size_statistics"],
    }
    if key and sum(map(len, charts.values())) <= MAX_SVG_BYTES:
        # A caller may itself be inside an atomic block. Discard its callback on rollback.
        transaction.on_commit(lambda: cache.set(key, outputs, timeout=TTL_SECONDS))
    return records, analysis, outputs, key


def analyse_overview(
    criteria: FilterCriteria, load: RecordLoader, render_chart: ChartRenderer
) -> tuple[list[BasketRecord], dict, str | None]:
    """Return the version read with these records, never a newer revision."""
    records, analysis, _, key = _calculate(criteria, load, render_chart)
    return records, analysis, key


def graph_for(records: list[BasketRecord], key: str | None) -> ItemCooccurrenceGraph:
    """Reuse a complete graph across ranking choices without caching raw baskets."""
    budget = limit("graph_pair_operations")
    graph_key = f"{key}:graph:{budget}" if key else None
    cached = cache.get(graph_key) if graph_key else None
    if cached is not None:
        return cached
    graph = ItemCooccurrenceGraph(max_pair_operations=budget)
    graph.build(
        (record.item_description for record in basket)
        for basket in BasketAnalytics.group_baskets(records).values()
    )
    if (
        graph_key
        and graph.node_count <= MAX_CACHED_VERTICES
        and graph.edge_count <= MAX_CACHED_EDGES
    ):
        transaction.on_commit(lambda: cache.set(graph_key, graph, timeout=TTL_SECONDS))
    return graph


def baseline_graph(criteria: FilterCriteria, load: RecordLoader) -> ItemCooccurrenceGraph:
    """Build the unconditioned graph that lift needs for a product-filtered overview."""
    with transaction.atomic():
        key = _cache_key(criteria)
        if key:
            graph = cache.get(f"{key}:graph:{limit('graph_pair_operations')}")
            if graph is not None:
                return graph
        records = load(criteria)
    return graph_for(records, key)


def _outputs(
    criteria: FilterCriteria, load: RecordLoader, render_chart: ChartRenderer,
    expected_version: str | None = None,
) -> dict:
    """Support direct chart requests as well as images following a rendered overview."""
    key = _cache_key(criteria, expected_version)
    cached = cache.get(key) if key else None
    if cached is not None:
        return cached
    # Re-read the version with the records in case a writer committed after the lookup.
    return _calculate(criteria, load, render_chart, expected_version)[2]


def chart_svg(
    criteria: FilterCriteria, kind: str, load: RecordLoader, render_chart: ChartRenderer,
    *, expected_version: str | None = None,
) -> bytes:
    """Fetch a validated chart by name, never caching the page or user session."""
    return _outputs(criteria, load, render_chart, expected_version)["charts"][kind]


def summary_analysis(
    criteria: FilterCriteria, load: RecordLoader, render_chart: ChartRenderer
) -> dict:
    """Expose just the two groups of scalar values consumed by the CSV exporter."""
    outputs = _outputs(criteria, load, render_chart)
    return {name: outputs[name] for name in ("summary", "size_statistics")}
