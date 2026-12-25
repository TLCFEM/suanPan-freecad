# Copyright (C) 2017-2027 Theodore Chang
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Translate FreeCAD finite element meshes into suanPan element connectivity.

FreeCAD stores solid element nodes in its own internal order.  suanPan uses the
Abaqus order for ``C3D4``, ``C3D8`` and ``C3D20`` elements.  The conversion is
therefore a fixed permutation of the node list returned by
``FemMesh.getElementNodes``.  Keeping the permutations in one place makes it
straightforward to add further element types later.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import UnsupportedElementError


# A mapping is stored from the point of view of the FreeCAD internal order.
# ``freecad_to_abaqus[i]`` is the one-based index in the Abaqus order of the
# node at one-based FreeCAD index ``i + 1``.  ``abaqus_to_freecad`` is its
# inverse and is used when constructing a FreeCAD mesh from Abaqus data.
@dataclass(frozen=True)
class ElementMapping:
    """A supported bulk element type and its node ordering."""

    name: str
    node_count: int
    abaqus_to_freecad: tuple[int, ...]
    freecad_to_abaqus: tuple[int, ...]
    options: str = ""

    def to_abaqus(self, freecad_nodes: list[int] | tuple[int, ...]) -> list[int]:
        """Return *freecad_nodes* in Abaqus/suanPan order."""

        if len(freecad_nodes) != self.node_count:
            raise UnsupportedElementError(
                f"{self.name} requires {self.node_count} nodes, got {len(freecad_nodes)}"
            )
        return [freecad_nodes[index - 1] for index in self.freecad_to_abaqus]

    def to_freecad(self, abaqus_nodes: list[int] | tuple[int, ...]) -> list[int]:
        """Return *abaqus_nodes* in FreeCAD internal order."""

        if len(abaqus_nodes) != self.node_count:
            raise UnsupportedElementError(
                f"{self.name} requires {self.node_count} nodes, got {len(abaqus_nodes)}"
            )
        return [abaqus_nodes[index - 1] for index in self.abaqus_to_freecad]


C3D4 = ElementMapping(
    name="C3D4",
    node_count=4,
    abaqus_to_freecad=(2, 1, 3, 4),
    freecad_to_abaqus=(2, 1, 3, 4),
)

C3D8 = ElementMapping(
    name="C3D8",
    node_count=8,
    abaqus_to_freecad=(6, 7, 8, 5, 2, 3, 4, 1),
    freecad_to_abaqus=(8, 5, 6, 7, 4, 1, 2, 3),
)

C3D20 = ElementMapping(
    name="C3D20",
    node_count=20,
    abaqus_to_freecad=(6, 7, 8, 5, 2, 3, 4, 1, 14, 15, 16, 13, 10, 11, 12, 9, 18, 19, 20, 17),
    freecad_to_abaqus=(8, 5, 6, 7, 4, 1, 2, 3, 16, 13, 14, 15, 12, 9, 10, 11, 20, 17, 18, 19),
    # suanPan defaults C3D20 to a reduced 2x2x2 scheme.  The fully integrated
    # Irons scheme is more robust for the simple static models supported here.
    options="false",
)

SUPPORTED_ELEMENTS: tuple[ElementMapping, ...] = (C3D4, C3D8, C3D20)

_BY_NODE_COUNT = {mapping.node_count: mapping for mapping in SUPPORTED_ELEMENTS}


def mapping_for_node_count(node_count: int) -> ElementMapping:
    """Return the supported mapping for a given element node count."""

    try:
        return _BY_NODE_COUNT[node_count]
    except KeyError as error:
        raise UnsupportedElementError(
            f"Elements with {node_count} nodes are not supported by the suanPan backend"
        ) from error


@dataclass(frozen=True)
class ElementRecord:
    """A volume element ready to be written to the suanPan input deck."""

    tag: int
    mapping: ElementMapping
    nodes: tuple[int, ...]


class MeshConverter:
    """Extract nodes and bulk elements from a ``Fem::FemMesh``."""

    def __init__(self, femmesh):
        self.femmesh = femmesh

    def nodes(self) -> dict[int, object]:
        """Return ``{node_tag: FreeCAD.Vector}`` in ascending node order."""

        return {tag: self.femmesh.Nodes[tag] for tag in sorted(self.femmesh.Nodes)}

    def elements(self) -> list[ElementRecord]:
        """Return all volume elements in suanPan ordering."""

        records: list[ElementRecord] = []
        for tag in sorted(self.femmesh.Volumes):
            internal_nodes = list(self.femmesh.getElementNodes(tag))
            mapping = mapping_for_node_count(len(internal_nodes))
            records.append(
                ElementRecord(
                    tag=tag,
                    mapping=mapping,
                    nodes=tuple(mapping.to_abaqus(internal_nodes)),
                )
            )
        return records

    def element_count(self) -> int:
        """Return the number of volume elements in the mesh."""

        return len(self.femmesh.Volumes)


def add_volume_in_abaqus_order(femmesh, abaqus_nodes, tag: int) -> None:
    """Add a volume element to *femmesh* using Abaqus node ordering.

    This helper is primarily useful for examples and tests, where meshes are
    constructed programmatically instead of being generated by Gmsh.
    """

    mapping = mapping_for_node_count(len(abaqus_nodes))
    femmesh.addVolume(mapping.to_freecad(list(abaqus_nodes)), tag)
