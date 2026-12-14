"""Make a new UTF-8 BOM copy of a CSV from a known encoding, without cleaning rows."""

import argparse
import codecs
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.config import limit
from backend.exceptions import ApplicationError, ResourceLimitError, ValidationError
from data_processing.loader import DataLoader

ENCODINGS = ("gbk", "gb18030", "cp1252", "utf-16")
UTF16_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def decode_source(raw: bytes, encoding: str) -> str:
    """Require the selected encoding; never guess a fallback or replace bad bytes."""
    if encoding not in ENCODINGS:
        raise ValidationError("Choose one of: " + ", ".join(ENCODINGS))
    if raw.startswith((codecs.BOM_UTF8, codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValidationError("The file's UTF-8 or UTF-32 BOM conflicts with the chosen encoding.")
    if encoding == "utf-16" and not raw.startswith(UTF16_BOMS):
        raise ValidationError("UTF-16 input requires a little-endian or big-endian BOM.")
    if encoding != "utf-16" and raw.startswith(UTF16_BOMS):
        raise ValidationError("The file has a UTF-16 BOM. Check the source encoding.")
    try:
        text = raw.decode(encoding, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"Cannot decode as {encoding} at byte offset {exc.start}. Check the source encoding."
        ) from exc
    # UTF-16 can use zero bytes to represent ordinary letters. Check after decoding.
    if "\x00" in text:
        raise ValidationError("The decoded CSV contains a NUL character.")
    return text


def convert_csv(source: Path, destination: Path, encoding: str) -> int:
    """Validate the converted CSV before publishing it to a previously unused path."""
    loader = DataLoader(
        max_bytes=limit("upload_bytes"),
        max_rows=limit("import_rows"),
        max_field_length=limit("field_length"),
    )
    with source.open("rb") as stream:
        raw = stream.read(loader.max_bytes + 1)
    if len(raw) > loader.max_bytes:
        raise ResourceLimitError(f"Source exceeds the {loader.max_bytes}-byte input limit.")
    output = decode_source(raw, encoding).encode("utf-8-sig")
    count = len(loader.load(output).rows)

    # Publish only a complete file. Windows rename refuses an existing name;
    # POSIX rename would overwrite it, so use a no-clobber hard link there.
    with TemporaryDirectory(dir=destination.parent, prefix=".csv-convert-") as directory:
        staged = Path(directory) / "copy.csv"
        staged.write_bytes(output)
        try:
            if os.name == "nt":
                staged.rename(destination)
            else:
                os.link(staged, destination)
        except FileExistsError as exc:
            raise ValidationError("Output already exists. Choose a new filename.") from exc
    return count


def main(argv: list[str] | None = None) -> int:
    """Convert one CSV file and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--encoding", type=str.lower, choices=ENCODINGS, required=True)
    args = parser.parse_args(argv)
    try:
        count = convert_csv(args.input, args.output, args.encoding)
    except (ApplicationError, OSError) as exc:
        print(f"Conversion failed: {exc}", file=sys.stderr)
        return 1
    print(f"Created {args.output} (UTF-8 BOM, {count} data rows). Preview before importing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
