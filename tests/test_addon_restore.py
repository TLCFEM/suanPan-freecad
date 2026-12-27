"""Verify a linked addon can restore persisted proxy objects."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "solid_c3d8_elastic.FCStd"
FREECADCMD = os.environ.get("SUANPAN_FREECADCMD", "")

SCRIPT = """
import json
import os
import sys
import traceback

output = os.environ["SUANPAN_ADDON_TEST_OUTPUT"]
result = {}
try:
    import FreeCAD

    result["loaded"] = "suanpan_fem" in sys.modules
    document = FreeCAD.openDocument(os.environ["SUANPAN_ADDON_TEST_EXAMPLE"])
    solver = document.getObject("SolverSuanPan")
    result["proxy_module"] = type(solver.Proxy).__module__
except BaseException:
    result["error"] = traceback.format_exc()
with open(output, "w", encoding="utf-8") as stream:
    json.dump(result, stream)
os._exit(0)
"""


@pytest.mark.parametrize("target", ["root", "package"])
@pytest.mark.skipif(
    not FREECADCMD,
    reason="set SUANPAN_FREECADCMD to a freecadcmd executable to run addon restore",
)
def test_linked_addon_restores_solver_proxy(tmp_path: Path, target: str) -> None:
    home = tmp_path / "home"
    mod = home / ".local" / "share" / "FreeCAD" / "v26-3" / "Mod"
    mod.mkdir(parents=True)
    link_target = ROOT if target == "root" else ROOT / "suanpan_fem"
    (mod / "suanpan_fem").symlink_to(link_target, target_is_directory=True)

    script = tmp_path / "restore.py"
    script.write_text(SCRIPT, encoding="utf-8")
    output = tmp_path / "result.json"
    environment = dict(os.environ)
    environment["HOME"] = str(home)
    environment["SUANPAN_ADDON_TEST_OUTPUT"] = str(output)
    environment["SUANPAN_ADDON_TEST_EXAMPLE"] = str(EXAMPLE)
    environment.pop("PYTHONPATH", None)

    completed = subprocess.run(
        [FREECADCMD, str(script)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "blocked import of module" not in completed.stdout + completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert "error" not in result, result["error"]
    assert result["loaded"] is True
    assert result["proxy_module"] == "suanpan_fem.adapters.freecad.solver"
