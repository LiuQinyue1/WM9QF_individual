# Findings from the course dataset

These figures use **one copy of the course dataset**, no manual edits and no synthetic observations. The source spans 1 January 2014 to 30 December 2015. Use a fresh installation for comparison. Appending other data changes the denominator and may merge observations into existing member-day baskets.

| Input | Date format | SHA-256 |
| --- | --- | --- |
| Original `Supermarket_dataset_PAI.csv` | DD-MM-YYYY | `009a65ac0b8d8679b2a3fbc6c491aea307a42ad928f348c5add75e899c9c54fd` |
| [Cleaned export](../deliverables/cleaned_records.csv) | YYYY-MM-DD | `7ff8c6ace9b316cee0186bc71130d8e1502d6efe94e3f97c400c1f5da407e270` |

Load **either** file with repeated rows preserved to reproduce the main dashboard. Only the original file can reproduce the initial spelling and whitespace changes. The [recorded checks](../deliverables/checks.json) identify the original bytes used for the cleaning audit.

## Cleaning audit

| Quantity | Keep observations | Drop exact repeats |
| --- | ---: | ---: |
| Source records | 38,765 | 38,765 |
| Accepted records | 38,765 | 38,006 |
| Rejected records | 0 | 0 |
| Rows in repeated groups | 1,491 | 1,491 |
| Rows removed | 0 | 759 |
| Item strings changed | 823 | 823 |
| Members | 3,898 | 3,898 |
| Distinct items | 167 | 167 |
| Member-day baskets | 14,963 | 14,963 |

The 1,491 rows in repeated groups represent 732 unique triples and 759 additional observations. Case folding changed 323 instances of `UHT-milk` and 60 of `Instant food products`. Removing trailing spaces changed 358 instances of `cream cheese` and 82 of `roll products`. These four counts sum to 823. Zero rejections shows only that every row passed the [validation rules](../data_processing/README.md). It does not show that the values are correct.

Removing repeats changes observation totals and can affect ties broken by row count. Basket-level item sets stay identical, so the graph stays at 167 vertices, 6,260 edges and 37,686 within-basket pair contributions.

## Reproduce an item search

Clear all filters and use **Basket contains item** on Overview. These checks use the default `preserve` policy.

| Search | Baskets | Members | Distinct items | Records | Baskets containing other vegetables |
| --- | ---: | ---: | ---: | ---: | ---: |
| `milk`, partial name | 2,958 | 2,087 | 159 | 8,827 | 276 |
| `milk`, full name | 0 | 0 | 0 | 0 | 0 |
| `whole milk`, full name | 2,363 | 1,786 | 156 | 7,123 | 222 |

The partial search matches `whole milk` (2,363 baskets), `uht-milk` (320), `butter milk` (263) and `condensed milk` (98). These counts add up to 3,044 appearances across 2,958 baskets because some baskets contain more than one matching product. Each qualifying basket contributes its entire contents, which explains why vegetables can appear in the item ranking.

No product in this dataset has the exact name `milk`. For the single-product association analysis, use **Recommend from item** and choose `whole milk`.

## Reading the visualisations

| View | Observation | Consequence |
| --- | --- | --- |
| Item frequency | Whole milk occurs in 2,363 baskets and 2,502 rows. | Row frequency would count 139 extra appearances. |
| Member activity | Five members tie at 11 shopping days. Member 3737 leads on 33 rows. | A record-count tiebreaker changes the order within that tie. |
| Monthly trend | The highest month is May 2014 with 711 baskets. December 2015 has 539. | Months differ in length and the data stops on 30 December, so part of the month-to-month difference is calendar effect. |
| Size histogram | 10,012 baskets (66.9%) contain exactly two items. Only 205 contain one and the maximum is ten. | Most baskets contribute just one pair. Such a concentration suggests the source was sampled or simplified. |
| Empirical cumulative distribution | 68.28% of baskets contain at most two items and 95.01% contain at most four. | The median is two even though the mean is 2.54. |
| Association network | Of 412 pairs sharing at least 20 baskets, 65 have lift above one. The top 20 edges connect 28 products in eight visible groups. | All 167 products are connected in the full graph. The [display rule](algorithm.md) changes which paths are visible. |

The first and third quartiles of distinct-item count are 2 and 3. The interquartile range is 1 and the sample standard deviation is 1.061. There are 2,919 member–item combinations observed on multiple dates. A member can contribute more than one such combination.

## How sensitive are the results?

The ten most frequent member-day pairs all have lift below one. For whole milk, the most frequent neighbour is other vegetables (222 shared baskets, lift 0.769). Ranking by lift with at least 20 shared baskets puts semi-finished bread first (25, lift 1.115). Semi-finished bread appears in 1.06% of whole-milk baskets and 0.95% overall. A relative increase of roughly 11.5% corresponds to only 0.11 percentage points in absolute terms. That is a thin basis: 25 baskets.

Raising the minimum from 20 to 30 cuts the eligible pairs from 412 to 204 and the above-baseline pairs from 65 to 18. Citrus fruit and specialty chocolate lead at the lower threshold (21, lift 1.654). Curd and sausage lead at the higher threshold (44, lift 1.447). The winner depends on the threshold, so a threshold chosen after seeing the ranking proves little. Checking stability would need data from another period.

Changing the grouping unit has an even larger effect. Combining all dates for each member yields 3,898 groups averaging 8.919 distinct items. Whole milk and other vegetables then occur together in 746 member histories with lift 1.109. Among the same 412 pairs eligible in the daily analysis, 400 have lift above one when grouped by member. Frequent shoppers have more opportunities to buy both products across many visits. These figures describe customer overlap across two years, while the daily graph addresses same-day co-purchase. Neither grouping establishes a causal effect.

The [scope comparison](../deliverables/analysis/scopes.json), [SQL output](../deliverables/sql/results.md) and [test guide](testing.md) provide reproducible checks.
