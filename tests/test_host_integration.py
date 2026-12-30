"""Run the headless FreeCAD host integration when an explicit host is configured."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FREECADCMD = os.environ.get("SUANPAN_FREECADCMD", "")


@pytest.mark.skipif(
    not FREECADCMD,
    reason="set SUANPAN_FREECADCMD to a freecadcmd executable to run host integration",
)
@pytest.mark.parametrize("script", ["host_integration.py", "host_cdp.py"])
def test_host_integration(tmp_path: Path, script: str) -> None:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    completed = subprocess.run(
        [FREECADCMD, str(Path(__file__).with_name(script)), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "HOST-OK" in completed.stdout
