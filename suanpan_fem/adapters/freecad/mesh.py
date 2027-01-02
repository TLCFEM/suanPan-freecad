"""FreeCAD mesh access and canonical connectivity conversion."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

import FreeCAD

from ...catalog.registry import CATALOG
from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef
from ...framework.model import CellRecord, MeshSnapshot, NodeRecord
from .identity import object_origin

__all__ = [
    "MeshExtraction",
    "element_topology",
    "extract_mesh",
    "mm_to_metres",
]


#: Conversion factor from FreeCAD's internal millimetre to SI metres.
def mm_to_metres() -> float:
    """Return the millimetre-to-metre factor resolved through FreeCAD's unit system."""
    return float(FreeCAD.Units.Quantity(1.0, "mm").getValueAs("m"))


_VOLUME_TOPOLOGY: Mapping[int, str] = {
    4: "tetra4",
    8: "hexa8",
    20: "hexa20",
}

_FACE_TOPOLOGY: Mapping[int, str] = {
    3: "tria3",
    6: "tria6",
    4: "quad4",
    8: "quad8",
}

_EDGE_TOPOLOGY: Mapping[int, str] = {
    2: "line2",
}


def element_topology(shape: str, node_count: int) -> str | None:
    """Return the supported topology key for a FreeCAD element shape and node count."""
    if shape == "Volume":
        return _VOLUME_TOPOLOGY.get(node_count)
    if shape == "Face":
        return _FACE_TOPOLOGY.get(node_count)
    if shape == "Edge":
        return _EDGE_TOPOLOGY.get(node_count)
    return None


class MeshExtraction:
    """A mesh snapshot plus the cell-to-topology map needed by later extraction stages."""

    def __init__(
        self,
        snapshot: MeshSnapshot,
        topology_by_cell: Mapping[str, str],
        host_object: object,
    ) -> None:
        self.snapshot = snapshot
        self.topology_by_cell = topology_by_cell
        self.host_object = host_object

    @property
    def dimension(self) -> int:
        """Return the analysis dimension implied by the extracted cells."""
        return self.snapshot.dimension


def extract_mesh(
    mesh_obj: object,
    document: str,
) -> tuple[MeshExtraction | None, tuple]:
    """Extract a host mesh into an SI, canonical-order mesh snapshot.

    Supported volume elements are tetra4, hexa8, and hexa20; supported face elements are tria3,
    tria6, quad4, and quad8; supported edge elements are line2. Volume elements take precedence
    over face elements, which take precedence over edge elements. Elements with unsupported node
    counts are reported as diagnostics and excluded; if no supported element remains the
    extraction fails.
    """
    bag = DiagnosticBag()
    mesh_origin = object_origin(document, mesh_obj)
    fem_mesh = getattr(mesh_obj, "FemMesh", None)
    if fem_mesh is None:
        bag.error(
            "freecad.mesh.missing",
            "the selected mesh object has no FemMesh",
            mesh_origin,
        )
        return None, bag.items

    volumes = tuple(getattr(fem_mesh, "Volumes", ()) or ())
    faces = tuple(getattr(fem_mesh, "Faces", ()) or ())
    edges = tuple(getattr(fem_mesh, "Edges", ()) or ())
    if volumes:
        shape = "Volume"
        element_ids = volumes
        dimension = 3
    elif faces:
        shape = "Face"
        element_ids = faces
        dimension = 2
    elif edges:
        shape = "Edge"
        element_ids = edges
        dimension = 3
    else:
        bag.error(
            "freecad.mesh.empty",
            "the mesh contains no volume, face, or edge elements",
            mesh_origin,
        )
        return None, bag.items

    factor = mm_to_metres()
    all_nodes: Mapping[int, object] = dict(getattr(fem_mesh, "Nodes", {}) or {})
    topology_by_cell: dict[str, str] = {}
    cells: list[CellRecord] = []
    used_nodes: set[int] = set()

    for element_id in sorted(element_ids):
        cell_key = str(element_id)
        origin = replace(mesh_origin, subelement=cell_key)
        host_nodes = tuple(int(node) for node in fem_mesh.getElementNodes(element_id))
        topology_key = element_topology(shape, len(host_nodes))
        if topology_key is None:
            bag.error(
                "freecad.mesh.unsupported",
                f"element {element_id} has {len(host_nodes)} nodes and no supported "
                f"{shape.lower()} topology",
                origin,
            )
            continue
        missing = [node for node in host_nodes if node not in all_nodes]
        if missing:
            bag.error(
                "freecad.mesh.node",
                f"element {element_id} references missing nodes {missing}",
                origin,
            )
            continue
        topology = CATALOG.topology(topology_key)
        canonical_nodes = topology.connectivity_from_host(host_nodes)
        cells.append(
            CellRecord(
                EntityRef("cell", cell_key, origin),
                topology_key,
                element_id,
                tuple(map(str, canonical_nodes)),
                origin,
            )
        )
        topology_by_cell[cell_key] = topology_key
        used_nodes.update(canonical_nodes)

    if not cells:
        bag.error(
            "freecad.mesh.no_supported",
            "the mesh contains no supported elements",
            mesh_origin,
        )
        return None, bag.items

    nodes: list[NodeRecord] = []
    for node_id in sorted(used_nodes):
        point = all_nodes[node_id]
        key = str(node_id)
        origin = replace(mesh_origin, subelement=key)
        nodes.append(
            NodeRecord(
                EntityRef("node", key, origin),
                (
                    float(point.x) * factor,
                    float(point.y) * factor,
                    float(point.z) * factor,
                ),
                node_id,
                origin,
            )
        )

    if shape == "Edge":
        dimension = 2 if all(abs(node.coordinates[2]) <= 1e-12 for node in nodes) else 3

    snapshot = MeshSnapshot(
        name=str(getattr(mesh_obj, "Name", "mesh")),
        dimension=dimension,
        nodes=tuple(nodes),
        cells=tuple(cells),
    )
    return MeshExtraction(snapshot, topology_by_cell, mesh_obj), bag.items


def is_solid(fem_mesh: object) -> bool:
    """Return whether *fem_mesh* contains volume elements."""
    return bool(getattr(fem_mesh, "Volumes", ()) or ())
