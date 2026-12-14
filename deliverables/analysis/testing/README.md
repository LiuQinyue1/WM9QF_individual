# Test evidence for BasketLab V7

The [test guide](../../../docs/testing.md) explains the commands and the limits of these measurements. The suite grew from 253 methods to 287 after the short-read investigation and to 295 after separating the service dependencies. The current run includes another 13 regression tests, bringing the total to 308.

| Question | Evidence |
| --- | --- |
| What ran before the CSV issue was discovered? | [Original 253 methods](baseline.txt) and [original coverage](baseline-coverage.txt) |
| How was the short-read defect reproduced? | [34 cases](cases.csv), [before](before-fix.txt), [loader change](loader.diff), [after](after-fix.txt) |
| What ran immediately after the repair? | [Previous 287-method suite](prior.txt) and [previous coverage](prior-coverage.txt) |
| What changed in the services? | [Eight dependency and fallback cases](service_cases.csv) and [their tests](../../../tests/test_service_boundaries.py) |
| Did the current suite pass? | [Python 3.14 with SQLCipher](../tests.txt), [standard 3.14](standard.txt), [standard 3.12](python312.txt), [unittest subset](unittest.txt) |
| Which code ran under measurement? | [Current text](coverage.txt), [line-by-line HTML](htmlcov/index.html), [initial JSON](baseline-coverage.json) and [current JSON](coverage.json) |
| Do the course records agree with the results? | [27 integration stages](../validation.json) and [43 independent loader checks](../loader_audit.json) |
| What happens to sessions on restart? | [Restart](restart.txt) and [local TLS requests](https.txt) |
| Which interactions were checked in a browser? | [Developer verification](../browser/README.md) and [independent review plan](../../../docs/acceptance.md) |

The CSV investigation has three failed methods with five reported failures because one method covers three later-read errors. The 34-case CSV describes that experiment only. The 253 older methods are named in the original log and grouped by topic in the test guide. The eight V6 cases have a separate register so no new outcome is attributed to the earlier run.

The encrypted database test deliberately tries an incorrect key on a disposable file. Database diagnostics may appear before the passing result. The logs preserve those diagnostics and normalise line endings. Local workspace prefixes have been omitted.
