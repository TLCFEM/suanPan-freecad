"""Detached importing of completed run directories."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from suanpan_fem.application.importing import import_completed_run
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.results.model import (
    DatasetCell,
    FieldArray,
    NormalizedBlock,
    NormalizedDataset,
)

_MANIFEST = {
    "completion": {"status": "completed", "exit_code": 0},
    "artifacts": {
        "expected": ["results/U.vtm"],
        "inventory": ["results/U.vtm", "results/U/U_0.vtu"],
    },
    "nodes": [
        {"tag": 1, "framework_id": "1", "host_index": 11, "coordinates": [0.0, 0.0, 0.0]},
        {"tag": 2, "framework_id": "2", "host_index": 12, "coordinates": [1.0, 0.0, 0.0]},
        {"tag": 3, "framework_id": "3", "host_index": 13, "coordinates": [1.0, 1.0, 0.0]},
        {"tag": 4, "framework_id": "4", "host_index": 14, "coordinates": [0.0, 1.0, 0.0]},
    ],
    "cells": [
        {
            "tag": 1,
            "framework_id": "1",
            "topology": "tria3",
            "connectivity": [1, 2, 3],
            "material": "m1",
        },
        {
            "tag": 2,
            "framework_id": "2",
            "topology": "tria3",
            "connectivity": [1, 3, 4],
            "material": "m2",
        },
    ],
    "outputs": [
        {
            "key": "U",
            "vtk_array_name": "U",
            "association": "PointData",
            "components": ["UX", "UY", "UZ"],
            "source_component_indices": [0, 1, 2],
            "grouping": "material",
            "recovery": "point_direct",
            "relative_path": "results/U.vtm",
        }
    ],
}


class _Reader:
    def __init__(self, dataset: NormalizedDataset) -> None:
        self.dataset = dataset

    def read(self, inventory: object) -> tuple[NormalizedDataset, ...]:
        return (self.dataset,)


class _Publisher:
    def __init__(self) -> None:
        self.recovered: object | None = None
        self.workspace: object | None = None

    def publish(self, recovered: object, workspace: object) -> object:
        self.recovered = recovered
        self.workspace = workspace
        return "published"


def _run_directory(tmp_path: Path, manifest: dict[str, object]) -> Path:
    directory = tmp_path / "run-import"
    (directory / "results" / "U").mkdir(parents=True)
    (directory / "results" / "U.vtm").write_text("<VTKFile/>", encoding="utf-8")
    (directory / "results" / "U" / "U_0.vtu").write_text("<VTKFile/>", encoding="utf-8")
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _dataset(directory: Path, scale: float = 1.0) -> NormalizedDataset:
    coordinates = {
        1: (0.0, 0.0, 0.0),
        2: (1.0, 0.0, 0.0),
        3: (1.0, 1.0, 0.0),
        4: (0.0, 1.0, 0.0),
    }

    def block(name: str, nodes: tuple[int, ...], scale: float) -> NormalizedBlock:
        return NormalizedBlock(
            block_id=name,
            block_name=name,
            points=tuple(coordinates[node] for node in nodes),
            cells=(DatasetCell(vtk_cell_type=5, point_indices=(0, 1, 2)),),
            point_fields={
                "U": FieldArray(
                    name="U",
                    association="PointData",
                    components=("0", "1", "2", "3", "4", "5"),
                    values=tuple((scale * node, 0.0, 0.0, 0.0, 0.0, 0.0) for node in nodes),
                )
            },
        )

    return NormalizedDataset(
        path=str(directory / "results" / "U.vtm"),
        blocks=(
            block("Material 1", (1, 2, 3), 1.0),
            block("Material 2", (1, 3, 4), scale),
        ),
    )


def test_missing_manifest_is_reported(tmp_path: Path) -> None:
    outcome = import_completed_run(tmp_path, CATALOG, _Reader(_dataset(tmp_path)))
    assert not outcome.succeeded
    assert [item.code for item in outcome.diagnostics] == ["import.manifest"]


def test_incomplete_run_is_not_imported(tmp_path: Path) -> None:
    manifest = dict(_MANIFEST, completion={"status": "failed", "exit_code": 1})
    directory = _run_directory(tmp_path, manifest)
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)))
    assert not outcome.succeeded
    assert [item.code for item in outcome.diagnostics] == ["import.incomplete"]


def test_missing_artifact_is_reported(tmp_path: Path) -> None:
    directory = _run_directory(tmp_path, _MANIFEST)
    (directory / "results" / "U.vtm").unlink()
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)))
    assert not outcome.succeeded
    assert "import.artifact" in [item.code for item in outcome.diagnostics]


def test_completed_run_is_mapped_and_published(tmp_path: Path) -> None:
    directory = _run_directory(tmp_path, _MANIFEST)
    publisher = _Publisher()
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert outcome.succeeded
    assert outcome.published == "published"
    assert publisher.workspace is not None
    assert Path(publisher.workspace.directory) == directory
    assert outcome.recovered is not None
    displacement = outcome.recovered.fields["U"].values
    assert displacement["1"] == pytest.approx((1.0, 0.0, 0.0))
    assert displacement["4"] == pytest.approx((4.0, 0.0, 0.0))


def test_publisher_failure_is_reported(tmp_path: Path) -> None:
    directory = _run_directory(tmp_path, _MANIFEST)

    class _Failing:
        def publish(self, recovered: object, workspace: object) -> object:
            raise RuntimeError("no document")

    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), _Failing())
    assert not outcome.succeeded
    assert [item.code for item in outcome.diagnostics][-1] == "import.publish"


@pytest.mark.parametrize("data", [b"{", b"[]", b"null", b"\xff"])
def test_corrupt_manifest(tmp_path, data):
    (tmp_path / "manifest.json").write_bytes(data)
    outcome = import_completed_run(tmp_path, CATALOG, None)
    assert [item.code for item in outcome.diagnostics] == ["import.manifest"]


@pytest.mark.parametrize("key", ["inventory", "expected"])
@pytest.mark.parametrize("kind", ["relative", "absolute", "link"])
def test_external_artifacts_rejected(tmp_path, key, kind):
    external = tmp_path / "external.vtm"
    external.touch()
    reference = {"relative": "../external.vtm", "absolute": str(external), "link": "link"}[kind]
    artifacts = {**_MANIFEST["artifacts"], key: [reference]}
    directory = _run_directory(tmp_path, {**_MANIFEST, "artifacts": artifacts})
    (directory / "link").symlink_to(external)
    outcome = import_completed_run(directory, CATALOG, None)
    assert [item.code for item in outcome.diagnostics] == ["import.manifest"]


@pytest.mark.parametrize("outputs", [[], [{}], None])
def test_bad_output_contract_blocks_publication(tmp_path, outputs):
    directory = _run_directory(tmp_path, {**_MANIFEST, "outputs": outputs})
    publisher = _Publisher()
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert not outcome.succeeded
    assert publisher.recovered is None


def test_discontinuous_displacements_block_publication(tmp_path):
    directory = _run_directory(tmp_path, _MANIFEST)
    publisher = _Publisher()
    outcome = import_completed_run(
        directory, CATALOG, _Reader(_dataset(directory, 10.0)), publisher
    )
    assert not outcome.succeeded
    assert publisher.recovered is None
    assert outcome.recovered.fields["U"].discontinuous
    assert "1" not in outcome.recovered.fields["U"].values


def test_detached_import_rejects_fatal_solver_log(tmp_path):
    directory = _run_directory(tmp_path, _MANIFEST)
    (directory / "solver.log").write_text("[ERROR] Static.cpp ~> Cannot converge\n")
    publisher = _Publisher()
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert [item.code for item in outcome.diagnostics] == ["solver.log.error"]
    assert publisher.recovered is None


def test_wrong_publisher_is_not_silently_ignored(tmp_path):
    directory = _run_directory(tmp_path, _MANIFEST)
    outcome = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), object())
    assert not outcome.succeeded
    assert outcome.diagnostics[-1].code == "import.publish"


@pytest.mark.parametrize("record", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}'])
def test_invalid_json_records_fail_before_result_reading(tmp_path, record):
    (tmp_path / "manifest.json").write_text(record)
    outcome = import_completed_run(tmp_path, CATALOG, None)
    assert [item.code for item in outcome.diagnostics] == ["import.manifest"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("source_component_indices", [1, 0, 2]),
        ("source_component_indices", [False, 1, 2]),
        ("components", ["UY", "UX", "UZ"]),
        ("frame", "local"),
        ("dimension", "pressure"),
        ("vtk_array_name", "S"),
        ("association", "CellData"),
        ("storage_components", 3),
        ("recovery", "point_reorder"),
        ("solver_token", "E"),
    ],
)
def test_detached_result_contract_cannot_relabel_values(tmp_path, name, value):
    output = {**_MANIFEST["outputs"][0], name: value}
    directory = _run_directory(tmp_path, {**_MANIFEST, "outputs": [output]})
    publisher = _Publisher()
    result = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert not result.succeeded
    assert publisher.recovered is None
    assert result.diagnostics[0].code in {"map.output.components", "map.output.contract"}


def test_duplicate_declaration_cannot_overwrite_field(tmp_path):
    directory = _run_directory(tmp_path, {**_MANIFEST, "outputs": _MANIFEST["outputs"] * 2})
    result = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)))
    assert not result.succeeded
    assert "map.output.duplicate" in {item.code for item in result.diagnostics}


@pytest.mark.parametrize("code", [None, False, 0.0, "0", 1])
def test_completion_requires_a_successful_process_exit(tmp_path, code):
    manifest = dict(_MANIFEST, completion={"status": "completed", "exit_code": code})
    directory = _run_directory(tmp_path, manifest)
    result = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)))
    assert [item.code for item in result.diagnostics] == ["import.incomplete"]


@pytest.mark.parametrize(
    "change",
    [
        {"manifest_schema_version": 999},
        {"units": {"length": "mm"}},
        {"nodes": [*_MANIFEST["nodes"], _MANIFEST["nodes"][0]]},
        {"cells": [_MANIFEST["cells"][0]] * 2},
        {"vtk": {"geometry": "deformed", "geometry_scale": 1.0}},
        {"nodes": [{**_MANIFEST["nodes"][0], "tag": True}, *_MANIFEST["nodes"][1:]]},
    ],
)
def test_inconsistent_mesh_metadata_prevents_publication(tmp_path, change):
    directory = _run_directory(tmp_path, {**_MANIFEST, **change})
    publisher = _Publisher()
    result = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert not result.succeeded
    assert publisher.recovered is None


@pytest.mark.parametrize(
    "entries", [None, "U.vtm", [False], [""], ["results/U.vtm", "./results/U.vtm"]]
)
def test_malformed_artifact_inventory_blocks_publication(tmp_path, entries):
    artifacts = {**_MANIFEST["artifacts"], "inventory": entries}
    directory = _run_directory(tmp_path, {**_MANIFEST, "artifacts": artifacts})
    publisher = _Publisher()
    result = import_completed_run(directory, CATALOG, _Reader(_dataset(directory)), publisher)
    assert [item.code for item in result.diagnostics] == ["import.manifest"]
    assert publisher.recovered is None
