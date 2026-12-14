# BasketLab

**Supermarket Basket Data Management and AI-Ready Analytics System** · WM9QF Programming for AI, individual assignment

BasketLab groups supermarket records by member and date. Use the Django web interface to check a CSV, edit records, explore eight SQL reports and compare frequently bought products with pairs that occur more often than expected.

## Contents

1. [Quick start](#quick-start)
2. [Try the course example](#try-the-course-example)
3. [Set up a persistent site](#set-up-a-persistent-site)
4. [Choose data or transfer records](#choose-data-or-transfer-records)
5. [Start from a terminal](#start-from-a-terminal)
6. [Project layout](#project-layout)
7. [Evidence and implementation](#evidence-and-implementation)
8. [Upgrading an existing copy](#upgrading-an-existing-copy)

## Quick start

1. Install Python 3.11–3.14 with pip and venv. Clone or extract the project to a local folder you can write to, and open the folder that contains `manage.py`.
2. On Windows, double-click [Start_Demo.cmd](Start_Demo.cmd). On macOS or Linux, use the [terminal commands](#start-from-a-terminal). The first run needs an internet connection to install the two packages listed in [requirements.txt](requirements.txt).
3. Open [http://127.0.0.1:8768/](http://127.0.0.1:8768/) when the terminal displays the address. Sign in as `demo` using the **temporary password printed in that window**. The account has Editor access.
4. Stop with **Ctrl+C** in the server window. The next run starts again from the original course data.

The demo loads the course data into a temporary database and serves it over HTTP on this computer only, so it needs no certificate and no administrator account. Keep the terminal open while you use it. Edits are discarded when the demo stops. For a site that keeps them, use the [persistent setup](#set-up-a-persistent-site).

## Try the course example

| Action | Expected result after a fresh course import |
| --- | --- |
| Open **Overview** and clear all filters. | 38,765 observations, 14,963 member-day baskets, 3,898 members and 167 products. |
| Enter `milk` in **Basket contains item**. | 2,958 baskets qualify. The ranking includes every product in those baskets. Other vegetables appear in 276 of them. Repeated observations of an item count once per basket. |
| Clear the filters. In **Item relationships**, type `milk` and select `whole milk`. | At 20 shared baskets, **Lift** puts semi-finished bread first (1.115). **Shared baskets** puts other vegetables first (222). The recommendation compares one named product with the full set of eligible baskets. |
| In **Records**, look up member `1808`. | Ten records appear. Try an edit in the demo. In **SQL explorer**, compare the named reports with the updated selection. |

The [illustrated walkthrough](deliverables/screenshots/README.md) and [functional coverage](docs/requirements.md) include the network, input validation, import preview and exports. The counts change once records are added or edited.

## Set up a persistent site

1. On a new Windows installation, double-click [Setup_BasketLab.cmd](Setup_BasketLab.cmd). It prepares the project environment, applies migrations to a new database, creates the Viewer and Editor roles, loads the [cleaned course data](deliverables/cleaned_records.csv) once and prepares the local certificate. To use a different dataset, [choose it before this step](#choose-data-or-transfer-records).
2. When prompted, create the first local administrator. Use at least 12 characters for the password. Existing accounts keep their current credentials.
3. Check the certificate fingerprint. On Windows, type `TRUST` only if you want to add this installation's new local authority to your current user's trust store. **Enter** skips the change. The browser may warn about an untrusted issuer. See [certificate handling](docs/security.md#local-https).
4. Open the HTTPS address printed in the terminal, usually [https://127.0.0.1:8766/](https://127.0.0.1:8766/). Sign in and stop the server with **Ctrl+C**. Use [Start_BasketLab.cmd](Start_BasketLab.cmd) on later runs.

The persistent setup stores its SQLite database and certificates under `storage/`. That folder is excluded from version control, so the repository contains no passwords, private keys or live database.

## Choose data or transfer records

For a fresh persistent site, choose **one** command in Command Prompt instead of double-clicking setup. Use absolute file paths.

| Starting point | Windows command |
| --- | --- |
| Included ISO course export | `Setup_BasketLab.cmd` |
| Original course CSV with day-month-year dates (reproduces cleaning) | `Setup_BasketLab.cmd --csv "C:\Data\Supermarket_dataset_PAI.csv" --date-format dmy` |
| Raw CSV exported from a previous site | `Setup_BasketLab.cmd --transfer --csv "C:\Data\basket-records.csv"` |
| Empty database for a new import | `Setup_BasketLab.cmd --empty` |

To transfer all observations, clear filters on the old site's **Records** page and download **Raw CSV for re-import**. On the new computer, run the third command with the actual filename. The local `--transfer` option accepts a selection up to the analysis limit (200,000 rows by default), even when it exceeds the web upload limit. Larger selections must be narrowed before downloading. Check any compatibility warning for older records. Compare the four totals on **Overview**. The transfer preserves repeated observations and creates new internal IDs. Accounts, credentials, edit versions, audit history and certificates stay on the original machine. Keep a separate backup if you need that history.

An explicit CSV transfer during setup stops when records or import history are present. To prepare an empty site without starting a server, run `Setup_BasketLab.cmd --empty --prepare-only`. Finish with `Setup_BasketLab.cmd --empty`. A later default setup also honours the empty choice. To inspect the course file without writing records, run `python manage.py load_dataset "C:\Data\Supermarket_dataset_PAI.csv" --dry-run` with the environment active. See [date and duplicate rules](data_processing/README.md).

## Start from a terminal

On macOS or Linux, run these commands in the project folder.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python local_setup.py demo
```

For persistent HTTPS, replace the last command with `python local_setup.py setup`. Later launches use `python manage.py runhttps`. The same Python commands work on Windows inside an active virtual environment. `python local_setup.py setup --help` lists the data and certificate options.

`python manage.py runserver` is switched off in this project. For a quick look use `python local_setup.py demo`, and for the persistent site use `python manage.py runhttps`.

## Project layout

```text
backend/           Django settings, forms, views and the service classes (analytics, graph, recommendations, imports)
data_processing/   DataLoader, DataCleaner, validators and ReportExporter
database/          Models, migrations, BasketRepository, the eight SQL reports and management commands
frontend/          Templates, static files and the SVG chart code (VisualisationService)
tests/             308 automated tests plus the scripts that rebuild the evidence
deliverables/      Cleaned data, schema, query results, charts and screenshots from one course import
docs/              Design notes: architecture, database, algorithm, data decisions, findings, testing, security
config.toml        Cleaning defaults and workload limits
```

In these documents *item* and *product* mean the same thing, as do *record* and *observation*: one row of the CSV. A *basket* is everything one member bought on one date.

## Evidence and implementation

| Question | Inspect |
| --- | --- |
| What did the running site show? | [Browser captures](deliverables/screenshots/README.md), [chart interpretations and exports](deliverables/README.md) |
| How did cleaning affect the records? | [CSV rules](data_processing/README.md), [cleaning decisions](docs/data_decisions.md), [verified totals](deliverables/checks.json) |
| How do the classes work together? | [Architecture and import sequence](docs/architecture.md), [functional coverage](docs/requirements.md) |
| How are the records stored and retrieved? | [Database design](docs/database.md), [schema](deliverables/sql/schema.sql), [queries and output](deliverables/sql/results.md) |
| How reliable are the rankings? | [Graph and heap](docs/algorithm.md), [findings](docs/dataset_validation.md), [membership comparison](deliverables/analysis/scopes.json), [ranking comparison](deliverables/analysis/ranking_regression.json) |
| How can results be checked? | [Test guide](docs/testing.md), [test run](deliverables/analysis/tests.txt), [integration checks](deliverables/analysis/validation.json), [timing experiment](deliverables/analysis/topk.json) |
| What are the operating limits? | [Safeguards](docs/security.md), [configuration](config.toml) |

Run `python manage.py test tests` with the virtual environment active. The [test guide](docs/testing.md) explains how to reproduce the tests, measure coverage and rebuild the course outputs. The [design guide](docs/architecture.md#design-principles-and-patterns) maps principles to implementation choices. Review the [CSV regression and boundary cases](deliverables/analysis/testing/cases.csv), [service tests](tests/test_service_boundaries.py) and [independent acceptance plan](docs/acceptance.md).

The [browser checks](deliverables/analysis/browser/README.md) use a disposable course database. An independent review is still needed to assess clarity and usability. The cleaning audit needs the original CSV to count spelling and case changes. The included evidence is a snapshot of one course import.

## Upgrading an existing copy

This section only matters if you already ran an earlier version on the same computer. Stop the server, back up the project folder including `storage/`, then replace the project files. The database schema has not changed, so no migration is needed.

On Windows, launch [Start_BasketLab.cmd](Start_BasketLab.cmd) and sign in as before. A restart signs out earlier browser sessions. If port 8766 is busy, use the address printed in the terminal. `Start_BasketLab.cmd --trust` shows the Windows certificate prompt again.