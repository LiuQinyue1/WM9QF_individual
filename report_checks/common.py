"""Load the course CSV into member-day baskets without importing the Django application."""

import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from itertools import combinations

Row = tuple[str, date, str]
BasketKey = tuple[str, date]
Pair = tuple[str, str]

DEFAULT_CSV = "Supermarket_dataset_PAI.csv"


def normalise(name: str) -> str:
    """Trim, collapse inner whitespace and lower-case an item name, as the cleaner does."""
    return re.sub(r"\s+", " ", name.strip()).lower()


def csv_path() -> str:
    """Return the CSV path given on the command line, or the default file name."""
    return sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CSV


def load_rows(path: str) -> list[Row]:
    """Read every observation as (member number, date, normalised item name)."""
    rows: list[Row] = []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for record in csv.DictReader(handle):
            day = datetime.strptime(record["Date"].strip(), "%d-%m-%Y").date()
            item = normalise(record["itemDescription"])
            rows.append((record["Member_number"].strip(), day, item))
    return rows


def group_baskets(rows: list[Row]) -> dict[BasketKey, list[str]]:
    """Group observations by member and date. Repeated rows are kept."""
    baskets: dict[BasketKey, list[str]] = defaultdict(list)
    for member, day, item in rows:
        baskets[(member, day)].append(item)
    return dict(baskets)


def build_graph(baskets: dict[BasketKey, list[str]]) -> tuple[Counter[str], Counter[Pair]]:
    """Count item coverage and shared baskets, counting each item once per basket."""
    coverage: Counter[str] = Counter()
    pairs: Counter[Pair] = Counter()
    for items in baskets.values():
        distinct = sorted(set(items))
        coverage.update(distinct)
        pairs.update(combinations(distinct, 2))
    return coverage, pairs


def neighbours(pairs: Counter[Pair]) -> dict[str, dict[str, int]]:
    """Turn pair counts into a symmetric adjacency mapping."""
    adjacency: dict[str, dict[str, int]] = defaultdict(dict)
    for (left, right), count in pairs.items():
        adjacency[left][right] = count
        adjacency[right][left] = count
    return adjacency
