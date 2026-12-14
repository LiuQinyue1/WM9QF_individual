# Functional coverage

Use the [quick start](../README.md) to open BasketLab or follow the [annotated screenshots](../deliverables/screenshots/README.md). The figures below assume one copy of the course file, the default duplicate policy and no edits. The [course data checks](dataset_validation.md) identify the source, cleaning choices and expected results.

## Assignment brief, requirement by requirement

The left column uses the headings of the assignment brief.

| Brief requirement | Where to see it | Where it is implemented |
| --- | --- | --- |
| 1. Software design and object-oriented programming | [Class diagram and responsibilities](architecture.md#class-and-function-responsibilities) | `DataLoader`, `DataCleaner`, `BasketRepository`, `BasketAnalytics`, `ItemCooccurrenceGraph`, `RecommendationService`, `VisualisationService`, `ReportExporter`, `ImportService`, `BasketService` |
| 2. Data loading, cleaning and preparation | **Import data** page, [cleaning audit](dataset_validation.md#cleaning-audit) | [data_processing/](../data_processing/README.md) |
| 3. SQL database design and CRUD operations | **Records** and **SQL explorer** pages, [schema](../deliverables/sql/schema.sql) | [models](../database/models.py), [repository](../database/basket_repository.py), [eight SQL reports](../database/queries.py) |
| 4. Basket analytics and AI-ready insights | **Overview** page and its filters | [BasketAnalytics](../backend/services/analytics.py) |
| 5. Data structures and algorithms | **Item relationships** and **Product network** on Overview, [algorithm notes](algorithm.md) | [graph, heap top-k and breadth-first search](../backend/services/item_graph.py), [recommendations](../backend/services/recommendation.py) |
| 6. Presentation, visualisation and output | Web interface, five charts and the network diagram, [screenshots](../deliverables/screenshots/README.md) | [charts](../frontend/charts.py), [templates](../frontend/templates/) |
| 7. Extension features | All eight are included, listed below | |

| Extension in the brief | Where to see it | Where it is implemented |
| --- | --- | --- |
| Export filtered data to CSV | **Records** → download, across all pages of the selection | [report views](../backend/views/reports.py), [ReportExporter](../data_processing/exporter.py) |
| Export reports to CSV or Excel | Summary, member activity and rejection reports as CSV | [ReportExporter](../data_processing/exporter.py) |
| Log user activity | Audit events in the database and `storage/logs/application.log` | [activity logger](../backend/activity_logger.py), [request middleware](../backend/middleware.py) |
| Handle invalid inputs | Import preview with rejected rows, form errors, HTTP 400 on a reversed date range | [validators](../data_processing/validators.py), [forms](../backend/forms.py) |
| Add, update or delete basket records | **Records** page with an Editor account | [BasketService](../backend/services/basket_service.py), [repository](../database/basket_repository.py) |
| Use a configuration file | Cleaning defaults and limits | [config.toml](../config.toml), [config loader](../backend/config.py) |
| Include unit tests | `python manage.py test tests` discovers 308 tests, including unit and integration checks | [tests/](../tests/), [test guide](testing.md) |
| Provide a README file | Setup, a worked example and links to everything else | [README](../README.md) |

## What to inspect

| Area | How to check it | Implementation and evidence |
| --- | --- | --- |
| Modular Python design | Trace an import from file parsing through confirmation, persistence and logging. Follow a saved observation through analysis and rendering. | [Class responsibilities](architecture.md) and [service construction](../backend/bootstrap.py) |
| Data preparation | Preview a file with a missing column, then a valid header with a blank member or impossible date. Compare the file error with the row report. Try both duplicate policies on the small example. | [CSV example and rules](../data_processing/README.md), [cleaning decisions](data_decisions.md) and [cleaned records](../deliverables/cleaned_records.csv) |
| Relational storage and SQL | Inspect keys and indexes. Use **Records** to find, add, edit and delete observations in a disposable database. Run a named query in **SQL explorer** and compare its result with the same selection on **Overview**. | [Schema and query design](database.md), [repository](../database/basket_repository.py) and [SQL results](../deliverables/sql/results.md) |
| Selection and analysis | Combine member, item, date range, basket size and item frequency filters. Inspect totals, most and least frequent products, active members, repeat purchases, period activity and basket sizes. | [BasketAnalytics](../backend/services/analytics.py), [summary](../deliverables/summary.csv), [member activity](../deliverables/member_activity.csv) and [period tests](../tests/test_period_aggregation.py) |
| Data structures and algorithms | Inspect the weighted graph, compare count and lift rankings and trace breadth-first search on both the full graph and the displayed edges. | [Algorithm and complexity](algorithm.md), [component tests](../tests/test_components.py) and [heap comparison](../deliverables/analysis/topk.json) |
| Interface and visualisation | Use **Import data**, **Records**, **Overview** and **SQL explorer**. Compare the activity line, item and member bars, size histogram, cumulative distribution and product network with their tables. | [Charts](../deliverables/charts/), [interpretation](dataset_validation.md) and [accessibility tests](../tests/test_frontend_accessibility.py) |
| Extensions | Exercise the export, audit, recovery and configuration paths below. | [Test guide](testing.md) and [access controls](security.md) |

## Walkthrough with course data

1. On **Overview**, clear the filters. Expect 38,765 observations, 14,963 baskets, 3,898 members and 167 products. A basket groups one member's purchases on one calendar day.
2. Enter `milk` in **Basket contains item** and apply the filters. The 2,958 matching baskets include 276 containing other vegetables. Open **Records** and apply the same filter to inspect all 8,827 observations, including products bought alongside the matching items.
3. Select **Match the full item name** and apply again. The exact name `milk` produces an empty selection. Change it to `whole milk` and expect 2,363 baskets. The selection still includes other products in those baskets.
4. Clear the filters. Under **Item relationships**, type `milk` in **Recommend from item**. Choose `whole milk` by clicking or using the arrow keys and Enter, then select **Find related items**. With a minimum of 20 shared baskets, **Shared baskets** puts other vegetables first with 222. **Lift** puts semi-finished bread first with 25 shared baskets and lift 1.115.
5. Keep the source fixed and raise **Minimum shared baskets** to 30. Semi-finished bread no longer qualifies. Compare **Most common pairs**, which uses the Overview selection independently of that minimum, with the network, which also requires lift above one.

### Choosing a single product

The Overview item filter can match several names. A recommendation uses one exact normalised source. Suggestions show basket counts in the recommendation population, which retains the member, date, size and frequency limits while omitting the Overview product filter. This keeps baskets without the source product in the comparison.

The enhanced list displays up to eight matches from the 500 most frequent items. Press Escape to dismiss it. Submit a partial name without an exact match to search the entire eligible graph and receive up to eight full-name links. This fallback also works without JavaScript. An unknown name, a product with no neighbours and a threshold that excludes every neighbour give different messages. See the [selection tests](../tests/test_recommendation_choices.py).

## Extensions and checks

- **Filtered data and reports.** Download all matching records across pages, a ranked member list, a numerical summary or a rejection report. The [export guide](../data_processing/README.md) describes which file can be re-imported.
- **Input handling and record management.** Preview a rejected row, correct the source and preview again. In a disposable database, open an edit in two tabs and save one. Submitting the older form should leave the newer record intact. See the [repository tests](../tests/test_repository.py).
- **Logging.** Trace a successful change through the [audit logger](../backend/activity_logger.py). The audit row shares the transaction with the change. The log message is scheduled after commit.
- **Configuration, testing and setup.** Review the cleaning defaults and workload limits in [config.toml](../config.toml), follow the [setup instructions](../README.md) and use the [test guide](testing.md) to reproduce the checks.

The dataset holds only a member identifier, a date and a product description, so the analysis covers purchase days and co-occurrence. It has no prices or quantities, which puts spend and units sold out of scope.
