"""Run the headless FreeCAD adapter checks when an explicit host is configured."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).with_name("host_adapters.py")
FREECADCMD = os.environ.get("SUANPAN_FREECADCMD", "")


@pytest.mark.skipif(
    not FREECADCMD,
    reason="set SUANPAN_FREECADCMD to a freecadcmd executable to run adapter tests",
)
def test_host_adapters(tmp_path: Path) -> None:
    environment = dict(os.environ)
    environment["HOME"] = str(tmp_path / "home")
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    completed = subprocess.run(
        [FREECADCMD, str(SCRIPT)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "HOST-ADAPTERS-OK" in completed.stdout
