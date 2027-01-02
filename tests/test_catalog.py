"""Catalog integrity and topology convention tests."""

from __future__ import annotations

from dataclasses import replace

import pytest
from suanpan_fem.catalog.analysis import (
    ANALYSIS_PROCEDURES,
    ANALYSIS_TYPES,
    MODAL_RECORDER_TAG,
    AnalysisKind,
    storage_controls,
)
from suanpan_fem.catalog.convergers import (
    CONVERGER_TYPES,
    CONVERGERS,
    DEFAULT_CONVERGER,
)
from suanpan_fem.catalog.formulations import FORMULATIONS
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.catalog.topology import HEXA20, QUAD8, TETRA4, TRIA6
from suanpan_fem.framework.fields import REQUIRED, ValueType
from suanpan_fem.framework.units import TIME, Quantity, megapascal


def test_catalog_validates_without_diagnostics() -> None:
    diagnostics = CATALOG.validate()
    assert [item.render() for item in diagnostics] == []


def test_catalog_fingerprint_is_stable() -> None:
    assert CATALOG.fingerprint() == CATALOG.fingerprint()
    assert len(CATALOG.fingerprint()) == 64


def _signed_tetra_volume(points: list[tuple[float, float, float]]) -> float:
    p0, p1, p2, p3 = points
    a = tuple(p1[index] - p0[index] for index in range(3))
    b = tuple(p2[index] - p0[index] for index in range(3))
    c = tuple(p3[index] - p0[index] for index in range(3))
    cross = (
        b[1] * c[2] - b[2] * c[1],
        b[2] * c[0] - b[0] * c[2],
        b[0] * c[1] - b[1] * c[0],
    )
    return (a[0] * cross[0] + a[1] * cross[1] + a[2] * cross[2]) / 6.0


def test_tetra4_host_permutation_flips_the_signed_volume() -> None:
    coordinates = {
        1: (0.0, 0.0, 0.0),
        2: (1.0, 0.0, 0.0),
        3: (0.0, 1.0, 0.0),
        4: (1.0, 0.0, 1.0),
    }
    # FreeCAD's node order for this positively oriented tetrahedron is ``(1, 3, 2, 4)``,
    # which reverses the canonical orientation used by the solver.
    host_order = (1, 3, 2, 4)
    canonical_order = TETRA4.connectivity_from_host(host_order)
    assert canonical_order == (1, 2, 3, 4)
    assert _signed_tetra_volume([coordinates[node] for node in host_order]) < 0.0
    assert _signed_tetra_volume([coordinates[node] for node in canonical_order]) > 0.0


@pytest.mark.parametrize("key", sorted(CATALOG.topologies))
def test_topology_permutations_are_bijections(key: str) -> None:
    topology = CATALOG.topology(key)
    expected = set(range(topology.node_count))
    for permutation in (
        topology.host_to_canonical,
        topology.solver_to_canonical,
        topology.vtk_to_canonical,
    ):
        assert set(permutation) == expected
        assert len(permutation) == topology.node_count


@pytest.mark.parametrize("key", sorted(CATALOG.topologies))
def test_vtk_local_order_matches_solver_encoding(key: str) -> None:
    topology = CATALOG.topology(key)
    assert topology.vtk_to_canonical == topology.solver_to_canonical


@pytest.mark.parametrize("key", sorted(CATALOG.topologies))
def test_connectivity_round_trips_between_solver_and_canonical(key: str) -> None:
    topology = CATALOG.topology(key)
    identity = tuple(range(topology.node_count))
    solver = topology.connectivity_to_solver(identity)
    assert topology.connectivity_from_solver(solver) == identity
    vtk = topology.connectivity_to_vtk(identity)
    assert topology.connectivity_from_vtk(vtk) == identity


def test_default_formulations() -> None:
    assert CATALOG.default_formulation("hexa8", None, 3) == "solid.c3d8"
    assert CATALOG.default_formulation("tetra4", None, 3) == "solid.c3d4"
    assert CATALOG.default_formulation("hexa20", None, 3) == "solid.c3d20"
    assert CATALOG.default_formulation("quad4", None, 2) == "membrane.cp4"
    assert CATALOG.default_formulation("tria3", None, 2) == "membrane.cp3"
    assert CATALOG.default_formulation("quad8", None, 2) == "membrane.cp8"
    assert CATALOG.default_formulation("tria6", None, 2) == "membrane.cp6"
    assert CATALOG.default_formulation("quad4", "shell_thickness", 3) == "shell.s4"
    assert CATALOG.default_formulation("tria3", "shell_thickness", 3) == "shell.dkts3"
    assert CATALOG.default_formulation("line2", "truss_area", 2) == "truss.t2d2"
    assert CATALOG.default_formulation("line2", "truss_area", 3) == "truss.t3d2"
    assert CATALOG.default_formulation("line2", "rectangle_2d", 2) == "beam.b21"
    assert CATALOG.default_formulation("line2", "rectangle_3d", 3) == "beam.b31"
    assert CATALOG.default_formulation("hexa8", None, 2) is None


_MATERIAL = (
    "SP",
    "MISES",
    "HYDRO",
    "EP",
    "EEQ",
    "EE",
    "EEP",
    "EEEQ",
    "PE",
    "PEP",
    "PEEQ",
    "YF",
    "DT",
    "DC",
)


def test_quadratic_and_shell_formulation_traits() -> None:
    cp6 = CATALOG.formulation("membrane.cp6").traits
    cp8 = CATALOG.formulation("membrane.cp8").traits
    assert (cp6.topology_key, cp8.topology_key) == ("tria6", "quad8")
    assert cp6.nodal_dofs == cp8.nodal_dofs == ("UX", "UY")
    assert (
        cp6.output_capabilities == cp8.output_capabilities == ("U", "S", "E", "V", "A", *_MATERIAL)
    )
    assert cp6.material_dimension == cp8.material_dimension == 2
    for key, topology, thickness_required in (
        ("shell.dkts3", "tria3", True),
        ("shell.s4", "quad4", False),
        ("shell.sgcms", "quad4", False),
    ):
        traits = CATALOG.formulation(key).traits
        assert traits.topology_key == topology
        assert traits.analysis_dimension == 3
        assert traits.nodal_dofs == ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
        assert traits.output_capabilities == ("U", "S", "E", "V", "A")
        assert traits.supports_pressure is True
        thickness = CATALOG.formulation(key).command.field("thickness")
        assert thickness.required is thickness_required
        assert (thickness.default is REQUIRED) is thickness_required
        if not thickness_required:
            assert thickness.default.value == pytest.approx(1.0)
    assert CATALOG.formulation("solid.c3d20").traits.topology_key == "hexa20"
    assert CATALOG.formulation("solid.c3d20").traits.output_capabilities == (
        "U",
        "S",
        "E",
        "V",
        "A",
        *_MATERIAL,
    )


def test_formulations_declare_tokens_and_descriptions() -> None:
    for key, formulation in CATALOG.formulations.items():
        assert formulation.key == key
        assert formulation.solver_token == formulation.command.tokens[-1]
        assert formulation.description
        assert formulation.command.tokens[0] == "element"


def test_drilling_and_mixed_membrane_formulation_traits() -> None:
    allman = CATALOG.formulation("membrane.allman").traits
    gcmq = CATALOG.formulation("membrane.gcmq").traits
    gq12 = CATALOG.formulation("membrane.gq12").traits
    ps = CATALOG.formulation("membrane.ps").traits
    qe2 = CATALOG.formulation("membrane.qe2").traits

    assert "membrane.sgcmq" not in CATALOG.formulations
    assert (allman.topology_key, allman.nodal_dofs) == ("tria3", ("UX", "UY", "ROTZ"))
    for traits in (gcmq, gq12):
        assert (traits.topology_key, traits.nodal_dofs) == ("quad4", ("UX", "UY", "ROTZ"))
    for traits in (ps, qe2):
        assert (traits.topology_key, traits.nodal_dofs) == ("quad4", ("UX", "UY"))
    for key in (
        "membrane.allman",
        "membrane.gcmq",
        "membrane.gq12",
        "membrane.ps",
        "membrane.qe2",
    ):
        traits = CATALOG.formulation(key).traits
        assert traits.analysis_dimension == traits.material_dimension == 2
        assert traits.kinematic_family == "membrane"
        assert traits.output_capabilities == ("U", "S", "E", "V", "A", *_MATERIAL)
        assert traits.supports_nlgeom is False
        assert traits.supports_pressure is False
        assert traits.section_requirements == ("thickness",)
        assert traits.section_families == ("shell_thickness",)
        thickness = CATALOG.formulation(key).command.field("thickness")
        assert thickness.default.value == pytest.approx(1.0)
        assert "nlgeom" not in CATALOG.formulation(key).command.field_names


def test_line_formulation_traits() -> None:
    truss = CATALOG.formulation("truss.t3d2").traits
    assert truss.topology_key == "line2"
    assert truss.kinematic_family == "truss"
    assert truss.analysis_dimension == 3
    assert truss.material_dimension == 1
    assert truss.nodal_dofs == ("UX", "UY", "UZ")
    assert truss.section_families == ("truss_area",)
    assert truss.requires_section is True

    planar_truss = CATALOG.formulation("truss.t2d2").traits
    assert planar_truss.analysis_dimension == 2
    assert planar_truss.nodal_dofs == ("UX", "UY")

    beam = CATALOG.formulation("beam.b31").traits
    assert beam.kinematic_family == "beam"
    assert beam.analysis_dimension == 3
    assert beam.material_dimension == 1
    assert beam.nodal_dofs == ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
    assert beam.section_families == ("rectangle_3d", "circle_3d")
    assert beam.output_capabilities == ("U", "S", "E", "V", "A")

    planar_beam = CATALOG.formulation("beam.b21").traits
    assert planar_beam.analysis_dimension == 2
    assert planar_beam.nodal_dofs == ("UX", "UY", "ROTZ")
    assert planar_beam.section_families == ("rectangle_2d", "circle_2d")

    assert CATALOG.orientation("beam_3d").linear_command.tokens == ("orientation", "B3DL")
    assert CATALOG.orientation("beam_3d").nonlinear_command.tokens == ("orientation", "B3DC")


def test_converger_catalog_covers_scalar_solver_types() -> None:
    assert DEFAULT_CONVERGER == "RelIncreDisp"
    assert CONVERGER_TYPES == (
        "AbsResidual",
        "RelResidual",
        "AbsIncreDisp",
        "RelIncreDisp",
        "AbsIncreAcc",
        "RelIncreAcc",
        "AbsDisp",
        "RelDisp",
        "AbsError",
        "RelError",
        "AbsIncreEnergy",
        "RelIncreEnergy",
        "FixedNumber",
    )
    assert not any("Logic" in key for key in CONVERGERS)
    for key, definition in CONVERGERS.items():
        assert CATALOG.converger(key) is definition
        assert definition.solver_token == key
        assert definition.command.tokens == ("converger", key)
        assert definition.has_tolerance is (key != "FixedNumber")
        if key == "FixedNumber":
            assert definition.command.field_names == ("tag", "iteration", "print_flag")
        else:
            assert definition.command.field_names == (
                "tag",
                "tolerance",
                "iteration",
                "print_flag",
            )


def test_analysis_configuration_catalog() -> None:
    analysis = CATALOG.analysis("linear_static")
    assert analysis.kind is AnalysisKind.STATIC
    assert analysis.procedure == "static"
    assert analysis.step_time_field == "time"
    step_time = analysis.step_command.field("time")
    assert step_time.required is False
    assert step_time.dimension == TIME
    assert step_time.default == Quantity(1.0, TIME)
    controls = {control.key: control for control in analysis.controls}
    assert {
        "fixed_step_size",
        "ini_step_size",
        "min_step_size",
        "max_step_size",
        "max_substep",
        "sparse_mat",
        "band_mat",
        "symm_mat",
        "converger",
    } <= set(controls)
    assert controls["ini_step_size"].default["value"] == Quantity(1.0, TIME)
    assert controls["converger"].default["iteration"] == 20
    assert controls["converger"].default["type"] == "RelIncreDisp"
    assert controls["converger"].variant_field == "type"
    assert set(controls["converger"].variants) == set(CONVERGERS)
    assert controls["sparse_mat"].default["value"] is False
    assert controls["band_mat"].default["value"] is True
    assert controls["symm_mat"].default["value"] is False
    assert ANALYSIS_PROCEDURES == {
        "static": "linear_static",
        "frequency": "eigen",
        "dynamic": "dynamic",
    }
    assert ANALYSIS_TYPES == ("static", "frequency", "dynamic")

    eigen = CATALOG.analysis("eigen")
    assert eigen.kind is AnalysisKind.EIGEN
    assert eigen.procedure == "frequency"
    assert eigen.step_time_field is None
    assert eigen.step_command.tokens == ("step", "frequency")
    assert eigen.step_command.field("num_mode").required is True
    assert eigen.step_command.field("type").default == "S"
    assert eigen.recorder_command is not None
    assert eigen.recorder_values["tag"] == MODAL_RECORDER_TAG
    assert eigen.save_command is not None
    assert {control.key for control in eigen.controls} == {
        "sparse_mat",
        "band_mat",
        "symm_mat",
    }

    dynamic = CATALOG.analysis("dynamic")
    assert dynamic.kind is AnalysisKind.DYNAMIC
    assert dynamic.procedure == "dynamic"
    assert dynamic.step_command.tokens == ("step", "dynamic")
    assert dynamic.step_time_field == "time"
    assert dynamic.default_integrator == "newmark"
    assert {control.key for control in dynamic.controls} == set(controls)


def test_integrator_catalog_declarations() -> None:
    newmark = CATALOG.integrator("newmark")
    assert newmark.solver_token == "Newmark"
    assert newmark.command.tokens == ("integrator", "Newmark")
    assert newmark.command.tag_namespace == "integrator"
    assert newmark.parameter_names == ("alpha", "beta")
    assert newmark.parameter("alpha").default == 0.25
    assert newmark.parameter("beta").default == 0.5

    for key, token in (("gssss_u0", "GSSSSU0"), ("gssss_v0", "GSSSSV0")):
        integrator = CATALOG.integrator(key)
        assert integrator.solver_token == token
        assert integrator.command.tokens == ("integrator", token)
        assert integrator.parameter_names == ("r1", "r2", "r3")
        assert all(integrator.parameter(name).required for name in ("r1", "r2", "r3"))

    optimal = CATALOG.integrator("gssss_optimal")
    assert optimal.solver_token == "GSSSSOptimal"
    assert optimal.parameter("radius").default == 0.5


def test_matrix_storage_switches() -> None:
    assert storage_controls(sparse=True, symmetric=False) == {
        "sparse_mat": True,
        "band_mat": False,
        "symm_mat": False,
    }
    assert storage_controls(sparse=True, symmetric=True) == {
        "sparse_mat": True,
        "band_mat": False,
        "symm_mat": True,
    }
    assert storage_controls(sparse=False, symmetric=False) == {
        "sparse_mat": False,
        "band_mat": True,
        "symm_mat": False,
    }
    assert storage_controls(sparse=False, symmetric=True) == {
        "sparse_mat": False,
        "band_mat": True,
        "symm_mat": True,
    }


def test_declared_output_support_matches_kinematics() -> None:
    expected = {
        "membrane.cp3": ("U", "S", "E"),
        "membrane.cp4": ("U", "S", "E"),
        "membrane.cp6": ("U", "S", "E"),
        "membrane.cp8": ("U", "S", "E"),
        "membrane.allman": ("U", "S", "E"),
        "membrane.gcmq": ("U", "S", "E"),
        "membrane.gq12": ("U", "S", "E"),
        "membrane.ps": ("U", "S", "E"),
        "membrane.qe2": ("U", "S", "E"),
        "solid.c3d4": ("U", "S", "E"),
        "solid.c3d8": ("U", "S", "E"),
        "solid.c3d20": ("U", "S", "E"),
        "shell.dkts3": ("U", "S", "E"),
        "shell.s4": ("U", "S", "E"),
        "shell.sgcms": ("U", "S", "E"),
        "truss.t2d2": ("U", "S", "E"),
        "truss.t3d2": ("U", "S", "E"),
        "beam.b21": ("U", "S", "E"),
        "beam.b31": ("U", "S", "E"),
    }
    for key, capabilities in expected.items():
        capabilities += ("V", "A")
        if key.startswith(("membrane.", "solid.")):
            capabilities += _MATERIAL
        assert CATALOG.formulation(key).traits.output_capabilities == capabilities


def test_formulation_option_fields_exclude_structural_and_global_fields() -> None:
    cp4 = CATALOG.formulation("membrane.cp4")
    assert tuple(field.key for field in cp4.option_fields) == ("reduced_scheme", "penalty")
    assert tuple(field.key for field in CATALOG.formulation("membrane.cp8").option_fields) == (
        "reduced_scheme",
    )
    c3d8 = CATALOG.formulation("solid.c3d8")
    assert tuple(field.key for field in c3d8.option_fields) == ("reduced_scheme", "penalty")
    gcmq = CATALOG.formulation("membrane.gcmq")
    assert tuple(field.key for field in gcmq.option_fields) == (
        "simplified",
        "int_scheme",
        "objective_length",
    )
    assert tuple(field.key for field in CATALOG.formulation("shell.dkts3").option_fields) == (
        "num_ip",
    )
    assert tuple(field.key for field in CATALOG.formulation("truss.t2d2").option_fields) == (
        "update_area",
        "log_strain",
        "rigidity",
    )
    assert tuple(field.key for field in CATALOG.formulation("truss.t3d2").option_fields) == (
        "update_area",
        "log_strain",
    )
    for key in ("beam.b21", "beam.b31"):
        assert tuple(field.key for field in CATALOG.formulation(key).option_fields) == ("int_pt",)
    for definition in FORMULATIONS.values():
        names = {field.key for field in definition.option_fields}
        assert not names.intersection(
            {
                "tag",
                "nodes",
                "material",
                "section",
                "orientation",
                "thickness",
                "nlgeom",
                "nonlinear",
            }
        )


def test_domain_dimension_follows_topology_family() -> None:
    assert CATALOG.topology("line2").domain_dimension == 1
    assert CATALOG.topology("tria3").domain_dimension == 2
    assert CATALOG.topology("tria6").domain_dimension == 2
    assert CATALOG.topology("quad4").domain_dimension == 2
    assert CATALOG.topology("quad8").domain_dimension == 2
    assert CATALOG.topology("tetra4").domain_dimension == 3
    assert CATALOG.topology("hexa8").domain_dimension == 3
    assert CATALOG.topology("hexa20").domain_dimension == 3


@pytest.mark.parametrize(
    ("topology", "expected_facets"),
    [
        (TRIA6, (((0, 1, 2, 3, 4, 5), 22),)),
        (QUAD8, (((0, 1, 2, 3, 4, 5, 6, 7), 23),)),
        (
            HEXA20,
            (
                ((0, 3, 2, 1, 11, 10, 9, 8), 23),
                ((4, 5, 6, 7, 12, 13, 14, 15), 23),
                ((0, 1, 5, 4, 8, 17, 12, 16), 23),
                ((1, 2, 6, 5, 9, 18, 13, 17), 23),
                ((2, 3, 7, 6, 10, 19, 14, 18), 23),
                ((3, 0, 4, 7, 11, 16, 15, 19), 23),
            ),
        ),
    ],
)
def test_quadratic_facets_declare_canonical_nodes(topology, expected_facets) -> None:
    assert tuple((facet.node_indices, facet.vtk_cell_type) for facet in topology.facets) == (
        expected_facets
    )


def test_facet_shape_functions_are_a_partition_of_unity() -> None:
    samples = (
        (0.2, 0.3),
        (1.0 / 3.0, 1.0 / 3.0),
        (0.55, 0.4),
    )
    for topology in (CATALOG.topology("tria3"), TRIA6, CATALOG.topology("quad4"), QUAD8):
        facet = topology.facets[0]
        for reference in samples:
            if facet.reference_shape() == "triangle":
                r, s = reference
                if r + s >= 1.0:
                    continue
            values = facet.shape_values(reference)
            assert sum(values) == pytest.approx(1.0)
            derivatives = facet.shape_derivatives(reference)
            assert sum(derivative[0] for derivative in derivatives) == pytest.approx(0.0)
            assert sum(derivative[1] for derivative in derivatives) == pytest.approx(0.0)
        expected_measure = 0.5 if facet.reference_shape() == "triangle" else 4.0
        assert sum(weight for _, weight in facet.integration_points()) == pytest.approx(
            expected_measure
        )


def test_thickness_default_is_unit_length_and_nlgeom_defaults_off() -> None:
    for key in ("membrane.cp3", "membrane.cp4", "membrane.cp6", "membrane.cp8"):
        command = CATALOG.formulation(key).command
        thickness = command.field("thickness")
        assert thickness.default.value == pytest.approx(1.0)
        assert thickness.default.dimension == thickness.dimension
        nlgeom = command.field("nlgeom")
        assert nlgeom.default is False
    for key, reduced in (
        ("shell.dkts3", None),
        ("shell.s4", None),
        ("shell.sgcms", None),
        ("solid.c3d4", None),
        ("solid.c3d8", "G"),
        ("solid.c3d20", False),
    ):
        command = CATALOG.formulation(key).command
        assert command.field("nlgeom").default is False
        if reduced is not None:
            assert command.field("reduced_scheme").default == reduced


def test_pressure_support_matches_the_available_facets() -> None:
    assert CATALOG.formulation("membrane.cp4").traits.supports_pressure is False
    assert CATALOG.formulation("membrane.cp3").traits.supports_pressure is False
    for key in (
        "membrane.allman",
        "membrane.gcmq",
        "membrane.gq12",
        "membrane.ps",
        "membrane.qe2",
    ):
        assert CATALOG.formulation(key).traits.supports_pressure is False
    assert CATALOG.formulation("solid.c3d8").traits.supports_pressure is True
    assert CATALOG.formulation("solid.c3d4").traits.supports_pressure is True
    assert CATALOG.formulation("solid.c3d20").traits.supports_pressure is True
    assert CATALOG.formulation("shell.s4").traits.supports_pressure is True
    assert CATALOG.formulation("shell.dkts3").traits.supports_pressure is True


def test_vtk_cell_type_lookup() -> None:
    assert CATALOG.topology_for_vtk_cell_type(3) == ("line2",)
    assert CATALOG.topology_for_vtk_cell_type(22) == ("tria6",)
    assert CATALOG.topology_for_vtk_cell_type(23) == ("quad8",)
    assert CATALOG.topology_for_vtk_cell_type(25) == ("hexa20",)
    assert CATALOG.topology_for_vtk_cell_type(12) == ("hexa8",)
    assert CATALOG.topology_for_vtk_cell_type(9) == ("quad4",)
    assert CATALOG.topology_for_vtk_cell_type(5) == ("tria3",)
    assert CATALOG.topology_for_vtk_cell_type(10) == ("tetra4",)
    assert CATALOG.topology_for_vtk_cell_type(99) == ()


def test_materials_use_3d_models_with_plane_wrappers() -> None:
    law = CATALOG.material("linear_elastic")
    assert set(law.realizations) == {"1d", "2d", "3d"}
    solid = law.realizations["3d"]
    assert solid.model_command.tokens == ("material", "Elastic3D")
    assert not solid.is_wrapped
    planar = law.realizations["2d"]
    assert planar.model_command is solid.model_command
    assert planar.wrapper_parameter == "plane_type"
    assert planar.wrapper_commands[0].tokens == ("material", "PlaneStress")
    assert planar.wrapper_commands[1].tokens == ("material", "PlaneStrain")
    axial = law.realizations["1d"]
    assert axial.model_command.tokens == ("material", "Elastic1D")
    assert not axial.is_wrapped


def test_nonlinear_material_declarations() -> None:
    expected = {
        "bilinear_j2": ("material", "BilinearJ2"),
        "blatz_ko": ("material", "BlatzKo"),
        "cdp": ("material", "CDP"),
        "mooney_rivlin": ("material", "MooneyRivlin"),
        "yeoh": ("material", "Yeoh"),
    }
    for key, tokens in expected.items():
        law = CATALOG.material(key)
        assert set(law.realizations) == {"2d", "3d"}
        assert law.realizations["3d"].model_command.tokens == tokens
        planar = law.realizations["2d"]
        assert planar.model_command is law.realizations["3d"].model_command
        assert planar.wrapper_parameter == "plane_type"
        assert planar.wrapper_commands[0].tokens == ("material", "PlaneStress")
        assert planar.wrapper_commands[1].tokens == ("material", "PlaneStrain")
        assert "continuum_mechanics" in law.supported_responses
    for key in ("bilinear_j2", "cdp"):
        assert CATALOG.material(key).requires_nlgeom is False
    for key, tokens in expected.items():
        law = CATALOG.material(key)
        assert law.solver_token == tokens[-1]
        assert law.wrapper_parameters == ("plane_type",)
        assert "plane_type" not in {item.key for item in law.user_parameters}
    for key in ("blatz_ko", "mooney_rivlin", "yeoh"):
        assert CATALOG.material(key).requires_nlgeom is True
    for formulation in CATALOG.formulations.values():
        assert formulation.traits.constitutive_requirements == ("continuum_mechanics",)


def test_nonlinear_material_parameter_validation() -> None:
    bilinear = CATALOG.material("bilinear_j2")
    problems = bilinear.validate_parameters(
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.5,
            "yield_stress": megapascal.quantity(250.0),
        }
    )
    assert any("poissons_ratio" in problem for problem in problems)

    blatz = CATALOG.material("blatz_ko")
    problems = blatz.validate_parameters(
        {"young_modulus": megapascal.quantity(10.0), "poissons_ratio": -0.6}
    )
    assert any("poissons_ratio" in problem for problem in problems)

    yeoh = CATALOG.material("yeoh")
    problems = yeoh.validate_parameters(
        {
            "a0": (megapascal.quantity(1.0), megapascal.quantity(-0.2)),
            "a1": (megapascal.quantity(100.0),),
        }
    )
    assert any("equal-length" in problem for problem in problems)

    problems = yeoh.validate_parameters({"a0": (), "a1": ()})
    assert any("a0" in problem and "empty" in problem for problem in problems)

    cdp = CATALOG.material("cdp")
    assert cdp.parameters[0].key == "young_modulus"
    assert [item.key for item in cdp.parameters] == [
        "young_modulus",
        "poissons_ratio",
        "crack_stress",
        "crush_stress",
        "crack_energy",
        "crush_energy",
        "tension_hardening",
        "compression_hardening",
        "tension_stiffness_ratio",
        "compression_stiffness_ratio",
        "dilatancy",
        "biaxial_ratio",
        "stiffness_recovery",
        "density",
        "plane_type",
    ]
    valid = {
        "young_modulus": megapascal.quantity(32800.0),
        "poissons_ratio": 0.2,
        "crack_stress": megapascal.quantity(3.0),
        "crush_stress": megapascal.quantity(38.4),
        "crack_energy": megapascal.quantity(8.0e-3),
        "crush_energy": megapascal.quantity(0.8),
        "tension_hardening": 0.5,
        "compression_hardening": 4.0,
        "tension_stiffness_ratio": 0.6,
        "compression_stiffness_ratio": 0.9,
        "dilatancy": 0.2,
        "biaxial_ratio": 1.16,
        "stiffness_recovery": 0.2,
    }
    assert cdp.validate_parameters(valid) == ()
    for key, invalid in (
        ("young_modulus", megapascal.quantity(0.0)),
        ("poissons_ratio", 0.5),
        ("crack_stress", megapascal.quantity(-1.0)),
        ("crush_stress", megapascal.quantity(0.0)),
        ("crack_energy", megapascal.quantity(0.0)),
        ("crush_energy", megapascal.quantity(-1.0)),
        ("tension_hardening", 1.0),
        ("compression_hardening", 1.0),
        ("tension_stiffness_ratio", 0.0),
        ("compression_stiffness_ratio", 1.0),
        ("dilatancy", -0.1),
        ("biaxial_ratio", 1.0),
        ("stiffness_recovery", 1.1),
    ):
        problems = cdp.validate_parameters({**valid, key: invalid})
        assert any(key in problem for problem in problems), (key, problems)


def test_dof_tokens() -> None:
    assert CATALOG.dof_token("UX") == "1"
    assert CATALOG.dof_token("ROTZ") == "6"
    with pytest.raises(KeyError):
        CATALOG.dof_token("UQ")


def test_amplitude_tabular_command_declaration() -> None:
    command = CATALOG.command("amplitude.tabular")
    assert command.tokens == ("amplitude", "Tabular")
    assert command.tag_namespace == "amplitude"
    assert command.field_names == ("tag", "file")
    assert command.field("tag").value_type is ValueType.INTEGER
    assert command.field("file").value_type is ValueType.TEXT


def test_constraint_catalog_declarations_and_dof_aliases() -> None:
    from suanpan_fem.catalog.constraints import (
        CONSTRAINT_KEYS,
        CONSTRAINT_TYPES,
        CONSTRAINTS,
        MPC,
        MULTIPOINT,
    )

    assert CATALOG.constraint("mpc") is MPC
    assert CONSTRAINTS == {"mpc": MPC}
    assert MULTIPOINT is MPC
    assert CONSTRAINT_KEYS == CONSTRAINT_TYPES == ("mpc",)
    assert MPC.solver_token == "mpc"
    assert MPC.command.tokens == ("mpc",)
    assert MPC.command.tag_namespace == "constraint"
    assert MPC.command.field_names == ("tag", "amplitude", "magnitude", "terms")
    assert MPC.amplitude_field == "amplitude"
    assert MPC.term_fields == ("terms",)
    assert MPC.parameter_names == ("magnitude", "terms")
    assert MPC.parameter("magnitude").required is False
    assert MPC.parameter("magnitude").default == 0.0
    assert MPC.parameter("terms").value_type is ValueType.MATRIX
    assert MPC.parameter("terms").required is True
    assert MPC.default_parameters() == {"magnitude": 0.0}

    assert MPC.validate_parameters({"terms": (("2", "UY", -1.0),)}) == ()
    problems = MPC.validate_parameters(
        {"magnitude": "large", "terms": (), "invented": 1},
    )
    assert any("unknown parameter 'invented'" in problem for problem in problems)
    assert any("magnitude" in problem for problem in problems)
    assert any("terms" in problem and "empty" in problem for problem in problems)
    assert any(
        "terms" in problem and "required" in problem for problem in MPC.validate_parameters({})
    )

    assert CATALOG.dof_name("u1") == "UX"
    assert CATALOG.dof_name("U2") == "UY"
    assert CATALOG.dof_name("u3") == "UZ"
    assert CATALOG.dof_name("UR1") == "ROTX"
    assert CATALOG.dof_name("5") == "ROTY"
    assert CATALOG.dof_name("rotz") == "ROTZ"
    with pytest.raises(KeyError):
        CATALOG.dof_name("UQ")


@pytest.mark.parametrize("indices", [(-1, 1, 2), (0, 1, 6), (0, 0, 2), (False, 1, 2), (0, 1.0, 2)])
def test_output_catalog_requires_distinct_in_range_source_indices(indices):
    output = replace(CATALOG.output("U"), source_component_indices=indices)
    catalog = replace(CATALOG, outputs={**CATALOG.outputs, "U": output})
    assert "catalog.output.source_index" in {item.code for item in catalog.validate()}


@pytest.mark.parametrize(
    "change",
    [
        {"storage_components": 7},
        {"vtk_array_name": "Displacement"},
        {"frame": "local"},
        {"adaptive_grouping": True},
        {"grouping": "material"},
        {"dimension": TIME},
    ],
)
def test_output_layout_changes_catalog_fingerprint(change):
    output = replace(CATALOG.output("U"), **change)
    catalog = replace(CATALOG, outputs={**CATALOG.outputs, "U": output})
    assert catalog.fingerprint() != CATALOG.fingerprint()


@pytest.mark.parametrize("key", sorted(CATALOG.topologies))
def test_host_connectivity_round_trip(key):
    topology = CATALOG.topology(key)
    nodes = tuple(5 * i + 2 for i in range(topology.node_count))
    assert topology.connectivity_to_host(topology.connectivity_from_host(nodes)) == nodes
    with pytest.raises(ValueError, match="connectivity length"):
        topology.connectivity_to_host(nodes[:-1])


def test_section_quadrature_limits():
    for key, minimum in (
        ("rectangle_2d", 1),
        ("rectangle_3d", 3),
        ("circle_2d", 2),
        ("circle_3d", 2),
    ):
        count = CATALOG.section(key).parameter("int_pt")
        assert count.validate(minimum - 1)
        assert not count.validate(minimum)
        assert not count.validate(20)
        assert count.validate(21)
