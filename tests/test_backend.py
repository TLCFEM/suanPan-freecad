"""Backend discovery, probing, and inventory tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from suanpan_fem.adapters.suanpan.discovery import (
    ProbeError,
    find_executable,
    probe_executable,
    strip_terminal_sequences,
)
from suanpan_fem.adapters.suanpan.inventory import referenced_datasets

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
