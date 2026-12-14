# Units, cleaning and statistical choices

This document explains what the system counts, how it cleans the CSV and how the summary statistics are defined, with the reason for each choice.

## What counts as one purchase?

The CSV gives a member, a calendar date and an item description. It has no receipt ID, quantity or price. The system therefore distinguishes three units.

| Unit | Construction | Appropriate use |
| --- | --- | --- |
| Observation | One retained CSV record or manually entered row | Source reconciliation and record editing |
| Basket | All observations sharing a member and date | Shopping-day counts, basket size and co-occurrence |
| Item appearance | One normalised item per basket | Basket frequency, pair support and lift |

In these documents *record* and *observation* are used interchangeably, as are *item* and *product*.

A customer who shops twice on the same day contributes one basket. Items bought on separate visits that day can appear together in the graph. A member's basket count is consequently a count of shopping dates. A repeat purchase means the same member and item occur on two or more distinct dates.

## What does an item filter select?

An item search selects **whole baskets**. If a basket contains two entries for whole milk and one for bread, a search for `milk` retains all three records. The item chart counts that basket once for whole milk and once for bread. The Records export includes both milk entries. Selecting **Match the full item name** changes how the search identifies a basket. Other items in a matching basket still count.

The recommendation input serves a different purpose. A score needs one named source product. Choose a full product from the suggestions to see its neighbours. The [association baseline](algorithm.md) retains eligible baskets without the source product so that the comparison measures how common each neighbour is overall.

## Why keep repeated rows?

Two identical rows could represent two units or a duplicate created during extraction. The data cannot distinguish these explanations. `preserve` keeps all valid observations so the source can be reconciled. `drop_exact` retains the first valid row for each normalised member, date and item within that file. Either policy counts each item once per basket in association analysis.

The loader treats an invalid column layout as a file error. Once a record can be mapped to three fields, the cleaner checks all fields and attaches rejection reasons to its source line. Filling a missing member or date would assign a record to a guessed basket. Filling an unknown item would invent edges. The browser preview lets the operator review rejections and download a report with export permission.

The [CSV contract](../data_processing/README.md) specifies the accepted text and date formats. Unicode case folding and whitespace collapse make matching consistent. They also remove original typography such as `UHT-milk`. The original file is still needed to audit spelling changes. Similar product names stay separate unless the stated normalisation rules make them identical.

## Reconciliation checks

For each file, `input_rows = accepted_rows + rejected_rows + duplicates_removed`. The duplicate candidate count includes the first row in every repeated group. The normalisation count includes every valid row whose item text changed, even if a later duplicate check drops it. The same row can be counted in both, so neither figure should be added to the row total.

The application distinguishes repetition within a file, across imports and during confirmation.

1. The row policy handles repeated keys inside a file.
2. An append fingerprint covers the file bytes, date format, duplicate policy and a stable namespace. Changing a policy or re-encoding a file yields a different fingerprint, so overlap between different imports remains possible. The [command-line importer](../database/management/commands/load_dataset.py) also checks the source hash directly and refuses to apply new settings to the same bytes in an existing batch.
3. A browser confirmation is single-use. Its token prevents replay even after a dataset replacement.

## Interpreting the descriptive statistics

[BasketAnalytics](../backend/services/analytics.py) measures basket size in distinct product descriptions. It calculates quartiles by linearly interpolating at zero-based position `(n − 1)p` in the sorted sample. The interquartile range is Q3 minus Q1. Empty selections have undefined averages and quartiles. Sample standard deviation requires at least two baskets.

The empirical cumulative distribution function at size `x` is the fraction of observed baskets with **at most** `x` distinct products. A histogram bar counts baskets of one size or a labelled interval. The dashboard's 95% threshold is the smallest observed size at which the cumulative share reaches 95%.

## Time windows and distinct counts

The global date filters use inclusive endpoints. The activity panel can further narrow its own display to a trailing window ending on the latest selected date. For example, a one-week range covers that date and the preceding six days. Grouping by ISO week can split that range across two Monday-based weeks. The table includes only periods with observations. Because the source has gaps, a missing date does not show that nobody shopped that day.

Daily basket totals add up to the monthly count because a basket belongs to just one day. Distinct-member and distinct-product counts require a fresh set over the whole period. The [period tests](../tests/test_period_aggregation.py) cover repeated observations and periods spanning calendar boundaries.

See [the observed counts](dataset_validation.md) for the impact of these decisions.
