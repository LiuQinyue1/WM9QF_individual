# Access and data handling

This document describes how the two local modes are protected, who may do what, and the limits placed on requests. The production figures and the deployment section describe an optional mode that exists in the code but was not run on a real server for this coursework.

## Temporary demonstration

[Start_Demo.cmd](../Start_Demo.cmd) runs the [local launcher](../local_setup.py) on the IPv4 loopback address and port 8768. It provides HTTP access for teaching data on the same computer. Sign in with the temporary Editor password printed at startup. The server continues to enforce login, CSRF checks and action permissions. The demo is for teaching data only; the HTTPS site keeps saved records.

Each run has its own database, secrets, logs and cookie names. Stopping the server normally closes the database and removes the temporary directory. Forced termination can leave files in the operating system's temporary folder. The next launch always uses a new directory. Production mode refuses both local launchers.

## Local HTTPS

Use [Setup_BasketLab.cmd](../Setup_BasketLab.cmd) on a new computer. Subsequent starts use [Start_BasketLab.cmd](../Start_BasketLab.cmd) or `python manage.py runhttps` in the project environment. The server binds to 127.0.0.1. A local certificate authority (CA) signs a server certificate for localhost and 127.0.0.1. Its signing key exists only during issuance. The encrypted server key and both public certificates stay in `storage/https`. Each machine generates its own certificate.

When a new local CA is created, Windows setup offers a current-user trust prompt. Verify the printed fingerprint before entering `TRUST`. Press Enter to skip or use `Setup_BasketLab.cmd --no-trust`. To request the prompt again after stopping the server, run `Start_BasketLab.cmd --trust`. The command prints how to remove the trust entry. For renewal, stop the service, remove the old trust entry, archive the three files together privately and prepare a new set. Verify the new fingerprint before accepting it.

For unattended preparation, `Setup_BasketLab.cmd --prepare-only` runs the database and certificate steps without an account prompt, trust changes or a listening server. On an existing site, `python manage.py runhttps --prepare-only` prepares or verifies only the TLS files. An explicit `--empty` choice creates a local `storage/database/.start-empty` marker. Setup skips the sample seed on subsequent launches. An explicit CSV import is still available on a fresh site.

Local HTTPS uses SQLite. Optional encrypted deployments require [additional dependencies](../requirements-production.txt) and separate key management. A server restart expires previous browser sessions. Keys, uploads, exports, logs and backups stay under `storage/`, which is excluded from version control. The course data includes member identifiers.

## Who can do what?

The [permission decorator](../backend/permissions.py) requires an active, authenticated account with the appropriate action permission. Downloads and direct URLs go through the same server-side checks as links in the interface.

| Role | Permitted actions |
| --- | --- |
| Viewer | View and export records and analysis |
| Editor | Viewer actions plus import, add, change and delete |
| Active superuser | All application actions |

`python manage.py setup_roles` sets the exact permission lists for the Viewer and Editor groups. Rerunning it replaces manual edits to those group permissions. A management command runs with local operating-system access, outside browser authorisation.

## Boundaries and checks

| Boundary | Control | Remaining consideration |
| --- | --- | --- |
| SQL explorer | [Fixed report catalogue](../database/queries.py), bound filter values and a maximum of 2,000 displayed rows | A short result set can still require many joins. The pair query checks the work budget first. |
| Web forms | Django CSRF checks, action permissions and explicit field validation | A valid session still grants access to all baskets within the user's role. |
| Uploads | Body-size check, streamed file limit, strict CSV syntax and field checks | Staging and archiving need free disk space; a full disk returns HTTP 503. |
| Rejection reports | Each link needs the current session, permission and the matching report identifier. The confirmation token stays out of the link. | If a later preview or import supersedes the report, request a new link. |
| Import confirmation | Session ownership, expiry, content hash, one-use token and a dataset revision check for replacement | File cleanup is independent of SQLite rollback. An interrupted import can leave an orphan archive file. |
| Edits and deletions | Expected row version in the write condition | After a conflict, reload the row and compare the current values before retrying. |
| Browser output | Template escaping, escaped SVG text, same-origin resource policy, frame restrictions and private responses | The policy allows same-origin resources only. |
| CSV download | Spreadsheet mode prefixes potentially executable text. Raw mode preserves stored values. | Spreadsheet behaviour varies, so raw mode is meant for programs. |

The [request middleware](../backend/middleware.py) attaches a request ID and logs the method, path, status, elapsed time and actor ID. It omits the query string and form body. [Audit events](../backend/activity_logger.py) persist changes with their transaction and emit the corresponding application log message after commit.

## Request limits

Local HTTPS uses the per-address values in [config.toml](../config.toml). The [traffic guard](../backend/traffic.py) shares counters across workers using the same local directory. Each qualifying request uses both the general budget and its category budget where applicable. The table shows how many requests are allowed in each clock minute. Only the local column was exercised; the production and site-total columns are the values coded for the optional deployment mode.

| Request | Local per address | Production per address | Site total for HTTPS |
| --- | ---: | ---: | ---: |
| All dynamic requests | 300 | 180 | 600 |
| Login submissions | 10 | 10 | 60 |
| Session checks | 90 | 60 | 360 |
| Import submissions | 12 | 10 | 30 |
| Overview | 90 | 60 | 180 |
| Charts | 240 | 120 | 360 |
| SQL reports | 45 | 30 | 120 |
| Exports | 30 | 20 | 60 |

The shared guard permits up to eight costly requests and up to two imports concurrently. Static GET and HEAD requests and health checks are exempt. An HTTP 429 response indicates the client should wait before retrying. The disposable demo uses process-local counters for login, imports, Overview, charts, SQL reports and exports. It keeps no shared counter file.

## Optional deployment settings

For multiple production workers, the supervisor should provide one fresh `BASKET_WORKER_GENERATION` per launch. The analysis cache is process-local. Its keys assume all authorised viewers can see the same dataset. Adding per-user row restrictions would require the visibility scope in those keys.

[Settings](../backend/settings.py) distinguish development from production. Production mode requires an explicit secret and allowed hosts and enables secure cookies and HTTPS redirects. Install requirements-production.txt and configure BASKET_DB_KEY_HEX for the encrypted production database. The project was not deployed. A real service would also need a server, trusted certificates, a proxy, backups and monitoring. The [automated checks](testing.md) cover the application paths described here.

## References

- [Cryptography X.509 certificate authorities](https://cryptography.io/en/latest/x509/tutorial/)
- [Microsoft certificate stores](https://learn.microsoft.com/en-us/powershell/module/pki/import-certificate)
- [Django management commands](https://docs.djangoproject.com/en/5.2/ref/django-admin/)
