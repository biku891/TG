"""
pytest configuration — per-test isolation for persistent state.

Each test function gets its own temporary directory for the zombie SQLite
store, so zombie kill-state from one test can't leak into the next.

Without this, all tests share /tmp/zombie_store.db and an agent killed in
test_A is still marked killed when test_B starts with the same agent_id.
"""
import os
import tempfile
import pytest


@pytest.fixture(autouse=True)
def _isolate_zombie_db(monkeypatch, tmp_path):
    """
    Point TOKEN_GOVERNOR_DATA_DIR at a fresh per-test temp directory so each
    test gets its own zombie_store.db.  The directory is automatically
    removed by pytest after the test finishes.

    Uses monkeypatch so the env var is restored to its original value
    (or unset) after every test, even on failure.
    """
    monkeypatch.setenv("TOKEN_GOVERNOR_DATA_DIR", str(tmp_path))
    yield
    # monkeypatch automatically undoes setenv on teardown
