"""Present association rates and lay out connected products on consecutive rows."""

from collections.abc import Callable
from math import sqrt

from backend.services.item_graph import components_from_edges


def _lift_label(value: float) -> str:
    """Keep the direction visible when three decimal places would show independence."""
    label = f"{value:.3f}"
    if value != 1 and label == "1.000":
        label = f"{value:.6f}"
        if label == "1.000000":
            return "< 1" if value < 1 else "> 1"
    return label


def association_rows(rows: list[dict]) -> list[dict]:
    """Add display precision without changing raw scores or their ranking."""
    result = []
    for row in rows:
        confidence, baseline = row["confidence_pct"], row["baseline_pct"]
        digits = 2
        if row["lift"] != 1 and f"{confidence:.2f}" == f"{baseline:.2f}":
            digits = 5
        result.append({**row, "rate_digits": digits, "lift_label": _lift_label(row["lift"])})
    return result


def layout_network(edges: list[dict], weighted_degree: Callable[[str], int]) -> dict:
    """Lay out a small undirected subgraph without duplicating shared vertices."""
    if not edges:
        return {}
    visible_pairs = ((edge["item_a"], edge["item_b"]) for edge in edges)
    positions = {}
    nodes = []
    y = 30
    # Only visible links determine grouping. Node size still uses full-graph degree.
    for component in components_from_edges(visible_pairs):
        y += 9
        for name in component:
            positions[name] = y
            degree = weighted_degree(name)
            nodes.append({
                "name": name, "label": name if len(name) <= 24 else name[:23] + "…",
                "degree": degree, "y": y,
            })
            y += 25
    largest = max(n["degree"] for n in nodes)
    peak = max(e["baskets"] for e in edges)
    arcs = []
    for node in nodes:
        node["radius"] = round(3 + 5 * sqrt(node["degree"] / largest), 2)
    for edge in edges:
        y1, y2 = positions[edge["item_a"]], positions[edge["item_b"]]
        span = abs(y2 - y1)
        reach = round(38 + 185 * span / (span + 110), 1)
        arcs.append({
            "lift_label": _lift_label(edge["lift"]),
            **edge, "y1": y1, "y2": y2, "control": 260 + reach,
            "width": round(1.6 + 4 * edge["baskets"] / peak, 2),
        })
    return {"nodes": nodes, "arcs": arcs, "height": y + 4}
