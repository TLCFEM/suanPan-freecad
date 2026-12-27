"""Verify FreeCAD's Solve -> Run Solver path publishes on the host thread."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "solid_c3d8_elastic.FCStd"
FREECADCMD = os.environ.get("SUANPAN_FREECADCMD", "")
SUANPAN = os.environ.get("SUANPAN_EXECUTABLE", "")

SCRIPT = """
import json
import os
import shutil
import threading
import traceback

result = {}
try:
    import FreeCAD
    import suanpan_fem.adapters.freecad.publish as publish
    import suanpan_fem.adapters.freecad.tasks as tasks
    from femsolver.run import run_fem_solver

    source = os.environ["SUANPAN_FRAMEWORK_TEST_EXAMPLE"]
    target = os.environ["SUANPAN_FRAMEWORK_TEST_MODEL"]
    shutil.copyfile(source, target)
    document = FreeCAD.openDocument(target)
    solver = document.getObject("SolverSuanPan")
    solver.Executable = os.environ["SUANPAN_FRAMEWORK_TEST_EXECUTABLE"]

    host_thread = threading.get_ident()
    events = []

    original_extract = tasks.extract_snapshot

    def extract_snapshot(*args, **kwargs):
        events.append(["extract", threading.get_ident() == host_thread])
        return original_extract(*args, **kwargs)

    tasks.extract_snapshot = extract_snapshot

    original_publish = publish.FreeCADPublisher.publish

    def publish_result(self, *args, **kwargs):
        events.append(["publish", threading.get_ident() == host_thread])
        return original_publish(self, *args, **kwargs)

    publish.FreeCADPublisher.publish = publish_result

    run_fem_solver(solver)
    result["events"] = events
    result["results"] = sorted(
        obj.Name
        for obj in document.Objects
        if obj.TypeId in {"Fem::FemResultObjectPython", "Fem::FemPostObject"}
    )
except BaseException:
    result["error"] = traceback.format_exc()
with open(os.environ["SUANPAN_FRAMEWORK_TEST_OUTPUT"], "w", encoding="utf-8") as stream:
    json.dump(result, stream)
os._exit(0)
"""


@pytest.mark.skipif(
    not FREECADCMD or not SUANPAN,
    reason="set SUANPAN_FREECADCMD and SUANPAN_EXECUTABLE to run solver-framework tests",
)
def test_solver_framework_runs_document_work_on_host_thread(tmp_path: Path) -> None:
    home = tmp_path / "home"
    mod = home / ".local" / "share" / "FreeCAD" / "v26-3" / "Mod"
    mod.mkdir(parents=True)
    (mod / "suanpan_fem").symlink_to(ROOT, target_is_directory=True)

    script = tmp_path / "framework.py"
    script.write_text(SCRIPT, encoding="utf-8")
    output = tmp_path / "result.json"
    environment = dict(os.environ)
    environment["HOME"] = str(home)
    environment["SUANPAN_FRAMEWORK_TEST_EXAMPLE"] = str(EXAMPLE)
    environment["SUANPAN_FRAMEWORK_TEST_MODEL"] = str(tmp_path / "model.FCStd")
    environment["SUANPAN_FRAMEWORK_TEST_EXECUTABLE"] = SUANPAN
    environment["SUANPAN_FRAMEWORK_TEST_OUTPUT"] = str(output)
    environment.pop("PYTHONPATH", None)

    completed = subprocess.run(
        [FREECADCMD, str(script)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert "error" not in result, result["error"]
    assert result["events"] == [["extract", True], ["publish", True]]
    assert len(result["results"]) == 1
