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
Abaqus order for ``C3D4``, ``C3D8`` and ``C3D20`` elements, and uses its
``DKTS3`` three-node shell element for triangular face meshes.  The conversion
is therefore a fixed permutation of the node list returned by
``FemMesh.getElementNodes``.  Keeping the mappings in one place makes it
straightforward to add further element types later.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import UnsupportedElementError


# Both permutations are one-based.  ``abaqus_to_freecad[j]`` is the FreeCAD
# index of the node that Abaqus/suanPan calls node ``j + 1``, and
# ``freecad_to_abaqus`` is its inverse.  The Abaqus side is the node order used
# by ``FemMesh.cpp`` (``elemOrderMap``) for the CalculiX ``C3D*`` elements.
@dataclass(frozen=True)
class ElementMapping:
    """A supported element type, its node ordering and material family."""

    name: str
    node_count: int
    abaqus_to_freecad: tuple[int, ...]
    freecad_to_abaqus: tuple[int, ...]
    options: str = ""
    material_type: str = "Elastic3D"

    @property
    def is_shell(self) -> bool:
        """Whether this element represents a shell/face element."""

        return self.material_type == "Elastic2D"

    def to_abaqus(self, freecad_nodes: list[int] | tuple[int, ...]) -> list[int]:
        """Return *freecad_nodes* in Abaqus/suanPan order."""

        if len(freecad_nodes) != self.node_count:
            raise UnsupportedElementError(
                f"{self.name} requires {self.node_count} nodes, got {len(freecad_nodes)}"
            )
        return [freecad_nodes[index - 1] for index in self.abaqus_to_freecad]

    def to_freecad(self, abaqus_nodes: list[int] | tuple[int, ...]) -> list[int]:
        """Return *abaqus_nodes* in FreeCAD internal order."""

        if len(abaqus_nodes) != self.node_count:
            raise UnsupportedElementError(
                f"{self.name} requires {self.node_count} nodes, got {len(abaqus_nodes)}"
            )
        return [abaqus_nodes[index - 1] for index in self.freecad_to_abaqus]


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
    # suanPan defaults C3D20 to a reduced 2x2x2 scheme.  The fourteen-point
    # Irons scheme is more robust for the simple static models supported here.
    options="false",
)

DKTS3 = ElementMapping(
    name="DKTS3",
    node_count=3,
    abaqus_to_freecad=(1, 2, 3),
    freecad_to_abaqus=(1, 2, 3),
    material_type="Elastic2D",
)

SUPPORTED_ELEMENTS: tuple[ElementMapping, ...] = (C3D4, C3D8, C3D20, DKTS3)

_BY_NODE_COUNT = {mapping.node_count: mapping for mapping in SUPPORTED_ELEMENTS}
_SOLID_BY_NODE_COUNT = {
    mapping.node_count: mapping for mapping in SUPPORTED_ELEMENTS if not mapping.is_shell
}
_SHELL_BY_NODE_COUNT = {
    mapping.node_count: mapping for mapping in SUPPORTED_ELEMENTS if mapping.is_shell
}


def mapping_for_node_count(node_count: int, *, shell: bool | None = None) -> ElementMapping:
    """Return the supported mapping for a given element node count.

    Pass ``shell=True`` for face elements and ``shell=False`` for volume
    elements when the node count alone would be ambiguous.
    """

    if shell is None:
        table = _BY_NODE_COUNT
    elif shell:
        table = _SHELL_BY_NODE_COUNT
    else:
        table = _SOLID_BY_NODE_COUNT

    try:
        return table[node_count]
    except KeyError as error:
        kind = "Face" if shell else "Volume" if shell is False else None
        subject = f"{kind} elements" if kind else "Elements"
        raise UnsupportedElementError(
            f"{subject} with {node_count} nodes are not supported by the suanPan backend"
        ) from error


@dataclass(frozen=True)
class ElementRecord:
    """A volume or face element ready to be written to the suanPan input deck."""

    tag: int
    mapping: ElementMapping
    nodes: tuple[int, ...]

    @property
    def is_shell(self) -> bool:
        return self.mapping.is_shell


class MeshConverter:
    """Extract nodes and bulk or face elements from a ``Fem::FemMesh``."""

    def __init__(self, femmesh):
        self.femmesh = femmesh
        # ``FemMesh.Volumes`` and ``FemMesh.Faces`` return fresh dictionaries on
        # every access in FreeCAD.  Snapshot them once so large meshes are not
        # copied repeatedly while converting elements.
        self._volumes = femmesh.Volumes
        self._faces = {} if self._volumes else femmesh.Faces

    @property
    def is_shell(self) -> bool:
        """Return whether this mesh contains face elements rather than volumes."""

        return not self._volumes and bool(self._faces)

    def nodes(self) -> dict[int, object]:
        """Return ``{node_tag: FreeCAD.Vector}`` in ascending node order."""

        nodes = self.femmesh.Nodes
        return {tag: nodes[tag] for tag in sorted(nodes)}

    def elements(self) -> list[ElementRecord]:
        """Return all volume or face elements in suanPan ordering."""

        if self.is_shell or not self._volumes:
            shell = bool(self._faces)
            tags = sorted(self._faces)
        else:
            shell = False
            tags = sorted(self._volumes)

        records: list[ElementRecord] = []
        for tag in tags:
            internal_nodes = list(self.femmesh.getElementNodes(tag))
            mapping = mapping_for_node_count(len(internal_nodes), shell=shell)
            records.append(
                ElementRecord(
                    tag=tag,
                    mapping=mapping,
                    nodes=tuple(mapping.to_abaqus(internal_nodes)),
                )
            )
        return records

    def element_count(self) -> int:
        """Return the number of volume or face elements in the mesh."""

        if self.is_shell:
            return len(self._faces)
        return len(self._volumes)


def add_volume_in_abaqus_order(femmesh, abaqus_nodes, tag: int) -> None:
    """Add a volume element to *femmesh* using Abaqus node ordering.

    This helper is primarily useful for examples and tests, where meshes are
    constructed programmatically instead of being generated by Gmsh.
    """

    mapping = mapping_for_node_count(len(abaqus_nodes), shell=False)
    femmesh.addVolume(mapping.to_freecad(list(abaqus_nodes)), tag)


def add_face_in_abaqus_order(femmesh, abaqus_nodes, tag: int) -> None:
    """Add a triangular face element using suanPan node ordering."""

    mapping = mapping_for_node_count(len(abaqus_nodes), shell=True)
    femmesh.addFace(mapping.to_freecad(list(abaqus_nodes)), tag)
