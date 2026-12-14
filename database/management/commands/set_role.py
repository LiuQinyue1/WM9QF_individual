"""Assign an existing account an application role without removing other groups."""

from argparse import ArgumentParser
from typing import Any

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from .setup_roles import ROLE_ACTIONS, configure_roles


class Command(BaseCommand):
    """Assign Viewer or Editor to an existing account."""

    help = "Assign an existing account Viewer or Editor while retaining unrelated groups."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the username and role arguments."""
        parser.add_argument("username", help="Username of an existing account.")
        parser.add_argument("role", choices=tuple(ROLE_ACTIONS))

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        """Move the account to the chosen role and report the change."""
        user_model = get_user_model()
        try:
            user = user_model.objects.get(**{user_model.USERNAME_FIELD: options["username"]})
        except user_model.DoesNotExist as exc:
            raise CommandError("No account has that username.") from exc
        roles = configure_roles()
        user.groups.remove(*roles.values())
        user.groups.add(roles[options["role"]])
        self.stdout.write(
            self.style.SUCCESS(f"Assigned {options['username']} to {options['role']}.")
        )
        if user.is_superuser:
            self.stdout.write("This account is a superuser and retains all permissions.")
