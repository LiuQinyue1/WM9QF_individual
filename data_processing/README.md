# CSV input and export

The loader accepts comma-separated UTF-8 text, with or without a byte order mark (BOM). The [blank template](../frontend/static/csv/basket-template.csv) gives the standard headers. In this example the member identifier has leading zeroes and the first two rows describe the same product.

```csv
Member_number,Date,itemDescription
0017,21-07-2015,Whole Milk
0017,21-07-2015,whole milk
0017,21-07-2015,bread
```

On **Import data**, choose DD-MM-YYYY and select **Preview cleaning**. The default `preserve` policy accepts all three rows. With `drop_exact`, the preview reports two accepted rows and one removal. Both spellings become `whole milk`.

Importing either version into an empty database creates one basket for member `0017` with two distinct items. This contributes one shared basket to the bread and whole milk pair. The [network](../docs/algorithm.md) omits this pair because a single shared basket falls below the default minimum.

## File checks

[DataLoader](loader.py) accepts bytes or a binary stream. The three header names are case-sensitive and may appear in any order. `Member number` is also accepted in place of `Member_number`. Additional columns, both member aliases together, duplicate column names, NUL bytes, invalid CSV syntax, blank records, inconsistent row widths and undecodable input stop the import. Enclose a field containing a comma in double quotes.

For web uploads and ordinary command-line imports, the defaults in [config.toml](../config.toml) allow 10 MiB, 100,000 data records and 500 characters per raw field. The loader records the starting physical line of each CSV record, including quoted multiline fields. A header with no data fails file validation.

For a known source encoding, convert to a new file before preview. Run from the project root.

```sh
python -m data_processing.convert_csv input.csv converted.csv --encoding gb18030
```

The [converter](convert_csv.py) also accepts `gbk`, `cp1252` and `utf-16` with a BOM for UTF-16. It checks the CSV structure and writes a UTF-8 BOM copy to a previously unused filename. Pick the encoding the source was saved in and read the preview: a wrong encoding can decode without an error and still produce wrong characters.

## Row checks

[DataCleaner](cleaner.py) uses [shared validators](validators.py) and keeps the original fields and reasons for rejected rows. The web editor shares the member and item checks.

| Field | Rule |
| --- | --- |
| All three | Required. Reject whole-field missing markers `NULL`, `NaN`, `N/A` and `#N/A` after normalising case and whitespace. Reject control, format and surrogate characters, U+FFFD and Unicode line or paragraph separators. |
| Member | Trim and require `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`. Keep case and leading zeroes. |
| Date | Choose `DD-MM-YYYY` or `YYYY-MM-DD`. Check leading zeroes, ASCII digits and the calendar date. |
| Item | Apply Unicode NFKC, case folding and whitespace collapse. Require 1–200 characters before and after normalisation and at least one alphanumeric character. Disallow initial `=`, `+`, `-` and `@`. |

## Preview and confirmation

The browser preview summarises the file and shows up to 20 accepted and 20 rejected records. Review the source lines and reasons. With export permission, download the complete rejection report. Confirmation can save the accepted subset. **Append** adds records to the existing dataset. **Replace** clears existing basket data and import batches before loading the accepted rows. A preview expires after 30 minutes by default.

## Local validation and import

After [setup](../README.md), activate the project environment and run one of the following checks from the directory containing `manage.py`. The first uses the bundled cleaned export. The second assumes the original course file sits one directory above the project. Adjust that path to match the file location.

```sh
python manage.py load_dataset deliverables/cleaned_records.csv --date-format iso --dry-run
python manage.py load_dataset ../Supermarket_dataset_PAI.csv --date-format dmy --dry-run
```

The [command](../database/management/commands/load_dataset.py) aborts on any rejected row. A dry run validates only the file. For either course file under the default policy, expect 38,765 records in 14,963 baskets with 3,898 members and 167 distinct items.

To populate a fresh database, omit `--dry-run` for **one** file. The two course files contain the same observations in different formats. During a real import, repeating identical bytes with identical settings leaves an existing batch unchanged. Changing settings for the same bytes requires a fresh database. Loading a different source into a populated database requires `--append`. Check for overlapping observations first. The [data decisions](../docs/data_decisions.md) explain how `--duplicate-policy preserve` compares with `--duplicate-policy drop_exact`.

## Export and re-import

[ReportExporter](exporter.py) writes quoted UTF-8 CSV with a BOM. The Records page offers a spreadsheet view and a raw export. The first prefixes potentially executable values with an apostrophe. Raw CSV keeps stored values unchanged and is meant for re-import, not for spreadsheets.

Only the three-column records export uses the import schema. Select **Raw CSV for re-import** and choose ISO dates on re-import. The download contains every row in the current selection across all pages. It retains stored text, including any older values that now fail validation. Check the compatibility warning before re-importing. Member, summary and rejection reports have separate schemas.

### Local transfer of a large export

For a trusted raw export, use [the transfer setup command](../README.md#choose-data-or-transfer-records) on the new machine. To check it on a prepared database before writing, run `python manage.py load_dataset "basket-records.csv" --transfer --dry-run`. Remove `--dry-run` to load the file on the empty site.

Transfer mode uses ISO dates, preserves repeated observations and rejects `--append`. It limits the file to the configured analysis row count plus a byte budget of 1 KiB per row and 1 KiB for the header. Each field is limited to 200 characters before applying the member, date and product rules. Web uploads keep their normal size limits. The Records page checks all selected rows and warns if the raw download requires transfer mode.
