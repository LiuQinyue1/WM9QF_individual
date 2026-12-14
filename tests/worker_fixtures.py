"""Test process entry points must import without initialising Django."""

import os
from multiprocessing import parent_process


def stop_test_worker(marker, content, loader, cleaner):
    """Record reaching the child entry point before an intentional abrupt exit."""
    if parent_process() is None:
        raise AssertionError("Refusing to terminate the parent test process.")
    with marker.open("a", encoding="ascii") as stream:
        stream.write("exit\n")
    os._exit(17)
