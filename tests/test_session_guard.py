"""Session revocation and sign-in event tests."""

from datetime import date

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from backend.domain import BasketRecord
from backend.session_guard import EPOCH, PAGE, STARTED, TrustedGateway
from database.basket_repository import BasketRepository
from database.models import BasketItem


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SessionGuardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.actor = get_user_model().objects.create_superuser("operator", password="example-only")
        self.client.force_login(self.actor)

    def test_account_routes(self):
        from backend.urls import urlpatterns

        paths = {str(rule.pattern) for rule in urlpatterns if str(rule.pattern).startswith("accounts/")}
        self.assertEqual(paths, {"accounts/login/", "accounts/session/", "accounts/logout/"})

    def test_https_login_requires_csrf_and_accepts_username_and_password(self):
        client = Client(enforce_csrf_checks=True, HTTP_ORIGIN="https://testserver")
        login = "/accounts/login/"
        response = client.get(login, secure=True)
        self.assertEqual(set(response.context["form"].fields), {"username", "password"})
        fields = {"username": "operator", "password": "example-only"}
        self.assertEqual(client.post(login, fields, secure=True).status_code, 403)
        self.assertNotIn(SESSION_KEY, client.session)
        fields["csrfmiddlewaretoken"] = client.cookies[settings.CSRF_COOKIE_NAME].value
        failed = client.post(login, dict(fields, password="incorrect"), secure=True)
        self.assertEqual(failed.status_code, 200)
        self.assertNotIn(SESSION_KEY, client.session)
        response = client.post(login, fields, secure=True)
        self.assertRedirects(response, "/analytics/", fetch_redirect_response=False)
        self.assertEqual(client.session[SESSION_KEY], str(self.actor.pk))
        self.assertEqual(client.get("/analytics/", secure=True).status_code, 200)

    def test_restarting_requires_password_on_all_private_views(self):
        old = self.client.cookies["sessionid"].value
        self.assertEqual(self.client.get("/records/").status_code, 200)
        with self.settings(BASKET_SESSION_EPOCH="next-generation"):
            with self.assertLogs("basket.security", level="WARNING") as logs:
                self.assertEqual(self.client.get("/accounts/session/").status_code, 401)
            self.assertIn("restart_or_legacy", str(logs.output))
            self.assertNotIn(old, str(logs.output))
            for path in ("/analytics/", "/records/", "/queries/", "/charts/items.svg",
                         "/exports/records/", "/imports/"):
                self.assertRedirects(self.client.get(path), "/accounts/login/?next=" + path,
                                     fetch_redirect_response=False)
            self.assertTrue(self.client.login(username="operator", password="example-only"))
            self.assertEqual(self.client.get("/records/").status_code, 200)

    def test_old_cookie_cannot_post_delete_after_restart(self):
        row = BasketRepository().add(BasketRecord("011", date(2025, 1, 1), "milk"))
        with self.settings(BASKET_SESSION_EPOCH="reboot"):
            response = self.client.post(f"/records/{row.record_id}/delete/", {"version": 1})
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.url.startswith("/accounts/login/"))
            self.assertEqual(BasketItem.objects.count(), 1)

    def test_old_format_and_expired_sessions_fail_closed(self):
        for field, value in ((EPOCH, None), (STARTED, 1), (PAGE, None)):
            self.client.force_login(self.actor)
            session = self.client.session
            session[field] = value
            session.save()
            self.assertEqual(self.client.get("/accounts/session/").status_code, 401)

    def test_status_is_private_does_not_refresh_and_changes_on_login(self):
        response = self.client.get("/accounts/session/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"page"})
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("sessionid", response.cookies)
        self.assertContains(self.client.get("/records/"), "js/session.js")
        self.client.logout()
        self.assertEqual(self.client.get("/accounts/session/").status_code, 401)
        self.client.force_login(self.actor)
        self.assertNotEqual(response.json(), self.client.get("/accounts/session/").json())

    def test_session_cookie_dies_at_browser_close_and_logs_omit_credentials(self):
        c = Client()
        with self.assertLogs("basket.security", level="INFO") as logs:
            c.post("/accounts/login/", {"username": "operator", "password": "wrong-pass"})
            response = c.post("/accounts/login/", {"username": "operator", "password": "example-only"})
            c.post("/accounts/logout/")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(response.cookies["sessionid"]["max-age"])
        for label in ("login_denied", "login_success", "logout"):
            self.assertIn(label, str(logs.output))
        for secret in ("wrong-pass", "example-only", response.cookies["sessionid"].value):
            self.assertNotIn(secret, str(logs.output))


class ProxyTests(SimpleTestCase):
    def test_only_direct_loopback_proxy_can_set_single_client_ip(self):
        guard = TrustedGateway(lambda r: HttpResponse(r.META["REMOTE_ADDR"]))
        f = RequestFactory()
        headers = dict(HTTP_X_REAL_IP="192.0.2.1", HTTP_X_FORWARDED_PROTO="https")
        self.assertEqual(guard(f.get("/", **headers)).content, b"192.0.2.1")
        self.assertEqual(guard(f.get("/", REMOTE_ADDR="192.0.2.3", **headers)).status_code, 403)
        self.assertEqual(guard(f.get("/", HTTP_X_REAL_IP="192.0.2.1, 192.0.2.2")).status_code, 400)
