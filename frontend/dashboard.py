"""Build display values from the same in-memory selection used by the charts."""

from datetime import date

from backend.domain import BasketRecord, FilterCriteria
from frontend.charts import histogram_rows


def _line(rows: list[dict], key: str) -> str:
    """Plot up to 24 observed months with equal calendar spacing and local scales."""
    window = rows[-24:]
    if len(window) < 2:
        return ""
    months = [entry["ordinal"] for entry in window]
    values = [entry[key] for entry in window]
    low, high = min(values), max(values)
    span = months[-1] - months[0]
    points = []
    for month, value in zip(months, values, strict=True):
        x = 2 + (month - months[0]) * 100 / span
        y = 19 if high == low else 34 - (value - low) * 29 / (high - low)
        points.append(f"{x:.2f},{y:.2f}")
    return " ".join(points)


def _item_chart_text(analysis: dict, criteria: FilterCriteria | None) -> dict[str, str]:
    """Explain the current ranking using only the rows already shown in the chart."""
    total = analysis["summary"]["baskets"]
    term = criteria.item_description if criteria else ""
    if not term:
        return {
            "scope": "Items ranked by how many baskets contain them.",
            "tip": (
                "Each basket counts once per item, even if the item is listed several times. "
                "Open Item frequencies to compare basket counts with individual records."
            ),
        }

    label = term if len(term) <= 24 else term[:23] + "…"
    if total == 1:
        scope = f"One basket matches “{label}”. All its items count."
    else:
        scope = f"{total:,} baskets match “{label}”. Other items in those baskets count too."

    # Pick a short, visible example. Never infer or change which baskets matched.
    query = term.casefold()
    example = ""
    for row in analysis["item_frequency"][:10]:
        name = row["item"]
        matches = name.casefold() == query if criteria.item_exact else query in name.casefold()
        if matches or len(name) > 32:
            continue
        if total == 1:
            example = f"The same basket also contains “{name}”. "
        else:
            n = row["baskets"]
            verb = "contains" if n == 1 else "contain"
            example = f"For example, {n:,} of the {total:,} matching baskets also {verb} “{name}”. "
        break
    return {
        "scope": scope,
        "tip": (
            "Each bar shows how many baskets contain that item. "
            f"{example}Repeated entries in one basket count once."
        ),
    }


def dashboard_data(
    records: list[BasketRecord], analysis: dict, *, criteria: FilterCriteria | None = None
) -> dict:
    """Format prepared statistics for the cards, text tables and mini charts."""
    monthly = []
    for entry in analysis["monthly_metrics"]:
        year, number = map(int, entry["month"].split("-"))
        monthly.append({**entry, "ordinal": year * 12 + number})
    tips = {
        "records": (
            "Every item row counts, including repeated entries. "
            "This total does not measure units sold."
        ),
        "baskets": (
            "One member on one date counts as one basket, "
            "even when several item rows share that date."
        ),
        "members": (
            "Each member ID counts once across the selection, "
            "even if it appears in several months."
        ),
        "items": (
            "Each different product name counts once across the selection, "
            "regardless of how often it appears."
        ),
    }
    metrics = []
    for key, label, icon in (
        ("records", "Item records", "records"),
        ("baskets", "Baskets", "basket"),
        ("members", "Members", "members"),
        ("items", "Distinct items", "box"),
    ):
        metrics.append({
            "key": key, "label": label, "icon": icon, "tip": tips[key],
            "total": f'{analysis["summary"][key]:,}',
            "line": _line(monthly, key),
        })
    days = analysis["daily_activity"]
    cumulative = [
        {
            "size": row["size"], "total": row["total"], "exact": row["exact"],
            "percent": row["proportion"] * 100,
        }
        for row in analysis["size_distribution"]
    ]
    return {
        "metrics": metrics,
        "item_chart": _item_chart_text(analysis, criteria),
        "cumulative": cumulative,
        "cover_95": analysis["cover_95"],
        "member_height": max(420, 20 + 40 * min(len(analysis["member_activity"]), 20)),
        "monthly": monthly,
        "start": date.fromisoformat(days[0]["date"]) if days else None,
        "end": date.fromisoformat(days[-1]["date"]) if days else None,
        "bins": histogram_rows(analysis["basket_sizes"]),
    }
