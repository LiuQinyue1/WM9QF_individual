"""Django application configuration for the basket data tables."""

from django.apps import AppConfig


class DatabaseConfig(AppConfig):
    """Register the basket data app and its session signal handlers."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "database"
    verbose_name = "Basket data"

    def ready(self) -> None:
        """Connect the sign-in and sign-out signal handlers."""
        from backend import session_guard  # noqa: F401  register auth event handlers
