"""Create or refresh the two application roles after migrations."""

from typing import Any

from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

ROLE_ACTIONS = {
    "Viewer": ("view", "export"),
    "Editor": ("view", "export", "add", "change", "delete", "import"),
}


@transaction.atomic
def configure_roles() -> dict[str, Group]:
    """Give each application role its exact basket permissions, idempotently."""
    all_codes = {f"{action}_basketitem" for actions in ROLE_ACTIONS.values() for action in actions}
    permissions = {
        permission.codename: permission
        for permission in Permission.objects.filter(
            content_type__app_label="database",
            content_type__model="basketitem",
            codename__in=all_codes,
        )
    }
    if set(permissions) != all_codes:
        raise CommandError("Basket permissions are missing. Run python manage.py migrate first.")
    roles = {}
    for name, actions in ROLE_ACTIONS.items():
        group, _ = Group.objects.get_or_create(name=name)
        group.permissions.set([permissions[f"{action}_basketitem"] for action in actions])
        roles[name] = group
    return roles


class Command(BaseCommand):
    """Create or refresh the Viewer and Editor groups."""

    help = "Create or refresh Viewer and Editor groups with basket permissions."

    def handle(self, *args: Any, **options: Any) -> None:
        """Configure both roles and confirm the result."""
        configure_roles()
        self.stdout.write(self.style.SUCCESS("Viewer and Editor roles are configured."))

