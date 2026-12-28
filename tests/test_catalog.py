"""Catalog integrity and topology convention tests."""

from __future__ import annotations

import pytest
from suanpan_fem.catalog.analysis import (
    ANALYSIS_PROCEDURES,
    ANALYSIS_TYPES,
    AnalysisKind,
    storage_controls,
)
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.catalog.topology import HEXA20, QUAD8, TRIA6
from suanpan_fem.framework.fields import REQUIRED
from suanpan_fem.framework.units import TIME, Quantity


def test_catalog_validates_without_diagnostics() -> None:
    diagnostics = CATALOG.validate()
    assert [item.render() for item in diagnostics] == []


def test_catalog_fingerprint_is_stable() -> None:
    assert CATALOG.fingerprint() == CATALOG.fingerprint()
    assert len(CATALOG.fingerprint()) == 64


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
def test_vtk_order_is_reversed(key: str) -> None:
    topology = CATALOG.topology(key)
    assert topology.vtk_to_canonical == tuple(reversed(range(topology.node_count)))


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


def test_quadratic_and_shell_formulation_traits() -> None:
    cp6 = CATALOG.formulation("membrane.cp6").traits
    cp8 = CATALOG.formulation("membrane.cp8").traits
    assert (cp6.topology_key, cp8.topology_key) == ("tria6", "quad8")
    assert cp6.nodal_dofs == cp8.nodal_dofs == ("UX", "UY")
    assert cp6.output_capabilities == cp8.output_capabilities == ("U", "S", "E")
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
        assert traits.output_capabilities == ("U", "S", "E")
        assert traits.supports_pressure is True
        thickness = CATALOG.formulation(key).command.field("thickness")
        assert thickness.required is thickness_required
        assert (thickness.default is REQUIRED) is thickness_required
        if not thickness_required:
            assert thickness.default.value == pytest.approx(1.0)
    assert CATALOG.formulation("solid.c3d20").traits.topology_key == "hexa20"
    assert CATALOG.formulation("solid.c3d20").traits.output_capabilities == ("U", "S", "E")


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
    assert beam.output_capabilities == ("U", "S", "E")

    planar_beam = CATALOG.formulation("beam.b21").traits
    assert planar_beam.analysis_dimension == 2
    assert planar_beam.nodal_dofs == ("UX", "UY", "ROTZ")
    assert planar_beam.section_families == ("rectangle_2d", "circle_2d")

    assert CATALOG.orientation("beam_3d").linear_command.tokens == ("orientation", "B3DL")
    assert CATALOG.orientation("beam_3d").nonlinear_command.tokens == ("orientation", "B3DC")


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
    assert ANALYSIS_PROCEDURES == {"static": "linear_static"}
    assert ANALYSIS_TYPES == ("static",)


def test_matrix_storage_presets() -> None:
    assert storage_controls("sparse") == {
        "sparse_mat": True,
        "band_mat": False,
        "symm_mat": False,
    }
    assert storage_controls("banded") == {
        "sparse_mat": False,
        "band_mat": True,
        "symm_mat": False,
    }
    assert storage_controls("symmetric") == {
        "sparse_mat": False,
        "band_mat": False,
        "symm_mat": True,
    }
    assert storage_controls("full") == {
        "sparse_mat": False,
        "band_mat": False,
        "symm_mat": False,
    }
    with pytest.raises(ValueError, match="unknown matrix storage mode"):
        storage_controls("unknown")


def test_declared_output_support_matches_kinematics() -> None:
    expected = {
        "membrane.cp3": ("U", "S"),
        "membrane.cp4": ("U", "S"),
        "membrane.cp6": ("U", "S", "E"),
        "membrane.cp8": ("U", "S", "E"),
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
        assert CATALOG.formulation(key).traits.output_capabilities == capabilities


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
        ("solid.c3d8", "I"),
        ("solid.c3d20", True),
    ):
        command = CATALOG.formulation(key).command
        assert command.field("nlgeom").default is False
        if reduced is not None:
            assert command.field("reduced_scheme").default == reduced


def test_pressure_support_matches_the_available_facets() -> None:
    assert CATALOG.formulation("membrane.cp4").traits.supports_pressure is False
    assert CATALOG.formulation("membrane.cp3").traits.supports_pressure is False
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


def test_dof_tokens() -> None:
    assert CATALOG.dof_token("UX") == "1"
    assert CATALOG.dof_token("ROTZ") == "6"
    with pytest.raises(KeyError):
        CATALOG.dof_token("UQ")
