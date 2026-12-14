"""BasketLab management entry point."""

import os
import sys


def main() -> None:
    """Route commands to Django, replacing runserver with the supported launchers."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
    if sys.argv[1:2] == ["runserver"]:
        sys.exit(
            "For a temporary demo, use python local_setup.py demo. "
            "For your existing HTTPS site, use python manage.py runhttps."
        )
    if sys.argv[1:2] == ["runhttps"]:
        if os.environ.get("BASKET_ENV") == "production":
            sys.exit("Local HTTPS is only available in a development environment.")
        os.environ["BASKET_HTTPS_LOCAL"] = "1"
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
