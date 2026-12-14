# Testing and reproduction

Run from the directory containing `manage.py` after installing the dependencies described in the [quick start](../README.md). The examples use the active virtual environment. Replace `../Supermarket_dataset_PAI.csv` with the location of the original day–month–year course file.

## Test types and evidence

A test level describes how much of the system runs. Black-box and white-box describe how the checks were chosen. Regression describes why a test is kept. These categories overlap. The counts below refer to the linked examples and must not be summed.

| Approach | Scope of the example | Evidence and count |
| --- | --- | --- |
| Unit testing | Check byte limits, date validation, graph budgets and ranking ties in memory. | [Processing](../tests/test_processing_boundaries.py) and [ranking](../tests/test_ranking_boundaries.py), 15 + 7 methods using Python unittest. |
| Integration testing | Compare the ORM, named SQL reports, complete-basket selection and exported rows. | [SQL filters](../tests/test_sql_filters.py), 9 methods. A separate [course workflow](../deliverables/analysis/validation.json) checks 27 stages. |
| System testing | Two signed-in editors work on the same row. An obsolete delete must leave the new value intact. | [Django client journey](../tests/test_system_journey.py), 1 method. [Edge verification](../deliverables/analysis/browser/README.md) separately exercises the observable parts of 7 browser tasks. |
| Acceptance testing | An independent user decides whether the workflows and explanations meet their needs. | [Review plan](acceptance.md), 7 tasks prepared. No independent decisions have been recorded. |
| Black-box testing | Supply filters and inspect public outcomes such as HTTP status, downloads and visible results. | [Report boundaries](../tests/test_report_boundaries.py), 5 methods. |
| White-box testing | Exercise cache reuse, revision changes and rollback with knowledge of the internal transaction and cache keys. | [Analysis reuse](../tests/test_analysis_reuse.py), 6 methods. |
| Regression testing | Read a stream in short chunks. A valid first row must not hide later records, an error or a size violation. | [Before](../deliverables/analysis/testing/before-fix.txt) and [after](../deliverables/analysis/testing/after-fix.txt), 3 previously failing methods in the 34-case group. |

## Automated checks

```sh
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test tests
```

### Tested environments

The three runs use Windows, Django 5.2.20 and cryptography 50.0.2. Each uses an isolated database. The two standard environments omit SQLCipher. The skipped test exercises native encryption and Django driver integration.

| Interpreter | Installed profile | Discovered | Passed | Skipped | Failed |
| --- | --- | ---: | ---: | ---: | ---: |
| [Python 3.14.5](../deliverables/analysis/tests.txt) | Standard plus sqlcipher3 0.6.5, coverage enabled | 308 | 308 | 0 | 0 |
| [Python 3.14.5](../deliverables/analysis/testing/standard.txt) | Standard | 308 | 307 | 1 | 0 |
| [Python 3.12.14](../deliverables/analysis/testing/python312.txt) | Standard | 308 | 307 | 1 | 0 |

These are local Windows checks. Python 3.11 and 3.13, other operating systems and a public server are outside this run.

### What the extra tests check

The [case register](../deliverables/analysis/testing/cases.csv) records each additional method, input, expected outcome, result on the original code and outcome after the fix. A method can contain several subtests. The 34 cases cover the loader investigation and boundary tests added after the original [253 methods](../deliverables/analysis/testing/baseline.txt). The earlier methods are identified by their names in the test log and grouped by topic in the question table below. The [eight subsequent cases](../deliverables/analysis/testing/service_cases.csv) check service boundaries. These 295 methods remain in the suite. Another 13 methods cover the new cases below, for 308 methods in 39 test modules. Independent CSV, course and browser checks are reported separately.

| Test module | Methods | Example of a fault the assertions can detect |
| --- | ---: | --- |
| [Processing](../tests/test_processing_boundaries.py) | 15 | A short read that ends on a valid row hides a later row, error or excess byte. |
| [Ranking](../tests/test_ranking_boundaries.py) | 7 | A pair with 19 shared baskets displaces an eligible pair at the default threshold of 20. |
| [Write contracts](../tests/test_write_contracts.py) | 6 | An unsuccessful audit leaves edited data, a changed revision or a success log. |
| [Reports](../tests/test_report_boundaries.py) | 5 | An over-budget request returns a truncated export or records a successful download. |
| [Two-editor journey](../tests/test_system_journey.py) | 1 | A stale deletion silently removes a record another editor moved. |
| [Service boundaries](../tests/test_service_boundaries.py) | 8 | A bulk import requires single-row methods, a failed renderer publishes a partial chart or a startup error hides the demo option. |

The 13 latest regression checks cover four workflows.

| Workflow | New methods | Expected outcome |
| --- | ---: | --- |
| [Import confirmation and reports](../tests/test_workflows.py) | 3 | A stale replacement retains intervening edits. An old link cannot download a different report. |
| [Empty setup and transfer](../tests/test_local_setup.py) | 2 | The next setup honours the empty choice. Explicit transfers select the local loader. |
| [Raw CSV and pagination](../tests/test_record_transfer.py) | 4 | Exact encoded size and row limits select the correct guidance. A valid page beyond 10,000 opens. |
| [Analysis consistency](../tests/test_analysis_consistency.py) | 4 | A write triggers at most one retry, stale chart links fail and displayed lift retains its direction. |

The first two modules in the earlier table use the standard library directly. Django's runner discovers them alongside tests that need database setup and URL routing. For a fast unit check or a focused rerun, use one of these commands.

```sh
python -m unittest tests.test_processing_boundaries tests.test_ranking_boundaries -v
python manage.py test tests.test_processing_boundaries tests.test_ranking_boundaries tests.test_write_contracts tests.test_report_boundaries tests.test_system_journey tests.test_service_boundaries -v 2
```

The original [253-method suite](../deliverables/analysis/testing/baseline.txt) passed. Against the same original loader, [three added methods failed](../deliverables/analysis/testing/before-fix.txt). The runner lists five failures because one method checks three different second-read failures. The reader took one bounded read and treated it as the entire stream. It now reads until binary EOF or one byte beyond the limit, checks every chunk and hashes the full accepted input. The [same 34 methods](../deliverables/analysis/testing/after-fix.txt) then passed. The defect was demonstrated through the binary-stream interface. An ordinary in-memory bytes input uses its existing path.

### Measuring Python coverage

Install coverage.py in the development environment only. From the project root, run the following commands. Open `htmlcov/index.html` locally to inspect individual lines, or use the [recorded HTML report](../deliverables/analysis/testing/htmlcov/index.html).

```sh
python -m pip install coverage
python -m coverage run manage.py test tests -v 2
python -m coverage report -m
python -m coverage html
python -m coverage json -o coverage.json
```

| Run | Executable lines | Branch exits | Combined |
| --- | ---: | ---: | ---: |
| [Initial 253](../deliverables/analysis/testing/baseline-coverage.txt) | 3,056 / 3,438 (88.89%) | 1,123 / 1,370 (81.97%) | 86.92% |
| [After the loader fix, 287](../deliverables/analysis/testing/prior-coverage.txt) | 3,106 / 3,444 (90.19%) | 1,149 / 1,374 (83.62%) | 88.31% |
| [Current 308](../deliverables/analysis/testing/coverage.txt) | 3,270 / 3,599 (90.86%) | 1,207 / 1,430 (84.41%) | 89.02% |

The three Windows runs used coverage.py 6.5.0, the same [.coveragerc](../.coveragerc) and native SQLCipher. The current measurement includes 65 application Python files. The combined rate is (covered statements + covered branch exits) / (all statements + all branch exits). Changes to source code affect the denominators. These figures describe the measured executions. They cannot isolate the effect of adding one particular test.

### Where coverage is strong and where it is limited

The following figures use the same combined measure as the [module report](../deliverables/analysis/testing/coverage.json).

| Code under test | Combined | What to check alongside the number |
| --- | ---: | --- |
| [File loading](../data_processing/loader.py) | 99.21% | The short-read regression checks later chunks even when the first chunk ends at a valid record. |
| [Cleaning](../data_processing/cleaner.py) | 98.86% | Dates, missing values and both duplicate policies need explicit expected results. |
| [Repository](../database/basket_repository.py) | 94.57% | Concurrent writes and database error paths still have gaps. |
| [Basket analytics](../backend/services/analytics.py) | 95.36% | Period tests distinguish a unique member from a sum of daily counts. |
| [Item graph](../backend/services/item_graph.py) | 100.00% | Reaching every measured exit cannot prove that the graph represents a useful business relationship. |
| [Ranking](../backend/services/recommendation.py) | 96.77% | An independent full sort checks the top-k order and tie rules. |
| [Analysis reuse](../backend/services/analysis_reuse.py) | 95.10% | A renderer failure must never publish a partial bundle. |
| [Repository protocols](../backend/contracts.py) | 80.00% | Protocol method bodies contain placeholders. The service tests exercise concrete implementations and substitutes. |
| [Local setup](../local_setup.py) and [HTTPS command](../database/management/commands/runhttps.py) | 50.93% and 48.70% | Interactive account setup, certificate prompts and server loops are only partly exercised in the measured process. |
| [HTTPS wrapper](../runhttps.py) and [secure launcher](../secure_start.py) | 0% each | The suite enters through Django's test runner. The separate [TLS check](../deliverables/analysis/testing/https.txt) starts the management command without executing these wrappers. |

This report includes settings, migrations and launcher scripts. It excludes tests, environments and runtime data. Worker subprocesses and the separate verification scripts do not contribute to this Python measurement. The browser checks cover selected interactions, without measuring JavaScript, template or CSS coverage. A different coverage.py release can also count branches differently.

The standalone loader audit checks file boundaries independently of web requests. All 43 [loader cases](../deliverables/analysis/loader_audit.json) passed separately. Run `python tests/verify_loader_cases.py --output ../loader-audit.json` to reproduce that check.

| Question | Test |
| --- | --- |
| Do invalid values fail consistently in a file and a form? | [CSV contract](../tests/test_csv_contract.py) and [form consistency](../tests/test_form_consistency.py) |
| Can a double submission or failed import leave a partial batch? | [Replay](../tests/test_import_replay.py), [failure handling](../tests/test_import_resilience.py) and [command-line import](../tests/test_load_dataset.py) |
| Do reads, edits and deletes preserve row versions? | [Repository](../tests/test_repository.py) |
| Does SQL count pairs and months like Python under combined filters? | [SQL and complete baskets](../tests/test_sql_filters.py) |
| Do ties, repeated items, isolated vertices and budget errors behave predictably? | [Graph](../tests/test_graph.py) and [association scores](../tests/test_associations.py) |
| Can a stale result be returned after an application write or rollback? | [Analysis reuse](../tests/test_analysis_reuse.py) |
| Are permission checks, upload limits and failed filters enforced by the server? | [Web access](../tests/test_web_security.py), [upload limits](../tests/test_upload_limits.py) and [regression flows](../tests/test_review_flows.py) |
| Does first setup preserve an existing site and reject a mixed transfer? | [Local setup and limits](../tests/test_local_setup.py) and [traffic guard](../tests/test_traffic.py) |
| Can time grouping or the product selector change the comparison population? | [Periods and cross-year weeks](../tests/test_period_aggregation.py) and [product choices](../tests/test_recommendation_choices.py) |
| Do complete and displayed graphs share the same traversal rules? | [Connected components](../tests/test_components.py) including isolated products |

### Testing the rendered network

The [network tests](../tests/test_network_view.py) cover the default minimum, alternate rankings, retained filters, XML escaping and graph reuse after a change, a rollback or a lower pair budget. The [browser captures](../deliverables/screenshots/README.md) show a separate live run. The [ranking regression](../deliverables/analysis/ranking_regression.json) compares the old and new defaults using the same course CSV and a separate full sort.

### A ranking counterexample

The [association test](../tests/test_associations.py) constructs ten baskets. Four contain A, six contain B and one contains C. A and B occur together twice, while A and C occur together once. Selecting the highest count first would return B and discard C before computing lift.

| Candidate | Shared baskets | Confidence | Baseline | Lift |
| --- | ---: | ---: | ---: | ---: |
| B | 2 | 50% | 60% | 0.833 |
| C | 1 | 25% | 10% | 2.500 |

The fix scores every eligible neighbour before selecting the top result. With a minimum of one, lift selects C. Raising the minimum to two excludes C and leaves B. This test separates the scoring decision from the evidence threshold.

### An invalid date range

On Records enter member `1808` and a start date of `2015-12-01` with an end date of `2015-01-01`. A previous page could expose a download link that lost the invalid selection. The current view sets a result flag only on successful validation. The regression test checks HTTP 400, no result controls and no download links. It also requests the export URLs directly and checks that no attachment is returned. Clear the dates to recover the ten records for this member in the original dataset.

## Rebuild the course evidence

Use a new output directory for the evidence builder. The remaining commands write separate JSON results. Their timings will depend on the computer and concurrent activity.

```sh
python tests/build_evidence.py --dataset ../Supermarket_dataset_PAI.csv --output ../basket-check
python tests/validate_dataset.py --dataset ../Supermarket_dataset_PAI.csv --output ../basket-check/validation.json
python tests/compare_scopes.py --dataset ../Supermarket_dataset_PAI.csv --output ../basket-check/scopes.json
python tests/benchmark_topk.py --dataset ../Supermarket_dataset_PAI.csv --output ../basket-check/topk.json
python tests/benchmark_charts.py --dataset ../Supermarket_dataset_PAI.csv --output ../basket-check/charts.json
```

The first two scripts create private temporary SQLite databases and exercise HTTP requests through Django's test client with CSRF checking enabled. The builder verifies exports, SQL, rankings and SVG output. The [integration results](../deliverables/analysis/validation.json) cover 27 stages, including agreement for all 6,260 distinct pair counts and 24 monthly counts. The [chart benchmark](../deliverables/analysis/charts.json) compares SVG bytes before reporting timings with and without analysis reuse. The [grouping comparison](../deliverables/analysis/scopes.json) and [heap benchmark](../deliverables/analysis/topk.json) run directly against the source without a database.

For an interactive check, load one copy of the dataset into a fresh installation. Verify 38,765 observations, 14,963 member-day baskets, 3,898 members and 167 distinct items. In Overview, select whole milk and switch between count and lift with the minimum set to 20. The first result should change from other vegetables to semi-finished bread. The [findings](dataset_validation.md) explain why.

The [Edge checks](../deliverables/analysis/browser/README.md) also exercise keyboard navigation, narrow layouts, exported data and two-tab editing. Narrow viewports do not reproduce every effect of native zoom. The [independent review](acceptance.md) includes a separate 200% browser zoom check.

## Check a fresh machine

1. Extract a clean copy and run [Start_Demo.cmd](../Start_Demo.cmd). Sign in with the credentials in that terminal. Check the [example filters](../README.md#try-the-course-example), try an edit and stop with Ctrl+C. Restart the demo and confirm that the edit is gone.
2. In a separate fresh copy, run [Setup_BasketLab.cmd](../Setup_BasketLab.cmd) with `--prepare-only`. Run it again. Confirm it reports an existing site, retains one set of records and prints the same certificate fingerprint. Run setup normally to create a local account. See [trust options](security.md#local-https).
3. After signing in, compare the four course totals and a recommendation with the [screenshots](../deliverables/screenshots/README.md). Stop and restart the persistent server. The previous session should require a new login and saved records should remain.

For isolated checks of certificate names, login, CSRF and session expiry, use `python tests/verify_https.py` and `python tests/verify_restart.py`. These scripts use disposable test data. The HTTPS check binds local ports and verifies the generated certificate through its own test client. No operating-system trust change is required.
