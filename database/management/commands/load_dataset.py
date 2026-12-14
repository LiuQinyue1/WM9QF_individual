"""Load a local CSV through the same cleaning and transaction path as a web import."""

import hashlib
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction

from backend.bootstrap import import_service
from backend.config import CONFIG, limit
from backend.domain import CleanResult
from backend.exceptions import ApplicationError
from backend.services.import_service import ImportService
from data_processing.cleaner import DataCleaner
from data_processing.loader import DataLoader
from database.models import BasketItem, ImportBatch


class Command(BaseCommand):
    """Load one CSV file from the command line."""

    help = "Validate and load a CSV after migrate. Any rejected row cancels the entire load."
    DATE_FORMATS = {"dmy": "%d-%m-%Y", "iso": "%Y-%m-%d"}

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the file path and the cleaning options."""
        parser.add_argument("csv", type=Path, help="Local UTF-8 dataset path.")
        parser.add_argument("--date-format", choices=self.DATE_FORMATS, help="dmy or iso.")
        parser.add_argument("--duplicate-policy", choices=sorted(DataCleaner.POLICIES))
        parser.add_argument(
            "--dry-run", action="store_true", help="Validate only, without writing."
        )
        parser.add_argument(
            "--append", action="store_true",
            help="Allow a different source to be added to a populated database. Rows may overlap.",
        )
        parser.add_argument(
            "--transfer", action="store_true",
            help="Load a trusted local Raw CSV export into an empty database, preserving repeats.",
        )

    @staticmethod
    def _transfer_loader() -> DataLoader:
        """Allow one exported selection without increasing the public upload limits."""
        rows = limit("analysis_rows")
        # A valid raw row fits in 1 KiB even with 64 ASCII member characters,
        # 200 four-byte item characters, an ISO date, quoting and CRLF.
        return DataLoader(max_bytes=(rows + 1) * 1024, max_rows=rows, max_field_length=200)

    @staticmethod
    def _read(path: Path, maximum: int) -> bytes:
        """Check the file size against the selected limit before parsing."""
        if not path.is_file():
            raise CommandError("Supply the path to a readable CSV file.")
        try:
            with path.open("rb") as stream:
                content = stream.read(maximum + 1)
        except OSError as exc:
            raise CommandError("Could not read the CSV file.") from exc
        if len(content) > maximum:
            raise CommandError(f"CSV exceeds the {maximum}-byte upload limit.")
        return content

    @staticmethod
    @transaction.atomic
    def _load(
        service: ImportService,
        content: bytes,
        source_name: str,
        date_format: str,
        policy: str,
        append: bool,
    ) -> CleanResult | None:
        """Import the file once, or return None if it was already loaded."""
        # Compare file contents, independent of the filename, before admitting further rows.
        prior = ImportBatch.objects.filter(source_hash=hashlib.sha256(content).hexdigest())
        if prior.filter(date_format=date_format, duplicate_policy=policy).exists():
            return None
        if prior.exists():
            raise CommandError("This CSV was loaded with different settings. Use a fresh database.")
        if not append and BasketItem.objects.exists():
            raise CommandError("Existing records found. Use --append only for a separate dataset.")
        _, result = service.commit(
            content, date_format=date_format, duplicate_policy=policy, mode="append",
            source_name=source_name, actor=None, require_all_rows=True,
        )
        return result

    def handle(self, *args: Any, **options: Any) -> None:
        """Validate or import the file and report the totals."""
        source = options["csv"]
        defaults = CONFIG["cleaning"]
        date_format = self.DATE_FORMATS.get(options["date_format"], defaults["date_format"])
        policy = options["duplicate_policy"] or defaults["duplicate_policy"]
        loader = None
        if options["transfer"]:
            if (
                options["append"]
                or options["date_format"] not in {None, "iso"}
                or options["duplicate_policy"] not in {None, "preserve"}
            ):
                raise CommandError(
                    "--transfer requires ISO dates, preserved repeats and no --append."
                )
            date_format, policy = self.DATE_FORMATS["iso"], "preserve"
            loader = self._transfer_loader()
        content = self._read(source, loader.max_bytes if loader else limit("upload_bytes"))
        service = import_service(loader=loader)
        try:
            if options["dry_run"]:
                result = service.preview(content, date_format, policy)
                service.require_complete(result)
            else:
                result = self._load(
                    service, content, source.name, date_format, policy, options["append"],
                )
        except ApplicationError as exc:
            raise CommandError(str(exc)) from exc
        except DatabaseError as exc:
            raise CommandError(
                "Database unavailable. Check migrations and database access."
            ) from exc

        if result is None:
            self.stdout.write("Already imported with these settings. No changes made.")
            return
        self._report(result, dry_run=options["dry_run"])

    def _report(self, result: CleanResult, *, dry_run: bool) -> None:
        """Report the same units for a successful preview or import."""
        rows = result.records
        baskets = len({(row.member_number, row.transaction_date) for row in rows})
        members = len({row.member_number for row in rows})
        items = len({row.item_description for row in rows})
        action = "Dry run" if dry_run else "Imported"
        self.stdout.write(self.style.SUCCESS(
            f"{action} | records={len(rows)} baskets={baskets} members={members} items={items} "
            f"rejected={len(result.rejected)} "
            f"duplicates_removed={result.summary['duplicates_removed']}"
        ))
