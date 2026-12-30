"""Export compiled suanPan input decks to user-designated locations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from suanpan_fem.adapters.suanpan.writer import write_exported_input
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot
from suanpan_fem.framework.model import AmplitudeDefinition, AmplitudePoint

from .factories import ORIGIN, hexa8_snapshot, ref


def _compilation():
    return compile_snapshot(hexa8_snapshot(), CATALOG)


def _amplitude_compilation():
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
    return compile_snapshot(snapshot, CATALOG)


def test_export_to_file_writes_only_the_deck(tmp_path: Path) -> None:
    compilation = _compilation()
    target = tmp_path / "nested" / "custom.supan"

    exported = write_exported_input(compilation, target)

    assert exported.input_path == target
    assert exported.manifest_path is None
    assert target.read_text(encoding="utf-8") == compilation.deck
    assert list(target.parent.iterdir()) == [target]


def test_export_to_new_directory_writes_deck_and_manifest(tmp_path: Path) -> None:
    compilation = _compilation()
    target = tmp_path / "exported-model"

    exported = write_exported_input(compilation, target)

    assert exported.destination == target
    assert exported.input_path == target / "model.supan"
    assert exported.manifest_path == target / "manifest.json"
    assert exported.input_path.read_text(encoding="utf-8") == compilation.deck

    manifest = json.loads(exported.manifest_path.read_text(encoding="utf-8"))
    assert manifest["input"]["filename"] == "model.supan"
    assert manifest["input"]["path"] == str(exported.input_path)
    assert manifest["input"]["sha256"] == hashlib.sha256(compilation.deck.encode()).hexdigest()
    assert manifest["completion"] == {"status": "compiled"}


def test_existing_directory_is_the_default_folder_target(tmp_path: Path) -> None:
    compilation = _compilation()
    target = tmp_path / "folder.with.dots"
    target.mkdir()

    exported = write_exported_input(compilation, target)

    assert exported.input_path == target / "model.supan"
    assert exported.manifest_path == target / "manifest.json"


def test_as_directory_overrides_the_suffix_heuristic(tmp_path: Path) -> None:
    compilation = _compilation()
    target = tmp_path / "exported.dir"

    exported = write_exported_input(compilation, target, as_directory=True)

    assert exported.input_path == target / "model.supan"
    assert exported.manifest_path == target / "manifest.json"


def test_as_file_overrides_the_suffix_heuristic(tmp_path: Path) -> None:
    compilation = _compilation()
    target = tmp_path / "input-without-extension"

    exported = write_exported_input(compilation, target, as_directory=False)

    assert exported.input_path == target
    assert exported.manifest_path is None
    assert target.read_text(encoding="utf-8") == compilation.deck


def test_export_replaces_existing_files_without_leaving_temporary_files(
    tmp_path: Path,
) -> None:
    compilation = _compilation()
    target = tmp_path / "export"
    target.mkdir()
    (target / "model.supan").write_text("old deck\n", encoding="utf-8")
    (target / "manifest.json").write_text("old manifest\n", encoding="utf-8")

    write_exported_input(compilation, target)
    write_exported_input(compilation, target)

    assert sorted(path.name for path in target.iterdir()) == ["manifest.json", "model.supan"]
    assert (target / "model.supan").read_text(encoding="utf-8") == compilation.deck


def test_export_to_file_writes_amplitude_files_beside_the_deck(tmp_path: Path) -> None:
    compilation = _amplitude_compilation()
    target = tmp_path / "nested" / "custom.supan"

    exported = write_exported_input(compilation, target)

    amplitude_file = target.parent / "amplitudes" / "A.txt"
    assert exported.input_path == target
    assert exported.manifest_path is None
    assert exported.auxiliary_paths == (amplitude_file,)
    assert target.read_text(encoding="utf-8") == compilation.deck
    assert amplitude_file.read_text(encoding="utf-8") == "0 0\n1 0.5\n"
    assert sorted(
        path.relative_to(target.parent).as_posix() for path in target.parent.rglob("*")
    ) == ["amplitudes", "amplitudes/A.txt", "custom.supan"]


def test_export_to_directory_writes_amplitude_files_and_manifest(tmp_path: Path) -> None:
    compilation = _amplitude_compilation()
    target = tmp_path / "exported"

    exported = write_exported_input(compilation, target)

    amplitude_file = target / "amplitudes" / "A.txt"
    assert exported.auxiliary_paths == (amplitude_file,)
    assert amplitude_file.read_text(encoding="utf-8") == "0 0\n1 0.5\n"
    assert sorted(path.name for path in target.iterdir()) == [
        "amplitudes",
        "manifest.json",
        "model.supan",
    ]
    manifest = json.loads(exported.manifest_path.read_text(encoding="utf-8"))
    assert manifest["amplitudes"][0]["relative_path"] == "amplitudes/A.txt"
    assert manifest["amplitudes"][0]["points"] == [
        {"time": 0.0, "value": 0.0},
        {"time": 1.0, "value": 0.5},
    ]


@pytest.mark.parametrize("path", ["../outside.txt", "model.supan", "manifest.json", "link/A.txt"])
def test_auxiliary_files_cannot_escape_or_overwrite_export(tmp_path, path):
    compilation = _amplitude_compilation()
    auxiliary = replace(compilation.compiled.auxiliary_files[0], relative_path=path)
    compiled = replace(compilation.compiled, auxiliary_files=(auxiliary,))
    target = tmp_path / "export"
    target.mkdir()
    (target / "link").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match=r"outside destination|same file"):
        write_exported_input(replace(compilation, compiled=compiled), target)
    assert not (tmp_path / "outside.txt").exists()
    assert not (tmp_path / "A.txt").exists()
    assert not (target / "model.supan").exists()
