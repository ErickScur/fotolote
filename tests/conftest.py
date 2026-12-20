"""Shared test setup: no test may ever open a real system window."""

import os

os.environ.setdefault("FOTOLOTE_SEM_JANELA", "1")
