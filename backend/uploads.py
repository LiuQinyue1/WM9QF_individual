"""Bound upload bytes before Django's memory and temporary-file handlers."""

import logging
from typing import Any, NoReturn

from django.core.files.uploadedfile import UploadedFile
from django.core.files.uploadhandler import (
    FileUploadHandler,
    StopUpload,
    TemporaryFileUploadHandler,
)
from django.http import HttpRequest

from backend.config import limit

logger = logging.getLogger("basket.uploads")


class UploadStorageError(Exception):
    """A temporary-file storage failure, handled at the multipart parsing boundary."""


class ResilientTemporaryFileUploadHandler(TemporaryFileUploadHandler):
    """Translate only expected disk errors and clean partially received files."""

    def _storage_failure(self, error: OSError) -> NoReturn:
        """Discard the partial file and raise the storage error for the parser."""
        try:
            super().upload_interrupted()
        except OSError:
            logger.warning("An interrupted temporary upload could not be cleaned up.")
        finally:
            if hasattr(self, "file"):
                del self.file
        raise UploadStorageError("Temporary upload storage is unavailable.") from error

    def new_file(self, *args: Any, **kwargs: Any) -> None:
        """Open the temporary file, translating disk errors."""
        try:
            return super().new_file(*args, **kwargs)
        except OSError as exc:
            self._storage_failure(exc)

    def receive_data_chunk(self, raw_data: bytes, start: int) -> bytes | None:
        """Write one chunk, translating disk errors."""
        try:
            return super().receive_data_chunk(raw_data, start)
        except OSError as exc:
            self._storage_failure(exc)

    def file_complete(self, file_size: int) -> UploadedFile | None:
        """Finish the temporary file, translating disk errors."""
        try:
            return super().file_complete(file_size)
        except OSError as exc:
            self._storage_failure(exc)


class BoundedUploadHandler(FileUploadHandler):
    """Count actual streamed file bytes, even when Content-Length is inaccurate."""

    def __init__(self, request: HttpRequest | None = None) -> None:
        """Start the request's streamed-byte counter at zero."""
        super().__init__(request)
        self.received_bytes = 0

    def receive_data_chunk(self, raw_data: bytes, start: int) -> bytes:
        """Count each chunk and stop uploads exceeding the configured limit."""
        self.received_bytes += len(raw_data)
        if self.received_bytes > limit("upload_bytes"):
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size: int) -> None:
        """Leave file construction to the remaining upload handlers."""
        return None
