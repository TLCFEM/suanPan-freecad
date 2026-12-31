"""Backend discovery, probing, and inventory tests."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from suanpan_fem.adapters.suanpan.discovery import (
    DEFAULT_CANDIDATES,
    TESTED_RELEASES,
    ProbeError,
    find_executable,
    probe_executable,
    release_note,
    strip_terminal_sequences,
)
from suanpan_fem.adapters.suanpan.inventory import (
    block_references,
    collect_outputs,
    referenced_datasets,
)
from suanpan_fem.adapters.suanpan.smoke import run_smoke, verify_executable
from suanpan_fem.adapters.suanpan.writer import mark_inventory, write_prepared_run
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot
from suanpan_fem.framework.execution.protocol import BackendCapabilities, RunWorkspace

from .factories import hexa8_snapshot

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


def test_find_executable_searches_supported_platform_names(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEFAULT_CANDIDATES == (
        "suanPan",
        "suanpan",
        "sp",
        "suanPan.exe",
        "suanpan.exe",
        "sp.exe",
    )
    searched: list[str] = []

    def which(name: str, path: str | None = None) -> str | None:
        searched.append(name)
        return "/usr/local/bin/sp.exe" if name == "sp.exe" else None

    monkeypatch.setattr("suanpan_fem.adapters.suanpan.discovery.shutil.which", which)
    assert find_executable(None, environ={"PATH": "/usr/local/bin"}) == "/usr/local/bin/sp.exe"
    assert tuple(searched) == DEFAULT_CANDIDATES


def test_find_executable_uses_environment_path(tmp_path: Path) -> None:
    candidate = tmp_path / "suanPan"
    candidate.write_text("#!/bin/sh\n", encoding="utf-8")
    candidate.chmod(0o755)
    assert find_executable(None, environ={"PATH": str(tmp_path)}) == str(candidate)


def test_release_note_accepts_tested_versions() -> None:
    assert release_note(TESTED_RELEASES[0]) is None


def test_release_note_flags_untested_versions() -> None:
    note = release_note("0.0.1")
    assert note is not None
    assert "tested release set" in note
    assert TESTED_RELEASES[0] in note


def test_probe_executable_rejects_missing_program() -> None:
    with pytest.raises(ProbeError):
        probe_executable("/nonexistent/suanpan")


@pytest.mark.skipif(not BINARY.is_file(), reason="suanPan binary is not available")
def test_probe_real_executable() -> None:
    capabilities = probe_executable(str(BINARY))
    assert capabilities.name == "suanPan"
    assert capabilities.version
    assert capabilities.vtk is True
    assert capabilities.notes == ()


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
    return SimpleNamespace(compiled=SimpleNamespace(outputs=outputs, modal=None))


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


def test_block_references_lists_named_blocks(tmp_path: Path) -> None:
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "s_0.vtu").write_text("<VTKFile/>\n", encoding="utf-8")
    (tmp_path / "S.vtm").write_text(
        '<VTKFile type="vtkMultiBlockDataSet"><vtkMultiBlockDataSet>'
        '<Block index="0" name="Material 1"><DataSet index="0" file="s/s_0.vtu"/></Block>'
        '<Block index="1" name="Material 2"><DataSet index="0" file="s/s_0.vtu"/></Block>'
        "</vtkMultiBlockDataSet></VTKFile>\n",
        encoding="utf-8",
    )
    references = block_references(tmp_path / "S.vtm")
    assert [item.name for item in references] == ["Material 1", "Material 2"]
    assert all(item.dataset == (tmp_path / "s" / "s_0.vtu").resolve() for item in references)


def test_collect_outputs_records_blocks_and_unclaimed(tmp_path: Path) -> None:
    workspace = RunWorkspace.create(tmp_path, "blocks")
    (workspace.results_directory / "U").mkdir()
    (workspace.results_directory / "U" / "U_0.vtu").write_text("<VTKFile/>\n", encoding="utf-8")
    (workspace.results_directory / "U.vtm").write_text(
        '<VTKFile type="vtkMultiBlockDataSet"><vtkMultiBlockDataSet>'
        '<DataSet index="0" name="Default" file="U/U_0.vtu"/>'
        "</vtkMultiBlockDataSet></VTKFile>\n",
        encoding="utf-8",
    )
    (workspace.results_directory / "extra.txt").write_text("unexpected", encoding="utf-8")
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert [(item.name, item.dataset.name) for item in inventory.blocks] == [("Default", "U_0.vtu")]
    assert [path.name for path in inventory.unclaimed] == ["extra.txt"]


def test_mark_inventory_persists_blocks_and_unclaimed(tmp_path: Path) -> None:
    import json

    workspace = RunWorkspace.create(tmp_path, "manifest")
    workspace.manifest_path.write_text('{"artifacts": {}}\n', encoding="utf-8")
    mark_inventory(
        workspace,
        ["results/U.vtm", "results/U/U_0.vtu"],
        exit_code=0,
        status="completed",
        blocks=[
            {
                "artifact": "results/U.vtm",
                "name": "Default",
                "dataset": "results/U/U_0.vtu",
            }
        ],
        unclaimed=["results/extra.txt"],
    )
    manifest = json.loads(workspace.manifest_path.read_text(encoding="utf-8"))
    assert manifest["artifacts"]["blocks"] == [
        {"artifact": "results/U.vtm", "name": "Default", "dataset": "results/U/U_0.vtu"}
    ]
    assert manifest["artifacts"]["unclaimed"] == ["results/extra.txt"]


def test_write_prepared_run_records_solver_probe(tmp_path: Path) -> None:
    import json

    workspace = RunWorkspace.create(tmp_path, "prepared")
    compilation = compile_snapshot(hexa8_snapshot(), CATALOG)
    capabilities = BackendCapabilities(
        name="suanPan",
        executable="/opt/suanpan",
        version="0.0.1",
        vtk=True,
        notes=("untested release",),
    )
    prepared = write_prepared_run(workspace, compilation, "/opt/suanpan", capabilities)
    manifest = json.loads(workspace.manifest_path.read_text(encoding="utf-8"))
    assert manifest["solver"]["version"] == "0.0.1"
    assert manifest["solver"]["executable"] == "/opt/suanpan"
    assert manifest["solver"]["probe_notes"] == ["untested release"]
    assert manifest["solver"]["command_line"] == ["/opt/suanpan", "-f", "model.supan", "-nu"]
    assert manifest["run"]["command_line"] == ["/opt/suanpan", "-f", "model.supan", "-nu"]
    assert manifest["input"]["filename"] == "model.supan"
    assert prepared.command_line == ("/opt/suanpan", "-f", "model.supan", "-nu")


def test_write_prepared_run_writes_amplitude_files(tmp_path: Path) -> None:
    import json
    from dataclasses import replace

    from suanpan_fem.framework.model import AmplitudeDefinition, AmplitudePoint

    from .factories import ORIGIN, ref

    base = hexa8_snapshot()
    snapshot = replace(
        base,
        loads=(replace(base.loads[0], amplitude="A"),),
        amplitudes=(
            AmplitudeDefinition(
                ref("amplitude", "A"),
                (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 0.5)),
                ORIGIN,
            ),
        ),
    )
    compilation = compile_snapshot(snapshot, CATALOG)
    workspace = RunWorkspace.create(tmp_path, "amplitude")
    capabilities = BackendCapabilities(
        name="suanPan",
        executable="/opt/suanpan",
        version="4.4.1",
        vtk=True,
    )
    write_prepared_run(workspace, compilation, "/opt/suanpan", capabilities)
    amplitude_file = workspace.directory / "amplitudes" / "A.txt"
    assert amplitude_file.read_text(encoding="utf-8") == "0 0\n1 0.5\n"
    manifest = json.loads(workspace.manifest_path.read_text(encoding="utf-8"))
    assert manifest["amplitudes"][0]["relative_path"] == "amplitudes/A.txt"
    assert (
        "amplitude Tabular 1 amplitudes/A.txt"
        in workspace.input_path.read_text(encoding="utf-8").splitlines()
    )


def test_nested_references_terminate_on_cycles_and_deduplicate(tmp_path):
    root = tmp_path / "root.vtm"
    nested = tmp_path / "nested.vtm"
    root.write_text('<R><D file="nested.vtm"/><D file="x.vtu"/></R>')
    nested.write_text('<R><D file="root.vtm"/><D file="x.vtu"/></R>')
    assert referenced_datasets(root) == (nested, tmp_path / "x.vtu")


def test_external_top_level_artifact_is_not_read(tmp_path):
    workspace = RunWorkspace.create(tmp_path, "external")
    outside = tmp_path / "external.vtm"
    outside.write_text('<D file="other.vtu"/>')
    (workspace.results_directory / "U.vtm").symlink_to(outside)
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert inventory.missing == (outside,)
    assert not inventory.artifacts
    assert not inventory.blocks


def test_relative_workspace_collects_absolute_inventory(tmp_path, monkeypatch):
    from suanpan_fem.adapters.suanpan.backend import SuanPanBackend
    from suanpan_fem.framework.execution.protocol import RunHandle, read_manifest

    monkeypatch.chdir(tmp_path)
    workspace = RunWorkspace.create(Path("runs"), "relative")
    compilation = compile_snapshot(hexa8_snapshot(outputs=("U",)), CATALOG)
    prepared = write_prepared_run(
        workspace, compilation, "solver", BackendCapabilities("solver", "solver", "1", True)
    )
    assert "path" not in compilation.manifest["input"]
    assert compilation.manifest["solver"]["version"] == "unknown"
    (workspace.results_directory / "U.vtm").write_text(
        '<R><DataSet name="Default" file="leaf.vtu"/></R>'
    )
    (workspace.results_directory / "leaf.vtu").touch()
    handle = RunHandle(workspace, prepared.command_line, prepared=prepared, exit_code=0)
    SuanPanBackend().collect_outputs(handle)
    manifest = read_manifest(workspace.manifest_path)
    assert manifest["completion"]["status"] == "collecting"
    assert manifest["artifacts"]["inventory"] == ["results/U.vtm", "results/leaf.vtu"]
    assert manifest["artifacts"]["blocks"][0]["dataset"] == "results/leaf.vtu"


def test_failed_manifest_replace_preserves_prepared_state(tmp_path, monkeypatch):
    workspace = RunWorkspace.create(tmp_path, "atomic")
    original = '{"completion":{"status":"prepared"}}'
    workspace.manifest_path.write_text(original)

    def fail(*args):
        raise OSError("replacement failed")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="replacement failed"):
        mark_inventory(workspace, [], exit_code=0, status="completed")
    assert workspace.manifest_path.read_text() == original
    assert not list(workspace.directory.glob("*.tmp"))


def test_relative_solver_path_survives_workspace_change(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    program = tmp_path / "solver"
    program.touch()
    assert find_executable("solver") == str(program)


def test_callback_failure_does_not_truncate_solver_log(tmp_path):
    from io import StringIO

    from suanpan_fem.adapters.suanpan.backend import _pump_output
    from suanpan_fem.framework.execution.protocol import RunCallbacks, RunHandle

    def broken_callback(line):
        raise RuntimeError("panel closed")

    workspace = RunWorkspace.create(tmp_path, "output")
    handle = RunHandle(workspace, ("solver",))
    output = "started\n[ERROR] cannot converge\n"
    process = SimpleNamespace(stdout=StringIO(output))
    _pump_output(process, handle, RunCallbacks(on_output=broken_callback))
    assert "panel closed" in handle.output_error
    assert workspace.log_path.read_text() == output
    assert process.stdout.closed


def test_inventory_reads_each_multiblock_once_and_preserves_order(tmp_path, monkeypatch):
    import xml.etree.ElementTree as ET

    workspace = RunWorkspace.create(tmp_path, "nested")
    results = workspace.results_directory
    root = results / "U.vtm"
    nested = results / "part.vtm"
    root.write_text(
        '<R><Block name="outer"><DataSet file="part.vtm"/>'
        '<DataSet name="override" file="b.vtu"/></Block><DataSet file="a.vtu"/></R>'
    )
    nested.write_text('<R><DataSet file="a.vtu"/><DataSet file="U.vtm"/></R>')
    for filename in ("a.vtu", "b.vtu"):
        (results / filename).touch()
    parsed = []
    parse = ET.parse

    def record(path):
        parsed.append(path)
        return parse(path)

    monkeypatch.setattr(ET, "parse", record)
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert parsed == [root, nested]
    assert [block.name for block in inventory.blocks] == ["outer", "override", ""]
    assert inventory.leaf_files == (nested, results / "a.vtu", results / "b.vtu")
    assert not inventory.missing
    assert not inventory.unclaimed


def test_inventory_rejects_reference_outside_artifact_directory(tmp_path):
    workspace = RunWorkspace.create(tmp_path, "sibling")
    other = workspace.directory / "other.vtu"
    other.touch()
    (workspace.results_directory / "U.vtm").write_text('<R><DataSet file="../other.vtu"/></R>')
    inventory = collect_outputs(workspace, _compilation("results/U.vtm"), 0)
    assert inventory.missing == (other,)
    assert not inventory.leaf_files
