"""Shared test setup: no test may ever open a real system window."""

import os

os.environ.setdefault("FOTOLOTE_SEM_JANELA", "1")


def pytest_collection_modifyitems(config, items):
    """The gate runs the slowest files in parts: HARNESS_FATIA=2/4 keeps the second of four."""
    part = os.environ.get("HARNESS_FATIA")
    if not part:
        return
    number, total = (int(value) for value in part.split("/"))
    config.hook.pytest_deselected(
        items=[item for index, item in enumerate(items) if index % total != number - 1]
    )
    items[:] = items[number - 1 :: total]
