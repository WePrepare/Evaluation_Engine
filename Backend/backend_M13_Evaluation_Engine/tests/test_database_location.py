"""The default database is beside Backend/, wherever the server starts (2026-12-10, register D2).

Platform_Core's default, `sqlite:///./dev.db`, followed the working directory: a server started from
another folder came up on a new, empty database. The package sets the default before Core reads it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def test_the_default_database_does_not_follow_the_working_directory(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env["PYTHONPATH"] = str(BACKEND)
    code = (
        "import backend_M13_Evaluation_Engine; "
        "from ai_core.config import settings; print(settings.database_url)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == f"sqlite:///{(BACKEND / 'dev.db').as_posix()}"


def test_a_database_url_that_is_set_still_wins(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "DATABASE_URL": "sqlite:///elsewhere.db"}
    code = (
        "import backend_M13_Evaluation_Engine; "
        "from ai_core.config import settings; print(settings.database_url)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "sqlite:///elsewhere.db"
