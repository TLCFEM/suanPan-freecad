"""Solver-backed regression checks for the advertised formulations and fields.

These tests require a VTK-enabled suanPan executable and a Python interpreter with VTK. They are
skipped unless ``SUANPAN_EXECUTABLE`` is set.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from suanpan_fem.adapters.suanpan.backend import SuanPanBackend
from suanpan_fem.adapters.vtk.reader import VtkXmlReader
from suanpan_fem.application.service import AnalysisService, RunOutcome
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.identity import EntityRef, OriginRef
from suanpan_fem.framework.model import (
    AnalysisSettings,
    CellRecord,
    DocumentIdentity,
    DocumentSnapshot,
    DofValue,
    MaterialAssignment,
    MeshSnapshot,
    NodeRecord,
    OutputRequest,
    SectionAssignment,
    SolverPreferences,
    SupportCondition,
)
from suanpan_fem.framework.units import megapascal, millimetre

ORIGIN = OriginRef("doc", 1, "Regression", "Part::Feature", None)

_EXECUTABLE = os.environ.get("SUANPAN_EXECUTABLE", "")

pytestmark = pytest.mark.skipif(
    not _EXECUTABLE,
    reason="set SUANPAN_EXECUTABLE to a VTK-enabled suanPan executable",
)


def _ref(kind: str, key: str) -> EntityRef:
    return EntityRef(kind, key, ORIGIN)


def _support(
    key: str,
    kind: str,
    nodes: tuple[str, ...],
    dofs: tuple[tuple[str, float], ...],
    active: tuple[str, ...],
) -> SupportCondition:
    return SupportCondition(
        _ref("support", key),
        kind,
        nodes,
        tuple(DofValue(dof, value) for dof, value in dofs),
        ORIGIN,
        active,
    )


def _nodes(coordinates: dict[str, tuple[float, float, float]]) -> tuple[NodeRecord, ...]:
    return tuple(
        NodeRecord(_ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )


def _run(snapshot: DocumentSnapshot, tmp_path: Path) -> RunOutcome:
    service = AnalysisService(
        CATALOG,
        SuanPanBackend(_EXECUTABLE),
        VtkXmlReader(),
    )
    outcome = service.run_blocking(snapshot, tmp_path / "runs", "regression")
    errors = [item.render() for item in outcome.diagnostics if item.severity.value == "error"]
    assert outcome.succeeded, "\n".join(errors)
    return outcome


def _hexa_coordinates() -> dict[str, tuple[float, float, float]]:
    return {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
    }


def _prescribed_hexa(material: MaterialAssignment) -> DocumentSnapshot:
    mesh = MeshSnapshot(
        "mesh",
        3,
        _nodes(_hexa_coordinates()),
        (CellRecord(_ref("cell", "1"), "hexa8", 1, tuple("12345678"), ORIGIN),),
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support("x0", "fixed", ("1", "4", "5", "8"), (("UX", 0.0),), active),
        _support("y0", "fixed", ("1", "2", "5", "6"), (("UY", 0.0),), active),
        _support("z0", "fixed", ("1", "2", "3", "4"), (("UZ", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("2", "3", "6", "7"),
            (("UX", 0.001),),
            active,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        3,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (material,),
        (),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


def test_c3d8_uniaxial_patch_has_expected_displacement_stress_and_strain(
    tmp_path: Path,
) -> None:
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        ("1",),
        ORIGIN,
    )
    outcome = _run(_prescribed_hexa(material), tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}

    modulus = 210.0e9
    strain = 0.001
    lateral = -0.3 * strain
    for node in ("1", "4", "5", "8"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for node in ("2", "3", "6", "7"):
        assert fields["U"].values[node][0] == pytest.approx(strain, rel=1.0e-6)
    for node in ("3", "4", "7", "8"):
        assert fields["U"].values[node][1] == pytest.approx(lateral, rel=1.0e-5)
    for node in ("5", "6", "7", "8"):
        assert fields["U"].values[node][2] == pytest.approx(lateral, rel=1.0e-5)

    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(modulus * strain, rel=1.0e-6)
        assert value[1] == pytest.approx(0.0, abs=1.0)
        assert value[2] == pytest.approx(0.0, abs=1.0)
        assert value[3] == pytest.approx(0.0, abs=1.0)
        assert value[4] == pytest.approx(0.0, abs=1.0)
        assert value[5] == pytest.approx(0.0, abs=1.0)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(strain, rel=1.0e-5)
        assert value[1] == pytest.approx(lateral, rel=1.0e-5)
        assert value[2] == pytest.approx(lateral, rel=1.0e-5)
        assert value[3] == pytest.approx(0.0, abs=1.0e-6)
        assert value[4] == pytest.approx(0.0, abs=1.0e-6)
        assert value[5] == pytest.approx(0.0, abs=1.0e-6)


@pytest.mark.parametrize("plane_type", [0, 1])
def test_cp4_membrane_uniaxial_tension_advertises_u_and_stress(
    tmp_path: Path, plane_type: int
) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
    }
    mesh = MeshSnapshot(
        "mesh",
        2,
        _nodes(coordinates),
        (CellRecord(_ref("cell", "1"), "quad4", 1, ("1", "2", "3", "4"), ORIGIN),),
    )
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
            "plane_type": plane_type,
        },
        ("1",),
        ORIGIN,
    )
    section = SectionAssignment(
        _ref("section", "1"),
        "shell_thickness",
        {"thickness": millimetre.quantity(10.0)},
        ("1",),
        ORIGIN,
    )
    active = ("UX", "UY")
    supports = (
        _support("x0", "fixed", ("1", "4"), (("UX", 0.0),), active),
        _support("y0", "fixed", ("1", "2"), (("UY", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("2", "3"),
            (("UX", 0.001),),
            active,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S")),
        2,
    )
    snapshot = DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (material,),
        (section,),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S"}
    if plane_type == 0:
        expected_u = -0.0003
        expected_xx = 210.0e6
        expected_zz = 0.0
    else:
        expected_u = -0.3 / 0.7 * 0.001
        expected_xx = 210000.0e6 / (1.0 - 0.3**2) * 0.001
        expected_zz = 210000.0e6 * 0.3 / (1.3 * 0.7) * 0.001
    assert fields["U"].values["3"][1] == pytest.approx(expected_u, rel=1.0e-5)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(expected_xx, rel=1.0e-6)
        assert value[1] == pytest.approx(0.0, abs=1.0)
        assert value[2] == pytest.approx(expected_zz, rel=1.0e-6, abs=1.0)
        assert value[3] == pytest.approx(0.0, abs=1.0)
        assert value[4] == pytest.approx(0.0, abs=1.0)
        assert value[5] == pytest.approx(0.0, abs=1.0)


def test_two_material_region_stress_is_exported_in_grouped_blocks(tmp_path: Path) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
        "9": (2.0, 0.0, 0.0),
        "10": (2.0, 1.0, 0.0),
        "11": (2.0, 0.0, 1.0),
        "12": (2.0, 1.0, 1.0),
    }
    cells = (
        CellRecord(_ref("cell", "1"), "hexa8", 1, tuple("12345678"), ORIGIN),
        CellRecord(
            _ref("cell", "2"),
            "hexa8",
            2,
            ("2", "9", "10", "3", "6", "11", "12", "7"),
            ORIGIN,
        ),
    )
    mesh = MeshSnapshot("mesh", 3, _nodes(coordinates), cells)
    materials = (
        MaterialAssignment(
            _ref("material", "1"),
            "linear_elastic",
            {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
            ("1",),
            ORIGIN,
        ),
        MaterialAssignment(
            _ref("material", "2"),
            "linear_elastic",
            {"young_modulus": megapascal.quantity(100_000.0), "poissons_ratio": 0.3},
            ("2",),
            ORIGIN,
        ),
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support("x0", "fixed", ("1", "4", "5", "8"), (("UX", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("2", "3", "6", "7"),
            (("UX", 0.001),),
            active,
        ),
        _support(
            "x2",
            "prescribed_displacement",
            ("9", "10", "11", "12"),
            (("UX", 0.002),),
            active,
        ),
        _support("y0", "fixed", ("1", "2", "5", "6", "9", "11"), (("UY", 0.0),), active),
        _support("z0", "fixed", ("1", "2", "3", "4", "9", "10"), (("UZ", 0.0),), active),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S")),
        3,
    )
    snapshot = DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        materials,
        (),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    stress = outcome.recovered.fields["S"].values
    # Nodes only present in the first region retain its stress; the second region's own nodes
    # retain the stiffer/softer value. Shared interface nodes are averaged across blocks.
    assert stress["1"][0] == pytest.approx(210.0e6, rel=1.0e-6)
    assert stress["9"][0] == pytest.approx(100.0e6, rel=1.0e-6)
    assert stress["2"][0] == pytest.approx(155.0e6, rel=1.0e-6)
    assert any(item.code == "map.output.averaged" for item in outcome.diagnostics)
    blocks = [item for item in outcome.inventory.blocks if item.artifact.name == "S.vtm"]
    assert {item.name for item in blocks} == {"Material 1", "Material 2"}
