# Report checks

Offline checks written for the report. They are independent of the Django application: each script reads the
course CSV directly, normalises item names in the same way as the cleaner (trim, collapse whitespace, lower case)
and groups rows into member-day baskets. Only the Python standard library is used.

Run from this folder, passing the path of the course CSV:

```sh
python dataset_checks.py ../Supermarket_dataset_PAI.csv
python crossyear.py ../Supermarket_dataset_PAI.csv
python curveball.py ../Supermarket_dataset_PAI.csv
```

| Script | Report section | Output |
| --- | --- | --- |
| `dataset_checks.py` | Table 1, Table E2, Table E3, Table G1 and the dataset figures quoted in sections 4 to 6 | `dataset_checks.json` |
| `crossyear.py` | Appendix H, Table H1 (build on 2014, retrieve same-basket items in 2015) | `crossyear.json` |
| `curveball.py` | Appendix G, Table G2 and Figure 15 (fixed-margin reshuffle, seeds 9101 to 9104, 400 matrices) | `curveball.json` |

`curveball.py` takes about one minute. It asserts the row and column totals of every kept matrix.
`common.py` holds the shared loader. Each script also prints its result to the terminal.
