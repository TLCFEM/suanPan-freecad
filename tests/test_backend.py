"""Backend discovery, probing, and inventory tests."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from suanpan_fem.adapters.suanpan.discovery import (
    ProbeError,
    find_executable,
    probe_executable,
    strip_terminal_sequences,
)
from suanpan_fem.adapters.suanpan.inventory import collect_outputs, referenced_datasets
from suanpan_fem.adapters.suanpan.smoke import run_smoke, verify_executable
from suanpan_fem.framework.execution.protocol import RunWorkspace

BINARY = Path(
    os.environ.get(
        "SUANPAN_EXECUTABLE",
        "/workspace/.dirty/suanPan-binary/RelWithDebInfo/suanPan.sh",
    )
)


def test_strip_terminal_sequences() -> None:
    raw = "\x1b[38;2;000;255;127mhello\x1b[0m world\n"
    assert strip_terminal_sequences(raw) == "hello world\n"


def test_find_executable_prefers_explicit(tmp_path: Path) -> None:
    script = tmp_path / "suanpan.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    assert find_executable(str(script)) == str(script)


def test_find_executable_uses_environment(tmp_path: Path) -> None:
    script = tmp_path / "candidate.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    assert find_executable(None, environ={"SUANPAN_EXECUTABLE": str(script)}) == str(script)


def test_find_executable_returns_none_when_missing(tmp_path: Path) -> None:
    assert find_executable(None, environ={}, candidates=()) is None


def test_probe_executable_rejects_missing_program() -> None:
    with pytest.raises(ProbeError):
        probe_executable("/nonexistent/suanpan")


@pytest.mark.skipif(not BINARY.is_file(), reason="suanPan binary is not available")
def test_probe_real_executable() -> None:
    capabilities = probe_executable(str(BINARY))
    assert capabilities.name == "suanPan"
    assert capabilities.version
    assert capabilities.vtk is True


def test_referenced_datasets_resolves_nested_files(tmp_path: Path) -> None:
    leaf = tmp_path / "u" / "u_0.vtu"
    leaf.parent.mkdir()
    leaf.write_text("<VTKFile/>\n", encoding="utf-8")
    root = tmp_path / "u.vtm"
    root.write_text(
        '<VTKFile type="vtkMultiBlockDataSet"><vtkMultiBlockDataSet>'
        '<Block index="0" name="Default"><DataSet index="0" file="u/u_0.vtu"/>'
        "</Block></vtkMultiBlockDataSet></VTKFile>\n",
        encoding="utf-8",
    )
    assert referenced_datasets(root) == (leaf.resolve(),)


def test_referenced_datasets_ignores_non_multiblock(tmp_path: Path) -> None:
    leaf = tmp_path / "u.vtu"
    leaf.write_text("<VTKFile/>\n", encoding="utf-8")
    assert referenced_datasets(leaf) == ()


def _compilation(relative_path: str) -> SimpleNamespace:
    outputs = [SimpleNamespace(relative_path=relative_path)]
    return SimpleNamespace(compiled=SimpleNamespace(outputs=outputs))


def test_collect_outputs_reports_missing_leaf_dataset(tmp_path: Path) -> None:
    workspace = RunWorkspace.create(tmp_path, "leaf")
    (workspace.results_directory / "U.vtm").write_text(
        '<VTKFile type="vtkMultiBlockDataSet"><vtkMultiBlockDataSet>'
        '<DataSet index="0" name="Default" file="U/missing_0.vtu"/>'
        "</vtkMultiBlockDataSet></VTKFile>\n",
        encoding="utf-8",
    )
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert len(inventory.artifacts) == 1
    assert [path.name for path in inventory.missing] == ["missing_0.vtu"]


def test_collect_outputs_rejects_leaves_outside_the_run(tmp_path: Path) -> None:
    workspace = RunWorkspace.create(tmp_path, "external")
    outside = tmp_path / "outside.vtu"
    outside.write_text("<VTKFile/>\n", encoding="utf-8")
    (workspace.results_directory / "U.vtm").write_text(
        '<VTKFile type="vtkMultiBlockDataSet"><vtkMultiBlockDataSet>'
        '<DataSet index="0" name="Default" file="../../outside.vtu"/>'
        "</vtkMultiBlockDataSet></VTKFile>\n",
        encoding="utf-8",
    )
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert inventory.leaf_files == ()
    assert inventory.missing == (outside.resolve(),)


@pytest.mark.skipif(not BINARY.is_file(), reason="suanPan binary is not available")
def test_smoke_run_writes_multiblock_artifact(tmp_path: Path) -> None:
    artifact = run_smoke(str(BINARY), tmp_path)
    assert artifact.is_file()
    text = artifact.read_text(encoding="utf-8")
    assert 'name="Default"' in text
    assert "smoke/smoke_0.vtu" in text
    assert (artifact.parent / "smoke" / "smoke_0.vtu").is_file()


@pytest.mark.skipif(not BINARY.is_file(), reason="suanPan binary is not available")
def test_verify_executable_reads_smoke_dataset(tmp_path: Path) -> None:
    pytest.importorskip("vtk")
    from suanpan_fem.adapters.vtk.reader import VtkXmlReader
    from suanpan_fem.framework.diagnostics import Severity

    diagnostics = verify_executable(str(BINARY), VtkXmlReader(), tmp_path)
    assert not any(item.severity is Severity.ERROR for item in diagnostics)
