"""Construct services without global mutable connections or cached data."""

from database.basket_repository import BasketRepository
from data_processing.loader import DataLoader

from .services.basket_service import BasketService
from .services.import_service import ImportService


def repository() -> BasketRepository:
    """Create the data access object used by view queries and service factories."""
    return BasketRepository()


def basket_service() -> BasketService:
    """Create the record service with its repository."""
    return BasketService(repository())


def import_service(*, loader: DataLoader | None = None) -> ImportService:
    """Create the import service with its repository."""
    return ImportService(repository(), loader=loader)
