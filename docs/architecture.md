# Application design

BasketLab runs as a single Django application. A browser submits forms and receives HTML, CSV or SVG. A management command can load the same dataset without a browser. Both entry points use the same import service and SQLite schema. The [demo and the HTTPS site](../README.md) share the same analysis and persistence code. They differ in data lifetime, authentication setup, request limits and transport.

## Where to follow a result

1. The [Overview view](../backend/views/analytics.py) validates filters and asks the repository for every observation in each matching basket.
2. [BasketAnalytics](../backend/services/analytics.py) groups member dates, counts distinct items and calculates the distribution of basket sizes. It also supplies period totals for the dashboard and activity plot.
3. [The dashboard](../frontend/dashboard.py) formats totals, chooses chart labels and explains the item ranking using an example from the visible rows when available. [Activity controls](../frontend/activity.py) choose a time window, label periods and page through the table. Changing those controls leaves the Overview totals and CSV export filters unchanged.
4. The [recommendation service](../backend/services/recommendation.py) ranks product pairs on the [appropriate baseline](algorithm.md). The graph module groups connected items. The [network layout](../frontend/network.py) assigns positions to the selected groups.

For example, a member who visits on two separate dates in May contributes two baskets and one distinct monthly member. Adding daily member counts would double count that person. The shared `period_activity` method clips the requested dates before grouping and deduplicates members and products within each period. This keeps the monthly overview and shorter chart windows consistent even across month or year boundaries.

## One import, from source to saved records

```mermaid
sequenceDiagram
    participant View as Import view
    participant Service as ImportService
    participant Worker as DataLoader and DataCleaner
    participant Repository as BasketRepository
    participant DB as SQLite
    View->>Service: Preview bytes and policy
    Service->>Worker: Parse and validate
    Worker-->>Service: CleanResult
    Service-->>View: Summary and rejected rows
    View->>View: Stage bytes and bind preview to session
    View->>View: Verify confirmation, owner, expiry and digest
    View->>View: Archive a copy of the verified bytes
    View->>Service: Commit verified bytes
    Service->>Worker: Repeat validation
    Worker-->>Service: Validated records
    Service->>DB: Begin transaction and claim token
    opt Replace import
        Service->>DB: Check revision captured before preview
    end
    Service->>Repository: Import records and batch metadata
    Repository->>DB: Save rows and advance dataset revision
    Service->>DB: Record audit event and commit
    Service-->>View: Show completed batch
```

The [view](../backend/views/imports.py) owns the session, staged file and replacement confirmation. It associates a preview with the signed-in user and expires it after 30 minutes by default. Rechecking the digest prevents a change to the staged file from silently changing what is imported. Repeating the cleaning step costs another pass but keeps the browser from supplying the accepted rows.

[ImportService](../backend/services/import_service.py) passes bounded input to a short-lived [worker](../data_processing/import_worker.py). The worker returns a `CleanResult` with records, reasons and counts. A worker failure can be reported without an incomplete database write. Process startup and copying values across the process boundary cost time and memory.

The service coordinates the database transaction. For **Replace**, it compares the preview revision with the current revision after claiming the one-use token. A change aborts the transaction and asks the user to preview again. A rejection-report link identifies one preview or saved batch within the current session. Opening a newer preview invalidates the older preview link. A failed write or audit insert rolls back the batch, token claim and data revision together. Archiving the source file is a separate operation. The view removes the new archive on an ordinary import error. An abrupt interruption between file creation and commit can leave an orphan file.

The [local command](../database/management/commands/load_dataset.py) uses the same parser and persistence code. It fails the whole load if any row is rejected. The web path lets the operator inspect rejections and commit the accepted subset. The local command requires filesystem access and records no browser user.

## Class and function responsibilities

The following diagram traces the three ways data crosses the repository boundary. The repository satisfies the [protocols](../backend/contracts.py) through its method signatures. It can supply all three roles even though each caller asks for only one.

```mermaid
classDiagram
    direction TB
    class RecordReader {
        <<interface>>
        +all_records()
    }
    class RecordWriter {
        <<interface>>
        +add()
        +update()
        +delete()
    }
    class RecordImporter {
        <<interface>>
        +import_records()
    }
    AnalysisView ..> RecordReader : read within budget
    BasketService --> RecordWriter : edit a record
    ImportService --> RecordImporter : save a batch
    RecordReader <|.. BasketRepository
    RecordWriter <|.. BasketRepository
    RecordImporter <|.. BasketRepository
```

The analysis view obtains a reader for each request. Each write service retains its injected repository. Bulk imports use only the returned batch ID for the audit record. Paginated record views also need Django querysets and therefore use the concrete reader supplied by the [factory](../backend/bootstrap.py).

The analysis path below separates statistical calculations, graph scoring and output formatting. The views provide a rendering function to the cache layer. Only the website and the benchmark choose the concrete renderer for that layer.

```mermaid
classDiagram
    direction TB
    class BasketAnalytics {
        +group_baskets()
        +period_activity()
        +analyse()
    }
    class ItemCooccurrenceGraph {
        +build()
        +components()
        +weighted_degree()
    }
    class RecommendationService {
        +recommend()
        +associations()
        +network_edges()
    }
    class VisualisationService {
        +render()
        +activity_svg()
    }
    class ReportExporter {
        +records_csv()
        +members_csv()
        +summary_csv()
    }
    Views ..> AnalysisReuse : supplies renderer
    Views ..> VisualisationService : binds render
    Views ..> ReportExporter : writes CSV
    Views ..> RecommendationService : ranks items
    AnalysisReuse ..> BasketAnalytics : calculates
    AnalysisReuse ..> ItemCooccurrenceGraph : builds
    RecommendationService --> ItemCooccurrenceGraph : queries
```

`Views` and `AnalysisReuse` denote the [request handlers](../backend/views/) and [cache functions](../backend/services/analysis_reuse.py). They group functions in the diagram. The remaining boxes represent classes.

| Component | What it owns | Why the boundary matters |
| --- | --- | --- |
| `DataLoader` and `DataCleaner` | File structure, then field values and duplicate policy | A malformed file and an invalid row need different recovery paths. |
| `BasketService` | Record validation, the mutation and its audit event | A web edit and an import apply the same field validators. |
| `BasketRepository` | ORM selection, parent lookup, bulk writes and version checks | Database details stay out of the statistical routines. |
| `BasketAnalytics` | Member-day grouping, period totals, size distribution and repeat dates | Tables and charts can consume one analysis result. |
| `ItemCooccurrenceGraph` and `RecommendationService` | Weighted edges, then candidate selection and scoring | Ranking choices can change without rebuilding a graph for the same scope. |
| `VisualisationService` and `ReportExporter` | SVG and CSV encoding | Screens and exports share counting units but apply different escaping rules. |

[Service construction](../backend/bootstrap.py) supplies a repository to each write service. [Domain objects](../backend/domain.py) carry values across boundaries. A frozen `BasketRecord` describes a row without exposing a live database object to the cleaner or algorithm. Views can also read through the repository directly. The two write services own the transaction boundaries that span business changes and their audits.

The graph owns state that survives across queries, while each service groups operations around a shared dependency. Request handlers stay small by delegating to those objects. A [permission decorator](../backend/permissions.py) checks access before the view runs. [`record_activity`](../backend/activity_logger.py) writes an audit row inside the caller's transaction and schedules the log message for after commit. These functions need no per-request object state. A separate logging interface would be useful if deployments needed interchangeable audit destinations.

The `database/` package contains code, schema migrations and [named SQL reports](database.md). Runtime state belongs in `storage/` or the directory selected by `BASKET_STORAGE_DIR`. Keeping these paths separate permits a fresh checkout to create a clean database and allows test runs to use disposable storage.

## Design principles and patterns

A write illustrates the division of work. The browser sends a row version. A view validates the form, a service checks the business values and the repository updates only the matching version. The audit row and the edit share one transaction. This is why an obsolete delete confirmation can fail without losing the latest edit.

| Principle | Implementation and limits |
| --- | --- |
| Single responsibility (SOLID) | [DataLoader](../data_processing/loader.py) checks the file structure. [DataCleaner](../data_processing/cleaner.py) interprets fields. The [import view](../backend/views/imports.py) still handles staging, session state and archiving. Moving files to a remote store would justify extracting that work. |
| Dependency inversion and interface segregation (SOLID) | [RecordReader, RecordWriter and RecordImporter](../backend/contracts.py) describe the operations each consumer needs. A single-record writer has no batch operation. A bulk import returns a batch whose only required property is its ID. Test substitutes can implement just one interface. Import confirmation still depends on Django transactions and a token model. |
| Substitution (SOLID) | [Boundary tests](../tests/test_service_boundaries.py) use substitutes restricted to the interfaces. Integration tests check the concrete repository for the same outcomes, including [stale writes and rollback](../tests/test_write_contracts.py). A type annotation alone cannot enforce these behaviours. |
| Open/closed principle (SOLID) | [RecommendationService](../backend/services/recommendation.py) selects a ranking key once. A new score can reuse candidate filtering, heap selection and output formatting. The form still needs a label and the new key needs tests. |
| DRY and low coupling | File and web input share [validators](../data_processing/validators.py). The full graph and the network drawing reuse [one traversal](../backend/services/item_graph.py) on different edge sets. The [view layer](../backend/views/common.py) supplies a chart renderer to the caching service. |
| KISS and YAGNI | The demo needs only a disposable database and a local login. The optional encrypted database, key recovery, local CA and gateway configuration go beyond the basket analysis brief. They add setup paths and platform-specific tests. A smaller first release could keep these integrations in a separate optional package. |

| Pattern | Where to look | What it changes |
| --- | --- | --- |
| Repository and simple factory | [BasketRepository](../database/basket_repository.py) and [bootstrap](../backend/bootstrap.py) | One factory constructs the concrete repository for reads and both write services. The command-line importer also uses this wiring. These functions have no creator subclass hierarchy. |
| Decorator | [require_action](../backend/permissions.py) | Checks permissions before the wrapped view runs. |
| Strategy | [Ranking keys](../backend/services/recommendation.py) | Count and confidence share an ordering for a fixed source. Lift accounts for target frequency and breaks ties by evidence, then name. |
| Adapter | [VisualisationService._trend](../frontend/charts.py) | Converts the monthly analysis into the period structure used by the activity renderer. |
| Observer | [Session signal receivers](../backend/session_guard.py) | Django dispatches login and logout events to registered handlers. The audit logger separately uses a one-off commit callback to suppress success logs on rollback. |

[Configuration](../backend/config.py) is read at module import. Workers keep their own copy. A process-wide Singleton class would add no useful control over that lifetime.

## Reuse and scaling limits

[Analysis reuse](../backend/services/analysis_reuse.py) reads the dataset revision and selected records in one database snapshot. For bounded reads the repository counts and fetches rows in the same transaction. An oversized selection fails before materialisation. The overview computes its analysis outside that read transaction. It prepares five SVG charts and scalar summaries together. Follow-up chart and summary requests can reuse that bundle if the combined SVG payload is at most 128 KiB.

The [view functions](../backend/views/common.py) supply one SVG rendering function to Overview, direct chart requests and summary exports. The service accepts that callable without importing the frontend package. The renderer must produce the same chart format for a given key. If different styles or locales are introduced, the key must include that choice. A rendering error leaves no partially populated chart bundle.

A separate entry holds a complete co-occurrence graph with at most 500 vertices and 10,000 edges. A product-filtered overview may need a second graph for the broader recommendation population. Reusing that graph avoids reloading its records on a hit. The baseline lookup has its own read transaction. If a write separates these reads, the view repeats the complete calculation once. A second conflict returns HTTP 409 and asks the reader to refresh. Linked SVGs carry a digest of the overview revision and filters. A stale link returns HTTP 409. A direct SVG request without that digest uses the current data.

Keys include the database, revision, filter values and analysis limit. Graph keys also include the pair budget. A result is stored only after the database transaction commits, and it is discarded after 60 seconds. Changing a record or importing a batch through the repository changes the revision inside the write transaction. A rollback preserves the previous revision. Direct edits to the SQLite file bypass this mechanism.

Each worker process has a separate cache. Reloading Overview still fetches all **matching** observations, computes its tables and prepares the five-chart bundle. The repository fetches values in chunks of 2,000 and collects the resulting records in memory. The default analysis limit of 200,000 rows bounds this work.

Before changing storage, measure database reads, aggregation, graph construction, rendering and peak memory separately. Compare a first request with a repeat under the same filters, then repeat after an edit. Hold row count constant while varying the number of distinct items per basket. A two-item basket generates one pair, while a hundred-item basket generates 4,950. The [pair budget](algorithm.md) protects against this difference.

If aggregation dominates, grouped SQL queries can reduce row transfer. If graph construction dominates, an incremental approach could update only the affected baskets. It must account for an edit moving a row between baskets and for an item disappearing only when its last repeated row is removed.

## Tool choices

| Choice | Benefit here | Cost and alternative |
| --- | --- | --- |
| Django | Built-in sessions, forms, permissions, migrations and transactions support shared CRUD workflows. | A CLI or Streamlit interface would be shorter for a read-only exploration. Django requires routes, templates and account setup. |
| Standard-library CSV and statistics | Explicit text identifiers, field errors and basket definitions are easy to inspect. | pandas can express grouped transformations more compactly. The current code owns parsing rules, missing values and aggregate loops. |
| Custom adjacency lists and heap | Expose the edge-count invariant, tie handling and memory budget directly. | NetworkX would offer more ready-made graph algorithms but adds another representation to integrate. |
| Server-generated SVG | Charts scale in the page and can be checked as XML. | The project must maintain axis layout, text escaping and empty states. Matplotlib would provide more plotting conventions. |
| Django test runner | Combines Python unit tests with a disposable database, an HTTP client and permission checks. | pytest offers fixture and parametrisation options with extra setup. Explicit test cases here can repeat setup code. |

See [database design](database.md) for the SQLite trade-off and [safeguards](security.md) for access boundaries.
