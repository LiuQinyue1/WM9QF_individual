"""Exercise two editors using only public forms, links and downloads after setup."""

import csv
from html.parser import HTMLParser
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from database.management.commands.setup_roles import configure_roles


class _Page(HTMLParser):
    """Collect the main form's hidden inputs, ignoring the header's logout form."""

    def __init__(self, response):
        super().__init__()
        self.hidden = {}
        self.links = []
        self.in_main = False
        self.feed(response.content.decode("utf-8"))

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "main":
            self.in_main = True
        if self.in_main and tag == "input" and fields.get("type") == "hidden":
            self.hidden[fields["name"]] = fields["value"]
        if self.in_main and tag == "a" and "href" in fields:
            self.links.append(fields["href"])

    def handle_endtag(self, tag):
        if tag == "main":
            self.in_main = False


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class RecordJourneyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.editor_role = configure_roles()["Editor"]

    def page(self, client, path):
        response = client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return _Page(response)

    def sign_in(self, name):
        credentials = {"username": name, "password": "test-only-passphrase"}
        get_user_model().objects.create_user(**credentials).groups.add(self.editor_role)
        client = Client(enforce_csrf_checks=True)
        path = "/accounts/login/"
        response = client.post(path, {**self.page(client, path).hidden, **credentials})
        self.assertRedirects(response, "/analytics/")
        return client

    def assert_totals(self, client, records, baskets):
        response = client.get("/exports/summary/")
        self.assertEqual(response.status_code, 200)
        metrics = dict(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(int(metrics["records"]), records)
        self.assertEqual(int(metrics["baskets"]), baskets)

    def test_stale_delete_after_move_requires_review_before_retry(self):
        first = self.sign_in("first")
        second = self.sign_in("second")
        add = "/records/add/"
        for member, item in (("0001", "bread"), ("0002", "milk")):
            data = {
                **self.page(first, add).hidden,
                "member_number": member,
                "transaction_date": "2024-02-29",
                "item_description": item,
            }
            self.assertRedirects(first.post(add, data), "/records/")
        self.assert_totals(second, records=2, baskets=2)

        # Both editors see bread in its original basket. One leaves confirmation open.
        selection = "/records/?member_number=0001"
        (edit,) = [url for url in self.page(first, selection).links if url.endswith("/edit/")]
        (delete,) = [url for url in self.page(second, selection).links if url.endswith("/delete/")]
        old = self.page(second, delete).hidden
        move = {
            **self.page(first, edit).hidden,
            "member_number": "0002",
            "transaction_date": "2024-02-29",
            "item_description": "bread",
        }
        self.assertRedirects(first.post(edit, move), "/records/")
        self.assertContains(second.post(delete, old), "Refresh it before deleting")
        self.assertContains(second.get(selection), "No matching records")
        self.assert_totals(second, records=2, baskets=1)
        pairs = "/queries/?query_name=common_pairs"
        self.assertContains(
            second.get(pairs), "<tr><td>bread</td><td>milk</td><td>1</td></tr>", html=True
        )

        # Only a newly reviewed confirmation may remove the moved observation.
        refreshed = second.get(delete)
        self.assertContains(refreshed, "<dd>0002</dd>", html=True)
        current = _Page(refreshed).hidden
        self.assertNotEqual(old["version"], current["version"])
        self.assertRedirects(second.post(delete, current), "/records/")
        self.assert_totals(first, records=1, baskets=1)
        self.assertContains(first.get(pairs), "The query returned no rows.")
        remaining = first.get("/exports/records/?mode=raw")
        self.assertEqual(remaining.status_code, 200)
        rows = list(csv.DictReader(StringIO(remaining.content.decode("utf-8-sig"))))
        self.assertEqual(
            rows, [{"Member_number": "0002", "Date": "2024-02-29", "itemDescription": "milk"}]
        )
