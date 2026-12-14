"""Run CSV parsing and cleaning without Django or database access in the child."""

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context

from backend.domain import CleanResult
from backend.exceptions import ApplicationError, ImportUnavailableError

from .cleaner import DataCleaner
from .loader import DataLoader


def _clean(content: bytes, loader: DataLoader, cleaner: DataCleaner) -> CleanResult:
    """Return cleaned data only. The parent owns staging and database writes."""
    return cleaner.clean(loader.load(content))


def isolated_preview(content: bytes, loader: DataLoader, cleaner: DataCleaner) -> CleanResult:
    """Use a fresh worker for each job so a crashed worker cannot poison later jobs."""
    try:
        with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
            return pool.submit(_clean, content, loader, cleaner).result()
    except ApplicationError:
        raise
    except (BrokenProcessPool, OSError, EOFError, TypeError) as exc:
        # A worker failure must not be presented as a bad CSV or retried as a write.
        # Preserve the original exception for debugging without echoing row contents.
        raise ImportUnavailableError(
            "CSV processing was interrupted. No records were imported. Please retry."
        ) from exc
