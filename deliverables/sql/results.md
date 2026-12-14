# SQL explorer results

Each query below ran through the application with a result limit of 10. The final bound parameter is 11 because the application reads one extra row to detect truncation. A truncated table shows only its first 10 results. Django binds the values separately to the `%s` placeholders.

## All baskets

### Overview

Counts and date range for the selected complete baskets. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT COUNT(DISTINCT member_number) AS member_count,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT item_id) AS item_count,
       COUNT(*) AS record_count,
       MIN(transaction_date) AS first_date,
       MAX(transaction_date) AS last_date
FROM selected_rows
LIMIT %s
```

Bound values in order are `[11]`.

| member_count | basket_count | item_count | record_count | first_date | last_date |
| --- | --- | --- | --- | --- | --- |
| 3898 | 14963 | 167 | 38765 | 2014-01-01 | 2015-12-30 |

### Item frequency

Item observation counts and the number of baskets containing each item. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT item_description, COUNT(*) AS observation_count,
       COUNT(DISTINCT transaction_id) AS basket_count
FROM selected_rows
GROUP BY item_id, item_description
ORDER BY observation_count DESC, item_description ASC
LIMIT %s
```

Bound values in order are `[11]`.

| item_description | observation_count | basket_count |
| --- | --- | --- |
| whole milk | 2502 | 2363 |
| other vegetables | 1898 | 1827 |
| rolls/buns | 1716 | 1646 |
| soda | 1514 | 1453 |
| yogurt | 1334 | 1285 |
| root vegetables | 1071 | 1041 |
| tropical fruit | 1032 | 1014 |
| bottled water | 933 | 908 |
| sausage | 924 | 903 |
| citrus fruit | 812 | 795 |

### Member activity

Basket, observation and distinct item counts for each member. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT member_number, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY member_number
ORDER BY basket_count DESC, observation_count DESC, member_number ASC
LIMIT %s
```

Bound values in order are `[11]`.

| member_number | basket_count | observation_count | distinct_item_count |
| --- | --- | --- | --- |
| 3737 | 11 | 33 | 24 |
| 2271 | 11 | 31 | 19 |
| 1379 | 11 | 28 | 26 |
| 4338 | 11 | 28 | 22 |
| 2193 | 11 | 27 | 21 |
| 3180 | 10 | 36 | 24 |
| 2625 | 10 | 31 | 21 |
| 3915 | 10 | 31 | 22 |
| 3872 | 10 | 30 | 21 |
| 2394 | 10 | 29 | 21 |

### Daily activity

Daily basket, member and observation counts. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT transaction_date, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY transaction_date
ORDER BY transaction_date ASC
LIMIT %s
```

Bound values in order are `[11]`.

| transaction_date | basket_count | member_count | observation_count |
| --- | --- | --- | --- |
| 2014-01-01 | 21 | 21 | 48 |
| 2014-01-02 | 25 | 25 | 55 |
| 2014-01-03 | 21 | 21 | 46 |
| 2014-01-04 | 17 | 17 | 39 |
| 2014-01-05 | 24 | 24 | 59 |
| 2014-01-06 | 23 | 23 | 60 |
| 2014-01-07 | 27 | 27 | 68 |
| 2014-01-08 | 22 | 22 | 49 |
| 2014-01-09 | 21 | 21 | 45 |
| 2014-01-10 | 12 | 12 | 26 |

### Monthly activity

Monthly basket, member and observation counts. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT strftime('%%Y-%%m', transaction_date) AS month,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY month
ORDER BY month ASC
LIMIT %s
```

Bound values in order are `[11]`.

| month | basket_count | member_count | observation_count |
| --- | --- | --- | --- |
| 2014-01 | 665 | 612 | 1527 |
| 2014-02 | 623 | 589 | 1437 |
| 2014-03 | 608 | 573 | 1411 |
| 2014-04 | 678 | 632 | 1561 |
| 2014-05 | 711 | 660 | 1615 |
| 2014-06 | 674 | 613 | 1570 |
| 2014-07 | 680 | 628 | 1576 |
| 2014-08 | 690 | 637 | 1575 |
| 2014-09 | 651 | 602 | 1472 |
| 2014-10 | 697 | 639 | 1591 |

### Common pairs

Item pairs ranked by the number of baskets containing both items. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
),
basket_items_once AS (
    SELECT DISTINCT transaction_id, item_description FROM selected_rows
)
SELECT a.item_description AS item_a, b.item_description AS item_b, COUNT(*) AS baskets
FROM basket_items_once AS a
INNER JOIN basket_items_once AS b
    ON a.transaction_id = b.transaction_id AND a.item_description < b.item_description
GROUP BY a.item_description, b.item_description
ORDER BY baskets DESC, item_a ASC, item_b ASC
LIMIT %s
```

Bound values in order are `[11]`.

| item_a | item_b | baskets |
| --- | --- | --- |
| other vegetables | whole milk | 222 |
| rolls/buns | whole milk | 209 |
| soda | whole milk | 174 |
| whole milk | yogurt | 167 |
| other vegetables | rolls/buns | 158 |
| other vegetables | soda | 145 |
| sausage | whole milk | 134 |
| tropical fruit | whole milk | 123 |
| other vegetables | yogurt | 121 |
| rolls/buns | soda | 121 |

### Basket sizes

Observation and distinct item counts for each member/date basket. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT transaction_id, member_number, transaction_date,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY transaction_id, member_number, transaction_date
ORDER BY transaction_date ASC, member_number ASC, transaction_id ASC
LIMIT %s
```

Bound values in order are `[11]`.

| transaction_id | member_number | transaction_date | observation_count | distinct_item_count |
| --- | --- | --- | --- | --- |
| 915 | 1249 | 2014-01-01 | 2 | 2 |
| 1386 | 1381 | 2014-01-01 | 2 | 2 |
| 1599 | 1440 | 2014-01-01 | 2 | 2 |
| 2428 | 1659 | 2014-01-01 | 2 | 2 |
| 2911 | 1789 | 2014-01-01 | 2 | 2 |
| 3428 | 1922 | 2014-01-01 | 2 | 2 |
| 4556 | 2226 | 2014-01-01 | 2 | 2 |
| 4609 | 2237 | 2014-01-01 | 2 | 2 |
| 5033 | 2351 | 2014-01-01 | 2 | 2 |
| 5735 | 2542 | 2014-01-01 | 2 | 2 |

### Filtered records

Retained observations in the selected complete baskets. The table shows the first 10 rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE 1 = 1
)
SELECT record_id, member_number, transaction_date, item_description, source_row, version
FROM selected_rows
ORDER BY transaction_date ASC, member_number ASC, record_id ASC
LIMIT %s
```

Bound values in order are `[11]`.

| record_id | member_number | transaction_date | item_description | source_row | version |
| --- | --- | --- | --- | --- | --- |
| 10066 | 1249 | 2014-01-01 | citrus fruit | 10067 | 1 |
| 26215 | 1249 | 2014-01-01 | coffee | 26216 | 1 |
| 15339 | 1381 | 2014-01-01 | curd | 15340 | 1 |
| 31488 | 1381 | 2014-01-01 | soda | 31489 | 1 |
| 11135 | 1440 | 2014-01-01 | other vegetables | 11136 | 1 |
| 27284 | 1440 | 2014-01-01 | yogurt | 27285 | 1 |
| 15536 | 1659 | 2014-01-01 | specialty chocolate | 15537 | 1 |
| 31685 | 1659 | 2014-01-01 | frozen vegetables | 31686 | 1 |
| 12745 | 1789 | 2014-01-01 | hamburger meat | 12746 | 1 |
| 28894 | 1789 | 2014-01-01 | candles | 28895 | 1 |

## Member 1808

### Overview

Counts and date range for the selected complete baskets. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT COUNT(DISTINCT member_number) AS member_count,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT item_id) AS item_count,
       COUNT(*) AS record_count,
       MIN(transaction_date) AS first_date,
       MAX(transaction_date) AS last_date
FROM selected_rows
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| member_count | basket_count | item_count | record_count | first_date | last_date |
| --- | --- | --- | --- | --- | --- |
| 1 | 4 | 10 | 10 | 2014-11-29 | 2015-07-21 |

### Item frequency

Item observation counts and the number of baskets containing each item. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT item_description, COUNT(*) AS observation_count,
       COUNT(DISTINCT transaction_id) AS basket_count
FROM selected_rows
GROUP BY item_id, item_description
ORDER BY observation_count DESC, item_description ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| item_description | observation_count | basket_count |
| --- | --- | --- |
| candy | 1 | 1 |
| citrus fruit | 1 | 1 |
| long life bakery product | 1 | 1 |
| meat | 1 | 1 |
| napkins | 1 | 1 |
| rolls/buns | 1 | 1 |
| semi-finished bread | 1 | 1 |
| sugar | 1 | 1 |
| tropical fruit | 1 | 1 |
| whole milk | 1 | 1 |

### Member activity

Basket, observation and distinct item counts for each member. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT member_number, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY member_number
ORDER BY basket_count DESC, observation_count DESC, member_number ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| member_number | basket_count | observation_count | distinct_item_count |
| --- | --- | --- | --- |
| 1808 | 4 | 10 | 10 |

### Daily activity

Daily basket, member and observation counts. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT transaction_date, COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY transaction_date
ORDER BY transaction_date ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| transaction_date | basket_count | member_count | observation_count |
| --- | --- | --- | --- |
| 2014-11-29 | 1 | 1 | 2 |
| 2014-12-15 | 1 | 1 | 3 |
| 2015-02-04 | 1 | 1 | 2 |
| 2015-07-21 | 1 | 1 | 3 |

### Monthly activity

Monthly basket, member and observation counts. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT strftime('%%Y-%%m', transaction_date) AS month,
       COUNT(DISTINCT transaction_id) AS basket_count,
       COUNT(DISTINCT member_number) AS member_count, COUNT(*) AS observation_count
FROM selected_rows
GROUP BY month
ORDER BY month ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| month | basket_count | member_count | observation_count |
| --- | --- | --- | --- |
| 2014-11 | 1 | 1 | 2 |
| 2014-12 | 1 | 1 | 3 |
| 2015-02 | 1 | 1 | 2 |
| 2015-07 | 1 | 1 | 3 |

### Common pairs

Item pairs ranked by the number of baskets containing both items. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
),
basket_items_once AS (
    SELECT DISTINCT transaction_id, item_description FROM selected_rows
)
SELECT a.item_description AS item_a, b.item_description AS item_b, COUNT(*) AS baskets
FROM basket_items_once AS a
INNER JOIN basket_items_once AS b
    ON a.transaction_id = b.transaction_id AND a.item_description < b.item_description
GROUP BY a.item_description, b.item_description
ORDER BY baskets DESC, item_a ASC, item_b ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| item_a | item_b | baskets |
| --- | --- | --- |
| candy | rolls/buns | 1 |
| candy | tropical fruit | 1 |
| citrus fruit | napkins | 1 |
| citrus fruit | sugar | 1 |
| long life bakery product | semi-finished bread | 1 |
| meat | whole milk | 1 |
| napkins | sugar | 1 |
| rolls/buns | tropical fruit | 1 |

### Basket sizes

Observation and distinct item counts for each member/date basket. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT transaction_id, member_number, transaction_date,
       COUNT(*) AS observation_count, COUNT(DISTINCT item_id) AS distinct_item_count
FROM selected_rows
GROUP BY transaction_id, member_number, transaction_date
ORDER BY transaction_date ASC, member_number ASC, transaction_id ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| transaction_id | member_number | transaction_date | observation_count | distinct_item_count |
| --- | --- | --- | --- | --- |
| 2985 | 1808 | 2014-11-29 | 2 | 2 |
| 2986 | 1808 | 2014-12-15 | 3 | 3 |
| 2987 | 1808 | 2015-02-04 | 2 | 2 |
| 2988 | 1808 | 2015-07-21 | 3 | 3 |

### Filtered records

Retained observations in the selected complete baskets. The table shows all matching rows.

```sql
WITH selected_rows AS (
    SELECT bi.id AS record_id, bi.transaction_id, bi.item_id,
           m.member_number, t.date AS transaction_date,
           i.name AS item_description, bi.source_row, bi.version
    FROM basket_items AS bi
    INNER JOIN transactions AS t ON t.id = bi.transaction_id
    INNER JOIN members AS m ON m.member_number = t.member_number
    INNER JOIN items AS i ON i.id = bi.item_id
    WHERE t.member_number = %s
)
SELECT record_id, member_number, transaction_date, item_description, source_row, version
FROM selected_rows
ORDER BY transaction_date ASC, member_number ASC, record_id ASC
LIMIT %s
```

Bound values in order are `["1808", 11]`.

| record_id | member_number | transaction_date | item_description | source_row | version |
| --- | --- | --- | --- | --- | --- |
| 9091 | 1808 | 2014-11-29 | meat | 9092 | 1 |
| 25240 | 1808 | 2014-11-29 | whole milk | 25241 | 1 |
| 11489 | 1808 | 2014-12-15 | sugar | 11490 | 1 |
| 27638 | 1808 | 2014-12-15 | citrus fruit | 27639 | 1 |
| 38732 | 1808 | 2014-12-15 | napkins | 38733 | 1 |
| 4356 | 1808 | 2015-02-04 | long life bakery product | 4357 | 1 |
| 20505 | 1808 | 2015-02-04 | semi-finished bread | 20506 | 1 |
| 1 | 1808 | 2015-07-21 | tropical fruit | 2 | 1 |
| 16150 | 1808 | 2015-07-21 | rolls/buns | 16151 | 1 |
| 36089 | 1808 | 2015-07-21 | candy | 36090 | 1 |
