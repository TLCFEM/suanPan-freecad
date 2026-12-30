"""Topology declarations: reference shapes, connectivity permutations, and facets."""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

__all__ = [
    "HEXA8",
    "HEXA20",
    "LINE2",
    "QUAD4",
    "QUAD8",
    "TETRA4",
    "TRIA3",
    "TRIA6",
    "FacetDefinition",
    "TopologyDefinition",
]


def _reverse(count: int) -> tuple[int, ...]:
    return tuple(reversed(range(count)))


_TRI_QUADRATURE_3 = (
    ((1.0 / 6.0, 1.0 / 6.0), 1.0 / 6.0),
    ((2.0 / 3.0, 1.0 / 6.0), 1.0 / 6.0),
    ((1.0 / 6.0, 2.0 / 3.0), 1.0 / 6.0),
)


def _gauss_1d(order: int) -> tuple[tuple[float, float], ...]:
    if order == 2:
        a = 1.0 / sqrt(3.0)
        return ((-a, 1.0), (a, 1.0))
    if order == 3:
        a = sqrt(3.0 / 5.0)
        return ((-a, 5.0 / 9.0), (0.0, 8.0 / 9.0), (a, 5.0 / 9.0))
    raise ValueError(f"unsupported Gaussian order {order}")


def _quad_quadrature(order: int) -> tuple[tuple[tuple[float, float], float], ...]:
    return tuple(((r, s), wr * ws) for r, wr in _gauss_1d(order) for s, ws in _gauss_1d(order))


_QUAD_QUADRATURE_2 = _quad_quadrature(2)
_QUAD_QUADRATURE_3 = _quad_quadrature(3)


@dataclass(frozen=True, slots=True)
class FacetDefinition:
    """A boundary facet of a reference topology in canonical node indices.

    Facet node order follows the outward normal convention used for load integration.
    """

    key: str
    node_indices: tuple[int, ...]
    vtk_cell_type: int

    @property
    def node_count(self) -> int:
        """Return the number of facet nodes."""
        return len(self.node_indices)

    def triangles(self) -> tuple[tuple[int, int, int], ...]:
        """Return a fan triangulation of the facet corner nodes in canonical local indices."""
        if self.node_count in (3, 6):
            return (self.node_indices[:3],)
        if self.node_count in (4, 8):
            a, b, c, d = self.node_indices[:4]
            return ((a, b, c), (a, c, d))
        raise ValueError(f"facet {self.key!r} has unsupported node count")

    def reference_shape(self) -> str:
        """Return the reference shape family of this facet."""
        return "triangle" if self.node_count in (3, 6) else "quad"

    def integration_points(self) -> tuple[tuple[tuple[float, ...], float], ...]:
        """Return reference integration points and weights for surface integration.

        Reference domains are the unit triangle and the bi-unit quad. Weights sum to the domain
        measure, so a constant field integrates to the facet area.
        """
        if self.node_count == 3:
            return (((1.0 / 3.0, 1.0 / 3.0), 0.5),)
        if self.node_count == 6:
            return _TRI_QUADRATURE_3
        if self.node_count == 4:
            return _QUAD_QUADRATURE_2
        if self.node_count == 8:
            return _QUAD_QUADRATURE_3
        raise ValueError(f"facet {self.key!r} has unsupported node count")

    def shape_values(self, coordinates: tuple[float, ...]) -> tuple[float, ...]:
        """Evaluate the facet shape functions at reference *coordinates*."""
        r, s = coordinates
        if self.node_count == 3:
            return (1.0 - r - s, r, s)
        if self.node_count == 6:
            l1 = 1.0 - r - s
            l2 = r
            l3 = s
            return (
                l1 * (2.0 * l1 - 1.0),
                l2 * (2.0 * l2 - 1.0),
                l3 * (2.0 * l3 - 1.0),
                4.0 * l1 * l2,
                4.0 * l2 * l3,
                4.0 * l3 * l1,
            )
        if self.node_count == 4:
            return (
                0.25 * (1.0 - r) * (1.0 - s),
                0.25 * (1.0 + r) * (1.0 - s),
                0.25 * (1.0 + r) * (1.0 + s),
                0.25 * (1.0 - r) * (1.0 + s),
            )
        if self.node_count == 8:
            return (
                0.25 * (1.0 - r) * (1.0 - s) * (-r - s - 1.0),
                0.25 * (1.0 + r) * (1.0 - s) * (r - s - 1.0),
                0.25 * (1.0 + r) * (1.0 + s) * (r + s - 1.0),
                0.25 * (1.0 - r) * (1.0 + s) * (-r + s - 1.0),
                0.5 * (1.0 - r * r) * (1.0 - s),
                0.5 * (1.0 + r) * (1.0 - s * s),
                0.5 * (1.0 - r * r) * (1.0 + s),
                0.5 * (1.0 - r) * (1.0 - s * s),
            )
        raise ValueError(f"facet {self.key!r} has unsupported node count")

    def shape_derivatives(self, coordinates: tuple[float, ...]) -> tuple[tuple[float, float], ...]:
        """Evaluate reference-coordinate derivatives of the facet shape functions."""
        r, s = coordinates
        if self.node_count == 3:
            return ((-1.0, -1.0), (1.0, 0.0), (0.0, 1.0))
        if self.node_count == 6:
            l1 = 1.0 - r - s
            l2 = r
            l3 = s
            return (
                (-(4.0 * l1 - 1.0), -(4.0 * l1 - 1.0)),
                (4.0 * l2 - 1.0, 0.0),
                (0.0, 4.0 * l3 - 1.0),
                (4.0 * (l1 - l2), -4.0 * l2),
                (4.0 * l3, 4.0 * l2),
                (-4.0 * l3, 4.0 * (l1 - l3)),
            )
        if self.node_count == 4:
            return (
                (-0.25 * (1.0 - s), -0.25 * (1.0 - r)),
                (0.25 * (1.0 - s), -0.25 * (1.0 + r)),
                (0.25 * (1.0 + s), 0.25 * (1.0 + r)),
                (-0.25 * (1.0 + s), 0.25 * (1.0 - r)),
            )
        if self.node_count == 8:
            return (
                (0.25 * (1.0 - s) * (2.0 * r + s), 0.25 * (1.0 - r) * (r + 2.0 * s)),
                (0.25 * (1.0 - s) * (2.0 * r - s), 0.25 * (1.0 + r) * (-r + 2.0 * s)),
                (0.25 * (1.0 + s) * (2.0 * r + s), 0.25 * (1.0 + r) * (r + 2.0 * s)),
                (0.25 * (1.0 + s) * (2.0 * r - s), 0.25 * (1.0 - r) * (-r + 2.0 * s)),
                (-r * (1.0 - s), -0.5 * (1.0 - r * r)),
                (0.5 * (1.0 - s * s), -(1.0 + r) * s),
                (-r * (1.0 + s), 0.5 * (1.0 - r * r)),
                (-0.5 * (1.0 - s * s), -(1.0 - r) * s),
            )
        raise ValueError(f"facet {self.key!r} has unsupported node count")


@dataclass(frozen=True, slots=True)
class TopologyDefinition:
    """Reference topology and the permutations connecting host, solver, and VTK order.

    Canonical order is the internal positive element order used by facet definitions and solver
    commands. All permutations map *from* the external ordering *to* canonical position, so
    ``canonical[permutation[index]] = external[index]``.
    """

    key: str
    node_count: int
    domain_dimension: int
    vtk_cell_types: tuple[int, ...]
    host_to_canonical: tuple[int, ...]
    solver_to_canonical: tuple[int, ...]
    vtk_to_canonical: tuple[int, ...]
    facets: tuple[FacetDefinition, ...] = ()

    def validate(self) -> tuple[str, ...]:
        """Return problems with permutation shape or VTK identifiers."""
        problems: list[str] = []
        expected = set(range(self.node_count))
        for name, permutation in (
            ("host", self.host_to_canonical),
            ("solver", self.solver_to_canonical),
            ("vtk", self.vtk_to_canonical),
        ):
            if len(permutation) != self.node_count or set(permutation) != expected:
                problems.append(f"topology {self.key!r}: {name} permutation is not a bijection")
        if self.domain_dimension not in (1, 2, 3):
            problems.append(f"topology {self.key!r}: invalid domain dimension")
        if not self.vtk_cell_types:
            problems.append(f"topology {self.key!r}: no VTK cell type declared")
        for facet in self.facets:
            if len(facet.node_indices) not in (3, 4, 6, 8):
                problems.append(
                    f"topology {self.key!r}: facet {facet.key!r} has unsupported node count "
                    f"{len(facet.node_indices)}"
                )
            if any(index not in expected for index in facet.node_indices):
                problems.append(
                    f"topology {self.key!r}: facet {facet.key!r} uses an invalid node index"
                )
        return tuple(problems)

    def connectivity_from_host(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Convert host node indices into canonical order."""
        return _apply(self.host_to_canonical, connectivity)

    def connectivity_from_solver(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Convert solver node indices into canonical order."""
        return _apply(self.solver_to_canonical, connectivity)

    def connectivity_from_vtk(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Convert VTK local connectivity into canonical order."""
        return _apply(self.vtk_to_canonical, connectivity)

    def _external_order(
        self, connectivity: tuple[int, ...], permutation: tuple[int, ...]
    ) -> tuple[int, ...]:
        if len(connectivity) != self.node_count:
            raise ValueError("connectivity length does not match topology")
        return tuple(connectivity[index] for index in permutation)

    def connectivity_to_host(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Restore the FreeCAD node order from canonical connectivity."""
        return self._external_order(connectivity, self.host_to_canonical)

    def connectivity_to_solver(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Convert canonical connectivity into solver input order."""
        return self._external_order(connectivity, self.solver_to_canonical)

    def connectivity_to_vtk(self, connectivity: tuple[int, ...]) -> tuple[int, ...]:
        """Convert canonical connectivity into VTK local order."""
        return self._external_order(connectivity, self.vtk_to_canonical)

    def facet(self, key: str) -> FacetDefinition:
        """Return the facet named *key*."""
        for facet in self.facets:
            if facet.key == key:
                return facet
        raise KeyError(f"topology {self.key!r} has no facet {key!r}")


def _apply(permutation: tuple[int, ...], connectivity: tuple[int, ...]) -> tuple[int, ...]:
    if len(permutation) != len(connectivity):
        raise ValueError("connectivity length does not match topology")
    result = [0] * len(connectivity)
    for external_index, canonical_index in enumerate(permutation):
        result[canonical_index] = connectivity[external_index]
    return tuple(result)


_IDENTITY_2 = (0, 1)
_IDENTITY_3 = (0, 1, 2)
_IDENTITY_4 = (0, 1, 2, 3)
_IDENTITY_6 = (0, 1, 2, 3, 4, 5)
_IDENTITY_8 = (0, 1, 2, 3, 4, 5, 6, 7)
_IDENTITY_20 = tuple(range(20))

LINE2 = TopologyDefinition(
    key="line2",
    node_count=2,
    domain_dimension=1,
    vtk_cell_types=(3,),
    host_to_canonical=_IDENTITY_2,
    solver_to_canonical=_IDENTITY_2,
    vtk_to_canonical=_reverse(2),
)

TRIA3 = TopologyDefinition(
    key="tria3",
    node_count=3,
    domain_dimension=2,
    vtk_cell_types=(5,),
    host_to_canonical=_IDENTITY_3,
    solver_to_canonical=_IDENTITY_3,
    vtk_to_canonical=_reverse(3),
    facets=(FacetDefinition("face", _IDENTITY_3, 5),),
)

TRIA6 = TopologyDefinition(
    key="tria6",
    node_count=6,
    domain_dimension=2,
    vtk_cell_types=(22,),
    host_to_canonical=_IDENTITY_6,
    solver_to_canonical=_IDENTITY_6,
    vtk_to_canonical=_reverse(6),
    facets=(FacetDefinition("face", _IDENTITY_6, 22),),
)

QUAD4 = TopologyDefinition(
    key="quad4",
    node_count=4,
    domain_dimension=2,
    vtk_cell_types=(9,),
    host_to_canonical=_IDENTITY_4,
    solver_to_canonical=_IDENTITY_4,
    vtk_to_canonical=_reverse(4),
    facets=(FacetDefinition("face", _IDENTITY_4, 9),),
)

QUAD8 = TopologyDefinition(
    key="quad8",
    node_count=8,
    domain_dimension=2,
    vtk_cell_types=(23,),
    host_to_canonical=_IDENTITY_8,
    solver_to_canonical=_IDENTITY_8,
    vtk_to_canonical=_reverse(8),
    facets=(FacetDefinition("face", _IDENTITY_8, 23),),
)

TETRA4 = TopologyDefinition(
    key="tetra4",
    node_count=4,
    domain_dimension=3,
    vtk_cell_types=(10,),
    host_to_canonical=(0, 2, 1, 3),
    solver_to_canonical=_IDENTITY_4,
    vtk_to_canonical=_reverse(4),
    facets=(
        FacetDefinition("face0", (0, 2, 1), 5),
        FacetDefinition("face1", (0, 1, 3), 5),
        FacetDefinition("face2", (1, 2, 3), 5),
        FacetDefinition("face3", (0, 3, 2), 5),
    ),
)

HEXA8 = TopologyDefinition(
    key="hexa8",
    node_count=8,
    domain_dimension=3,
    vtk_cell_types=(12,),
    host_to_canonical=_IDENTITY_8,
    solver_to_canonical=_IDENTITY_8,
    vtk_to_canonical=_reverse(8),
    facets=(
        FacetDefinition("face0", (0, 3, 2, 1), 9),
        FacetDefinition("face1", (4, 5, 6, 7), 9),
        FacetDefinition("face2", (0, 1, 5, 4), 9),
        FacetDefinition("face3", (1, 2, 6, 5), 9),
        FacetDefinition("face4", (2, 3, 7, 6), 9),
        FacetDefinition("face5", (3, 0, 4, 7), 9),
    ),
)

HEXA20 = TopologyDefinition(
    key="hexa20",
    node_count=20,
    domain_dimension=3,
    vtk_cell_types=(25,),
    host_to_canonical=_IDENTITY_20,
    solver_to_canonical=_IDENTITY_20,
    vtk_to_canonical=_reverse(20),
    facets=(
        FacetDefinition("face0", (0, 3, 2, 1, 11, 10, 9, 8), 23),
        FacetDefinition("face1", (4, 5, 6, 7, 12, 13, 14, 15), 23),
        FacetDefinition("face2", (0, 1, 5, 4, 8, 17, 12, 16), 23),
        FacetDefinition("face3", (1, 2, 6, 5, 9, 18, 13, 17), 23),
        FacetDefinition("face4", (2, 3, 7, 6, 10, 19, 14, 18), 23),
        FacetDefinition("face5", (3, 0, 4, 7, 11, 16, 15, 19), 23),
    ),
)
