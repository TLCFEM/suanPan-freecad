"""Solver-backed regression checks for the advertised formulations and fields.

These tests require a VTK-enabled suanPan executable and a Python interpreter with VTK. They are
skipped unless ``SUANPAN_EXECUTABLE`` is set.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from suanpan_fem.adapters.hdf5.modal import Hdf5ModalReader
from suanpan_fem.adapters.suanpan.backend import SuanPanBackend
from suanpan_fem.adapters.vtk.reader import VtkXmlReader
from suanpan_fem.application.service import AnalysisService, RunOutcome
from suanpan_fem.catalog.analysis import storage_controls
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.identity import EntityRef, OriginRef
from suanpan_fem.framework.model import (
    AmplitudeDefinition,
    AmplitudePoint,
    AnalysisSettings,
    CellRecord,
    ConstraintCondition,
    ConstraintTerm,
    DocumentIdentity,
    DocumentSnapshot,
    DofValue,
    FormulationAssignment,
    LoadCondition,
    MaterialAssignment,
    MeshSnapshot,
    NodalLoad,
    NodeRecord,
    OrientationAssignment,
    OutputRequest,
    SectionAssignment,
    SolverPreferences,
    SupportCondition,
    Vector3,
)
from suanpan_fem.framework.units import (
    TIME,
    Quantity,
    kilogram_per_cubic_metre,
    megapascal,
    millimetre,
    square_millimetre,
)

from .factories import cdp_parameters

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
        modal_reader=Hdf5ModalReader(CATALOG),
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


def _material(plane_type: int | None = None, cells: tuple[str, ...] = ("1",)) -> MaterialAssignment:
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(210_000.0),
        "poissons_ratio": 0.3,
    }
    if plane_type is not None:
        parameters["plane_type"] = plane_type
    return MaterialAssignment(_ref("material", "1"), "linear_elastic", parameters, cells, ORIGIN)


def _section(cells: tuple[str, ...] = ("1",)) -> SectionAssignment:
    return SectionAssignment(
        _ref("section", "1"),
        "shell_thickness",
        {"thickness": millimetre.quantity(10.0)},
        cells,
        ORIGIN,
    )


def _membrane_snapshot(
    topology: str,
    coordinates: dict[str, tuple[float, float, float]],
    cells: tuple[CellRecord, ...],
    supports: tuple[SupportCondition, ...],
    *,
    plane_type: int = 0,
    nlgeom: bool = False,
    outputs: tuple[str, ...] = ("U", "S", "E"),
    formulation: str | None = None,
) -> DocumentSnapshot:
    mesh = MeshSnapshot("mesh", 2, _nodes(coordinates), cells)
    cell_ids = tuple(cell.key for cell in cells)
    analysis = AnalysisSettings(
        "linear_static",
        tuple(OutputRequest(key) for key in outputs),
        2,
        nlgeom=nlgeom,
    )
    formulations = (
        (FormulationAssignment(_ref("formulation", "1"), formulation, cell_ids, ORIGIN),)
        if formulation is not None
        else ()
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        formulations,
        (_material(plane_type, cell_ids),),
        (_section(cell_ids),),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


def _prescribed_hexa(material: MaterialAssignment) -> DocumentSnapshot:
    mesh = MeshSnapshot(
        "mesh",
        3,
        _nodes(_hexa_coordinates()),
        (CellRecord(_ref("cell", "1"), "hexa8", 1, tuple("12345678"), ORIGIN),),
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support("x0", "dirichlet", ("1", "4", "5", "8"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2", "5", "6"), (("UY", 0.0),), active),
        _support("z0", "dirichlet", ("1", "2", "3", "4"), (("UZ", 0.0),), active),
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


def test_tabular_amplitudes_scale_nodal_force_and_prescribed_displacement(
    tmp_path: Path,
) -> None:
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        ("1",),
        ORIGIN,
    )
    base = _prescribed_hexa(material)
    amplitude = AmplitudeDefinition(
        _ref("amplitude", "A"),
        (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 0.5)),
        ORIGIN,
    )
    prescribed = replace(
        base,
        supports=(
            *base.supports[:-1],
            replace(base.supports[-1], amplitude="A"),
        ),
        amplitudes=(amplitude,),
    )
    outcome = _run(prescribed, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert "amplitude Tabular 1 amplitudes/A.txt" in outcome.compilation.deck.splitlines()
    assert fields["U"].values["2"][0] == pytest.approx(0.0005, rel=1.0e-9)
    assert all(
        value[0] == pytest.approx(105.0e6, rel=1.0e-6) for value in fields["S"].values.values()
    )

    force_amplitude = AmplitudeDefinition(
        _ref("amplitude", "B"),
        (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 0.25)),
        ORIGIN,
    )
    loads = (
        LoadCondition(
            _ref("load", "1"),
            "nodal_force",
            tuple(
                NodalLoad(node, Vector3(52.5e6, 0.0, 0.0), ORIGIN) for node in ("2", "3", "6", "7")
            ),
            ORIGIN,
        ),
    )
    loaded = replace(
        base,
        supports=base.supports[:-1],
        loads=loads,
        amplitudes=(force_amplitude,),
    )
    loaded = replace(
        loaded,
        loads=(replace(loaded.loads[0], amplitude="B"),),
    )
    outcome = _run(loaded, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert "amplitude Tabular 1 amplitudes/B.txt" in outcome.compilation.deck.splitlines()
    for node in ("2", "3", "6", "7"):
        assert fields["U"].values[node][0] == pytest.approx(0.00025, rel=1.0e-6)
    assert all(
        value[0] == pytest.approx(52.5e6, rel=1.0e-6) for value in fields["S"].values.values()
    )


def test_mpc_relates_node_degrees_of_freedom_and_scales_with_amplitude(
    tmp_path: Path,
) -> None:
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        ("1",),
        ORIGIN,
    )
    base = _prescribed_hexa(material)
    terms = (ConstraintTerm("3", "UY", 1.0), ConstraintTerm("7", "UY", -1.0))
    cases = (None, "A", "B")
    amplitudes = (
        AmplitudeDefinition(
            _ref("amplitude", "A"),
            (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 0.5)),
            ORIGIN,
        ),
        AmplitudeDefinition(
            _ref("amplitude", "B"),
            (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 2.0)),
            ORIGIN,
        ),
    )
    for amplitude in cases:
        constraint = ConstraintCondition(
            _ref("constraint", "mpc"),
            "mpc",
            {"magnitude": 0.0002, "terms": terms},
            ORIGIN,
            amplitude,
        )
        snapshot = replace(
            base,
            constraints=(constraint,),
            amplitudes=amplitudes if amplitude is not None else (),
        )
        outcome = _run(snapshot, tmp_path / f"mpc-{amplitude or 'ramp'}")
        assert outcome.recovered is not None
        lines = outcome.compilation.deck.splitlines()
        assert any(line.startswith("mpc 4 ") for line in lines)
        fields = outcome.recovered.fields
        difference = fields["U"].values["3"][1] - fields["U"].values["7"][1]
        scale = {"A": 0.5, "B": 2.0}.get(amplitude, 1.0)
        assert difference == pytest.approx(0.0002 * scale, rel=1.0e-8)
        assert fields["U"].values["3"][0] == pytest.approx(0.001, rel=1.0e-8)
        assert fields["U"].values["7"][0] == pytest.approx(0.001, rel=1.0e-8)


def _eigen_hexa(scheme: str | None) -> DocumentSnapshot:
    coordinates = _hexa_coordinates()
    nodes = _nodes(coordinates)
    cells = (
        CellRecord(
            _ref("cell", "1"),
            "hexa8",
            1,
            ("1", "2", "3", "4", "5", "6", "7", "8"),
            ORIGIN,
        ),
    )
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
            "density": kilogram_per_cubic_metre.quantity(7850.0),
        },
        ("1",),
        ORIGIN,
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support(
            "fix",
            "dirichlet",
            ("1", "4", "5", "8"),
            (("UX", 0.0), ("UY", 0.0), ("UZ", 0.0)),
            active,
        ),
    )
    analysis = AnalysisSettings(
        "eigen",
        (),
        3,
        step_parameters={"num_mode": 4, "type": "S"},
        element_parameters={"solid.c3d8": {"reduced_scheme": scheme}} if scheme else {},
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        MeshSnapshot("mesh", 3, nodes, cells),
        (),
        (material,),
        (),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


@pytest.mark.parametrize(
    ("scheme", "expected_hz"),
    [
        # Unit cube with a consistent Gauss-integrated mass matrix for both schemes.
        pytest.param(None, [652.6197, 652.6197, 884.2374, 1468.9719], id="default-gauss"),
        pytest.param("I", [646.4699, 646.4699, 884.2374, 1468.9719], id="irons"),
    ],
)
def test_frequency_analysis_records_and_recovers_mode_shapes(tmp_path, scheme, expected_hz):
    outcome = _run(_eigen_hexa(scheme), tmp_path)
    assert outcome.modal is not None
    assert outcome.recovered is None
    assert len(outcome.modal.modes) == 4

    frequencies = sorted(mode.frequency for mode in outcome.modal.modes)
    assert frequencies == pytest.approx(expected_hz, rel=1.0e-5)
    for mode in outcome.modal.modes:
        assert set(mode.displacement) == {str(index) for index in range(1, 9)}
        peak = max(abs(value[index]) for value in mode.displacement.values() for index in range(3))
        assert peak > 0.0
        assert mode.participation
        assert mode.effective_mass

    expected = outcome.compilation.manifest["artifacts"]["expected"]
    assert expected == ["R1-Modal.h5"]
    assert [item.name for item in outcome.inventory.artifacts] == ["R1-Modal.h5"]


def _eigen_membrane() -> DocumentSnapshot:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (2.0, 0.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (1.0, 1.0, 0.0),
        "6": (2.0, 1.0, 0.0),
        "7": (0.0, 2.0, 0.0),
        "8": (1.0, 2.0, 0.0),
        "9": (2.0, 2.0, 0.0),
    }
    cells = (
        CellRecord(_ref("cell", "1"), "quad4", 1, ("1", "2", "5", "4"), ORIGIN),
        CellRecord(_ref("cell", "2"), "quad4", 2, ("2", "3", "6", "5"), ORIGIN),
        CellRecord(_ref("cell", "3"), "quad4", 3, ("4", "5", "8", "7"), ORIGIN),
        CellRecord(_ref("cell", "4"), "quad4", 4, ("5", "6", "9", "8"), ORIGIN),
    )
    cell_ids = tuple(cell.key for cell in cells)
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
            "density": kilogram_per_cubic_metre.quantity(7850.0),
            "plane_type": 0,
        },
        cell_ids,
        ORIGIN,
    )
    section = SectionAssignment(
        _ref("section", "1"),
        "shell_thickness",
        {"thickness": millimetre.quantity(10.0)},
        cell_ids,
        ORIGIN,
    )
    active = ("UX", "UY")
    supports = (_support("fix", "dirichlet", ("1", "4", "7"), (("UX", 0.0), ("UY", 0.0)), active),)
    analysis = AnalysisSettings(
        "eigen",
        (),
        2,
        step_parameters={"num_mode": 4, "type": "S"},
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        MeshSnapshot("mesh", 2, _nodes(coordinates), cells),
        (),
        (material,),
        (section,),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


def test_frequency_analysis_reads_planar_mode_shapes(tmp_path: Path) -> None:
    outcome = _run(_eigen_membrane(), tmp_path)
    assert outcome.modal is not None
    assert len(outcome.modal.modes) == 4
    assert all(mode.frequency > 0.0 for mode in outcome.modal.modes)
    for mode in outcome.modal.modes:
        assert set(mode.displacement) == {str(index) for index in range(1, 10)}
        assert all(value[2] == 0.0 for value in mode.displacement.values())
        peak = max(abs(value[index]) for value in mode.displacement.values() for index in range(2))
        assert peak > 0.0


def _dynamic_hexa(
    integrator: str | None = None,
    integrator_parameters: dict[str, object] | None = None,
) -> DocumentSnapshot:
    coordinates = _hexa_coordinates()
    cells = (
        CellRecord(
            _ref("cell", "1"),
            "hexa8",
            1,
            ("1", "2", "3", "4", "5", "6", "7", "8"),
            ORIGIN,
        ),
    )
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
            "density": kilogram_per_cubic_metre.quantity(7850.0),
        },
        ("1",),
        ORIGIN,
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support(
            "fix",
            "dirichlet",
            ("1", "4", "5", "8"),
            (("UX", 0.0), ("UY", 0.0), ("UZ", 0.0)),
            active,
        ),
    )
    loads = (
        LoadCondition(
            _ref("load", "1"),
            "nodal_force",
            tuple(
                NodalLoad(node, Vector3(0.0, 0.0, -1000.0), ORIGIN) for node in ("2", "3", "6", "7")
            ),
            ORIGIN,
        ),
    )
    analysis = AnalysisSettings(
        "dynamic",
        tuple(OutputRequest(key) for key in ("U", "V", "A", "S", "E")),
        3,
        controls={
            "fixed_step_size": True,
            "ini_step_size": Quantity(2.0e-4, TIME),
            "max_step_size": Quantity(2.0e-4, TIME),
        },
        step_time=Quantity(0.002, TIME),
        integrator=integrator,
        integrator_parameters=integrator_parameters or {},
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        MeshSnapshot("mesh", 3, _nodes(coordinates), cells),
        (),
        (material,),
        (),
        supports,
        loads,
        analysis,
        SolverPreferences("suanPan"),
    )


@pytest.mark.parametrize(
    ("integrator", "parameters", "command"),
    [
        ("newmark", {}, "integrator Newmark 1"),
        (
            "newmark",
            {"alpha": 0.3, "beta": 0.6},
            "integrator Newmark 1 0.3 0.6",
        ),
        (
            "gssss_u0",
            {"r1": 0.5, "r2": 0.6, "r3": 0.9},
            "integrator GSSSSU0 1 0.5 0.6 0.9",
        ),
        (
            "gssss_v0",
            {"r1": 0.5, "r2": 0.6, "r3": 0.9},
            "integrator GSSSSV0 1 0.5 0.6 0.9",
        ),
    ],
)
def test_dynamic_analysis_runs_with_declared_integrators(
    tmp_path: Path,
    integrator: str,
    parameters: dict[str, object],
    command: str,
) -> None:
    outcome = _run(_dynamic_hexa(integrator, parameters), tmp_path)
    assert command in outcome.compilation.deck.splitlines()
    assert "step dynamic 1 0.002" in outcome.compilation.deck.splitlines()
    metadata = outcome.compilation.manifest["analysis"]["integrator"]
    assert metadata["key"] == integrator
    assert metadata["parameters"] == parameters or (
        integrator == "newmark" and metadata["parameters"] == {"alpha": 0.25, "beta": 0.5}
    )
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "V", "A", "S", "E"}
    for key in ("V", "A"):
        assert fields[key].components == tuple(key + axis for axis in "XYZ")
        assert any(abs(value[2]) > 0 for value in fields[key].values.values())
    assert max(abs(value[i]) for value in fields["U"].values.values() for i in range(3)) > 0.0
    assert max(abs(value[0]) for value in fields["S"].values.values()) > 0.0
    assert max(abs(value[0]) for value in fields["E"].values.values()) > 0.0


def _nonlinear_hexa(law: str, parameters: dict[str, object], *, nlgeom: bool) -> DocumentSnapshot:
    material = MaterialAssignment(
        _ref("material", "1"),
        law,
        parameters,
        ("1",),
        ORIGIN,
    )
    base = _prescribed_hexa(material)
    return replace(base, analysis=replace(base.analysis, nlgeom=nlgeom))


def test_bilinear_j2_yields_and_reports_all_fields(tmp_path: Path) -> None:
    snapshot = _nonlinear_hexa(
        "bilinear_j2",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
            "yield_stress": megapascal.quantity(100.0),
            "hardening_ratio": 0.01,
        },
        nlgeom=False,
    )
    tokens = (
        "U",
        "S",
        "E",
        "PEEQ",
        "EEQ",
        "EEEQ",
        "MISES",
        "HYDRO",
        "SP",
        "EP",
        "EE",
        "EEP",
        "PE",
        "PEP",
        "YF",
    )
    analysis = replace(snapshot.analysis, outputs=tuple(OutputRequest(key) for key in tokens))
    outcome = _run(replace(snapshot, analysis=analysis), tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == set(tokens)
    for node, stress in fields["S"].values.items():
        assert fields["YF"].values[node] == pytest.approx((1.0,))
        assert fields["SP"].values[node] == pytest.approx(sorted(stress[:3]), abs=1.0)
        for tensor, principal in (("E", "EP"), ("EE", "EEP"), ("PE", "PEP")):
            assert fields[principal].values[node] == pytest.approx(
                sorted(fields[tensor].values[node][:3]), abs=1e-9
            )
        assert fields["EE"].values[node][0] == pytest.approx(stress[0] / 210e9)
        assert fields["PE"].values[node][0] == pytest.approx(0.001 - stress[0] / 210e9, rel=1e-4)
        assert fields["PEEQ"].values[node] == pytest.approx((0.001 - stress[0] / 210e9,), rel=1e-4)
        assert fields["MISES"].values[node] == pytest.approx((stress[0],), rel=1e-4)
        assert fields["HYDRO"].values[node] == pytest.approx((stress[0] / 3,), rel=1e-4)
        assert fields["EEQ"].values[node][0] > fields["EEEQ"].values[node][0] > 0
    for node in ("2", "3", "6", "7"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-6)
    axial = [value[0] for value in fields["S"].values.values()]
    assert min(axial) > 100.0e6
    assert max(axial) < 110.0e6
    assert max(abs(value[0]) for value in fields["E"].values.values()) == pytest.approx(
        0.001, rel=1.0e-3
    )


@pytest.mark.parametrize(
    ("law", "parameters"),
    [
        (
            "blatz_ko",
            {"young_modulus": megapascal.quantity(10.0), "poissons_ratio": 0.45},
        ),
        (
            "mooney_rivlin",
            {
                "bulk_modulus": megapascal.quantity(200.0),
                "a10": megapascal.quantity(1.0),
                "a01": megapascal.quantity(0.5),
            },
        ),
        (
            "yeoh",
            {
                "a0": (
                    megapascal.quantity(1.0),
                    megapascal.quantity(-0.2),
                    megapascal.quantity(0.02),
                ),
                "a1": (
                    megapascal.quantity(100.0),
                    megapascal.quantity(50.0),
                    megapascal.quantity(100.0 / 3.0),
                ),
            },
        ),
    ],
)
def test_hyperelastic_hexa_reports_all_fields(
    tmp_path: Path, law: str, parameters: dict[str, object]
) -> None:
    outcome = _run(_nonlinear_hexa(law, parameters, nlgeom=True), tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for node in ("1", "4", "5", "8"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for node in ("2", "3", "6", "7"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-5)
    assert max(abs(value[0]) for value in fields["S"].values.values()) > 0.0
    assert max(abs(value[0]) for value in fields["E"].values.values()) > 0.0


@pytest.mark.parametrize(
    ("sparse", "symmetric"),
    [(False, False), (False, True), (True, True)],
)
def test_custom_step_and_storage_controls_run(
    tmp_path: Path, sparse: bool, symmetric: bool
) -> None:
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        ("1",),
        ORIGIN,
    )
    base = _prescribed_hexa(material)
    active = ("UX", "UY", "UZ")
    supports = (
        _support("x0", "dirichlet", ("1", "4", "5", "8"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2", "5", "6"), (("UY", 0.0),), active),
        _support("z0", "dirichlet", ("1", "2", "3", "4"), (("UZ", 0.0),), active),
    )
    loads = (
        LoadCondition(
            _ref("load", "1"),
            "nodal_force",
            (
                NodalLoad("2", Vector3(1000.0, 0.0, 0.0), ORIGIN),
                NodalLoad("3", Vector3(1000.0, 0.0, 0.0), ORIGIN),
            ),
            ORIGIN,
        ),
    )
    snapshot = replace(
        base,
        supports=supports,
        loads=loads,
        analysis=replace(
            base.analysis,
            step_time=Quantity(0.8, TIME),
            controls={
                "fixed_step_size": True,
                "ini_step_size": Quantity(0.2, TIME),
                "min_step_size": Quantity(0.05, TIME),
                "max_step_size": Quantity(0.2, TIME),
                "max_substep": 100,
                **storage_controls(sparse=sparse, symmetric=symmetric),
                "converger": {"tolerance": 1.0e-10, "iteration": 15, "print_flag": 0},
            },
        ),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    assert max(abs(value[0]) for value in fields["U"].values.values()) > 0.0
    assert max(abs(value[0]) for value in fields["S"].values.values()) > 0.0
    assert max(abs(value[0]) for value in fields["E"].values.values()) > 0.0
    manifest = outcome.compilation.manifest["analysis"]
    assert manifest["step_time"]["value"] == 0.8
    assert manifest["controls"]["sparse_mat"]["value"] is sparse
    assert manifest["controls"]["band_mat"]["value"] is not sparse
    assert manifest["controls"]["symm_mat"]["value"] is symmetric
    assert manifest["controls"]["converger"]["iteration"] == 15


@pytest.mark.parametrize("plane_type", [0, 1])
@pytest.mark.parametrize("reduced_scheme", [False, True])
def test_cp4_membrane_uniaxial_tension_advertises_displacement_stress_and_strain(
    tmp_path: Path, plane_type: int, reduced_scheme: bool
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
        _support("x0", "dirichlet", ("1", "4"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2"), (("UY", 0.0),), active),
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
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        2,
        element_parameters={
            "membrane.cp4": {"reduced_scheme": reduced_scheme},
        },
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
    assert set(fields) == {"U", "S", "E"}
    if plane_type == 0:
        expected_u = -0.0003
        expected_xx = 210.0e6
        expected_zz = 0.0
        expected_ey = -0.0003
        expected_ez = -0.0003
    else:
        expected_u = -0.3 / 0.7 * 0.001
        expected_xx = 210000.0e6 / (1.0 - 0.3**2) * 0.001
        expected_zz = 210000.0e6 * 0.3 / (1.3 * 0.7) * 0.001
        expected_ey = -0.3 / 0.7 * 0.001
        expected_ez = 0.0
    assert fields["U"].values["3"][1] == pytest.approx(expected_u, rel=1.0e-5)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(expected_xx, rel=1.0e-6)
        assert value[1] == pytest.approx(0.0, abs=1.0)
        assert value[2] == pytest.approx(expected_zz, rel=1.0e-6, abs=1.0)
        assert value[3] == pytest.approx(0.0, abs=1.0)
        assert value[4] == pytest.approx(0.0, abs=1.0)
        assert value[5] == pytest.approx(0.0, abs=1.0)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=1.0e-6)
        assert value[1] == pytest.approx(expected_ey, rel=1.0e-5)
        assert value[2] == pytest.approx(expected_ez, rel=1.0e-5)
        assert value[3] == pytest.approx(0.0, abs=1.0e-12)
        assert value[4] == pytest.approx(0.0, abs=1.0e-12)
        assert value[5] == pytest.approx(0.0, abs=1.0e-12)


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
        _support("x0", "dirichlet", ("1", "4", "5", "8"), (("UX", 0.0),), active),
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
        _support("y0", "dirichlet", ("1", "2", "5", "6", "9", "11"), (("UY", 0.0),), active),
        _support("z0", "dirichlet", ("1", "2", "3", "4", "9", "10"), (("UZ", 0.0),), active),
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
    # retain the stiffer/softer value. Interface nodes preserve both values.
    assert stress["1"][0] == pytest.approx(210.0e6, rel=1.0e-6)
    assert stress["9"][0] == pytest.approx(100.0e6, rel=1.0e-6)
    interface = outcome.recovered.fields["S"].block_values["2"]
    assert sorted(value[0] for value in interface.values()) == pytest.approx([100e6, 210e6])
    assert "2" not in stress
    assert outcome.recovered.fields["S"].discontinuous
    assert any(item.code == "map.output.discontinuous" for item in outcome.diagnostics)
    blocks = [item for item in outcome.inventory.blocks if item.artifact.name == "S.vtm"]
    assert {item.name for item in blocks} == {"Material 1", "Material 2"}


def test_cp3_triangle_uniaxial_advertises_displacement_stress_and_strain(tmp_path: Path) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (0.0, 1.0, 0.0),
    }
    cells = (CellRecord(_ref("cell", "1"), "tria3", 1, ("1", "2", "3"), ORIGIN),)
    active = ("UX", "UY")
    supports = (
        _support("x0", "dirichlet", ("1", "3"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2"), (("UY", 0.0),), active),
        _support("x1", "prescribed_displacement", ("2",), (("UX", 0.001),), active),
    )
    snapshot = _membrane_snapshot("tria3", coordinates, cells, supports, outputs=("U", "S", "E"))
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    assert fields["U"].values["2"][0] == pytest.approx(0.001, rel=1.0e-9)
    for node in ("1", "3"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(210.0e6, rel=1.0e-6)
        assert value[1:] == pytest.approx((0.0,) * 5, abs=1.0)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=1.0e-6)
        assert value[1] == pytest.approx(-0.0003, rel=1.0e-5)
        assert value[2] == pytest.approx(-0.0003, rel=1.0e-5)


@pytest.mark.parametrize("nlgeom", [False, True])
def test_cp6_two_triangle_patch_reports_displacement_stress_and_strain(
    tmp_path: Path, nlgeom: bool
) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.5, 0.0, 0.0),
        "6": (1.0, 0.5, 0.0),
        "7": (0.5, 1.0, 0.0),
        "8": (0.0, 0.5, 0.0),
        "9": (0.5, 0.5, 0.0),
    }
    cells = (
        CellRecord(_ref("cell", "1"), "tria6", 1, ("1", "2", "3", "5", "6", "9"), ORIGIN),
        CellRecord(_ref("cell", "2"), "tria6", 2, ("1", "3", "4", "9", "7", "8"), ORIGIN),
    )
    active = ("UX", "UY")
    supports = (
        _support("x0", "dirichlet", ("1", "4", "8"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2", "5"), (("UY", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("2", "3", "6"),
            (("UX", 0.001),),
            active,
        ),
    )
    outcome = _run(
        _membrane_snapshot("tria6", coordinates, cells, supports, nlgeom=nlgeom),
        tmp_path,
    )
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is nlgeom
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for node in ("2", "3", "6"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-9)
    for node in ("1", "4", "8"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(210.0e6, rel=2.0e-3)
        assert value[1] == pytest.approx(0.0, abs=1.0e4)
        assert value[2] == pytest.approx(0.0, abs=1.0e4)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=2.0e-3)
        assert value[1] == pytest.approx(-0.0003, rel=5.0e-2)
        assert value[2] == pytest.approx(-0.0003, rel=5.0e-2)


@pytest.mark.parametrize("nlgeom", [False, True])
def test_cp8_quadratic_membrane_uniaxial_patch(tmp_path: Path, nlgeom: bool) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.5, 0.0, 0.0),
        "6": (1.0, 0.5, 0.0),
        "7": (0.5, 1.0, 0.0),
        "8": (0.0, 0.5, 0.0),
    }
    cells = (CellRecord(_ref("cell", "1"), "quad8", 1, tuple(coordinates), ORIGIN),)
    active = ("UX", "UY")
    supports = (
        _support("x0", "dirichlet", ("1", "4", "8"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2", "5"), (("UY", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("2", "3", "6"),
            (("UX", 0.001),),
            active,
        ),
    )
    outcome = _run(
        _membrane_snapshot("quad8", coordinates, cells, supports, nlgeom=nlgeom),
        tmp_path,
    )
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is nlgeom
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for node in ("2", "3", "6"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-9)
    for node in ("1", "4", "8"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(210.0e6, rel=2.0e-3)
        assert value[1] == pytest.approx(0.0, abs=1.0e4)
        assert value[2] == pytest.approx(0.0, abs=1.0e4)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=2.0e-3)
        assert value[1] == pytest.approx(-0.0003, rel=5.0e-2)


_ALTERNATIVE_MEMBRANE_FORMULATIONS = (
    ("tria3", "membrane.allman"),
    ("quad4", "membrane.gcmq"),
    ("quad4", "membrane.gq12"),
    ("quad4", "membrane.ps"),
    ("quad4", "membrane.qe2"),
)

_DRILLING_MEMBRANES = {
    "membrane.allman",
    "membrane.gcmq",
    "membrane.gq12",
}


@pytest.mark.parametrize(
    ("topology", "formulation"),
    _ALTERNATIVE_MEMBRANE_FORMULATIONS,
)
def test_alternative_membrane_formulations_report_all_fields(
    tmp_path: Path, topology: str, formulation: str
) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (2.0, 0.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (1.0, 1.0, 0.0),
        "6": (2.0, 1.0, 0.0),
    }
    if topology == "tria3":
        cells = (
            CellRecord(_ref("cell", "1"), "tria3", 1, ("1", "2", "5"), ORIGIN),
            CellRecord(_ref("cell", "2"), "tria3", 2, ("1", "5", "4"), ORIGIN),
            CellRecord(_ref("cell", "3"), "tria3", 3, ("2", "3", "6"), ORIGIN),
            CellRecord(_ref("cell", "4"), "tria3", 4, ("2", "6", "5"), ORIGIN),
        )
    else:
        cells = (
            CellRecord(_ref("cell", "1"), "quad4", 1, ("1", "2", "5", "4"), ORIGIN),
            CellRecord(_ref("cell", "2"), "quad4", 2, ("2", "3", "6", "5"), ORIGIN),
        )
    drilling = formulation in _DRILLING_MEMBRANES
    active = ("UX", "UY", "ROTZ") if drilling else ("UX", "UY")
    fixed_left = (("UX", 0.0),) + ((("ROTZ", 0.0),) if drilling else ())
    supports = [
        _support("x0", "dirichlet", ("1", "4"), fixed_left, active),
        _support("y0", "dirichlet", ("1",), (("UY", 0.0),), active),
        _support(
            "x1",
            "prescribed_displacement",
            ("3", "6"),
            (("UX", 0.001),),
            active,
        ),
    ]
    if drilling:
        supports.append(_support("rz", "dirichlet", ("1",), (("ROTZ", 0.0),), active))
    snapshot = _membrane_snapshot(
        topology,
        coordinates,
        cells,
        tuple(supports),
        formulation=formulation,
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is False
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for node in ("3", "6"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-9)
    for node in ("1", "4"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)

    if formulation in {"membrane.ps", "membrane.qe2"}:
        # The two-element patch is in a uniform uniaxial plane-stress state:
        # epsilon_xx = 0.001 / 2, sigma_xx = E epsilon_xx, epsilon_yy = -nu epsilon_xx.
        for value in fields["S"].values.values():
            assert value[0] == pytest.approx(105.0e6, rel=1.0e-6)
            assert value[1:] == pytest.approx((0.0,) * 5, abs=1.0)
        for value in fields["E"].values.values():
            assert value[0] == pytest.approx(0.0005, rel=1.0e-6)
            assert value[1] == pytest.approx(-0.00015, rel=1.0e-4)
    else:
        assert max(abs(value[0]) for value in fields["S"].values.values()) > 20.0e6
        assert max(abs(value[0]) for value in fields["E"].values.values()) > 1.0e-4


def test_c3d4_tetrahedron_uniaxial_reports_all_fields(tmp_path: Path) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (0.0, 1.0, 0.0),
        "4": (0.0, 0.0, 1.0),
    }
    mesh = MeshSnapshot(
        "mesh",
        3,
        _nodes(coordinates),
        (CellRecord(_ref("cell", "1"), "tetra4", 1, tuple(coordinates), ORIGIN),),
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support("x0", "dirichlet", ("1", "3", "4"), (("UX", 0.0),), active),
        _support("y0", "dirichlet", ("1", "2", "4"), (("UY", 0.0),), active),
        _support("z0", "dirichlet", ("1", "2", "3"), (("UZ", 0.0),), active),
        _support("x1", "prescribed_displacement", ("2",), (("UX", 0.001),), active),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        3,
    )
    snapshot = DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (_material(),),
        (),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    assert fields["U"].values["2"][0] == pytest.approx(0.001, rel=1.0e-9)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(210.0e6, rel=1.0e-6)
        assert value[1:] == pytest.approx((0.0,) * 5, abs=1.0)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=1.0e-6)
        assert value[1] == pytest.approx(-0.0003, rel=1.0e-5)
        assert value[2] == pytest.approx(-0.0003, rel=1.0e-5)


def test_c3d4_nodal_tension_stretches_the_host_order_tetrahedron(tmp_path: Path) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (0.0, 1.0, 0.0),
        "3": (0.0, 0.0, 1.0),
        "4": (1.0, 0.5, 0.5),
    }
    topology = CATALOG.topology("tetra4")
    # ``(1, 3, 2, 4)`` is the inverted FreeCAD node order of a positively oriented
    # tetrahedron; extraction must convert it to the solver's positive order.
    canonical = topology.connectivity_from_host((1, 3, 2, 4))
    mesh = MeshSnapshot(
        "mesh",
        3,
        _nodes(coordinates),
        (
            CellRecord(
                _ref("cell", "1"),
                "tetra4",
                1,
                tuple(str(node) for node in canonical),
                ORIGIN,
            ),
        ),
    )
    active = ("UX", "UY", "UZ")
    supports = (
        _support(
            "dirichlet", "dirichlet", ("1", "2", "3"), tuple((dof, 0.0) for dof in active), active
        ),
    )
    loads = (
        LoadCondition(
            _ref("load", "1"),
            "nodal_force",
            (NodalLoad("4", Vector3(1.0e6, 0.0, 0.0), ORIGIN),),
            ORIGIN,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        3,
    )
    snapshot = DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (_material(),),
        (),
        supports,
        loads,
        analysis,
        SolverPreferences("suanPan"),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    for node in ("1", "2", "3"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    assert fields["U"].values["4"][0] > 0.0
    assert all(value[0] > 0.0 for value in fields["S"].values.values())
    assert all(value[0] > 0.0 for value in fields["E"].values.values())


@pytest.mark.parametrize("nlgeom", [False, True])
def test_c3d20_quadratic_solid_uniaxial_patch(tmp_path: Path, nlgeom: bool) -> None:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
        "9": (0.5, 0.0, 0.0),
        "10": (1.0, 0.5, 0.0),
        "11": (0.5, 1.0, 0.0),
        "12": (0.0, 0.5, 0.0),
        "13": (0.5, 0.0, 1.0),
        "14": (1.0, 0.5, 1.0),
        "15": (0.5, 1.0, 1.0),
        "16": (0.0, 0.5, 1.0),
        "17": (0.0, 0.0, 0.5),
        "18": (1.0, 0.0, 0.5),
        "19": (1.0, 1.0, 0.5),
        "20": (0.0, 1.0, 0.5),
    }
    mesh = MeshSnapshot(
        "mesh",
        3,
        _nodes(coordinates),
        (CellRecord(_ref("cell", "1"), "hexa20", 1, tuple(coordinates), ORIGIN),),
    )
    active = ("UX", "UY", "UZ")
    x0 = ("1", "4", "5", "8", "12", "16", "17", "20")
    y0 = ("1", "2", "5", "6", "9", "13", "17", "18")
    z0 = ("1", "2", "3", "4", "9", "10", "11", "12")
    x1 = ("2", "3", "6", "7", "10", "14", "18", "19")
    supports = (
        _support("x0", "dirichlet", x0, (("UX", 0.0),), active),
        _support("y0", "dirichlet", y0, (("UY", 0.0),), active),
        _support("z0", "dirichlet", z0, (("UZ", 0.0),), active),
        _support("x1", "prescribed_displacement", x1, (("UX", 0.001),), active),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        3,
        nlgeom=nlgeom,
    )
    snapshot = DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (_material(),),
        (),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )
    outcome = _run(snapshot, tmp_path)
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is nlgeom
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for node in x0:
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    for node in x1:
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-9)
    for value in fields["S"].values.values():
        assert value[0] == pytest.approx(210.0e6, rel=2.0e-3)
        assert value[1] == pytest.approx(0.0, abs=1.0e4)
        assert value[2] == pytest.approx(0.0, abs=1.0e4)
    for value in fields["E"].values.values():
        assert value[0] == pytest.approx(0.001, rel=2.0e-3)
        assert value[1] == pytest.approx(-0.0003, rel=5.0e-2)
        assert value[2] == pytest.approx(-0.0003, rel=5.0e-2)


def _shell_snapshot(topology: str, formulation: str, *, nlgeom: bool) -> DocumentSnapshot:
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (2.0, 0.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (1.0, 1.0, 0.0),
        "6": (2.0, 1.0, 0.0),
    }
    if topology == "tria3":
        cells = (
            CellRecord(_ref("cell", "1"), "tria3", 1, ("1", "2", "5"), ORIGIN),
            CellRecord(_ref("cell", "2"), "tria3", 2, ("1", "5", "4"), ORIGIN),
            CellRecord(_ref("cell", "3"), "tria3", 3, ("2", "3", "6"), ORIGIN),
            CellRecord(_ref("cell", "4"), "tria3", 4, ("2", "6", "5"), ORIGIN),
        )
    else:
        cells = (
            CellRecord(_ref("cell", "1"), "quad4", 1, ("1", "2", "5", "4"), ORIGIN),
            CellRecord(_ref("cell", "2"), "quad4", 2, ("2", "3", "6", "5"), ORIGIN),
        )
    cell_ids = tuple(cell.key for cell in cells)
    mesh = MeshSnapshot("mesh", 2, _nodes(coordinates), cells)
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        cell_ids,
        ORIGIN,
    )
    section = _section(cell_ids)
    formulation_assignment = FormulationAssignment(
        _ref("formulation", "1"), formulation, cell_ids, ORIGIN
    )
    active = ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
    supports = (
        _support(
            "x0",
            "dirichlet",
            ("1", "4"),
            (("UX", 0.0), ("UY", 0.0), ("UZ", 0.0), ("ROTX", 0.0), ("ROTY", 0.0), ("ROTZ", 0.0)),
            active,
        ),
        _support(
            "x1",
            "prescribed_displacement",
            ("3", "6"),
            (("UX", 0.001),),
            active,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        3,
        nlgeom=nlgeom,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (formulation_assignment,),
        (material,),
        (section,),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


@pytest.mark.parametrize(
    ("topology", "formulation"),
    [("tria3", "shell.dkts3"), ("quad4", "shell.s4"), ("quad4", "shell.sgcms")],
)
@pytest.mark.parametrize("nlgeom", [False, True])
def test_shell_formulations_export_displacement_stress_and_strain(
    tmp_path: Path, topology: str, formulation: str, nlgeom: bool
) -> None:
    outcome = _run(_shell_snapshot(topology, formulation, nlgeom=nlgeom), tmp_path)
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is nlgeom
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    for key in ("S", "E"):
        assert fields[key].frame == "shell"
        assert fields[key].grouping == "element"
        assert set(fields[key].block_values["2"]) == (
            {"1", "3", "4"} if topology == "tria3" else {"1", "2"}
        )
    for node in ("3", "6"):
        assert fields["U"].values[node][0] == pytest.approx(0.001, rel=1.0e-6)
    for node in ("1", "4"):
        assert fields["U"].values[node][0] == pytest.approx(0.0, abs=1.0e-12)
    assert max(abs(value[0]) for value in fields["S"].values.values()) > 10.0e6
    assert max(abs(value[0]) for value in fields["E"].values.values()) > 1.0e-4
    assert any(value[1] != 0.0 or value[2] != 0.0 for value in fields["S"].values.values())


def _line_snapshot(
    behavior: str,
    dimension: int,
    *,
    nlgeom: bool = False,
    tip_dof: str = "UX",
) -> DocumentSnapshot:
    coordinates = {"1": (0.0, 0.0, 0.0), "2": (1.0, 0.0, 0.0)}
    mesh = MeshSnapshot(
        "mesh",
        dimension,
        _nodes(coordinates),
        (CellRecord(_ref("cell", "1"), "line2", 1, ("1", "2"), ORIGIN),),
    )
    material = MaterialAssignment(
        _ref("material", "1"),
        "linear_elastic",
        {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
        ("1",),
        ORIGIN,
    )
    if behavior == "truss":
        section = SectionAssignment(
            _ref("section", "1"),
            "truss_area",
            {"area": square_millimetre.quantity(100.0)},
            ("1",),
            ORIGIN,
        )
        active = ("UX", "UY") if dimension == 2 else ("UX", "UY", "UZ")
    else:
        section = SectionAssignment(
            _ref("section", "1"),
            "rectangle_2d" if dimension == 2 else "rectangle_3d",
            {"width": millimetre.quantity(20.0), "height": millimetre.quantity(30.0)},
            ("1",),
            ORIGIN,
        )
        active = (
            ("UX", "UY", "ROTZ") if dimension == 2 else ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
        )
    supports = (
        _support("fix", "dirichlet", ("1",), tuple((dof, 0.0) for dof in active), active),
        _support(
            "guide",
            "dirichlet",
            ("2",),
            tuple((dof, 0.0) for dof in active if dof != tip_dof),
            active,
        ),
        _support(
            "tip",
            "prescribed_displacement",
            ("2",),
            ((tip_dof, 0.001),),
            active,
        ),
    )
    orientations = (
        (
            OrientationAssignment(
                _ref("orientation", "1"),
                "beam_3d",
                (0.0, 0.0, 1.0),
                ("1",),
                ORIGIN,
            ),
        )
        if behavior == "beam" and dimension == 3
        else ()
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        dimension,
        nlgeom=nlgeom,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Regression", "26.3"),
        mesh,
        (),
        (material,),
        (section,),
        supports,
        (),
        analysis,
        SolverPreferences("suanPan"),
        orientations=orientations,
    )


@pytest.mark.parametrize(
    ("behavior", "dimension", "formulation"),
    [
        ("truss", 2, "truss.t2d2"),
        ("truss", 3, "truss.t3d2"),
        ("beam", 2, "beam.b21"),
        ("beam", 3, "beam.b31"),
    ],
)
def test_line_formulations_export_displacement_and_local_member_records(
    tmp_path: Path, behavior: str, dimension: int, formulation: str
) -> None:
    outcome = _run(_line_snapshot(behavior, dimension), tmp_path)
    assert outcome.compilation.manifest["cells"][0]["formulation"] == formulation
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    assert fields["U"].values["1"][0] == pytest.approx(0.0, abs=1.0e-12)
    assert fields["U"].values["2"][0] == pytest.approx(0.001, rel=1.0e-6)
    stress, strain = fields["S"], fields["E"]
    assert stress.frame == strain.frame == "member"
    assert stress.grouping == strain.grouping == "element"
    if behavior == "beam":
        assert stress.components == ("AxialForce", "MomentZ", "MomentY")[:dimension]
        assert strain.components == ("AxialStrain", "CurvatureZ", "CurvatureY")[:dimension]
        assert stress.component_units == ("N", "N m", "N m")[:dimension]
        assert strain.component_units == ("1", "1/m", "1/m")[:dimension]
        expected = 210e9 * 0.001 * 0.02 * 0.03
    else:
        assert stress.components == ("AxialStress",)
        assert stress.component_units == ("Pa",)
        expected = 210e9 * 0.001
    for node in ("1", "2"):
        assert stress.block_values[node]["1"][0] == pytest.approx(expected)
        assert strain.block_values[node]["1"][0] == pytest.approx(0.001)


@pytest.mark.parametrize(
    ("dimension", "tip_dof", "axis", "curvature", "inertia"),
    [
        (2, "UY", "Z", 0.006, 0.02 * 0.03**3 / 12),
        (3, "UY", "Z", 0.006, 0.02 * 0.03**3 / 12),
        (3, "UZ", "Y", -0.006, 0.03 * 0.02**3 / 12),
    ],
)
def test_guided_beam_bending(tmp_path, dimension, tip_dof, axis, curvature, inertia):
    # A 1 m beam with fixed end rotations has opposite end curvatures of magnitude 6δ/L².
    snapshot = _line_snapshot("beam", dimension, tip_dof=tip_dof)
    fields = _run(snapshot, tmp_path).recovered.fields
    moment_index = fields["S"].components.index(f"Moment{axis}")
    curvature_index = fields["E"].components.index(f"Curvature{axis}")
    for node, value in (("1", curvature), ("2", -curvature)):
        assert fields["E"].values[node][curvature_index] == pytest.approx(value)
        assert fields["S"].values[node][moment_index] == pytest.approx(210e9 * inertia * value)


def test_spatial_beam_nlgeom_reports_line_results(tmp_path: Path) -> None:
    outcome = _run(_line_snapshot("beam", 3, nlgeom=True), tmp_path)
    assert outcome.compilation.manifest["analysis"]["nlgeom"] is True
    assert outcome.recovered is not None
    fields = outcome.recovered.fields
    assert set(fields) == {"U", "S", "E"}
    assert fields["U"].values["2"][0] == pytest.approx(0.001, rel=1.0e-5)
    assert max(abs(value[0]) for value in fields["S"].values.values()) > 1.0e4
    assert max(abs(value[0]) for value in fields["E"].values.values()) > 1.0e-5


@pytest.mark.parametrize(
    ("displacement", "active", "inactive"),
    [(0.001, "DT", "DC"), (-0.002, "DC", "DT")],
)
def test_cdp_distinguishes_tension_and_compression(tmp_path, displacement, active, inactive):
    snapshot = _nonlinear_hexa("cdp", cdp_parameters(), nlgeom=False)
    support = replace(snapshot.supports[-1], dofs=(DofValue("UX", displacement),))
    outputs = tuple(OutputRequest(key) for key in ("U", "DT", "DC", "PEEQ"))
    snapshot = replace(
        snapshot,
        supports=(*snapshot.supports[:-1], support),
        analysis=replace(snapshot.analysis, outputs=outputs),
    )
    fields = _run(snapshot, tmp_path).recovered.fields
    for node in fields["U"].values:
        assert fields[active].values[node][0] > 0.01
        assert fields[inactive].values[node][0] == pytest.approx(0.0, abs=1e-8)
        assert fields["PEEQ"].values[node][0] > 0
