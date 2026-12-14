"""Run the optional Edge preflight using a disposable Django site and temporary profile.

Run in the project environment with Python 3.11+, Microsoft Edge and Node Playwright.
The neighbouring browser_journey.js file provides all browser actions.
"""

import argparse
import csv
import json
import logging
import os
import platform
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
COURSE_SHA = "7ff8c6ace9b316cee0186bc71130d8e1502d6efe94e3f97c400c1f5da407e270"


@contextmanager
def browser(work, env, edge):
    """Create a headless Edge profile solely for this process and its temporary site."""
    if not edge:
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    profile = work / "edge"
    launch = [
        str(edge.resolve()), "--headless=new", "--disable-gpu", "--no-first-run",
        "--no-default-browser-check", "--disable-background-networking",
        "--disable-component-update", "--remote-debugging-address=127.0.0.1",
        "--remote-debugging-port=0", "--lang=en-GB", "--force-device-scale-factor=1",
        f"--user-data-dir={profile}", "about:blank",
    ]
    proc = subprocess.Popen(launch, cwd=work, env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        active = profile / "DevToolsActivePort"
        for _ in range(150):
            if active.is_file() and active.stat().st_size > 0:
                break
            if proc.poll() is not None:
                raise RuntimeError("Headless Edge exited.")
            time.sleep(0.1)
        port = int(active.read_text().splitlines()[0])
        yield f"http://127.0.0.1:{port}"
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def check_exports(folder, course, results):
    """Compare whole baskets against an independent CSV scan, preserving duplicates."""
    with course.open(encoding="utf-8-sig", newline="") as source:
        source_rows = list(csv.reader(source))
    header, rows = source_rows[0], source_rows[1:]
    for sample in ("partial", "exact"):
        keys = {
            (person, day)
            for person, day, product in rows
            if ("milk" in product if sample == "partial" else product == "whole milk")
        }
        expected = Counter(tuple(r) for r in rows if tuple(r[:2]) in keys)
        with (folder / (sample + ".csv")).open(encoding="utf-8-sig", newline="") as data:
            reader = csv.reader(data)
            assert next(reader) == header
            actual = Counter(tuple(r) for r in reader)
        assert expected == actual, sample + " export mismatch"
        assert results["U2"][sample]["records"] == expected.total()
        assert results["U2"][sample]["baskets"] == len(keys)
        results["U2"][sample]["export_matches_independent_counter"] = True
        results["U2"][sample]["baskets_containing_other_vegetables"] = len({
            row[:2] for row in actual if row[-1] == "other vegetables"
        })
    with (folder / "rejected.csv").open(encoding="utf-8-sig", newline="") as data:
        rejected = list(csv.DictReader(data))
    assert len(rejected) == 1
    row = rejected[0]
    assert row["source_row"] == "4" and row["transaction_date"] == "31-04-2024"
    assert "date" in row["reason"].lower()
    results["U6"]["downloaded_rejection_line"] = 4
    results["U6"]["downloaded_reason"] = row["reason"]


def verify(work, project, out, edge):
    sys.path.insert(0, str(project))
    for key in list(os.environ):
        if key.startswith(("BASKET_", "DJANGO_")):
            os.environ.pop(key)
    os.environ.update(TEMP=str(work), TMP=str(work), TMPDIR=str(work),
                      PYTHONDONTWRITEBYTECODE="1")
    import local_setup

    source = local_setup.EXAMPLE
    if sha256(source.read_bytes()).hexdigest() != COURSE_SHA:
        raise ValueError("Use the original packaged course export.")
    data = work / "isolated"
    local_setup.initialise(data)
    import django
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.core.servers.basehttp import (
        ThreadedWSGIServer,
        WSGIRequestHandler,
        get_internal_wsgi_application,
    )
    from django.db import connections

    from database.management.commands.runhttps import LocalAssets
    from database.models import BasketItem, ImportBatch

    db = Path(settings.DATABASES["default"]["NAME"]).resolve()
    if not db.is_relative_to(data) or db.exists() or not settings.BASKET_DEMO:
        raise RuntimeError("Expected fresh isolated site.")

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    try:
        local_setup.prepare_schema()
        local_setup.load_once(source, "iso")
        password = secrets.token_urlsafe(32)
        editor = get_user_model().objects.create_user("demo", password=password)
        editor.groups.add(Group.objects.get(name="Editor"))
        assert editor.is_active and not editor.is_superuser
        node = Path(shutil.which("node") or "node")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "BASKET_"))}
        if node.is_absolute():
            env.setdefault("NODE_PATH", str(node.parents[1] / "node_modules"))
        with ThreadedWSGIServer(("127.0.0.1", 0), Quiet) as server, browser(work, env, edge) as endpoint:
            server.set_app(LocalAssets(get_internal_wsgi_application()))
            worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            worker.start()
            try:
                params = dict(
                    base=f"http://127.0.0.1:{server.server_port}", work=str(work),
                    fixture=str(project / "tests/fixtures/acceptance.csv"),
                    password=password, browser=endpoint,
                )
                subprocess.run(
                    [node, HERE / "browser_journey.js"], cwd=work, env=env, timeout=220,
                    check=True, input=json.dumps(params).encode(),
                )
            finally:
                server.shutdown()
                worker.join(5)
        evidence = json.loads((work / "evidence.json").read_text("utf-8"))
        results = evidence["observations"]
        check_exports(work, source, results)
        assert BasketItem.objects.count() == 38765
        assert ImportBatch.objects.count() == 1
        assert BasketItem.objects.filter(item__name="browser preflight item").count() == 1
        results["U7"]["database_retained_edit"] = True
        results["U6"]["database_import_batches_after_walkthrough"] = 1
        evidence.update(
            recorded_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            platform=platform.system(), python=platform.python_version(),
            django=django.get_version(), course_export_sha256=COURSE_SHA,
        )
        dump = json.dumps(evidence, indent=2) + "\n"
        assert password not in dump and str(work) not in dump
        out.write_text(dump, "utf-8")
        print("PASS objective browser assertions, independent CSV comparison and final DB state.")
    finally:
        connections.close_all()
        logging.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--edge", type=Path)
    opts = parser.parse_args()
    if not __debug__:
        parser.error("Run without optimisation so the verification assertions are enabled.")
    out = opts.output.resolve()
    if out.suffix != ".json" or out.exists():
        parser.error("Choose a new .json file.")
    out.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix="journey-", dir=out.parent, ignore_cleanup_errors=True) as tmp:
        verify(Path(tmp).resolve(), opts.project.resolve(), out, opts.edge)


if __name__ == "__main__":
    main()
