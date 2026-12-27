"""Export compiled suanPan input decks to user-designated locations."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from suanpan_fem.adapters.suanpan.writer import write_exported_input
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot

from .factories import hexa8_snapshot


def _compilation():
    return compile_snapshot(hexa8_snapshot(), CATALOG)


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
