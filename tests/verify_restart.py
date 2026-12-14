"""Exercise a real process restart with Django's Client and a disposable SQLite database.

Run python -B tests/verify_restart.py. No network, user database, or pre-existing account
is used. Credentials are synthetic and passed to process children via stdin only.
"""

import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
LOGIN = "/accounts/login/"
ANALYTICS = "/analytics/"
PING = "/accounts/session/"


def require(condition, failure):
    if not condition:
        raise RuntimeError(failure)


def launch(stage):
    """Run in a child interpreter with its own settings and normal startup identity."""
    data = json.load(sys.stdin)
    private = Path(data["private"]).resolve()
    require(
        private.parent == Path(gettempdir()).resolve() and private.name.startswith("basketlab-restart-"),
        "Unexpected test directory",
    )
    store = private / "storage"
    os.environ.update(BASKET_STORAGE_DIR=str(store), DJANGO_SETTINGS_MODULE="backend.settings")
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.auth import SESSION_KEY, get_user_model
    from django.contrib.sessions.models import Session
    from django.core.management import call_command
    from django.test import Client

    require(
        not settings.SECURE_SITE and
        Path(settings.DATABASES["default"]["NAME"]).resolve() == store / "database" / "baskets.sqlite3",
        "Unexpected test settings",
    )
    client = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
    username, password = data["username"], data["password"]
    jar = private / "cookies.json"
    session_name = settings.SESSION_COOKIE_NAME

    def sign_in(secret):
        require(client.get(LOGIN).status_code == 200, "Login page unavailable")
        return client.post(LOGIN, {
            "username": username,
            "password": secret,
            "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
        })

    if stage == "A":
        call_command("migrate", interactive=False, verbosity=0)
        get_user_model().objects.create_superuser(username=username, password=password)
    else:
        prior = json.loads(jar.read_text(encoding="utf-8"))
        old_key = prior[session_name]
        for name, value in prior.items():
            client.cookies[name] = value
        old_session = Session.objects.get(session_key=old_key)
        require(SESSION_KEY in old_session.get_decoded(), "Missing signed login in shared database")
        stale = client.get(ANALYTICS)
        require(stale.status_code == 302 and stale.url == LOGIN + "?next=" + ANALYTICS,
                "Stale browser was not redirected to login")
        require(client.get(PING).status_code == 401, "Stale session ping was accepted")
        require(not Session.objects.filter(session_key=old_key).exists(), "Old session not flushed")
        rejected = sign_in(data["invalid"])
        require(rejected.status_code == 200 and rejected.wsgi_request.user.is_anonymous,
                "Synthetic rejected login failed the negative check")

    response = sign_in(password)
    require(response.status_code == 302 and response.url == ANALYTICS, "Sign-in failed")
    dashboard = client.get(ANALYTICS)
    require(dashboard.status_code == 200 and dashboard.wsgi_request.user.is_superuser,
            "Authenticated administrator could not access analytics")
    require(client.get(PING).status_code == 200, "Authenticated session ping failed")
    if stage == "A":
        with os.fdopen(os.open(jar, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            json.dump({name: cookie.value for name, cookie in client.cookies.items()}, f)
    else:
        require(client.cookies[session_name].value != old_key, "Re-login reused the old cookie")
        log = (store / "logs" / "application.log").read_text(encoding="utf-8")
        private_values = [username, password, data["invalid"], *prior.values()]
        private_values.extend(cookie.value for cookie in client.cookies.values())
        require(not any(value and value in log for value in private_values), "Unexpected secret in logs")


def main():
    # Never inherit a real deployment profile, secret, database location, or worker identity.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BASKET_", "DJANGO_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with TemporaryDirectory(prefix="basketlab-restart-") as folder:
        data = {"private": folder, "username": secrets.token_hex(10),
                "password": secrets.token_urlsafe(24), "invalid": secrets.token_urlsafe(24)}
        for stage in ("A", "B"):
            # Keep child diagnostics private. Only fixed test outcomes reach the terminal.
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 f"from tests.verify_restart import launch; launch('{stage}')"],
                cwd=ROOT, env=env, input=json.dumps(data).encode("ascii"),
                capture_output=True, timeout=90,
            )
            if result.returncode:
                reasons = re.findall(rb"^RuntimeError: ([A-Za-z -]+)$", result.stderr.replace(b"\r", b""), re.M)
                reason = reasons[-1].decode() if reasons else "Unexpected child error"
                raise SystemExit(f"Restart check failed in process {stage}. {reason}")
        log = (Path(folder) / "storage/logs/application.log").read_text(encoding="utf-8")
        boots = re.findall(r"event=server_start boot=([0-9a-f]{12})", log)
        require(len(set(boots)) == 2, "Expected two different server starts")
        for boot in boots:
            require(re.search(rf"event=login_success actor=\d+ boot={boot}", log),
                    "Missing successful login event")
        require(f"event=login_denied boot={boots[-1]}" in log, "Missing rejection event")
        require(re.search(rf"event=session_revoked reason=restart_or_legacy actor=\d+ boot={boots[-1]}", log),
                "Missing restart revocation event")
    print("PASS  A: admin analytics 200. B: old session 302 to login, ping 401, "
          "fresh admin login 200. Two launches, revocation and login events verified. "
          "Temporary storage removed.")


if __name__ == "__main__":
    main()
