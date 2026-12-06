import os
import tempfile
from pathlib import Path

import pytest

# Point the whole stack at a scratch directory before anything imports it.
TMP = Path(tempfile.mkdtemp(prefix="visual-memory-tests-"))
os.environ["MEMORY_DB"] = str(TMP / "memory.db")
os.environ["CAPTURE_DIR"] = str(TMP / "captures")
os.environ["VLM_PROVIDER"] = "mock"

from laptop import memory  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    for leftover in TMP.glob("memory.db*"):
        leftover.unlink()
    memory.init_db()
    yield


@pytest.fixture
def capture_dir():
    path = Path(os.environ["CAPTURE_DIR"])
    path.mkdir(parents=True, exist_ok=True)
    return path
