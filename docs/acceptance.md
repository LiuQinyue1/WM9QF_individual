# Independent acceptance plan

**Awaiting independent review.** The [developer browser checks](../deliverables/analysis/browser/README.md) verify technical outcomes. An independent user still needs to judge whether the explanations are understandable and the workflow is usable. There is no acceptance decision yet.

## Instructions for the reviewer

Start a fresh [temporary demo](../README.md#quick-start) with the course records. Use the Editor credentials printed for this run. Clear filters before each task. Try the steps without looking at the reference answers. Say what you expect to happen and note what you actually see.

| ID | Task | What to record |
| --- | --- | --- |
| U1 | Open Overview. Describe each of the four totals in your own words. | How can the number of records differ from the number of baskets? |
| U2 | Filter by `milk` and compare with an exact search for `whole milk`. Download the raw CSV for each selection from Records. Inspect the files as text. | Which rows did you expect to find? Explain any unexpected products. |
| U3 | In Item relationships select `whole milk` using only the keyboard. Keep the minimum at 20 and switch from Shared baskets to Lift. | Which item leads each ranking? What decision would each ranking help you make? |
| U4 | In Records, select member `1808`. Enter `2015-12-01` as the start and `2015-01-01` as the end. Try to export. Clear the dates and retry. | Was the problem easy to find and correct? |
| U5 | Try a narrow window and separately use browser zoom at 200%. Use the keyboard to reach filters, chart details and network tables. | Record browser, width, zoom and any lost focus or unreadable values. |
| U6 | In the demo, preview the [small CSV](../tests/fixtures/acceptance.csv) with DD-MM-YYYY, Append and preserved duplicates. Open the rejection report and leave without confirming. | What would be imported? What has already changed? |
| U7 | In the demo, open a row's Delete page in a second tab without confirming. Edit the same product in the first tab. Submit the older confirmation in the second tab and inspect the record again. | Which version survived? Was the explanation enough to decide what to do next? |

Stop the demo with Ctrl+C after testing. Delete exported files after the review. Record an alias, date, build, browser and display settings only.

## Recording the decision

Copy the following fields for each task. Choose **Pass** if the result met your needs, **Fail** if it did not, or **Blocked** if you could not complete it. Record the cause and a retest date where needed.

| Task ID | Expected outcome | Actual outcome | Decision and reason | Issue or retest |
| --- | --- | --- | --- | --- |
| | | | | |

Choose an overall decision of **accept**, **accept with changes** or **defer**. List unresolved needs and identify the build to retest. A developer can investigate a failure, but the reviewer owns the acceptance decision.

<details>
<summary>Reference outcomes for the facilitator after the review</summary>

- **U1** groups 38,765 observations into 14,963 member-day baskets for 3,898 members and 167 products.
- **U2** selects 2,958 baskets and 8,827 observations for partial matching. Exact whole milk yields 2,363 baskets and 7,123 observations. All items in those baskets remain eligible.
- **U3** gives other vegetables by count (222) and semi-finished bread by lift (1.115).
- **U4** rejects the reversed range and hides downloads. Clearing the dates restores ten observations.
- **U5** requires an actual zoom check and a judgement about keyboard focus, reading and comparison.
- **U6** accepts two rows for preview and flags line 4. Leaving without confirmation preserves the original totals.
- **U7** refuses the stale deletion and retains the edit.

</details>
