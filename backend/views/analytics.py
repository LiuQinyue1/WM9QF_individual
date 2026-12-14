"""Analysis pages preserve complete baskets and report resource limits explicitly."""

from dataclasses import replace
from heapq import nsmallest

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ConflictError, ResourceLimitError
from backend.forms import RecommendationForm
from backend.permissions import require_action
from backend.services.analysis_reuse import (
    analyse_overview, baseline_graph, graph_for, overview_is_current,
)
from backend.services.item_graph import ItemCooccurrenceGraph
from backend.services.recommendation import RecommendationService
from frontend.activity import UNITS, WINDOWS, activity_data
from frontend.dashboard import dashboard_data
from frontend.network import association_rows, layout_network

from .common import analysis_records, error_response, filters_from_request, render_chart


def _item_choices(graph: ItemCooccurrenceGraph, term: str = "") -> list[tuple[str, int]]:
    """Bound the page size but search the entire recommendation graph on submission."""
    candidates = (
        (name, graph.item_baskets(name)) for name in graph.adjacency if term in name
    )
    return nsmallest(8 if term else 500, candidates, key=lambda row: (-row[1], row[0]))


def _overview_with_graphs(
    criteria: FilterCriteria,
) -> tuple[list[BasketRecord], dict, ItemCooccurrenceGraph | None]:
    """Retry once if a write separates the overview and unconditioned baseline reads."""
    for _ in range(2):
        records, analysis, key = analyse_overview(criteria, analysis_records, render_chart)
        results = {"analysis": analysis, "chart_version": key.rsplit(":", 1)[-1] if key else ""}
        try:
            graph = graph_for(records, key)
            results["pairs"] = RecommendationService(graph).common_pairs()
            if criteria.item_description:
                # Lift needs the population before conditioning on a product name.
                baseline = replace(criteria, item_description="", item_exact=False)
                graph = baseline_graph(baseline, analysis_records)
                if not overview_is_current(criteria, key):
                    continue
        except ResourceLimitError as exc:
            results["graph_info"] = {"error": str(exc)}
            graph = None
        return records, results, graph
    raise ConflictError("The data changed during analysis. Refresh the overview to try again.")


@require_action("view")
@require_http_methods(["GET"])
def analytics(request: HttpRequest) -> HttpResponse:
    """Display descriptive statistics and bounded item co-occurrence analysis."""
    filter_form, criteria, query = filters_from_request(
        request, extra=(*RecommendationForm.base_fields, "interval", "window", "activity_page")
    )
    interval = request.GET.get("interval", "month")
    window = request.GET.get("window", "all")
    if interval not in UNITS or window not in WINDOWS:
        return error_response(request, "Choose a valid period and range for basket activity.")
    recommendation_form = RecommendationForm(
        {
            "item": request.GET.get("item", ""),
            "top_k": request.GET.get("top_k", "5"),
            "min_shared_baskets": request.GET.get(
                "min_shared_baskets", RecommendationForm.DEFAULT_MINIMUM
            ),
            "rank_by": request.GET.get("rank_by", "lift"),
        }
    )
    context = {
        "filter_form": filter_form,
        "filter_query": query,
        "recommendation_form": recommendation_form,
        "recommendations": [],
        "pairs": [],
        "graph_info": {},
    }
    recommendation_valid = recommendation_form.is_valid()
    if criteria is None or not recommendation_valid:
        return render(request, "analytics.html", context, status=400)
    try:
        records, results, graph = _overview_with_graphs(criteria)
        context.update(results)
    except ConflictError as exc:
        return error_response(request, str(exc), status=409)
    except ResourceLimitError as exc:
        return error_response(request, str(exc), status=413)
    context["dashboard"] = dashboard_data(records, context["analysis"], criteria=criteria)
    context["activity"] = activity_data(
        records, context["analysis"], context["dashboard"], interval, window,
        request.GET.get("activity_page"),
    )
    context["results_ready"] = True
    options = recommendation_form.cleaned_data
    item = options["item"]
    minimum = options["min_shared_baskets"] or RecommendationForm.DEFAULT_MINIMUM
    context["minimum"] = minimum
    context["rank_label"] = dict(RecommendationForm.RANKINGS)[options["rank_by"]]
    context["source_item"] = item
    if graph is not None:
        service = RecommendationService(graph)
        context["graph_info"] = {"nodes": graph.node_count, "edges": graph.edge_count}
        context["baseline_baskets"] = graph.basket_count
        context["item_choices"] = _item_choices(graph)
        edges = service.network_edges(min_shared_baskets=minimum)
        context["network"] = layout_network(edges, graph.weighted_degree)
        if item:
            context["source_baskets"] = graph.item_baskets(item)
            if not context["source_baskets"]:
                context["item_matches"] = _item_choices(graph, item)
            context["source_degree"] = graph.weighted_degree(item)
            context["recommendations"] = service.associations(
                item, top_k=options["top_k"] or 5,
                min_shared_baskets=minimum, rank_by=options["rank_by"],
            )
            context["recommendation_rows"] = association_rows(context["recommendations"])
    return render(request, "analytics.html", context)
