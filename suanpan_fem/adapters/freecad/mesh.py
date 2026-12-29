"""FreeCAD mesh access and canonical connectivity conversion."""

from __future__ import annotations

from collections.abc import Mapping

import FreeCAD

from ...catalog.registry import CATALOG
from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import CellRecord, MeshSnapshot, NodeRecord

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


def _origin(document: str, obj: object, subelement: str | None = None) -> OriginRef:
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
        subelement=subelement,
    )


def _node_key(node_id: int) -> str:
    return str(node_id)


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
    fem_mesh = getattr(mesh_obj, "FemMesh", None)
    if fem_mesh is None:
        bag.error(
            "freecad.mesh.missing",
            "the selected mesh object has no FemMesh",
            _origin(document, mesh_obj),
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
            _origin(document, mesh_obj),
        )
        return None, bag.items

    factor = mm_to_metres()
    all_nodes: Mapping[int, object] = dict(getattr(fem_mesh, "Nodes", {}) or {})
    topology_by_cell: dict[str, str] = {}
    cells: list[CellRecord] = []
    used_nodes: set[int] = set()

    for element_id in sorted(element_ids):
        host_nodes = tuple(int(node) for node in fem_mesh.getElementNodes(element_id))
        topology_key = element_topology(shape, len(host_nodes))
        if topology_key is None:
            bag.error(
                "freecad.mesh.unsupported",
                f"element {element_id} has {len(host_nodes)} nodes and no supported "
                f"{shape.lower()} topology",
                _origin(document, mesh_obj, str(element_id)),
            )
            continue
        missing = [node for node in host_nodes if node not in all_nodes]
        if missing:
            bag.error(
                "freecad.mesh.node",
                f"element {element_id} references missing nodes {missing}",
                _origin(document, mesh_obj, str(element_id)),
            )
            continue
        topology = CATALOG.topology(topology_key)
        canonical_nodes = topology.connectivity_from_host(host_nodes)
        cell_key = str(element_id)
        cells.append(
            CellRecord(
                EntityRef("cell", cell_key, _origin(document, mesh_obj, str(element_id))),
                topology_key,
                element_id,
                tuple(_node_key(node) for node in canonical_nodes),
                _origin(document, mesh_obj, str(element_id)),
            )
        )
        topology_by_cell[cell_key] = topology_key
        used_nodes.update(canonical_nodes)

    if not cells:
        bag.error(
            "freecad.mesh.no_supported",
            "the mesh contains no supported elements",
            _origin(document, mesh_obj),
        )
        return None, bag.items

    nodes: list[NodeRecord] = []
    for node_id in sorted(used_nodes):
        point = all_nodes[node_id]
        nodes.append(
            NodeRecord(
                EntityRef("node", _node_key(node_id), _origin(document, mesh_obj, str(node_id))),
                (
                    float(point.x) * factor,
                    float(point.y) * factor,
                    float(point.z) * factor,
                ),
                node_id,
                _origin(document, mesh_obj, str(node_id)),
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
