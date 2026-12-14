"""Prepare a persistent HTTPS site or a separate, disposable loopback demonstration."""

import argparse
import logging
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "deliverables" / "cleaned_records.csv"
DEMO_HOST = "127.0.0.1"
DEMO_PORT = 8768


def arguments(argv: list[str] | None) -> argparse.Namespace:
    """Parse the launch mode and its options."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    setup = modes.add_parser("setup", help="Prepare the persistent local HTTPS site.")
    data = setup.add_mutually_exclusive_group()
    data.add_argument("--csv", type=Path, help="Seed a fresh site from a raw CSV export.")
    data.add_argument("--empty", action="store_true", help="Start without importing records.")
    setup.add_argument(
        "--transfer", action="store_true",
        help="Allow a larger local Raw CSV export with --csv. Requires ISO dates.",
    )
    setup.add_argument("--date-format", choices=("iso", "dmy"), default="iso")
    setup.add_argument("--no-trust", action="store_true", help="Skip the Windows trust prompt.")
    setup.add_argument(
        "--prepare-only", action="store_true",
        help="Prepare data and certificates without account prompts, trust changes or a server.",
    )
    modes.add_parser("demo", help="Use a fresh temporary database and a temporary Editor login.")
    opts = parser.parse_args(argv)
    if opts.mode == "setup":
        if opts.transfer and (opts.csv is None or opts.date_format != "iso"):
            parser.error("Use --transfer with --csv and ISO dates only.")
        if opts.date_format != "iso" and opts.csv is None:
            parser.error("Use --date-format dmy with --csv for a day-month-year source.")
        if opts.csv is not None and not opts.csv.is_file():
            parser.error("Choose a readable CSV file.")
    return opts


def initialise(demo_directory: Path | None = None) -> None:
    """Choose storage before importing any application models."""
    if os.environ.get("BASKET_ENV") == "production":
        raise RuntimeError("Local launchers cannot run in production.")
    os.environ["DJANGO_SETTINGS_MODULE"] = "backend.settings"
    if demo_directory is not None:
        for key in ("BASKET_HTTPS_LOCAL", "BASKET_SECURE_LOCAL", "DJANGO_SECRET_KEY"):
            os.environ.pop(key, None)
        os.environ["BASKET_STORAGE_DIR"] = str(demo_directory)
    else:
        os.environ["BASKET_HTTPS_LOCAL"] = "1"
        folder = Path(os.environ.get("BASKET_STORAGE_DIR", ROOT / "storage")).resolve()
        if folder != ROOT / "storage":
            raise RuntimeError("Set up a clean local folder without a custom storage path.")
        if os.environ.get("BASKET_SECURE_LOCAL") == "1" or (
            folder / "database" / ".secure-local"
        ).exists():
            raise RuntimeError("Keep the existing encrypted site. Use its normal HTTPS launcher.")

    import django
    from django.conf import settings

    if demo_directory is not None:
        if settings.STORAGE_DIR != demo_directory or settings.SECURE_SITE:
            raise RuntimeError("Cannot isolate demo storage.")
        settings.ALLOWED_HOSTS = [DEMO_HOST, "localhost"]
        settings.DEBUG = False
        settings.SESSION_COOKIE_NAME = "basketlab_demo_session"
        settings.CSRF_COOKIE_NAME = "basketlab_demo_csrf"
        settings.BASKET_DEMO = True
    django.setup()


def prepare_schema() -> None:
    """Create a new schema, or check an existing installation before touching it."""
    from django.contrib.auth.models import Group
    from django.core.management import call_command
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    from database.management.commands.setup_roles import ROLE_ACTIONS

    db = Path(connection.settings_dict["NAME"])
    if db.exists() and db.stat().st_size:
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise RuntimeError(
                "This database needs a version upgrade. Back it up and run manage.py migrate "
                "before continuing. No automatic migration of existing data."
            )
    else:
        call_command("migrate", interactive=False, verbosity=0)

    existing = Group.objects.filter(name__in=ROLE_ACTIONS).count()
    if not existing:
        call_command("setup_roles")
    elif existing != len(ROLE_ACTIONS):
        raise RuntimeError(
            "Incomplete roles. Review existing permissions before using setup_roles."
        )
    call_command("check")


def load_once(
    source: Path, date_format: str, *, explicit: bool = False, transfer: bool = False,
) -> None:
    """Never repopulate a cleared site or combine two sources implicitly."""
    from django.contrib.auth import get_user_model
    from django.core.management import call_command

    from database.models import (
        BasketItem,
        BasketTransaction,
        ImportBatch,
        ImportOperation,
        Item,
        Member,
    )

    occupied = any(model.objects.exists() for model in (
        BasketItem, ImportBatch, ImportOperation, BasketTransaction, Member, Item,
    ))
    if occupied or (not explicit and get_user_model().objects.exists()):
        if explicit:
            raise RuntimeError("Existing records or history. Use a fresh folder for CSV transfer.")
        print("Existing site detected. Keeping all accounts, records and imports.")
        return
    print(f"Loading {source.name} ({date_format}) ...", flush=True)
    call_command(
        "load_dataset", str(source), date_format=date_format, duplicate_policy="preserve",
        transfer=transfer,
    )


def persistent(opts: argparse.Namespace) -> None:
    """Prepare the persistent site, then serve it over local HTTPS."""
    initialise()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core.management import call_command

    from backend.local_tls import CA_NAME, cert_directory

    prepare_schema()
    # Keep a deliberately empty site empty between preparation and account creation.
    empty_choice = settings.STORAGE_DIR / "database" / ".start-empty"
    if opts.empty:
        empty_choice.touch(exist_ok=True)
    elif opts.csv is not None:
        load_once(opts.csv, opts.date_format, explicit=True, transfer=opts.transfer)
    elif not empty_choice.exists():
        load_once(EXAMPLE, "iso")
    first_ca = not (cert_directory() / CA_NAME).exists() and not os.environ.get("BASKET_TLS_CERT")
    call_command("runhttps", prepare_only=True)
    if opts.prepare_only:
        command = "Setup_BasketLab.cmd"
        if opts.empty:
            command += " --empty"
        print(f"Setup complete. Run {command} to finish account setup and start HTTPS.")
        return
    if not get_user_model().objects.exists():
        print("Create your local administrator. Use a new password with at least 12 characters.")
        call_command("createsuperuser", interactive=True)
    else:
        print("Use your existing login. No account or password was changed.")
    ask = os.name == "nt" and first_ca and not opts.no_trust
    call_command("runhttps", trust=ask)


def serve_demo() -> None:
    """Bind only the local interface. Require a fresh Editor login for every launch."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.core.servers.basehttp import (
        ThreadedWSGIServer,
        WSGIRequestHandler,
        get_internal_wsgi_application,
    )

    from database.management.commands.runhttps import LocalAssets

    class QuietRequest(WSGIRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            # Request paths are already logged without query strings.
            pass

    with ThreadedWSGIServer(
        (DEMO_HOST, DEMO_PORT), QuietRequest, allow_reuse_address=False
    ) as server:
        server.set_app(LocalAssets(get_internal_wsgi_application()))
        password = secrets.token_urlsafe(12)
        editor = get_user_model().objects.create_user("demo", password=password)
        editor.groups.add(Group.objects.get(name="Editor"))
        print(f"\nTemporary demo: http://{DEMO_HOST}:{DEMO_PORT}/")
        print(f"Username: demo\nPassword: {password}")
        print("Use the temporary login only. Changes expire on exit. Stop with Ctrl+C.", flush=True)
        server.serve_forever()


def demo() -> None:
    """Run the demo on temporary storage that is removed on exit."""
    with TemporaryDirectory(prefix="basketlab-demo-", ignore_cleanup_errors=True) as folder:
        initialise(Path(folder).resolve())
        from django.db import connections

        try:
            prepare_schema()
            load_once(EXAMPLE, "iso")
            serve_demo()
        finally:
            connections.close_all()
            logging.shutdown()


def main(argv: list[str] | None = None) -> int:
    """Run the chosen mode and return a process exit code."""
    opts = arguments(argv)
    try:
        if opts.mode == "demo":
            demo()
        else:
            persistent(opts)
    except KeyboardInterrupt:
        print("\nBasketLab stopped.")
    except Exception as exc:
        print(f"BasketLab stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
