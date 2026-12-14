# SQLite schema and report semantics

The [Django models](../database/models.py) and [migrations](../database/migrations/) define the database. The [installation guide](../README.md) covers first setup. For a manual installation, run `python manage.py migrate` in the project environment to create the business and authentication tables and initialise the dataset revision. The [schema extract](../deliverables/sql/schema.sql) documents the table definitions. Running that file by itself is not enough to create a working database, because one row in the dataset revision table is created by a Python migration. Use `manage.py migrate`.

Ordinary local installations use SQLite. Enabling HTTPS protects browser traffic independently of the database format. Optional encrypted storage has separate requirements in the [security guide](security.md). A new installation can reproduce the analysis from migrations and a CSV without transferring accounts, keys or a live database.

## Relationships

```mermaid
erDiagram
    MEMBERS ||--o{ TRANSACTIONS : groups
    TRANSACTIONS ||--o{ BASKET_ITEMS : contains
    ITEMS ||--o{ BASKET_ITEMS : identifies
    MEMBERS {
        string member_number PK
    }
    TRANSACTIONS {
        integer id PK
        string member_number FK
        date date
    }
    ITEMS {
        integer id PK
        string name UK
    }
    BASKET_ITEMS {
        integer id PK
        integer transaction_id FK
        integer item_id FK
        integer source_row
        integer version
    }
```

The database enforces one transaction per member and date. Item names are unique after the application normalises them. Each observation has its own primary key so repeated items in one basket can be retained. The date index supports date restrictions. Foreign-key indexes support joins and parent lookups. Maintaining indexes increases storage and write cost.

The [repository](../database/basket_repository.py) creates missing parents when a record is added or moved. An edit updates the row only if its ID and expected version match. It increments the version inside the statement. Deletes also check the expected version. After a move or deletion the repository removes empty baskets and unreferenced members or items. The dataset revision invalidates derived results across the whole application, while the row version protects one edit.

`import_batches` stores source hashes, fingerprints and cleaning summaries. `import_operations` tracks one-use confirmations. A replacement removes the current basket data and import batches while retaining accounts, audit events and spent confirmation tokens.

## How selection works

Both the ORM and [named SQL reports](../database/queries.py) preserve complete baskets. The order matters.

1. Select an exact member and an inclusive date range if supplied.
2. Keep baskets within the minimum and maximum **distinct item** counts. Repeated rows do not make a basket larger.
3. Count the distinct eligible baskets containing each item. Apply the minimum item frequency and product text match to the **same item**. Without product text, any item meeting the frequency minimum can qualify a basket.
4. Return every observation from each qualifying basket, including its other items. Multiple matching items cannot multiply the returned rows.

Searching for `milk` can include `whole milk` and `uht-milk`. With exact matching, the entire normalised description must match. A basket containing bread and milk still contributes its bread row after a match. The network and recommendations remove the product text and exact flag when computing baseline rates. The other filters remain active. See the [course-only checks](dataset_validation.md) for expected counts.

## Eight reports

| SQL explorer query | Measurement |
| --- | --- |
| `overview` | Counts of members, baskets, distinct items and records, plus date bounds |
| `item_frequency` | Observation count and distinct basket count per item, ordered by observations |
| `member_activity` | Baskets, observations and distinct products per member, ordered by baskets, then observations, then member ID |
| `daily_activity` | Baskets, members and observations by calendar day |
| `monthly_activity` | The same counts by year and month using SQLite `strftime` |
| `basket_sizes` | Both raw row count and distinct item count per basket |
| `filtered_records` | Source lines, record IDs and versions for the selected observations |
| `common_pairs` | Number of distinct baskets shared by each unordered pair |

The item chart prioritises basket appearances. Compare its values against the SQL basket-count column, since the SQL report orders by row count. With the course data, `whole milk` has 2,502 observations in 2,363 baskets. A monthly distinct-member total must be calculated over the month because the same member can appear on several days.

## Why the pair query uses a self-join

Given observations `A, A, B, C` for one basket, directly joining observations would count the A–B pair twice. The query first collapses duplicate basket–item rows. This runnable example selects the whole dataset. The explorer applies the user’s filters when constructing `selected_rows`.

```sql
WITH selected_rows AS (
    SELECT r.transaction_id, i.name AS item_description
    FROM basket_items AS r
    JOIN items AS i ON i.id = r.item_id
), basket_items_once AS (
    SELECT DISTINCT transaction_id, item_description
    FROM selected_rows
)
SELECT a.item_description AS item_a,
       b.item_description AS item_b,
       COUNT(*) AS baskets
FROM basket_items_once AS a
JOIN basket_items_once AS b
  ON a.transaction_id = b.transaction_id
 AND a.item_description < b.item_description
GROUP BY a.item_description, b.item_description
ORDER BY baskets DESC, item_a, item_b
```

The strict ordering excludes self-pairs and reversals. For the single example basket the query yields three edges of weight one. For the full course dataset it yields 6,260 pairs, led by other vegetables and whole milk with 222 baskets. Both agree with the [Python graph](algorithm.md). In the explorer a separate pair-budget check runs in the same database snapshot as the join. A final row limit alone would still allow a large intermediate join.

The explorer lets a user run one of eight named reports with bound values. Keeping SQL structure in the catalogue makes the query and its interpretation reproducible. New report types require a code change. Escaping `%` and `_` in product searches preserves their literal meaning. The default display limit is 200, with a maximum of 2,000. The query requests one extra row to detect truncation. The separate member CSV export covers the full eligible analysis scope. See [examples and outputs](../deliverables/sql/results.md).

SQLite keeps local setup small and supports transactions in a single file. Concurrent writers must take turns, and a long import can delay another change. A multi-user deployment with sustained writes would justify evaluating PostgreSQL and revisiting the SQLite-specific date expression, operational cost and migration tests.

## Memory and consistency

The member CSV groups observations in SQLite and counts distinct transaction IDs in the same snapshot as the record budget check. It returns a row per member without computing the other overview measures. During import the repository constructs up to 300 new transaction objects or 500 observation objects at a time. The whole import still has one commit. A final count mismatch triggers a rollback. Cleaned records and identifier maps remain in memory throughout the import.
