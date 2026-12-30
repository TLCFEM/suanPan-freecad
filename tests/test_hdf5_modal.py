"""HDF5 modal-reader and eigen import tests."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from suanpan_fem.adapters.hdf5.modal import Hdf5ModalReader, ModalReadError
from suanpan_fem.adapters.hdf5.reader import Hdf5Error, read_numeric_datasets
from suanpan_fem.application.importing import import_completed_run
from suanpan_fem.catalog.registry import CATALOG

FIXTURE = Path(__file__).parent / "fixtures" / "hdf5" / "R2-Modal.h5"
NODES = [
    {"tag": 1, "framework_id": "n1", "host_index": 11, "coordinates": [0.0, 0.0, 0.0]},
    {"tag": 2, "framework_id": "n2", "host_index": 12, "coordinates": [1.0, 0.0, 0.0]},
    {"tag": 3, "framework_id": "n3", "host_index": 13, "coordinates": [1.0, 1.0, 0.0]},
    {"tag": 4, "framework_id": "n4", "host_index": 14, "coordinates": [0.0, 1.0, 0.0]},
    {"tag": 5, "framework_id": "n5", "host_index": 15, "coordinates": [0.0, 0.0, 1.0]},
    {"tag": 6, "framework_id": "n6", "host_index": 16, "coordinates": [1.0, 0.0, 1.0]},
    {"tag": 7, "framework_id": "n7", "host_index": 17, "coordinates": [1.0, 1.0, 1.0]},
    {"tag": 8, "framework_id": "n8", "host_index": 18, "coordinates": [0.0, 1.0, 1.0]},
]

MANIFEST: dict[str, object] = {
    "completion": {"status": "completed", "exit_code": 0},
    "source_mesh": {"fingerprint": "fixture"},
    "analysis": {
        "kind": "eigen",
        "modal": {
            "relative_path": "R2-Modal.h5",
            "num_modes": 4,
            "eigen_type": "S",
            "dofs": ["U1", "U2", "U3"],
        },
    },
    "artifacts": {"expected": ["R2-Modal.h5"], "inventory": ["R2-Modal.h5"]},
    "nodes": NODES,
    "cells": [
        {
            "tag": 1,
            "framework_id": "c1",
            "topology": "hexa8",
            "formulation": "solid.c3d8",
            "connectivity": [1, 2, 3, 4, 5, 6, 7, 8],
        }
    ],
}


class _Inventory:
    def __init__(self, root: Path, artifacts: tuple[Path, ...]) -> None:
        self.root = root
        self.artifacts = artifacts


class _RecordingPublisher:
    def __init__(self) -> None:
        self.modal: object | None = None
        self.workspace: object | None = None

    def publish_modal(self, modal: object, workspace: object) -> object:
        self.modal = modal
        self.workspace = workspace
        return "published"


def _read_fixture(manifest: Mapping[str, object] = MANIFEST) -> object:
    inventory = _Inventory(FIXTURE.parent, (FIXTURE,))
    return Hdf5ModalReader(CATALOG).read_modal(inventory, manifest)


def test_hdf5_reader_reads_recorder_datasets() -> None:
    datasets = read_numeric_datasets(FIXTURE)
    assert datasets["/Frequency"].shape == (4, 1)
    assert datasets["/Frequency"].values[0] == pytest.approx(652.6956935012278)
    assert datasets["/Mode 1/N1"].shape == (3, 1)
    assert datasets["/U2/EffectiveMass"].count == 4


def test_hdf5_reader_rejects_unsupported_superblock(tmp_path: Path) -> None:
    path = tmp_path / "unsupported.h5"
    payload = bytearray(b"\x89HDF\r\n\x1a\n" + bytes(88))
    payload[8] = 1
    path.write_bytes(payload)
    with pytest.raises(Hdf5Error, match="superblock version 1"):
        read_numeric_datasets(path)


def test_hdf5_reader_rejects_non_hdf5_input(tmp_path: Path) -> None:
    path = tmp_path / "plain.h5"
    path.write_bytes(b"not hdf5")
    with pytest.raises(Hdf5Error, match="not an HDF5 file"):
        read_numeric_datasets(path)


def test_modal_reader_maps_modes_and_frequencies() -> None:
    modal = _read_fixture()
    assert len(modal.modes) == 4
    assert [mode.number for mode in modal.modes] == [1, 2, 3, 4]
    assert [mode.frequency for mode in modal.modes] == pytest.approx(
        [652.6957, 652.6957, 1021.0294, 1475.9371], rel=1.0e-5
    )
    assert set(modal.modes[0].displacement) == {f"n{index}" for index in range(1, 9)}
    assert modal.modes[0].displacement["n2"] == pytest.approx(
        (0.004068234930679261, 0.015934169947587243, -0.0056396964628240495)
    )
    assert modal.modes[0].participation["U2"] == pytest.approx(67.45248640845028)
    assert modal.modes[0].effective_mass["U2"] == pytest.approx(4549.83792268217)
    assert modal.fingerprint == "fixture"
    assert modal.num_modes == 4
    assert modal.eigen_type == "S"
    assert modal.node_count == 8
    assert modal.cell_count == 1
    assert modal.diagnostics == ()


def test_modal_reader_reports_missing_mode_node(tmp_path: Path) -> None:
    manifest = dict(MANIFEST)
    manifest["nodes"] = [*NODES, {"tag": 99, "framework_id": "extra", "host_index": 99}]
    modal = _read_fixture(manifest)
    codes = {item.code for item in modal.diagnostics}
    assert "modal.mode.node" in codes


def test_modal_reader_ignores_extra_solver_rows() -> None:
    manifest = dict(MANIFEST)
    manifest["cells"] = [
        {
            "tag": 1,
            "framework_id": "c1",
            "topology": "quad4",
            "formulation": "membrane.cp4",
            "connectivity": [1, 2, 3, 4],
        },
        {
            "tag": 2,
            "framework_id": "c2",
            "topology": "quad4",
            "formulation": "membrane.cp4",
            "connectivity": [5, 6, 7, 8],
        },
    ]
    modal = _read_fixture(manifest)
    codes = {item.code for item in modal.diagnostics}
    assert "modal.mode.components" not in codes
    assert modal.modes[0].displacement["n2"] == pytest.approx(
        (0.004068234930679261, 0.015934169947587243, 0.0)
    )


def test_modal_reader_merges_shared_nodal_dofs() -> None:
    manifest = dict(MANIFEST)
    manifest["cells"] = [
        {
            "tag": 1,
            "framework_id": "c1",
            "topology": "hexa8",
            "formulation": "solid.c3d8",
            "connectivity": [1, 2, 3, 4, 5, 6, 7, 8],
        },
        {
            "tag": 2,
            "framework_id": "c2",
            "topology": "quad4",
            "formulation": "membrane.cp4",
            "connectivity": [1, 2, 3, 4],
        },
    ]
    modal = _read_fixture(manifest)
    codes = {item.code for item in modal.diagnostics}
    assert "modal.mode.components" not in codes
    assert modal.modes[0].displacement["n2"] == pytest.approx(
        (0.004068234930679261, 0.015934169947587243, -0.0056396964628240495)
    )


def test_modal_reader_requires_a_modal_artifact(tmp_path: Path) -> None:
    inventory = _Inventory(tmp_path, ())
    with pytest.raises(ModalReadError, match="modal recorder artifact"):
        Hdf5ModalReader(CATALOG).read_modal(inventory, MANIFEST)


def test_import_completed_run_reads_and_publishes_modes(tmp_path: Path) -> None:
    directory = tmp_path / "run"
    directory.mkdir()
    (directory / "R2-Modal.h5").write_bytes(FIXTURE.read_bytes())
    (directory / "manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    publisher = _RecordingPublisher()

    outcome = import_completed_run(
        directory,
        CATALOG,
        _NoReader(),
        publisher,
        modal_reader=Hdf5ModalReader(CATALOG),
    )

    assert outcome.succeeded
    assert outcome.published == "published"
    assert outcome.modal is not None
    assert len(outcome.modal.modes) == 4
    assert publisher.modal is outcome.modal


class _NoReader:
    def read(self, inventory: object) -> tuple[()]:
        raise AssertionError("the VTK reader must not run for an eigen analysis")


@pytest.mark.parametrize("kind", ["absolute", "relative", "unlisted", "symlink", "wrong_recorder"])
def test_modal_reader_uses_only_declared_run_artifact(tmp_path, kind):
    root = tmp_path / "run"
    root.mkdir()
    outside = tmp_path / FIXTURE.name
    outside.write_bytes(FIXTURE.read_bytes())
    local = root / FIXTURE.name
    if kind == "symlink":
        local.symlink_to(outside)
    else:
        local.write_bytes(FIXTURE.read_bytes())
    relative = {
        "absolute": str(local),
        "relative": "../R2-Modal.h5",
        "wrong_recorder": "R3-Modal.h5",
    }.get(kind, local.name)
    artifact = outside if kind == "relative" else local
    inventory = _Inventory(root, () if kind == "unlisted" else (artifact,))
    manifest = {**MANIFEST, "analysis": {"kind": "eigen", "modal": {"relative_path": relative}}}
    with pytest.raises(ModalReadError, match="modal recorder artifact"):
        Hdf5ModalReader(CATALOG).read_modal(inventory, manifest)


@pytest.mark.parametrize(
    ("path", "values", "code"),
    [
        ("/Mode 1/N2", (1.0, 2.0), "modal.mode.components"),
        ("/Mode 1/N2", (1.0, float("nan"), 3.0), "modal.mode.finite"),
        ("/U2/ParticipationFactor", (1.0, 2.0), "modal.property.count"),
        ("/U2/EffectiveMass", (1.0, 2.0, 3.0, float("inf")), "modal.property.finite"),
    ],
)
def test_bad_modal_values_are_diagnosed_and_excluded(monkeypatch, path, values, code):
    from suanpan_fem.adapters.hdf5.reader import Hdf5Dataset

    datasets = dict(read_numeric_datasets(FIXTURE))
    datasets[path] = Hdf5Dataset(path, (len(values), 1), values)
    monkeypatch.setattr("suanpan_fem.adapters.hdf5.modal.read_numeric_datasets", lambda _: datasets)
    modal = _read_fixture()
    assert code in {item.code for item in modal.diagnostics}
    if path.startswith("/Mode"):
        assert "n2" not in modal.modes[0].displacement
    elif path.endswith("EffectiveMass"):
        assert "U2" not in modal.modes[0].effective_mass
    else:
        assert "U2" not in modal.modes[0].participation


@pytest.mark.parametrize(
    "nodes", [[], [NODES[0], NODES[0]], [NODES[0], {**NODES[1], "framework_id": "n1"}]]
)
def test_modal_manifest_needs_unique_nodes(nodes):
    with pytest.raises(ModalReadError, match="unique node"):
        _read_fixture({**MANIFEST, "nodes": nodes})


def test_empty_frequency_table_is_not_a_successful_analysis(monkeypatch):
    from suanpan_fem.adapters.hdf5.reader import Hdf5Dataset

    empty = Hdf5Dataset("/Frequency", (0, 1), ())
    monkeypatch.setattr(
        "suanpan_fem.adapters.hdf5.modal.read_numeric_datasets", lambda _: {empty.path: empty}
    )
    with pytest.raises(ModalReadError, match="contains no modes"):
        _read_fixture()
