"""Audit CSV parser branches against the source and save a JSON evidence file."""

import ast
import codecs
import csv
import io
import json
import sys
import traceback
from argparse import ArgumentParser
from hashlib import sha256
from importlib import import_module
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source_path = root / "data_processing" / "loader.py"
assert source_path.is_file(), source_path
sys.path.insert(0, str(root))
loader = import_module("data_processing.loader")
assert Path(loader.__file__).resolve() == source_path.resolve()

parser = ArgumentParser(description=__doc__)
parser.add_argument(
    "--output", type=Path, default=root / "deliverables" / "analysis" / "loader_audit.json",
    help="Path for the audit JSON file.",
)
output = parser.parse_args().output
tree = ast.parse(source_path.read_text(encoding="utf-8"))
raises = {node.lineno: node.exc for node in ast.walk(tree) if isinstance(node, ast.Raise)}


def site(fragment, kind="ValidationError"):
    """Resolve the expected raise site by its contract, even when helper methods move."""
    matches = [
        line for line, exc in raises.items()
        if exc.func.id == kind and fragment in ast.unparse(exc.args[0])
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected one {kind} site for {fragment!r}, found {matches}")
    return matches[0]


header = b"Member_number,Date,itemDescription\n"
data = b"0001,01-01-2026,Milk\n"
good = header + data
cases = []


def check(title, source, line=None, *, options=None, underlying=None, expected=None):
    record = {
        "case": title, "expected_raise_line": line, "options": options or {},
        "expected_exception": raises[line].func.id if line else None,
        "expected_cause": underlying,
    }
    try:
        result = loader.DataLoader(**(options or {})).load(source)
    except Exception as error:
        origin = next((s.lineno for s in reversed(traceback.extract_tb(error.__traceback__))
                       if Path(s.filename).resolve() == source_path.resolve()), None)
        cause = error.__cause__
        name = type(cause).__name__ if cause else None
        if isinstance(cause, csv.Error):
            name = "csv.Error"
        passed = (
            line is not None and origin == line
            and type(error).__name__ == record["expected_exception"]
            and name == underlying and bool(str(error))
        )
        record.update(
            raise_line=origin, exception=type(error).__name__, error=str(error), cause=name,
            cause_message=str(cause) if cause else None, passed=passed,
        )
    else:
        raw = source.getvalue() if isinstance(source, io.BytesIO) else source
        valid = (
            line is None and len(result.rows) > 0 and result.source_hash == sha256(raw).hexdigest()
            and (expected(result.rows) if expected else True)
        )
        record.update(
            raise_line=None, exception=None, error=None, cause=None, rows=len(result.rows),
            passed=valid,
        )
    cases.append(record)


class Unavailable:
    def read(self, size):
        raise OSError("simulated read failure")


positive_limit = site("must be a positive integer")
unreadable = site("could not be read")
bad_source = site("CSV input must be bytes")
text_stream = site("upload must be a binary")
byte_limit = site("-byte upload limit", "ResourceLimitError")
nul_byte = site("must not contain NUL")
encoding = site("must use UTF-8 encoding")
empty_file = site("uploaded CSV is empty")
header_width = site("three distinct header columns")
unknown_column = site("Required CSV columns")
conflicting_alias = site("conflicting member aliases")
row_width = site("incorrect column count")
field_limit = site("field length limit", "ResourceLimitError")
row_limit = site("-record limit", "ResourceLimitError")
syntax = site("CSV syntax is invalid")
no_records = site("header but no data records")

closed = io.BytesIO(good)
closed.close()
check("Zero byte limit", good, positive_limit, options={"max_bytes": 0})
check("Negative row limit", good, positive_limit, options={"max_rows": -1})
check("String field limit", good, positive_limit, options={"max_field_length": "500"})
check("Boolean row limit", good, positive_limit, options={"max_rows": True})
check("Read fails (simulated OSError)", Unavailable(), unreadable, underlying="OSError")
check("Closed binary stream", closed, unreadable, underlying="ValueError")
check("Path string", "sample.csv", bad_source)
check("Decoded text string", good.decode(), bad_source)
check("Text file object returning str", io.StringIO(good.decode()), text_stream)
check("Binary stream, one byte above limit", io.BytesIO(good), byte_limit,
      options={"max_bytes": len(good) - 1})
check("NUL", good.replace(b"Milk", b"M\0ilk"), nul_byte)
check("UTF-16 with BOM, hits NUL check first", good.decode().encode("utf-16"), nul_byte)
check("Invalid UTF-8", good.replace(b"Milk", b"\xff"), encoding, underlying="UnicodeDecodeError")
check("Chinese GBK fails UTF-8 for these bytes", good.replace(b"Milk", "牛奶".encode("gbk")),
      encoding, underlying="UnicodeDecodeError")
check("Empty bytes", b"", empty_file)
check("Whitespace only", b" \t\r\n ", empty_file)
check("BOM only", codecs.BOM_UTF8, empty_file)
check("Two headers", b"Date,itemDescription\n"+data, header_width)
check("Four headers", b"Member_number,Date,itemDescription,extra\n"+data, header_width)
check("Identical headers", b"Date,Date,itemDescription\n"+data, header_width)
check("Semicolon separator", good.replace(b",", b";"), header_width)
check("Wrong header case", good.replace(b"Date", b"date"), unknown_column)
check("Trailing whitespace on header", good.replace(b"Date", b"Date "), unknown_column)
check("Two member aliases and missing item", b"Member_number,Member number,Date\n" + data,
      conflicting_alias)
check("Short record at line 2", header+b"0001,Milk\n", row_width)
check("Unquoted comma in product at line 3", good+b"0002,01-01-2026,Milk, whole\n", row_width)
check("Blank line", good+b"\n", row_width)
check("501 characters", good.replace(b"Milk", b"X"*501), field_limit)
check("One row too many", good+data, row_limit, options={"max_rows": 1})
check("Unclosed quote", header+b'0001,01-01-2026,"Milk\n', syntax, underlying="csv.Error")
check("Parser field limit before application limit",
      good.replace(b"Milk", b"X"*(csv.field_size_limit()+1)), syntax, underlying="csv.Error")
check("Header only", header, no_records)
check("Plain bytes", good, expected=lambda r: r[0]["member_number"] == "0001")
check("Binary stream", io.BytesIO(good), expected=lambda r: r[0]["item_description"] == "Milk")
check("BOM with UTF-8 Chinese", codecs.BOM_UTF8 + good.replace(b"Milk", "牛奶".encode()),
      expected=lambda r: r[0]["item_description"] == "牛奶")
check("Exact byte limit", io.BytesIO(good), options={"max_bytes":len(good)})
check("Exact row limit", good+data, options={"max_rows":2}, expected=lambda r: len(r) == 2)
check("500 characters not 500 bytes", good.replace(b"Milk", "奶".encode()*500),
      expected=lambda r: len(r[0]["item_description"]) == 500)
check("Alternate order and alias", b"itemDescription,Member number,Date\r\nMilk,0001,01-01-2026\r\n",
      expected=lambda r: r[0] == dict(member_number="0001", item_description="Milk",
          transaction_date="01-01-2026", source_row="2"))
check("Quoted comma with embedded double quotes", header+b'0001,01-01-2026,"Milk, ""whole"""\n',
      expected=lambda r: r[0]["item_description"] == 'Milk, "whole"')
check("Multiple physical lines and next start line",
      header+b'0001,01-01-2026,"Milk\nwhole"\n'+data, expected=lambda r: r[1]["source_row"] == "4")
check("Blank member and invalid date are structurally valid", header+b",31-02-2026,Milk\n",
      expected=lambda r: r[0]["member_number"] == "" and r[0]["transaction_date"] == "31-02-2026")
check("All empty cells, three columns", header+b",,\n")

observed = {c["raise_line"] for c in cases if c["passed"] and c["raise_line"] is not None}
summary = {"total": len(cases), "passed": sum(c["passed"] for c in cases),
           "accepted": sum(c["passed"] and c["exception"] is None for c in cases),
           "ValidationError": sum(c["passed"] and c["exception"] == "ValidationError" for c in cases),
           "ResourceLimitError": sum(c["passed"] and c["exception"] == "ResourceLimitError" for c in cases),
           "explicit_raise_sites": len(raises), "covered_sites": sorted(observed),
           "missed_sites": sorted(set(raises) - observed)}
audit = {"source": "data_processing/loader.py", "sha256": sha256(source_path.read_bytes()).hexdigest(),
         "python": sys.version.split()[0], "parser_field_limit": csv.field_size_limit(),
         "summary":summary, "cases":cases, "scope_notes":[
             "Empty content is rejected before reading the header. The parser failure "
             "is tested via csv.Error, without mocking StopIteration.",
             "OSError is simulated. Real closed BytesIO supplies ValueError. Small custom byte and row limits exercise equivalent comparisons.",
             "No web request, persistence or field-level business validation is attempted."]}
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(summary))
print(json.dumps([c for c in cases if not c["passed"]]))

if summary["missed_sites"] or summary["passed"] != summary["total"]:
    sys.exit(1)
