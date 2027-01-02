"""Compiler-stage tests for resolution, lowering, rendering, and manifests."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from suanpan_fem.catalog.convergers import CONVERGERS
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot
from suanpan_fem.framework.diagnostics import DiagnosticError
from suanpan_fem.framework.fields import ValueType
from suanpan_fem.framework.model import (
    AmplitudeDefinition,
    AmplitudePoint,
    AnalysisSettings,
    AuxiliaryFile,
    CellRecord,
    ConstraintCondition,
    ConstraintTerm,
    DocumentSnapshot,
    DofValue,
    FormulationAssignment,
    LoadCondition,
    MaterialAssignment,
    MeshSnapshot,
    NodalLoad,
    NodeRecord,
    OutputRequest,
    SolverPreferences,
    Vector3,
)
from suanpan_fem.framework.units import DENSITY, TIME, Quantity, megapascal

from .factories import (
    ORIGIN,
    cdp_parameters,
    element_snapshot,
    hexa8_snapshot,
    line_snapshot,
    quad4_snapshot,
    ref,
    surface_load_condition,
)


def _eigen_snapshot(
    *,
    density: float | None = 7850.0,
    num_mode: int | None = 4,
    mode_type: str = "S",
) -> DocumentSnapshot:
    base = hexa8_snapshot(outputs=())
    parameters = dict(base.materials[0].parameters)
    if density is not None:
        parameters["density"] = Quantity(density, DENSITY)
    step_parameters: dict[str, object] = {"type": mode_type}
    if num_mode is not None:
        step_parameters["num_mode"] = num_mode
    analysis = AnalysisSettings("eigen", (), 3, step_parameters=step_parameters)
    return replace(
        base,
        materials=(replace(base.materials[0], parameters=parameters),),
        analysis=analysis,
    )


def test_hexa8_compilation_is_deterministic() -> None:
    first = compile_snapshot(hexa8_snapshot(), CATALOG)
    second = compile_snapshot(hexa8_snapshot(), CATALOG)
    assert first.deck == second.deck
    assert first.fingerprint == second.fingerprint
    assert first.manifest == second.manifest
    assert not first.diagnostics


def test_hexa8_deck_contract() -> None:
    result = compile_snapshot(hexa8_snapshot(), CATALOG)
    lines = result.deck.splitlines()
    assert lines[0] == "node 1 0 0 0"
    assert "material Elastic3D 1 210000000000 0.3" in lines
    assert "element C3D8 1 1 2 3 4 5 6 7 8 1" in lines
    assert "penaltybc 1 E 1 4 5 8" in lines
    assert "step static 1" in lines
    assert "analyze" in lines
    assert "plot save results/U.vtm type U scale 0" in lines
    assert "plot save results/S.vtm type S scale 0" in lines
    assert lines[-1] == "exit"


def test_analysis_configuration_defaults() -> None:
    result = compile_snapshot(hexa8_snapshot(), CATALOG)
    lines = result.deck.splitlines()
    assert "step static 1" in lines
    assert "set fixed_step_size false" in lines
    assert "set ini_step_size 1" in lines
    assert "set min_step_size 1e-08" in lines
    assert "set max_step_size 1" in lines
    assert "set max_iteration 1000" in lines
    assert "set sparse_mat false" in lines
    assert "set band_mat true" in lines
    assert "set symm_mat false" in lines
    assert "converger RelIncreDisp 1 1e-10 20 1" in lines
    analysis = result.manifest["analysis"]
    assert analysis["kind"] == "static"
    assert analysis["step"] == "static"
    assert analysis["step_time"] == {"value": 1.0, "dimension": "s", "si": True}
    assert analysis["controls"]["min_step_size"]["value"]["dimension"] == "s"
    assert analysis["integrator"] is None


def test_analysis_configuration_controls_are_lowered() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        analysis=replace(
            base.analysis,
            step_time=Quantity(2.0, TIME),
            controls={
                "fixed_step_size": True,
                "ini_step_size": Quantity(0.25, TIME),
                "max_step_size": Quantity(0.5, TIME),
                "max_substep": 500,
                "sparse_mat": False,
                "band_mat": True,
                "converger": {"tolerance": 1.0e-8, "iteration": 15, "print_flag": 0},
            },
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert "step static 1 2" in lines
    assert "set fixed_step_size true" in lines
    assert "set ini_step_size 0.25" in lines
    assert "set max_step_size 0.5" in lines
    assert "set max_iteration 500" in lines
    assert "set sparse_mat false" in lines
    assert "set band_mat true" in lines
    assert "set symm_mat false" in lines
    assert "converger RelIncreDisp 1 1e-08 15 0" in lines
    controls = result.manifest["analysis"]["controls"]
    assert controls["ini_step_size"]["value"]["value"] == 0.25
    assert controls["converger"]["iteration"] == 15
    assert controls["band_mat"]["value"] is True


def test_analysis_configuration_rejects_invalid_ranges() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        analysis=replace(
            base.analysis,
            controls={
                "min_step_size": Quantity(1.0, TIME),
                "max_step_size": Quantity(0.5, TIME),
            },
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.control.step_range" in {item.code for item in info.value.diagnostics}


def test_analysis_configuration_rejects_unknown_control() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        analysis=replace(base.analysis, controls={"invented_control": True}),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.control.unknown" in {item.code for item in info.value.diagnostics}


def test_analysis_configuration_storage_switch_variants() -> None:
    from suanpan_fem.catalog.analysis import storage_controls

    base = hexa8_snapshot()
    cases = (
        (True, False, "set sparse_mat true", "set band_mat false", "set symm_mat false"),
        (True, True, "set sparse_mat true", "set band_mat false", "set symm_mat true"),
        (False, False, "set sparse_mat false", "set band_mat true", "set symm_mat false"),
        (False, True, "set sparse_mat false", "set band_mat true", "set symm_mat true"),
    )
    for sparse, symmetric, *expected in cases:
        snapshot = replace(
            base,
            analysis=replace(
                base.analysis,
                controls=storage_controls(sparse=sparse, symmetric=symmetric),
            ),
        )
        lines = compile_snapshot(snapshot, CATALOG).deck.splitlines()
        for line in expected:
            assert line in lines


def test_analysis_configuration_rejects_conflicting_storage_flags() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        analysis=replace(
            base.analysis,
            controls={"sparse_mat": True, "band_mat": True},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.control.storage" in {item.code for item in info.value.diagnostics}


def test_analysis_configuration_rejects_unknown_control_fields() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        analysis=replace(
            base.analysis,
            controls={"converger": {"tolerance": 1.0e-8, "invented": 3}},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.control.value" in {item.code for item in info.value.diagnostics}


def test_analysis_configuration_converger_type_variants() -> None:
    base = hexa8_snapshot()
    for key, definition in CONVERGERS.items():
        values: dict[str, object] = {"type": key, "iteration": 15, "print_flag": 0}
        if definition.has_tolerance:
            values["tolerance"] = 1.0e-8
        snapshot = replace(
            base,
            analysis=replace(base.analysis, controls={"converger": values}),
        )
        result = compile_snapshot(snapshot, CATALOG)
        expected = (
            f"converger {key} 1 1e-08 15 0"
            if definition.has_tolerance
            else f"converger {key} 1 15 0"
        )
        assert expected in result.deck.splitlines()
        manifest_control = result.manifest["analysis"]["controls"]["converger"]
        assert manifest_control["type"] == key
        assert manifest_control["iteration"] == 15
        assert manifest_control["print_flag"] == 0
        if definition.has_tolerance:
            assert manifest_control["tolerance"] == 1.0e-8
        else:
            assert "tolerance" not in manifest_control


def test_analysis_configuration_rejects_unknown_or_mismatched_converger() -> None:
    base = hexa8_snapshot()
    unknown = replace(
        base,
        analysis=replace(
            base.analysis,
            controls={"converger": {"type": "LogicAND", "iteration": 15, "print_flag": 0}},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(unknown, CATALOG)
    assert "lower.control.invalid" in {item.code for item in info.value.diagnostics}

    mismatched = replace(
        base,
        analysis=replace(
            base.analysis,
            controls={
                "converger": {
                    "type": "FixedNumber",
                    "tolerance": 1.0e-8,
                    "iteration": 15,
                    "print_flag": 0,
                }
            },
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(mismatched, CATALOG)
    assert "lower.control.value" in {item.code for item in info.value.diagnostics}


def test_eigen_compilation_emits_modal_recorder() -> None:
    result = compile_snapshot(_eigen_snapshot(), CATALOG)
    lines = result.deck.splitlines()
    assert "step frequency 1 4 S" in lines
    assert "recorder 1 hdf5 Modal U1 U2 U3" in lines
    assert "save recorder 1" in lines
    assert not any(line.startswith("plot save") for line in lines)
    assert "set sparse_mat false" in lines
    assert "set band_mat true" in lines
    assert "set symm_mat false" in lines

    manifest = result.manifest
    analysis = manifest["analysis"]
    assert analysis["kind"] == "eigen"
    assert analysis["step"] == "frequency"
    assert analysis["step_parameters"] == {"num_mode": 4, "type": "S"}
    assert analysis["modal"]["relative_path"] == "R1-Modal.h5"
    assert manifest["artifacts"]["expected"] == ["R1-Modal.h5"]
    assert result.compiled.modal is not None
    assert result.compiled.modal.num_modes == 4
    assert result.compiled.modal.eigen_type == "S"
    assert result.compiled.modal.dofs == ("U1", "U2", "U3")


def test_eigen_compilation_accepts_largest_magnitude_target() -> None:
    result = compile_snapshot(_eigen_snapshot(mode_type="L"), CATALOG)
    assert "step frequency 1 4 L" in result.deck.splitlines()


def test_eigen_requires_a_mode_count() -> None:
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(_eigen_snapshot(num_mode=None), CATALOG)
    assert "lower.analysis.step_parameter" in {item.code for item in info.value.diagnostics}


def test_eigen_rejects_an_unknown_mode_type() -> None:
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(_eigen_snapshot(mode_type="X"), CATALOG)
    assert "lower.analysis.step_parameter" in {item.code for item in info.value.diagnostics}


def test_eigen_requires_a_positive_density() -> None:
    for density in (None, 0.0, -1.0):
        with pytest.raises(DiagnosticError) as info:
            compile_snapshot(_eigen_snapshot(density=density), CATALOG)
        codes = {item.code for item in info.value.diagnostics}
        assert "validate.eigen.density" in codes


def _dynamic_snapshot(
    *,
    integrator: str | None = None,
    integrator_parameters: dict[str, object] | None = None,
    density: float | None = 7850.0,
) -> DocumentSnapshot:
    base = hexa8_snapshot(outputs=("U", "S"))
    parameters = dict(base.materials[0].parameters)
    if density is not None:
        parameters["density"] = Quantity(density, DENSITY)
    analysis = AnalysisSettings(
        "dynamic",
        base.analysis.outputs,
        3,
        step_time=Quantity(2.0, TIME),
        integrator=integrator,
        integrator_parameters=integrator_parameters or {},
    )
    return replace(
        base,
        materials=(replace(base.materials[0], parameters=parameters),),
        analysis=analysis,
    )


def test_dynamic_compilation_emits_step_and_default_newmark_integrator() -> None:
    result = compile_snapshot(_dynamic_snapshot(), CATALOG)
    lines = result.deck.splitlines()
    assert "step dynamic 1 2" in lines
    assert "integrator Newmark 1" in lines
    assert lines.index("step dynamic 1 2") < lines.index("integrator Newmark 1")
    assert lines.index("integrator Newmark 1") < lines.index("analyze")
    assert lines.index("analyze") < lines.index("exit")
    integrator = result.manifest["analysis"]["integrator"]
    assert integrator["key"] == "newmark"
    assert integrator["type"] == "Newmark"
    assert integrator["tag"] == 1
    assert integrator["parameters"] == {"alpha": 0.25, "beta": 0.5}
    assert result.compiled.integrator is not None
    assert result.compiled.integrator.solver_token == "Newmark"


def test_dynamic_newmark_parameters_are_emitted_together_when_nondefault() -> None:
    result = compile_snapshot(
        _dynamic_snapshot(integrator="newmark", integrator_parameters={"alpha": 0.3}),
        CATALOG,
    )
    assert "integrator Newmark 1 0.3 0.5" in result.deck.splitlines()
    assert result.manifest["analysis"]["integrator"]["parameters"] == {
        "alpha": 0.3,
        "beta": 0.5,
    }


@pytest.mark.parametrize(
    ("key", "line"),
    [
        ("gssss_u0", "integrator GSSSSU0 1 0.5 0.6 0.9"),
        ("gssss_v0", "integrator GSSSSV0 1 0.5 0.6 0.9"),
    ],
)
def test_gssss_compilation_emits_three_parameters(key: str, line: str) -> None:
    result = compile_snapshot(
        _dynamic_snapshot(
            integrator=key,
            integrator_parameters={"r1": 0.5, "r2": 0.6, "r3": 0.9},
        ),
        CATALOG,
    )
    assert line in result.deck.splitlines()
    assert result.manifest["analysis"]["integrator"]["parameters"] == {
        "r1": 0.5,
        "r2": 0.6,
        "r3": 0.9,
    }


def test_gssss_optimal_uses_default_radius() -> None:
    result = compile_snapshot(_dynamic_snapshot(integrator="gssss_optimal"), CATALOG)
    assert "integrator GSSSSOptimal 1" in result.deck.splitlines()
    assert result.manifest["analysis"]["integrator"]["parameters"] == {"radius": 0.5}


def test_dynamic_integrator_requires_parameters_and_valid_ranges() -> None:
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(_dynamic_snapshot(integrator="gssss_u0"), CATALOG)
    assert "lower.integrator.parameter" in {item.code for item in info.value.diagnostics}

    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(
            _dynamic_snapshot(
                integrator="gssss_u0",
                integrator_parameters={"r1": -0.1, "r2": 0.5, "r3": 0.9},
            ),
            CATALOG,
        )
    assert "lower.integrator.value" in {item.code for item in info.value.diagnostics}


def test_dynamic_rejects_unknown_integrator_and_static_rejects_integrator() -> None:
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(_dynamic_snapshot(integrator="invented"), CATALOG)
    assert "lower.integrator.unknown" in {item.code for item in info.value.diagnostics}

    static = hexa8_snapshot()
    snapshot = replace(
        static,
        analysis=replace(static.analysis, integrator="newmark"),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.integrator.unsupported" in {item.code for item in info.value.diagnostics}


def test_dynamic_requires_positive_mass_density() -> None:
    for density in (None, 0.0, -1.0):
        with pytest.raises(DiagnosticError) as info:
            compile_snapshot(_dynamic_snapshot(density=density), CATALOG)
        assert "validate.dynamic.density" in {item.code for item in info.value.diagnostics}


def test_manifest_records_mapping_and_identity() -> None:
    result = compile_snapshot(hexa8_snapshot(), CATALOG)
    manifest = result.manifest
    assert manifest["manifest_schema_version"] == 1
    assert manifest["source_mesh"]["nodes"] == 8
    assert manifest["source_mesh"]["cells"] == 1
    assert manifest["source_mesh"]["fingerprint"] == result.fingerprint
    assert [node["tag"] for node in manifest["nodes"]] == list(range(1, 9))
    assert manifest["cells"][0]["connectivity"] == list(range(1, 9))
    assert manifest["cells"][0]["formulation"] == "solid.c3d8"
    assert manifest["materials"][0]["tag"] == 1
    assert manifest["materials"][0]["id"] == manifest["cells"][0]["material"]
    assert manifest["artifacts"]["expected"] == ["results/U.vtm", "results/S.vtm"]
    assert manifest["outputs"][1]["source_component_indices"] == [0, 1, 2, 3, 5, 4]
    # The manifest must be JSON serializable and free of host objects.
    assert json.loads(json.dumps(manifest)) == manifest


def test_quad4_uses_default_section_and_plane_stress_wrapper() -> None:
    result = compile_snapshot(
        quad4_snapshot(outputs=("U",), with_section=False, plane_type=None), CATALOG
    )
    codes = {diagnostic.code for diagnostic in result.diagnostics}
    assert "resolve.section.default" in codes
    lines = result.deck.splitlines()
    assert "material Elastic3D 1 210000000000 0.3" in lines
    assert "material PlaneStress 2 1" in lines
    assert "element CP4 1 1 2 3 4 2 0.001" in lines
    material = result.manifest["materials"][0]
    assert material["tag"] == 2
    assert material["model_tag"] == 1
    assert material["model_command"] == "material.elastic3d"
    assert material["wrapper"] == "material.plane_stress"


def test_quad4_uses_explicit_section_thickness() -> None:
    result = compile_snapshot(quad4_snapshot(outputs=("U",)), CATALOG)
    assert "resolve.section.default" not in {item.code for item in result.diagnostics}
    assert "element CP4 1 1 2 3 4 2 0.002" in result.deck.splitlines()


def test_quad4_plane_strain_uses_plane_strain_wrapper() -> None:
    result = compile_snapshot(quad4_snapshot(outputs=("U",), plane_type=1), CATALOG)
    lines = result.deck.splitlines()
    assert "material Elastic3D 1 210000000000 0.3" in lines
    assert "material PlaneStrain 2 1" in lines
    assert "element CP4 1 1 2 3 4 2 0.002" in lines
    assert result.manifest["materials"][0]["wrapper"] == "material.plane_strain"


def _with_material(
    snapshot: DocumentSnapshot,
    law_key: str,
    parameters: dict[str, object],
) -> DocumentSnapshot:
    return replace(
        snapshot,
        materials=(replace(snapshot.materials[0], law_key=law_key, parameters=parameters),),
    )


def _bilinear_parameters(**overrides: object) -> dict[str, object]:
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(210_000.0),
        "poissons_ratio": 0.3,
        "yield_stress": megapascal.quantity(250.0),
    }
    parameters.update(overrides)
    return parameters


def test_cdp_lowers_to_deck_command_and_manifest() -> None:
    snapshot = _with_material(
        hexa8_snapshot(),
        "cdp",
        cdp_parameters(density=Quantity(2400.0, DENSITY)),
    )
    result = compile_snapshot(snapshot, CATALOG)
    expected = (
        "material CDP 1 32800000000 0.2 3000000 38400000 8000 800000 "
        "0.5 4 0.6 0.9 0.2 1.16 0.2 2400"
    )
    assert expected in result.deck.splitlines()
    manifest = result.manifest["materials"][0]
    assert manifest["law"] == "cdp"
    assert manifest["model_command"] == "material.cdp"
    assert manifest["parameters"]["crack_stress"]["dimension"] == "Pa"
    assert manifest["parameters"]["density"]["dimension"] == "kg/m^3"
    assert result.manifest["analysis"]["nlgeom"] is False


def test_cdp_uses_plane_wrapper_for_membranes() -> None:
    snapshot = _with_material(
        quad4_snapshot(outputs=("U", "S")),
        "cdp",
        cdp_parameters(plane_type=1),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert (
        "material CDP 1 32800000000 0.2 3000000 38400000 8000 800000 0.5 4 0.6 0.9 0.2 1.16 0.2"
        in lines
    )
    assert "material PlaneStrain 2 1" in lines
    material = result.manifest["materials"][0]
    assert material["tag"] == 2
    assert material["model_tag"] == 1
    assert material["wrapper"] == "material.plane_strain"


def test_cdp_rejects_invalid_parameters() -> None:
    snapshot = _with_material(hexa8_snapshot(), "cdp", cdp_parameters(biaxial_ratio=0.8))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.material.invalid" in {item.code for item in info.value.diagnostics}


def test_bilinear_j2_lowering_uses_model_defaults_for_positional_gaps() -> None:
    snapshot = _with_material(hexa8_snapshot(), "bilinear_j2", _bilinear_parameters())
    result = compile_snapshot(snapshot, CATALOG)
    assert "material BilinearJ2 1 210000000000 0.3 250000000" in result.deck.splitlines()

    snapshot = _with_material(hexa8_snapshot(), "bilinear_j2", _bilinear_parameters(beta=0.25))
    result = compile_snapshot(snapshot, CATALOG)
    assert "material BilinearJ2 1 210000000000 0.3 250000000 0 0.25" in result.deck.splitlines()


def test_bilinear_j2_renders_hardening_beta_and_density() -> None:
    parameters = _bilinear_parameters(
        hardening_ratio=0.01, beta=0.0, density=Quantity(7850.0, DENSITY)
    )
    snapshot = _with_material(hexa8_snapshot(), "bilinear_j2", parameters)
    result = compile_snapshot(snapshot, CATALOG)
    assert (
        "material BilinearJ2 1 210000000000 0.3 250000000 0.01 0 7850" in result.deck.splitlines()
    )
    manifest = result.manifest["materials"][0]
    assert manifest["law"] == "bilinear_j2"
    assert manifest["parameters"]["hardening_ratio"] == 0.01
    assert manifest["parameters"]["density"]["dimension"] == "kg/m^3"


def test_nonlinear_material_rejects_one_dimensional_realization() -> None:
    snapshot = line_snapshot()
    snapshot = _with_material(snapshot, "bilinear_j2", _bilinear_parameters())
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.material.realization" in {item.code for item in info.value.diagnostics}


def test_bilinear_j2_uses_plane_wrapper_for_membranes() -> None:
    snapshot = _with_material(
        quad4_snapshot(outputs=("U", "S")),
        "bilinear_j2",
        _bilinear_parameters(plane_type=0),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert "material BilinearJ2 1 210000000000 0.3 250000000" in lines
    assert "material PlaneStress 2 1" in lines
    material = result.manifest["materials"][0]
    assert material["tag"] == 2
    assert material["model_tag"] == 1
    assert material["wrapper"] == "material.plane_stress"


def test_hyperelastic_materials_require_nlgeom() -> None:
    snapshot = _with_material(
        hexa8_snapshot(),
        "blatz_ko",
        {"young_modulus": megapascal.quantity(10.0), "poissons_ratio": 0.45},
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "validate.material.nlgeom" in {item.code for item in info.value.diagnostics}


def test_hyperelastic_materials_lower_to_deck_commands() -> None:
    base = replace(
        hexa8_snapshot(),
        analysis=replace(hexa8_snapshot().analysis, nlgeom=True),
    )
    cases = (
        (
            "blatz_ko",
            {"young_modulus": megapascal.quantity(10.0), "poissons_ratio": 0.45},
            "material BlatzKo 1 10000000 0.45",
        ),
        (
            "mooney_rivlin",
            {
                "bulk_modulus": megapascal.quantity(200.0),
                "a10": megapascal.quantity(1.0),
                "a01": megapascal.quantity(0.5),
            },
            "material MooneyRivlin 1 200000000 1000000 500000",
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
            "material Yeoh 1 1000000 -200000 20000 100000000 50000000 33333333.333333336",
        ),
    )
    for law, parameters, expected in cases:
        result = compile_snapshot(_with_material(base, law, parameters), CATALOG)
        lines = result.deck.splitlines()
        assert expected in lines
        assert "element C3D8 1 1 2 3 4 5 6 7 8 1 G true" in lines
        assert result.manifest["materials"][0]["law"] == law
        assert result.manifest["analysis"]["nlgeom"] is True


def test_yeoh_requires_equal_length_constant_lists() -> None:
    snapshot = _with_material(
        replace(hexa8_snapshot(), analysis=replace(hexa8_snapshot().analysis, nlgeom=True)),
        "yeoh",
        {
            "a0": (megapascal.quantity(1.0), megapascal.quantity(-0.2)),
            "a1": (megapascal.quantity(100.0),),
        },
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.material.invalid" in {item.code for item in info.value.diagnostics}


def test_yeoh_requires_positive_volumetric_constants() -> None:
    snapshot = _with_material(
        replace(hexa8_snapshot(), analysis=replace(hexa8_snapshot().analysis, nlgeom=True)),
        "yeoh",
        {
            "a0": (megapascal.quantity(1.0),),
            "a1": (megapascal.quantity(-100.0),),
        },
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.material.invalid" in {item.code for item in info.value.diagnostics}


def test_bilinear_j2_requires_yield_stress() -> None:
    snapshot = _with_material(
        hexa8_snapshot(),
        "bilinear_j2",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
        },
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.material.invalid" in {item.code for item in info.value.diagnostics}


def test_hyperelastic_material_wraps_2d_model() -> None:
    snapshot = _with_material(
        replace(
            quad4_snapshot(outputs=("U", "S")),
            analysis=replace(quad4_snapshot().analysis, nlgeom=True),
        ),
        "mooney_rivlin",
        {
            "bulk_modulus": megapascal.quantity(200.0),
            "a10": megapascal.quantity(1.0),
            "a01": megapascal.quantity(0.5),
            "plane_type": 1,
        },
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert "material MooneyRivlin 1 200000000 1000000 500000" in lines
    assert "material PlaneStrain 2 1" in lines
    assert result.manifest["materials"][0]["wrapper"] == "material.plane_strain"


_ELEMENT_CASES = (
    ("tria3", 2, None, ("U", "S", "E"), "element CP3 1 1 2 3 2 0.01"),
    ("tria3", 3, None, ("U", "S", "E"), "element DKTS3 1 1 2 3 2 0.01"),
    ("tria6", 2, None, ("U", "S", "E"), "element CP6 1 1 2 3 4 5 6 2 0.01"),
    ("quad4", 2, None, ("U", "S", "E"), "element CP4 1 1 2 3 4 2 0.01"),
    ("quad4", 3, None, ("U", "S", "E"), "element S4 1 1 2 3 4 2 0.01"),
    (
        "quad4",
        3,
        "shell.sgcms",
        ("U", "S", "E"),
        "element SGCMS 1 1 2 3 4 2 0.01",
    ),
    ("quad8", 2, None, ("U", "S", "E"), "element CP8 1 1 2 3 4 5 6 7 8 2 0.01"),
    ("tetra4", 3, None, ("U", "S", "E"), "element C3D4 1 1 2 3 4 1"),
    ("hexa8", 3, None, ("U", "S", "E"), "element C3D8 1 1 2 3 4 5 6 7 8 1"),
    (
        "hexa20",
        3,
        None,
        ("U", "S", "E"),
        "element C3D20 1 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 1",
    ),
)


@pytest.mark.parametrize(
    ("topology", "dimension", "formulation", "outputs", "expected_line"),
    _ELEMENT_CASES,
)
def test_element_decks_omit_optional_defaults_when_nlgeom_is_off(
    topology: str,
    dimension: int,
    formulation: str | None,
    outputs: tuple[str, ...],
    expected_line: str,
) -> None:
    snapshot = element_snapshot(
        topology,
        analysis_dimension=dimension,
        formulation_key=formulation,
        outputs=outputs,
        plane_type=0 if dimension == 2 else None,
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert expected_line in lines
    assert result.manifest["analysis"]["nlgeom"] is False
    element_line = next(line for line in lines if line.startswith("element "))
    assert "true" not in element_line


_NLGEOM_SUFFIXES = {
    "tria3:2": " true",
    "tria3:3": " 3 true",
    "tria6:2": " true",
    "quad4:2": " false true",
    "quad4:3": " true",
    "quad8:2": " false true",
    "tetra4:3": " true",
    "hexa8:3": " G true",
    "hexa20:3": " false true",
}


@pytest.mark.parametrize(
    ("topology", "dimension", "formulation", "outputs", "expected_line"),
    _ELEMENT_CASES,
)
def test_element_decks_materialize_intervening_defaults_for_nlgeom(
    topology: str,
    dimension: int,
    formulation: str | None,
    outputs: tuple[str, ...],
    expected_line: str,
) -> None:
    snapshot = element_snapshot(
        topology,
        analysis_dimension=dimension,
        formulation_key=formulation,
        outputs=outputs,
        nlgeom=True,
        plane_type=0 if dimension == 2 else None,
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    suffix_key = f"{topology}:{dimension}"
    suffix = " true" if formulation == "shell.sgcms" else _NLGEOM_SUFFIXES[suffix_key]
    assert f"{expected_line}{suffix}" in lines
    assert result.manifest["analysis"]["nlgeom"] is True


_LINEAR_ONLY_MEMBRANE_CASES = (
    ("tria3", "membrane.allman", {}, "element Allman 1 1 2 3 2 0.01"),
    ("quad4", "membrane.gcmq", {}, "element GCMQ 1 1 2 3 4 2 0.01"),
    (
        "quad4",
        "membrane.gcmq",
        {"simplified": True},
        "element SGCMQI 1 1 2 3 4 2 0.01",
    ),
    ("quad4", "membrane.gq12", {}, "element GQ12 1 1 2 3 4 2 0.01"),
    ("quad4", "membrane.ps", {}, "element PS 1 1 2 3 4 2 0.01"),
    ("quad4", "membrane.qe2", {}, "element QE2 1 1 2 3 4 2 0.01"),
)


def test_cp8_reduced_integration_override_is_emitted() -> None:
    snapshot = element_snapshot("quad8", analysis_dimension=2, plane_type=0)
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"membrane.cp8": {"reduced_scheme": True}},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert "element CP8 1 1 2 3 4 5 6 7 8 2 0.01 true" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {
        "membrane.cp8": {"reduced_scheme": True}
    }


def test_c3d20_reduced_integration_override_is_emitted() -> None:
    snapshot = element_snapshot("hexa20", formulation_key="solid.c3d20")
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"solid.c3d20": {"reduced_scheme": True}},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert (
        "element C3D20 1 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 1 true"
        in result.deck.splitlines()
    )
    assert result.manifest["analysis"]["element_parameters"] == {
        "solid.c3d20": {"reduced_scheme": True}
    }


def test_c3d8_integration_scheme_override_is_emitted() -> None:
    snapshot = hexa8_snapshot(outputs=("U", "S", "E"))
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"solid.c3d8": {"reduced_scheme": "R", "penalty": 2.0}},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert "element C3D8 1 1 2 3 4 5 6 7 8 1 R false 2" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {
        "solid.c3d8": {"penalty": 2.0, "reduced_scheme": "R"}
    }


def test_c3d8_rejects_unknown_integration_scheme() -> None:
    snapshot = hexa8_snapshot(outputs=("U", "S", "E"))
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"solid.c3d8": {"reduced_scheme": "X"}},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.element_parameters.value" in {item.code for item in info.value.diagnostics}


@pytest.mark.parametrize(
    ("topology", "formulation", "parameters", "expected_line"),
    _LINEAR_ONLY_MEMBRANE_CASES,
)
def test_linear_only_membrane_decks_omit_nlgeom(
    topology: str, formulation: str, parameters: dict[str, object], expected_line: str
) -> None:
    snapshot = element_snapshot(
        topology,
        analysis_dimension=2,
        formulation_key=formulation,
        outputs=("U", "S", "E"),
        plane_type=0,
    )
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={formulation: parameters} if parameters else {},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert expected_line in lines
    command = CATALOG.formulation(formulation).command_for_parameters(parameters)
    assert command is not None
    assert "nlgeom" not in command.field_names
    element_line = next(line for line in lines if line.startswith("element "))
    assert "true" not in element_line


@pytest.mark.parametrize(
    ("topology", "formulation", "parameters"),
    tuple(
        (topology, formulation, parameters)
        for topology, formulation, parameters, _ in _LINEAR_ONLY_MEMBRANE_CASES
    ),
)
def test_linear_only_membranes_reject_nlgeom(
    topology: str, formulation: str, parameters: dict[str, object]
) -> None:
    snapshot = element_snapshot(
        topology,
        analysis_dimension=2,
        formulation_key=formulation,
        outputs=("U", "S", "E"),
        nlgeom=True,
        plane_type=0,
    )
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={formulation: parameters} if parameters else {},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "validate.formulation.nlgeom" in {item.code for item in info.value.diagnostics}


def test_element_parameters_override_optional_element_fields() -> None:
    snapshot = quad4_snapshot(outputs=("U", "S", "E"))
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={
                "membrane.cp4": {"reduced_scheme": True, "penalty": 2.5},
            },
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert "element CP4 1 1 2 3 4 2 0.002 true false 2.5" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {
        "membrane.cp4": {"penalty": 2.5, "reduced_scheme": True}
    }


@pytest.mark.parametrize(
    ("parameters", "code"),
    [
        ({"membrane.missing": {"penalty": 2.0}}, "resolve.element_parameters.unknown"),
        ({"membrane.cp4": {"missing": True}}, "resolve.element_parameters.field"),
        ({"membrane.cp4": {"penalty": "large"}}, "resolve.element_parameters.value"),
        ({"membrane.cp4": {"reduced_scheme": 1}}, "resolve.element_parameters.value"),
        ({"membrane.gcmq": {"int_scheme": "X"}}, "resolve.element_parameters.value"),
    ],
)
def test_invalid_element_parameters_are_diagnosed(parameters, code: str) -> None:
    snapshot = quad4_snapshot(outputs=("U", "S", "E"))
    snapshot = replace(
        snapshot,
        analysis=replace(snapshot.analysis, element_parameters=parameters),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert code in {item.code for item in info.value.diagnostics}


def test_gcmq_display_token_and_simplified_selector_defaults() -> None:
    formulation = CATALOG.formulation("membrane.gcmq")
    assert formulation.solver_token == "GCMQ"
    simplified = formulation.selector_field
    assert simplified is not None
    assert (simplified.key, simplified.default, simplified.value_type) == (
        "simplified",
        False,
        ValueType.FLAG,
    )
    default_command = formulation.command_for_parameters({})
    assert default_command is not None
    assert default_command.tokens[-1] == "GCMQ"
    assert default_command.field("int_scheme").default == "G"
    simplified_command = formulation.command_for_parameters({"simplified": True})
    assert simplified_command is not None
    assert simplified_command.tokens[-1] == "SGCMQI"
    assert simplified_command.field("objective_length").default == -1.0
    assert formulation.selector_values({}) == (False, "G")
    assert formulation.selector_values({"simplified": True}) == (True, "I")
    int_scheme = formulation.variant_fields[1]
    assert int_scheme.default == "G"
    assert int_scheme.choices == ("I", "G", "L")


def test_gcmq_integration_scheme_default_is_gauss() -> None:
    formulation = CATALOG.formulation("membrane.gcmq")
    command = formulation.command_for_parameters({})
    assert command is not None
    assert command.tokens[-1] == "GCMQ"
    assert command.field("int_scheme").default == "G"
    assert command.field("int_scheme").choices == ("I", "G", "L")


def test_gcmq_integration_scheme_override_is_emitted_as_plain_token_argument() -> None:
    snapshot = element_snapshot("quad4", formulation_key="membrane.gcmq")
    parameters = {"int_scheme": "I"}
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"membrane.gcmq": parameters},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert "element GCMQ 1 1 2 3 4 2 0.01 I" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {"membrane.gcmq": parameters}


def test_gcmq_rejects_unknown_integration_scheme() -> None:
    snapshot = quad4_snapshot(outputs=("U", "S", "E"))
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"membrane.gcmq": {"int_scheme": "X"}},
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "resolve.element_parameters.value" in {item.code for item in info.value.diagnostics}


def test_simplified_gcmq_objective_length_default_is_automatic() -> None:
    command = CATALOG.formulation("membrane.gcmq").command_for_parameters({"simplified": True})
    assert command is not None
    assert command.field("objective_length").default == -1.0


def test_gcmq_declares_token_selected_integration_schemes() -> None:
    formulation = CATALOG.formulation("membrane.gcmq")
    selectors = formulation.variant_fields
    assert [(selector.key, selector.default, selector.choices) for selector in selectors] == [
        ("simplified", False, ()),
        ("int_scheme", "G", ("I", "G", "L")),
    ]
    assert {
        choice: variant.tokens[-1]
        for choice, variant in formulation.command_variants.items()
        if choice[0]
    } == {
        (True, "I"): "SGCMQI",
        (True, "G"): "SGCMQG",
        (True, "L"): "SGCMQL",
    }
    assert {
        variant.tokens[-1] for key, variant in formulation.command_variants.items() if not key[0]
    } == {"GCMQ"}
    assert tuple(field.key for field in formulation.option_fields) == (
        "simplified",
        "int_scheme",
        "objective_length",
    )


@pytest.mark.parametrize(
    ("scheme", "token"),
    [("I", "SGCMQI"), ("G", "SGCMQG"), ("L", "SGCMQL")],
)
def test_simplified_gcmq_scheme_selects_token_variant(scheme: str, token: str) -> None:
    snapshot = element_snapshot("quad4", formulation_key="membrane.gcmq")
    parameters = {"simplified": True, "int_scheme": scheme, "objective_length": 0.5}
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"membrane.gcmq": parameters},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert f"element {token} 1 1 2 3 4 2 0.01 0.5" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {"membrane.gcmq": parameters}


@pytest.mark.parametrize(
    ("scheme", "token"),
    [("I", "GCMQI"), ("G", "GCMQG"), ("L", "GCMQL")],
)
def test_gcmq_objective_length_selects_suffixed_token_variant(scheme: str, token: str) -> None:
    snapshot = element_snapshot("quad4", formulation_key="membrane.gcmq")
    parameters = {"int_scheme": scheme, "objective_length": 0.5}
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"membrane.gcmq": parameters},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert f"element {token} 1 1 2 3 4 2 0.01 0.5" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {"membrane.gcmq": parameters}


def test_dkts3_num_ip_option_is_emitted() -> None:
    snapshot = element_snapshot("tria3", analysis_dimension=3, nlgeom=True)
    snapshot = replace(
        snapshot,
        analysis=replace(
            snapshot.analysis,
            element_parameters={"shell.dkts3": {"num_ip": 5}},
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    assert "element DKTS3 1 1 2 3 2 0.01 5 true" in result.deck.splitlines()
    assert result.manifest["analysis"]["element_parameters"] == {"shell.dkts3": {"num_ip": 5}}


def test_shell_uses_plane_stress_wrapper_by_default() -> None:
    result = compile_snapshot(element_snapshot("quad4", analysis_dimension=3), CATALOG)
    lines = result.deck.splitlines()
    assert "material Elastic3D 1 210000000000 0.3" in lines
    assert "material PlaneStress 2 1" in lines
    assert result.manifest["cells"][0]["formulation"] == "shell.s4"
    assert result.manifest["materials"][0]["dimension"] == 2
    assert result.manifest["materials"][0]["wrapper"] == "material.plane_stress"


def test_truss_uses_elastic1d_and_area_field() -> None:
    result = compile_snapshot(line_snapshot(behavior="truss", analysis_dimension=3), CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert "material Elastic1D 1 210000000000" in lines
    element = next(line for line in lines if line.startswith("element "))
    assert element.startswith("element T3D2 1 1 2 1 ")
    assert "PlaneStress" not in result.deck
    material = result.manifest["materials"][0]
    assert material["dimension"] == 1
    assert material["model_command"] == "material.elastic1d"


def test_planar_truss_uses_t2d2() -> None:
    result = compile_snapshot(line_snapshot(behavior="truss", analysis_dimension=2), CATALOG)
    assert not result.diagnostics
    element = next(line for line in result.deck.splitlines() if line.startswith("element "))
    assert element.startswith("element T2D2 1 1 2 1 ")


def test_planar_beam_emits_section_command_without_orientation() -> None:
    result = compile_snapshot(line_snapshot(behavior="beam", analysis_dimension=2), CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert "material Elastic1D 1 210000000000" in lines
    assert "section Rectangle2D 1 0.02 0.03 1 6 0" in lines
    assert "element B21 1 1 2 1" in lines
    assert not any(line.startswith("orientation ") for line in lines)
    section = result.manifest["sections"][0]
    assert section["command"] == "section.rectangle2d"
    assert section["material"] == result.manifest["cells"][0]["material"]


def test_spatial_beam_emits_orientation_and_section() -> None:
    result = compile_snapshot(line_snapshot(behavior="beam", analysis_dimension=3), CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert "section Rectangle3D 1 0.02 0.03 1 6 0 0" in lines
    assert "orientation B3DL 1 0 0 1" in lines
    assert "element B31 1 1 2 1 1" in lines
    orientation = result.manifest["orientations"][0]
    assert orientation["family"] == "beam_3d"
    assert orientation["vector"] == [0.0, 0.0, 1.0]
    assert result.manifest["cells"][0]["orientation"] == orientation["id"]


def test_truss_element_options_are_emitted() -> None:
    cases = (
        (
            2,
            "truss.t2d2",
            {"update_area": True, "log_strain": True, "rigidity": 12.5},
            "element T2D2 1 1 2 1 9.999999999999999e-05 true true true 12.5",
        ),
        (
            3,
            "truss.t3d2",
            {"update_area": True, "log_strain": True},
            "element T3D2 1 1 2 1 9.999999999999999e-05 true true true",
        ),
    )
    for dimension, formulation, parameters, expected in cases:
        snapshot = line_snapshot(behavior="truss", analysis_dimension=dimension, nlgeom=True)
        snapshot = replace(
            snapshot,
            analysis=replace(
                snapshot.analysis,
                element_parameters={formulation: parameters},
            ),
        )
        result = compile_snapshot(snapshot, CATALOG)
        assert not result.diagnostics
        assert expected in result.deck.splitlines()
        assert result.manifest["analysis"]["element_parameters"] == {formulation: parameters}
        assert result.manifest["analysis"]["nlgeom"] is True


@pytest.mark.parametrize(
    ("dimension", "section_key", "element_parameters", "section_line", "element_line"),
    [
        (
            2,
            "rectangle_2d",
            None,
            "section Rectangle2D 1 0.02 0.03 1 4 0",
            "element B21 1 1 2 1",
        ),
        (
            2,
            "rectangle_2d",
            {"int_pt": 8},
            "section Rectangle2D 1 0.02 0.03 1 4 0",
            "element B21 1 1 2 1 8",
        ),
        (
            3,
            "rectangle_3d",
            {"int_pt": 8},
            "section Rectangle3D 1 0.02 0.03 1 4 0 0",
            "element B31 1 1 2 1 1 8",
        ),
    ],
)
def test_beam_section_and_element_integration_points_are_independent(
    dimension: int,
    section_key: str,
    element_parameters: dict[str, object] | None,
    section_line: str,
    element_line: str,
) -> None:
    snapshot = line_snapshot(
        behavior="beam",
        analysis_dimension=dimension,
        section_key=section_key,
    )
    section = snapshot.sections[0]
    snapshot = replace(
        snapshot,
        sections=(replace(section, parameters={**section.parameters, "int_pt": 4}),),
        analysis=replace(
            snapshot.analysis,
            element_parameters=(
                {f"beam.b{dimension}1": element_parameters} if element_parameters else {}
            ),
        ),
    )
    result = compile_snapshot(snapshot, CATALOG)
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert section_line in lines
    assert element_line in lines


def test_spatial_beam_nlgeom_uses_nonlinear_orientation_and_flag() -> None:
    result = compile_snapshot(
        line_snapshot(behavior="beam", analysis_dimension=3, nlgeom=True), CATALOG
    )
    assert not result.diagnostics
    lines = result.deck.splitlines()
    assert "orientation B3DC 1 0 0 1" in lines
    assert "element B31 1 1 2 1 1 6 true" in lines


def test_spatial_beam_without_orientation_is_an_error() -> None:
    snapshot = line_snapshot(behavior="beam", analysis_dimension=3, with_orientation=False)
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    codes = {diagnostic.code for diagnostic in info.value.diagnostics}
    assert "resolve.orientation.missing" in codes


def test_truss_ignores_beam_orientation_assignment() -> None:
    from suanpan_fem.framework.model import OrientationAssignment

    snapshot = line_snapshot(behavior="truss", analysis_dimension=3)
    with_orientation = DocumentSnapshot(
        snapshot.document,
        snapshot.mesh,
        snapshot.formulations,
        snapshot.materials,
        snapshot.sections,
        snapshot.supports,
        snapshot.loads,
        snapshot.analysis,
        snapshot.solver,
        snapshot.members,
        (
            OrientationAssignment(
                ref("orientation", "extra"),
                "beam_3d",
                (0.0, 0.0, 1.0),
                ("1",),
                ORIGIN,
            ),
        ),
    )
    result = compile_snapshot(with_orientation, CATALOG)
    assert "resolve.orientation.ignored" in {item.code for item in result.diagnostics}
    assert not any(line.startswith("orientation ") for line in result.deck.splitlines())


def test_missing_material_is_an_error() -> None:
    snapshot = hexa8_snapshot(material_cells=("missing",))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    codes = {diagnostic.code for diagnostic in info.value.diagnostics}
    assert "resolve.material.missing" in codes


def test_unknown_output_is_an_error() -> None:
    snapshot = hexa8_snapshot(outputs=("Q",))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert any(diagnostic.code == "resolve.output.unknown" for diagnostic in info.value.diagnostics)


def test_unsupported_output_for_formulation_is_an_error() -> None:
    snapshot = element_snapshot("quad4", analysis_dimension=3, outputs=("SP",))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert any(
        diagnostic.code == "resolve.output.unsupported" for diagnostic in info.value.diagnostics
    )


def test_prescribed_displacement_lowering() -> None:
    from suanpan_fem.framework.model import DofValue, SupportCondition

    snapshot = hexa8_snapshot()
    prescribed = SupportCondition(
        ref("support", "disp"),
        "prescribed_displacement",
        ("2",),
        (DofValue("UZ", -0.001),),
        ORIGIN,
        ("UX", "UY", "UZ"),
    )
    snapshot = _replace_supports(snapshot, (prescribed, *snapshot.supports))
    result = compile_snapshot(snapshot, CATALOG)
    assert any(
        line.startswith("displacement ") and " -0.001 3 2" in line
        for line in result.deck.splitlines()
    )


def test_fixed_and_prescribed_conflict_is_an_error() -> None:
    from suanpan_fem.framework.model import DofValue, SupportCondition

    snapshot = hexa8_snapshot()
    prescribed = SupportCondition(
        ref("support", "disp"),
        "prescribed_displacement",
        ("1",),
        (DofValue("UX", 0.001),),
        ORIGIN,
        ("UX", "UY", "UZ"),
    )
    snapshot = _replace_supports(snapshot, (prescribed, *snapshot.supports))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.support.conflict" in {item.code for item in info.value.diagnostics}


def test_conflicting_prescribed_values_are_an_error() -> None:
    from suanpan_fem.framework.model import DofValue, SupportCondition

    snapshot = hexa8_snapshot(with_support=False)
    first = SupportCondition(
        ref("support", "disp1"),
        "prescribed_displacement",
        ("2",),
        (DofValue("UX", 0.001),),
        ORIGIN,
        ("UX", "UY", "UZ"),
    )
    second = SupportCondition(
        ref("support", "disp2"),
        "prescribed_displacement",
        ("2",),
        (DofValue("UX", 0.002),),
        ORIGIN,
        ("UX", "UY", "UZ"),
    )
    snapshot = _replace_supports(snapshot, (first, second))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "lower.support.value_conflict" in {item.code for item in info.value.diagnostics}


def test_fully_constrained_model_is_reported() -> None:
    from suanpan_fem.framework.model import DofValue, SupportCondition

    snapshot = hexa8_snapshot(with_support=False)
    conditions = tuple(
        SupportCondition(
            ref("support", f"s{key}"),
            "prescribed_displacement",
            (key,),
            tuple(
                DofValue(dof, 0.001 if key == "8" and dof == "UZ" else 0.0)
                for dof in ("UX", "UY", "UZ")
            ),
            ORIGIN,
            ("UX", "UY", "UZ"),
        )
        for key in (str(index) for index in range(1, 9))
    )
    snapshot = _replace_supports(snapshot, conditions)
    result = compile_snapshot(snapshot, CATALOG)
    assert "validate.support.fully_constrained" in {item.code for item in result.diagnostics}


def test_partially_constrained_model_is_not_reported() -> None:
    result = compile_snapshot(hexa8_snapshot(), CATALOG)
    assert "validate.support.fully_constrained" not in {item.code for item in result.diagnostics}


def test_multiple_materials_switch_stress_grouping() -> None:
    snapshot = _two_material_snapshot()
    result = compile_snapshot(snapshot, CATALOG)
    stress_lines = [line for line in result.deck.splitlines() if line.startswith("plot save")]
    assert "plot save results/S.vtm type S scale 0 material" in stress_lines


def _replace_supports(snapshot: DocumentSnapshot, supports: tuple[object, ...]) -> DocumentSnapshot:
    return DocumentSnapshot(
        snapshot.document,
        snapshot.mesh,
        snapshot.formulations,
        snapshot.materials,
        snapshot.sections,
        supports,
        snapshot.loads,
        snapshot.analysis,
        snapshot.solver,
        snapshot.members,
    )


def _two_material_snapshot() -> DocumentSnapshot:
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
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cells = (
        CellRecord(ref("cell", "1"), "hexa8", 1, ("1", "2", "3", "4", "5", "6", "7", "8"), ORIGIN),
        CellRecord(
            ref("cell", "2"), "hexa8", 2, ("2", "9", "10", "3", "6", "11", "12", "7"), ORIGIN
        ),
    )
    mesh = MeshSnapshot("mesh", 3, nodes, cells)
    from suanpan_fem.framework.units import megapascal

    materials = tuple(
        MaterialAssignment(
            ref("material", str(index)),
            "linear_elastic",
            {"young_modulus": megapascal.quantity(210_000.0), "poissons_ratio": 0.3},
            (cell,),
            ORIGIN,
        )
        for index, cell in enumerate(("1", "2"), start=1)
    )
    analysis = AnalysisSettings("linear_static", (OutputRequest("U"), OutputRequest("S")), 3)
    return DocumentSnapshot(
        hexa8_snapshot().document,
        mesh,
        (),
        materials,
        (),
        (),
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


def _amplitude(key: str = "A") -> AmplitudeDefinition:
    return AmplitudeDefinition(
        ref("amplitude", key),
        (
            AmplitudePoint(0.0, 0.0),
            AmplitudePoint(0.5, 0.25),
            AmplitudePoint(1.0, 0.5),
        ),
        ORIGIN,
    )


def test_tabular_amplitude_lowers_to_a_file_and_manifest() -> None:
    base = hexa8_snapshot()
    snapshot = replace(
        base,
        loads=(replace(base.loads[0], amplitude="A"),),
        amplitudes=(_amplitude(),),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert "amplitude Tabular 1 amplitudes/A.txt" in lines
    assert lines.index("amplitude Tabular 1 amplitudes/A.txt") < min(
        index for index, line in enumerate(lines) if line.startswith("cload ")
    )
    assert "cload 1 1 -1000 3 2" in lines
    assert "cload 2 1 -1000 3 3" in lines
    assert result.compiled.auxiliary_files == (
        AuxiliaryFile("amplitudes/A.txt", "0 0\n0.5 0.25\n1 0.5\n"),
    )
    assert result.manifest["amplitudes"] == [
        {
            "tag": 1,
            "id": "A",
            "framework_id": "A",
            "relative_path": "amplitudes/A.txt",
            "points": [
                {"time": 0.0, "value": 0.0},
                {"time": 0.5, "value": 0.25},
                {"time": 1.0, "value": 0.5},
            ],
            "origin": {
                "document": "doc",
                "object_id": 1,
                "label": "Test",
                "object_type": "Part::Feature",
                "subelement": None,
            },
        }
    ]
    assert result.manifest["artifacts"]["expected"] == ["results/U.vtm", "results/S.vtm"]


def test_prescribed_displacement_amplitude_uses_the_amplitude_tag() -> None:
    base = hexa8_snapshot()
    support = replace(
        base.supports[0],
        kind="prescribed_displacement",
        node_ids=("2",),
        dofs=(DofValue("UZ", 0.001),),
        amplitude="A",
    )
    snapshot = replace(
        base,
        supports=(support,),
        loads=(),
        amplitudes=(_amplitude(),),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    assert "amplitude Tabular 1 amplitudes/A.txt" in lines
    assert "displacement 1 1 0.001 3 2" in lines


def test_amplitudes_accumulate_per_node_dof_and_amplitude() -> None:
    base = hexa8_snapshot()
    condition_one = LoadCondition(
        ref("load", "1"),
        "nodal_force",
        (
            NodalLoad("2", Vector3(0.0, 0.0, -1000.0), ORIGIN),
            NodalLoad("3", Vector3(0.0, 0.0, -1000.0), ORIGIN),
        ),
        ORIGIN,
    )
    condition_two = LoadCondition(
        ref("load", "2"),
        "nodal_force",
        (
            NodalLoad("2", Vector3(0.0, 0.0, -500.0), ORIGIN),
            NodalLoad("3", Vector3(0.0, 0.0, -1000.0), ORIGIN),
        ),
        ORIGIN,
        amplitude="A",
    )
    condition_three = LoadCondition(
        ref("load", "3"),
        "nodal_force",
        (NodalLoad("2", Vector3(0.0, 0.0, -250.0), ORIGIN),),
        ORIGIN,
        amplitude="A",
    )
    snapshot = replace(
        base,
        loads=(condition_one, condition_two, condition_three),
        amplitudes=(_amplitude(),),
    )
    result = compile_snapshot(snapshot, CATALOG)
    lines = result.deck.splitlines()
    cloads = [line for line in lines if line.startswith("cload ")]
    assert cloads == [
        "cload 1 0 -1000 3 2",
        "cload 2 1 -750 3 2",
        "cload 3 0 -1000 3 3",
        "cload 4 1 -1000 3 3",
    ]


def test_invalid_amplitude_points_are_rejected() -> None:
    snapshot = replace(
        hexa8_snapshot(),
        amplitudes=(
            AmplitudeDefinition(
                ref("amplitude", "A"),
                (AmplitudePoint(0.0, 0.0), AmplitudePoint(1.0, 1.0), AmplitudePoint(1.0, 2.0)),
                ORIGIN,
            ),
        ),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert "validate.amplitude.points" in {item.code for item in info.value.diagnostics}


def test_unknown_and_duplicate_amplitudes_are_rejected() -> None:
    base = hexa8_snapshot()
    unknown = replace(
        base,
        loads=(replace(base.loads[0], amplitude="Missing"),),
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(unknown, CATALOG)
    assert "validate.amplitude.reference" in {item.code for item in info.value.diagnostics}

    duplicate = replace(base, amplitudes=(_amplitude(), _amplitude()))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(duplicate, CATALOG)
    assert "validate.amplitude.duplicate" in {item.code for item in info.value.diagnostics}


def _constraint_snapshot(
    parameters: object,
    *,
    kind: str = "mpc",
    key: str = "mpc1",
    amplitude: str | None = None,
    amplitudes: tuple[AmplitudeDefinition, ...] = (),
) -> DocumentSnapshot:
    constraint = ConstraintCondition(
        ref("constraint", key),
        kind,
        parameters,  # type: ignore[arg-type]
        ORIGIN,
        amplitude,
    )
    return replace(hexa8_snapshot(), constraints=(constraint,), amplitudes=amplitudes)


def test_mpc_compilation_renders_terms_manifest_and_metadata() -> None:
    terms = (ConstraintTerm("2", "UY", -1.0), ConstraintTerm("3", "U2", 1.0))
    result = compile_snapshot(_constraint_snapshot({"magnitude": 0.1, "terms": terms}), CATALOG)
    lines = result.deck.splitlines()
    assert "mpc 2 0 0.1 2 2 -1 3 2 1" in lines
    assert (
        lines.index("penaltybc 1 E 1 4 5 8")
        < lines.index("mpc 2 0 0.1 2 2 -1 3 2 1")
        < min(index for index, line in enumerate(lines) if line.startswith("cload "))
    )

    compiled = result.compiled.constraints[0]
    assert compiled.id == "mpc1"
    assert compiled.kind == compiled.key == "mpc"
    assert compiled.solver_token == "mpc"
    assert compiled.amplitude is None
    assert compiled.origin is ORIGIN
    assert compiled.parameters == {
        "magnitude": 0.1,
        "terms": (
            ConstraintTerm("2", "UY", -1.0),
            ConstraintTerm("3", "UY", 1.0),
        ),
    }

    assert result.manifest["constraints"] == [
        {
            "tag": 2,
            "id": "mpc1",
            "framework_id": "mpc1",
            "kind": "mpc",
            "solver_token": "mpc",
            "amplitude": None,
            "parameters": {
                "magnitude": 0.1,
                "terms": [
                    {"node": "2", "dof": "UY", "weight": -1.0},
                    {"node": "3", "dof": "UY", "weight": 1.0},
                ],
            },
            "origin": {
                "document": "doc",
                "object_id": 1,
                "label": "Test",
                "object_type": "Part::Feature",
                "subelement": None,
            },
        }
    ]
    assert json.loads(json.dumps(result.manifest)) == result.manifest


def test_mpc_defaults_magnitude_and_uses_amplitude_tags() -> None:
    terms = (ConstraintTerm("2", "UY", -1.0), ConstraintTerm("3", "UY", 1.0))
    defaulted = compile_snapshot(_constraint_snapshot({"terms": terms}), CATALOG)
    assert "mpc 2 0 0 2 2 -1 3 2 1" in defaulted.deck.splitlines()
    assert defaulted.compiled.constraints[0].parameters["magnitude"] == 0.0

    result = compile_snapshot(
        _constraint_snapshot(
            {"magnitude": 0.1, "terms": terms},
            amplitude="A",
            amplitudes=(_amplitude(),),
        ),
        CATALOG,
    )
    lines = result.deck.splitlines()
    assert "amplitude Tabular 1 amplitudes/A.txt" in lines
    assert "mpc 2 1 0.1 2 2 -1 3 2 1" in lines
    assert (
        lines.index("amplitude Tabular 1 amplitudes/A.txt")
        < lines.index("mpc 2 1 0.1 2 2 -1 3 2 1")
        < min(index for index, line in enumerate(lines) if line.startswith("cload "))
    )
    assert result.manifest["constraints"][0]["amplitude"] == "A"
    assert result.compiled.constraints[0].amplitude == "A"


def test_mpc_normalizes_mapping_and_sequence_terms() -> None:
    parameters = {
        "terms": (
            {"node": 2, "dof": "u2", "weight": -1.0},
            [3, "UY", 2.0],
        )
    }
    result = compile_snapshot(_constraint_snapshot(parameters), CATALOG)
    assert "mpc 2 0 0 2 2 -1 3 2 2" in result.deck.splitlines()
    assert result.compiled.constraints[0].parameters["terms"] == (
        ConstraintTerm("2", "UY", -1.0),
        ConstraintTerm("3", "UY", 2.0),
    )


@pytest.mark.parametrize(
    ("kind", "parameters", "code"),
    [
        ("unknown", {"terms": (ConstraintTerm("2", "UY", 1.0),)}, "lower.constraint.unknown"),
        (
            "mpc",
            {"magnitude": 0.1, "terms": (ConstraintTerm("2", "UY", 1.0),), "extra": 1},
            "lower.constraint.parameter",
        ),
        ("mpc", {"magnitude": 0.1}, "lower.constraint.parameter"),
        ("mpc", "not-a-mapping", "lower.constraint.parameter"),
        ("mpc", {"terms": ()}, "lower.constraint.value"),
        ("mpc", {"terms": "2, UY, 1"}, "lower.constraint.term"),
        ("mpc", {"terms": (("2", "UY"),)}, "lower.constraint.term"),
        ("mpc", {"terms": (ConstraintTerm("99", "UY", 1.0),)}, "lower.constraint.node"),
        ("mpc", {"terms": (ConstraintTerm("2", "UQ", 1.0),)}, "lower.constraint.dof"),
        ("mpc", {"terms": (ConstraintTerm("2", "ROTZ", 1.0),)}, "lower.constraint.dof"),
        ("mpc", {"terms": (ConstraintTerm("2", "UY", 0.0),)}, "lower.constraint.value"),
        ("mpc", {"terms": (ConstraintTerm("2", "UY", float("inf")),)}, "lower.constraint.value"),
        (
            "mpc",
            {
                "terms": (
                    ConstraintTerm("2", "UY", 1.0),
                    ConstraintTerm("2", "U2", -1.0),
                )
            },
            "lower.constraint.term",
        ),
        (
            "mpc",
            {"magnitude": "large", "terms": (ConstraintTerm("2", "UY", 1.0),)},
            "lower.constraint.value",
        ),
        (
            "mpc",
            {"magnitude": float("nan"), "terms": (ConstraintTerm("2", "UY", 1.0),)},
            "lower.constraint.value",
        ),
    ],
)
def test_mpc_rejects_invalid_definitions(kind: str, parameters: object, code: str) -> None:
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(_constraint_snapshot(parameters, kind=kind), CATALOG)
    assert code in {item.code for item in info.value.diagnostics}


def test_constraint_identifiers_and_amplitude_references_are_validated() -> None:
    terms = (ConstraintTerm("2", "UY", 1.0),)
    empty = ConstraintCondition(
        ref("constraint", ""),
        "mpc",
        {"terms": terms},
        ORIGIN,
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(replace(hexa8_snapshot(), constraints=(empty,)), CATALOG)
    assert "validate.constraint.id" in {item.code for item in info.value.diagnostics}

    duplicate = ConstraintCondition(
        ref("constraint", "mpc1"),
        "mpc",
        {"terms": terms},
        ORIGIN,
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(
            replace(hexa8_snapshot(), constraints=(duplicate, duplicate)),
            CATALOG,
        )
    assert "validate.constraint.duplicate" in {item.code for item in info.value.diagnostics}

    missing_amplitude = ConstraintCondition(
        ref("constraint", "mpc1"),
        "mpc",
        {"terms": terms},
        ORIGIN,
        "Missing",
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(
            replace(hexa8_snapshot(), constraints=(missing_amplitude,)),
            CATALOG,
        )
    assert "validate.amplitude.reference" in {item.code for item in info.value.diagnostics}


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
@pytest.mark.parametrize("axis", [0, 1, 2])
def test_nonfinite_mesh_coordinate(value, axis):
    snapshot = hexa8_snapshot()
    first, *others = snapshot.mesh.nodes
    coordinates = list(first.coordinates)
    coordinates[axis] = value
    mesh = replace(snapshot.mesh, nodes=(replace(first, coordinates=tuple(coordinates)), *others))
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(replace(snapshot, mesh=mesh), CATALOG)
    assert "validate.node.coordinates" in {item.code for item in info.value.diagnostics}


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
@pytest.mark.parametrize(
    ("factory", "code"),
    [(_dynamic_snapshot, "validate.dynamic.density"), (_eigen_snapshot, "validate.eigen.density")],
)
def test_nonfinite_density(factory, code, value):
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(factory(density=value), CATALOG)
    assert code in {item.code for item in info.value.diagnostics}


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("real", float("inf")),
        ("integer", True),
        ("real", False),
        ("flag", "false"),
        ("quantity", Quantity(float("nan"), TIME)),
        ("quantity_list", [Quantity(float("-inf"), TIME)]),
        ("vector", (1.0, float("nan"), 3.0)),
        ("matrix", ((1, float("inf")),)),
        ("matrix", ((1, "x\ry"),)),
        ("text", "first\nsecond"),
        ("text", "first\0second"),
        ("list", ["first", "a\nb"]),
    ],
)
def test_invalid_command_field_is_diagnosed(kind, value):
    from suanpan_fem.framework.compiler.render import render_deck
    from suanpan_fem.framework.fields import (
        CommandDefinition,
        CommandEntity,
        FieldDefinition,
        ValueType,
    )

    definition = CommandDefinition(
        "example", ("example",), None, (FieldDefinition("item", ValueType(kind)),)
    )
    command = CommandEntity("example", (("item", value),))
    deck, diagnostics = render_deck((command,), {"example": definition}, lambda *_: 1)
    assert [item.code for item in diagnostics] == ["render.field.invalid"]
    assert deck == "example\n"


@pytest.mark.parametrize("kind", ["node", "cell"])
@pytest.mark.parametrize("duplicate", ["host_index", "duplicate"])
def test_mesh_identity_must_be_unambiguous(kind, duplicate):
    snapshot = hexa8_snapshot()
    attribute = f"{kind}s"
    records = getattr(snapshot.mesh, attribute)
    first = records[0]
    extra = (
        replace(first, id=replace(first.id, key="99"))
        if duplicate == "host_index"
        else replace(first, host_index=99)
    )
    mesh = replace(snapshot.mesh, **{attribute: (*records, extra)})
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(replace(snapshot, mesh=mesh), CATALOG)
    assert f"validate.{kind}.{duplicate}" in {item.code for item in info.value.diagnostics}


@pytest.mark.parametrize(("dof", "token"), [("UX", "1"), ("UY", "2"), ("ROTZ", "6")])
def test_dirichlet_support_is_a_constraint_not_a_displacement_load(dof, token):
    assignment = FormulationAssignment(ref("formulation", "1"), "membrane.gcmq", ("1",), ORIGIN)
    base = replace(quad4_snapshot(), formulations=(assignment,))
    support = replace(
        base.supports[0],
        kind="dirichlet",
        dofs=(DofValue(dof, 0.0),),
        active_dofs=("UX", "UY", "ROTZ"),
    )
    result = compile_snapshot(replace(base, supports=(support,)), CATALOG)
    assert f"penaltybc 1 {token} 1 2" in result.deck.splitlines()
    assert "displacement " not in result.deck
    assert "cload 1 " in result.deck


@pytest.mark.parametrize(("value", "amplitude"), [(0.001, None), (0.0, "ramp")])
def test_dirichlet_support_rejects_prescribed_motion(value, amplitude):
    base = hexa8_snapshot()
    support = replace(
        base.supports[0], kind="dirichlet", dofs=(DofValue("UX", value),), amplitude=amplitude
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(replace(base, supports=(support,)), CATALOG)
    assert "lower.support.dirichlet" in {item.code for item in info.value.diagnostics}


def test_duplicate_output_requests_fail_before_writing():
    with pytest.raises(DiagnosticError, match="duplicate output"):
        compile_snapshot(hexa8_snapshot(outputs=("U", "U")), CATALOG)


def test_transverse_pressure_cannot_load_a_membrane():
    pressure = surface_load_condition("1", ("1", "2", "3", "4"), 1.0)
    with pytest.raises(DiagnosticError, match="inactive UZ"):
        compile_snapshot(replace(quad4_snapshot(), loads=(pressure,)), CATALOG)


@pytest.mark.parametrize("problem", ["duplicate", "absent", "short", "collapsed", "nonfinite"])
def test_invalid_pressure_is_a_compilation_diagnostic(problem):
    snapshot = hexa8_snapshot()
    mesh = snapshot.mesh
    face = ("1", "2", "3", "4")
    if problem == "duplicate":
        face += ("1",)
    elif problem == "absent":
        mesh = replace(mesh, nodes=mesh.nodes[1:])
    elif problem == "short":
        mesh = replace(mesh, cells=(replace(mesh.cells[0], node_ids=("1",)),))
    elif problem == "collapsed":
        nodes = tuple(replace(node, coordinates=(0.0, 0.0, 0.0)) for node in mesh.nodes)
        mesh = replace(mesh, nodes=nodes)
    value = float("nan") if problem == "nonfinite" else 1.0
    pressure = surface_load_condition("1", face, value)
    with pytest.raises(DiagnosticError) as error:
        compile_snapshot(replace(snapshot, mesh=mesh, loads=(pressure,)), CATALOG)
    assert any(
        item.code.startswith(("lower.surface.", "validate.cell.", "lower.element."))
        for item in error.value.diagnostics
    )


def test_required_positional_gap_cannot_synthesize_a_zero():
    from suanpan_fem.framework.compiler.render import render_deck
    from suanpan_fem.framework.fields import (
        CommandDefinition,
        CommandEntity,
        FieldDefinition,
        ValueType,
    )

    fields = (FieldDefinition("tag", ValueType.INTEGER), FieldDefinition("x", ValueType.REAL))
    definition = CommandDefinition("example", ("example",), None, fields)
    command = CommandEntity("example", (("x", 1.0),))
    _, diagnostics = render_deck((command,), {"example": definition}, lambda *_: 1)
    assert [item.code for item in diagnostics] == ["render.field.required"]


def test_unknown_cell_references_are_reported_for_all_assignment_types() -> None:
    base = line_snapshot(formulation_key="beam.b31")
    snapshot = replace(
        base,
        **{
            name: (replace(getattr(base, name)[0], cell_ids=("1", "unknown")),)
            for name in ("sections", "materials", "formulations", "orientations")
        },
    )
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(snapshot, CATALOG)
    assert {item.code for item in info.value.diagnostics} == {
        "resolve.formulation.cell",
        "resolve.material.cell",
        "resolve.orientation.cell",
        "resolve.section.cell",
    }


def test_modal_artifact_follows_catalog_recorder_tag() -> None:
    eigen = CATALOG.analysis("eigen")
    changed = replace(eigen, recorder_values={**eigen.recorder_values, "tag": 7})
    catalog = replace(CATALOG, analyses={**CATALOG.analyses, "eigen": changed})
    assert "catalog.analysis.recorder" in {item.code for item in catalog.validate()}

    changed = replace(changed, save_values={"tag": 7})
    catalog = replace(CATALOG, analyses={**CATALOG.analyses, "eigen": changed})
    assert not catalog.validate()
    result = compile_snapshot(_eigen_snapshot(), catalog)
    assert "recorder 7 hdf5 Modal" in result.deck
    assert "save recorder 7" in result.deck
    assert result.manifest["artifacts"]["expected"] == ["R7-Modal.h5"]


def test_cdp_scalar_snapshots():
    tokens = ("DT", "DC", "PEEQ", "EEQ", "EEEQ", "MISES", "HYDRO")
    snapshot = _with_material(quad4_snapshot(outputs=tokens), "cdp", cdp_parameters(plane_type=1))
    result = compile_snapshot(snapshot, CATALOG)
    for token, output in zip(tokens, result.manifest["outputs"], strict=True):
        assert f"plot save results/{token}.vtm type {token}" in result.deck
        assert output["components"] == [token]
        assert output["storage_components"] == 6
        assert output["source_component_indices"] == [0]


@pytest.mark.parametrize("token", ["DT", "DC", "PEEQ"])
def test_elastic_rejects_damage_and_plastic_fields(token):
    with pytest.raises(DiagnosticError, match="material laws"):
        compile_snapshot(hexa8_snapshot(outputs=(token,)), CATALOG)


@pytest.mark.parametrize("token", ["V", "A"])
def test_static_analysis_rejects_dynamic_outputs(token):
    with pytest.raises(DiagnosticError, match="dynamic"):
        compile_snapshot(hexa8_snapshot(outputs=(token,)), CATALOG)


@pytest.mark.parametrize(("dimension", "count"), [(2, 2), (3, 21)])
def test_beam_rejects_counts_clamped_by_solver(dimension, count):
    snapshot = line_snapshot(behavior="beam", analysis_dimension=dimension)
    parameters = {f"beam.b{dimension}1": {"int_pt": count}}
    analysis = replace(snapshot.analysis, element_parameters=parameters)
    with pytest.raises(DiagnosticError) as info:
        compile_snapshot(replace(snapshot, analysis=analysis), CATALOG)
    assert "resolve.element_parameters.value" in {item.code for item in info.value.diagnostics}
