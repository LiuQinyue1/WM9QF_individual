# Developer browser verification

**Independent user acceptance remains outstanding.** The automated checks below cover the observable parts of seven tasks. They cannot show whether people understand the labels, find the charts readable or would accept the workflow. Record a human review separately.

On 14 December 2026 (UTC+8), the runner opened an isolated Microsoft Edge profile, created a temporary database from the supplied course export and signed in as a non-administrative Editor. The site used the demo settings on a free loopback port. The [observations](observations.json) record the exact software versions, run time and input hash.

| Task | Browser action and observed result |
| --- | --- |
| U1 | Overview showed 38,765 records, 14,963 baskets, 3,898 members and 167 products. Four chart images loaded. |
| U2 | Partial `milk` selected 2,958 baskets and 8,827 rows. Exact `whole milk` selected 2,363 baskets and 7,123 rows. A separate Python CSV scan selected member–date keys and checked both downloaded files, including repeated rows. The two selections included other vegetables in 276 and 222 baskets respectively. |
| U3 | Typing `milk` offered four choices. Down Arrow and Enter selected `whole milk`. With the minimum fixed at 20, other vegetables ranked first by count (222), while semi-finished bread ranked first by lift (1.115 across 25 shared baskets). |
| U4 | A reversed date range on Records returned HTTP 400 and no export links. Clearing the two dates recovered all ten rows for the selected member. |
| U5 | At 640 × 400 and 320 × 568 CSS pixels, Tab reached the filter toggle, item field, frequency disclosure, degree disclosure and pair table. These controls showed a focus outline. The node and pair tables contained 28 and 20 rows. Document width stayed within the viewport. |
| U6 | Preview accepted two rows. The rejection download identified line 4 as an invalid date. Leaving without confirmation retained 38,765 rows and a single import batch. |
| U7 | A second tab opened the Delete form. The first tab edited the same record. Submitting the old confirmation prompted a refresh. Reopening the confirmation showed the revised value and a one-step version increment. A database check confirmed the edit survived. |

## Repeating the browser checks

The optional [Python runner](../../../tests/browser/verify_browser.py) and [browser actions](../../../tests/browser/browser_journey.js) are separate from the Django test suite. Run them from the folder containing `manage.py`, with the Python project environment active. This verification used Microsoft Edge on Windows and the Node.js package Playwright 1.62.1. Node.js and Playwright are required only to repeat these automated browser checks. Neither is required to run the website or perform the [human review](../../../docs/acceptance.md).

In a disposable project copy with Node.js and npm available, install the test dependency locally if needed. Use a new JSON output path for every run.

```sh
npm install --no-save --package-lock=false playwright@1.62.1
python tests/browser/verify_browser.py --output ../browser-observations.json
```

If Edge is outside its standard Windows installation folder, supply `--edge` followed by the executable path. The runner checks the course CSV digest, uses temporary storage and opens an isolated headless browser profile on loopback. It never requests an existing site password. The output contains measured results and excludes the temporary login and raw CSV rows.

## Limits

The 640-pixel viewport approximates the layout width available after zooming a 1,280-pixel window to 200%. This check did not change native browser zoom. Confirm actual zoom, focus visibility and ease of reading in the independent review. The overflow check covers the document. Individual tables may scroll within their own regions.
