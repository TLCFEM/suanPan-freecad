"""Catalog integrity and topology convention tests."""

from __future__ import annotations

import pytest
from suanpan_fem.catalog.registry import CATALOG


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
    assert CATALOG.default_formulation("quad4", None, 2) == "membrane.cp4"
    assert CATALOG.default_formulation("tria3", None, 2) == "membrane.cp3"
    assert CATALOG.default_formulation("quad4", "shell_thickness", 3) == "shell.s4"
    assert CATALOG.default_formulation("hexa8", None, 2) is None


def test_pressure_support_matches_the_available_facets() -> None:
    assert CATALOG.formulation("membrane.cp4").traits.supports_pressure is False
    assert CATALOG.formulation("membrane.cp3").traits.supports_pressure is False
    assert CATALOG.formulation("solid.c3d8").traits.supports_pressure is True
    assert CATALOG.formulation("solid.c3d4").traits.supports_pressure is True


def test_vtk_cell_type_lookup() -> None:
    assert CATALOG.topology_for_vtk_cell_type(12) == ("hexa8",)
    assert CATALOG.topology_for_vtk_cell_type(9) == ("quad4",)
    assert CATALOG.topology_for_vtk_cell_type(5) == ("tria3",)
    assert CATALOG.topology_for_vtk_cell_type(10) == ("tetra4",)
    assert CATALOG.topology_for_vtk_cell_type(99) == ()


def test_materials_use_3d_models_with_plane_wrappers() -> None:
    law = CATALOG.material("linear_elastic")
    assert set(law.realizations) == {"2d", "3d"}
    solid = law.realizations["3d"]
    assert solid.model_command.tokens == ("material", "Elastic3D")
    assert not solid.is_wrapped
    planar = law.realizations["2d"]
    assert planar.model_command is solid.model_command
    assert planar.wrapper_parameter == "plane_type"
    assert planar.wrapper_commands[0].tokens == ("material", "PlaneStress")
    assert planar.wrapper_commands[1].tokens == ("material", "PlaneStrain")


def test_dof_tokens() -> None:
    assert CATALOG.dof_token("UX") == "1"
    assert CATALOG.dof_token("ROTZ") == "6"
    with pytest.raises(KeyError):
        CATALOG.dof_token("UQ")
