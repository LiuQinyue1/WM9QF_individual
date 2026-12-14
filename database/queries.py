"""Fixed, parameterised SQL reports. Item searches preserve whole baskets."""

from contextlib import nullcontext

from django.db import connection, transaction
from django.db.backends.utils import CursorWrapper

from backend.config import limit as configured_limit
from backend.domain import FilterCriteria, QueryResult
from backend.exceptions import ResourceLimitError, ValidationError

QUERY_CATALOG = {
    "overview": "Counts and date range for the selected complete baskets.",
    "item_frequency": "Item observation counts and the number of baskets containing each item.",
    "member_activity": "Basket, observation and distinct item counts for each member.",
    "daily_activity": "Daily basket, member and observation counts.",
    "monthly_activity": "Monthly basket, member and observation counts.",
    "common_pairs": "Item pairs ranked by the number of baskets containing both items.",
    "basket_sizes": "Observation and distinct item counts for each member/date basket.",
    "filtered_records": "Retained observations in the selected complete baskets.",
}

# Every identifier and SQL expression is authored here. User input is only data.
_REPORT_SQL = {
    "overview": """
SELECT COUNT(DISTINCT member_number) AS member_count,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT item_id) AS item_count,
       COUNT(*) AS record_count,
       MIN(transaction_date) AS first_date,
       MAX(transaction_date) AS last_date
FROM selected_rows""",
    "item_frequency": """
SELECT item_description, COUNT(*) AS observation_count,
       COUNT(DISTINCT transaction_id) AS basket_count
FROM selected_rows
GROUP BY item_id, item_description
ORDER BY observation_count DESC, item_description ASC""",
    "member_activity": """
SELECT member_number, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY member_number
ORDER BY basket_count DESC, observation_count DESC, member_number ASC""",
    "daily_activity": """
SELECT transaction_date, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY transaction_date
ORDER BY transaction_date ASC""",
    # Django's parameterised cursor converts %% to a literal % for SQLite.
    "monthly_activity": """
SELECT strftime('%%Y-%%m', transaction_date) AS month,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY month
ORDER BY month ASC""",
    "common_pairs": """,
basket_items_once AS (
    SELECT DISTINCT transaction_id, item_description FROM selected_rows
)
SELECT a.item_description AS item_a, b.item_description AS item_b, COUNT(*) AS baskets
FROM basket_items_once AS a
INNER JOIN basket_items_once AS b
    ON a.transaction_id = b.transaction_id AND a.item_description < b.item_description
GROUP BY a.item_description, b.item_description
ORDER BY baskets DESC, item_a ASC, item_b ASC""",
    "basket_sizes": """
SELECT transaction_id, member_number, transaction_date,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY transaction_id, member_number, transaction_date
ORDER BY transaction_date ASC, member_number ASC, transaction_id ASC""",
    "filtered_records": """
SELECT record_id, member_number, transaction_date, item_description, source_row, version
FROM selected_rows
ORDER BY transaction_date ASC, member_number ASC, record_id ASC""",
}


def _selection(filters: FilterCriteria) -> tuple[str, list]:
    """Apply the scope in the same order as BasketRepository.queryset."""
    filters.validate()
    conditions = []
    parameters = []
    if filters.member_number:
        conditions.append("t.member_number = %s")
        parameters.append(filters.member_number)
    if filters.start_date:
        conditions.append("t.date >= %s")
        parameters.append(filters.start_date)
    if filters.end_date:
        conditions.append("t.date <= %s")
        parameters.append(filters.end_date)
    size_bounds = []
    if filters.min_basket_size:
        size_bounds.append("COUNT(DISTINCT item_id) >= %s")
        parameters.append(filters.min_basket_size)
    if filters.max_basket_size:
        size_bounds.append("COUNT(DISTINCT item_id) <= %s")
        parameters.append(filters.max_basket_size)
    if size_bounds:
        conditions.append("""t.id IN (
        SELECT transaction_id FROM basket_items
        GROUP BY transaction_id
        HAVING """ + " AND ".join(size_bounds) + "\n    )")
    where = " AND ".join(conditions) if conditions else "1 = 1"
    base = """
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE """ + where
    if not (filters.item_description or filters.min_item_frequency):
        return "WITH selected_rows AS (" + base + "\n)", parameters

    # A matched basket can contain several matching items and repeated observations.
    # IN selects each basket once, preserving all its source records for the report.
    sql = "WITH base_rows AS (" + base + """
), matching_items AS (
    SELECT item_id FROM base_rows"""
    if filters.item_description:
        sql += "\n    WHERE item_description LIKE %s ESCAPE '\\'"
        text = connection.ops.prep_for_like_query(filters.item_description)
        parameters.append(text if filters.item_exact else "%" + text + "%")
    sql += "\n    GROUP BY item_id"
    if filters.min_item_frequency:
        sql += "\n    HAVING COUNT(DISTINCT transaction_id) >= %s"
        parameters.append(filters.min_item_frequency)
    sql += """
), selected_rows AS (
    SELECT * FROM base_rows WHERE transaction_id IN (
        SELECT transaction_id FROM base_rows
        WHERE item_id IN (SELECT item_id FROM matching_items)
    )
)"""
    return sql, parameters


def _check_pair_budget(cursor: CursorWrapper, selection: str, parameters: list) -> None:
    """Reject a pair query whose self-join would exceed the work budget."""
    cursor.execute(selection + """
SELECT COALESCE(SUM(size * (size - 1) / 2), 0)
FROM (
    SELECT COUNT(DISTINCT item_id) AS size
    FROM selected_rows GROUP BY transaction_id
) AS sizes""", parameters)
    if cursor.fetchone()[0] > configured_limit("graph_pair_operations"):
        raise ResourceLimitError("Too many item pairs to compare. Narrow the basket filters.")


def run_query(name: str, filters: FilterCriteria, limit: int = 200) -> QueryResult:
    """Run an allowlisted report, returning an explicit result-truncation flag."""
    if name not in QUERY_CATALOG:
        raise ValidationError("Choose a query from the SQL report catalogue.")
    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValidationError("Query limit must be between 1 and 2000.")
    selection, parameters = _selection(filters)
    sql = selection + _REPORT_SQL[name] + "\nLIMIT %s"
    # Check the pair budget and perform the self-join on a single database snapshot.
    snapshot = transaction.atomic() if name == "common_pairs" else nullcontext()
    with snapshot, connection.cursor() as cursor:
        if name == "common_pairs":
            _check_pair_budget(cursor, selection, parameters)
        parameters.append(limit + 1)
        cursor.execute(sql, parameters)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()
    return QueryResult(
        name=name, sql=sql, parameters=parameters, columns=columns,
        rows=rows[:limit], truncated=len(rows) > limit,
    )
