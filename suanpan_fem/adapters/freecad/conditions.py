"""Native FreeCAD constraint and load object adapters."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import FreeCAD
from femmesh import meshtools

from ...framework.amplitude import parse_amplitude_rows
from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import (
    AmplitudeDefinition,
    DofValue,
    LoadCondition,
    MeshSnapshot,
    NodalLoad,
    SupportCondition,
    SurfaceLoad,
    Vector3,
)

__all__ = ["boundary_facets", "extract_loads", "extract_supports"]

#: Degrees of freedom that carry a prescribed value in FreeCAD's displacement object.
_TRANSLATIONS = (
    ("UX", "xFree", "xDisplacement"),
    ("UY", "yFree", "yDisplacement"),
    ("UZ", "zFree", "zDisplacement"),
)
_ROTATIONS = (
    ("ROTX", "rotxFree", "xRotation"),
    ("ROTY", "rotyFree", "yRotation"),
    ("ROTZ", "rotzFree", "zRotation"),
)


def _origin(document: str, obj: object, subelement: str | None = None) -> OriginRef:
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
        subelement=subelement,
    )


def _node_key(node_id: object) -> str:
    return str(int(node_id))


def _resolve_nodes(femobj: Mapping[str, object], known: set[str]) -> tuple[str, ...]:
    nodes = femobj.get("Nodes") or ()
    resolved: list[str] = []
    seen: set[str] = set()
    for node in nodes:
        key = _node_key(node)
        if key in known and key not in seen:
            resolved.append(key)
            seen.add(key)
    return tuple(resolved)


def _extract_amplitude(
    obj: object,
    document: str,
    bag: DiagnosticBag,
    definitions: dict[str, AmplitudeDefinition],
) -> str | None:
    """Read an enabled tabular amplitude from a force or displacement constraint."""
    if not bool(getattr(obj, "EnableAmplitude", False)):
        return None
    key = str(getattr(obj, "Name", ""))
    origin = _origin(document, obj)
    if not key:
        bag.error(
            "freecad.amplitude.name",
            f"constraint {getattr(obj, 'Label', '')!r} with an amplitude has no name",
            origin,
        )
        return None
    rows = tuple(str(value) for value in (getattr(obj, "AmplitudeValues", ()) or ()))
    points, issues = parse_amplitude_rows(rows)
    for issue in issues:
        bag.error(
            "freecad.amplitude.invalid",
            f"amplitude on constraint {getattr(obj, 'Label', key)!r} is invalid: {issue}",
            origin,
        )
    definitions[key] = AmplitudeDefinition(
        EntityRef("amplitude", key, origin),
        points,
        origin,
    )
    return key


def extract_supports(
    member: object,
    mesh: MeshSnapshot,
    active_dofs: Sequence[str],
    document: str,
) -> tuple[tuple[SupportCondition, ...], tuple[AmplitudeDefinition, ...], tuple]:
    """Convert FreeCAD fixed and displacement constraints into framework supports."""
    bag = DiagnosticBag()
    known = {node.key for node in mesh.nodes}
    active = tuple(active_dofs)
    supports: list[SupportCondition] = []
    amplitudes: dict[str, AmplitudeDefinition] = {}

    for index, femobj in enumerate(getattr(member, "cons_fixed", ()) or (), start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        nodes = _resolve_nodes(femobj, known)
        if not nodes:
            bag.error(
                "freecad.support.empty",
                f"fixed constraint {getattr(obj, 'Label', index)!r} resolves to no mesh nodes",
                _origin(document, obj),
            )
            continue
        supports.append(
            SupportCondition(
                EntityRef("support", str(getattr(obj, "Name", index)), _origin(document, obj)),
                "dirichlet",
                nodes,
                tuple(DofValue(dof, 0.0) for dof in active),
                _origin(document, obj),
                tuple(active),
            )
        )

    for index, femobj in enumerate(getattr(member, "cons_displacement", ()) or (), start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        nodes = _resolve_nodes(femobj, known)
        if not nodes:
            bag.error(
                "freecad.support.empty",
                f"displacement constraint {getattr(obj, 'Label', index)!r} resolves to no "
                "mesh nodes",
                _origin(document, obj),
            )
            continue
        values = _prescribed_values(obj, active)
        if not values:
            continue
        amplitude = _extract_amplitude(obj, document, bag, amplitudes)
        # A zero prescribed value is a Dirichlet boundary condition, not a displacement load.
        trivial = amplitude is None and all(item.value == 0 for item in values)
        supports.append(
            SupportCondition(
                EntityRef("support", str(getattr(obj, "Name", index)), _origin(document, obj)),
                "dirichlet" if trivial else "prescribed_displacement",
                nodes,
                tuple(values),
                _origin(document, obj),
                tuple(active),
                amplitude,
            )
        )

    return tuple(supports), tuple(amplitudes.values()), bag.items


def _prescribed_values(obj: object, active: Sequence[str]) -> list[DofValue]:
    values: list[DofValue] = []
    for dof, free_attr, value_attr in (*_TRANSLATIONS, *_ROTATIONS):
        if dof not in active:
            continue
        if bool(getattr(obj, free_attr, True)):
            continue
        raw = getattr(obj, value_attr, 0.0)
        unit = "m" if dof.startswith("U") else "rad"
        values.append(DofValue(dof, float(FreeCAD.Units.Quantity(raw).getValueAs(unit))))
    return values


def _direction(obj: object) -> Vector3:
    vector = getattr(obj, "DirectionVector", None)
    if vector is None:
        return Vector3(0.0, 0.0, 0.0)
    return Vector3(float(vector.x), float(vector.y), float(vector.z))


def extract_loads(
    member: object,
    mesh: MeshSnapshot,
    fem_mesh: object,
    document: str,
) -> tuple[tuple[LoadCondition, ...], tuple[AmplitudeDefinition, ...], tuple]:
    """Convert FreeCAD nodal-force and pressure constraints into framework loads."""
    bag = DiagnosticBag()
    known = {node.key for node in mesh.nodes}
    loads: list[LoadCondition] = []
    amplitudes: dict[str, AmplitudeDefinition] = {}
    loads.extend(_extract_forces(member, known, document, amplitudes, bag))
    loads.extend(_extract_pressures(member, mesh, fem_mesh, document, bag))
    return tuple(loads), tuple(amplitudes.values()), bag.items


def _extract_forces(
    member: object,
    known: set[str],
    document: str,
    amplitudes: dict[str, AmplitudeDefinition],
    bag: DiagnosticBag,
) -> list[LoadCondition]:
    conditions: list[LoadCondition] = []
    for index, femobj in enumerate(getattr(member, "cons_force", ()) or (), start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        direction = _direction(obj)
        length = direction.norm()
        if not math.isfinite(length) or length == 0:
            bag.error("freecad.force.direction", "force has no valid direction", origin)
            continue
        nodal: list[NodalLoad] = []
        table = femobj.get("NodeLoadTable") or ()
        for entry in table:
            if (
                not isinstance(entry, tuple | list)
                or len(entry) < 2
                or not isinstance(entry[1], Mapping)
                or not entry[1]
            ):
                bag.error("freecad.force.table", "invalid or empty nodal force table", origin)
                continue
            for node_id, magnitude in entry[1].items():
                try:
                    key = _node_key(node_id)
                except (TypeError, ValueError, OverflowError):
                    bag.error("freecad.force.node", f"invalid force node {node_id!r}", origin)
                    continue
                if key not in known:
                    bag.error("freecad.force.node", f"force references unknown node {key}", origin)
                    continue
                try:
                    value = float(magnitude)
                except (TypeError, ValueError, OverflowError):
                    value = math.nan
                if not math.isfinite(value):
                    bag.error("freecad.force.value", f"invalid force at node {key}", origin)
                    continue
                nodal.append(NodalLoad(key, direction * value, origin))
        if not nodal:
            bag.error("freecad.force.empty", "force resolves to no mesh nodes", origin)
            continue
        amplitude = _extract_amplitude(obj, document, bag, amplitudes)
        conditions.append(
            LoadCondition(
                EntityRef("load", str(getattr(obj, "Name", index)), _origin(document, obj)),
                "nodal_force",
                tuple(nodal),
                _origin(document, obj),
                amplitude=amplitude,
            )
        )
    return conditions


def _face_node_set(fem_mesh: object, target: object, name: str) -> set[str]:
    references = [(target, (name,))]
    nodes = meshtools.get_femnodes_by_references(fem_mesh, references)
    return {_node_key(node) for node in nodes}


def boundary_facets(mesh: MeshSnapshot) -> dict[frozenset[str], tuple[str, tuple[str, ...]]]:
    """Return boundary facets keyed by their node set.

    Volume meshes contribute facets that belong to exactly one element; face meshes contribute the
    element itself. Values store the owning cell and the facet nodes in canonical facet order.
    """
    from ...catalog.registry import CATALOG

    if mesh.dimension == 2:
        facets: dict[frozenset[str], tuple[str, tuple[str, ...]]] = {}
        for cell in mesh.cells:
            facets[frozenset(cell.node_ids)] = (cell.key, cell.node_ids)
        return facets

    counts: dict[frozenset[str], int] = {}
    ordered: dict[frozenset[str], tuple[str, tuple[str, ...]]] = {}
    for cell in mesh.cells:
        topology = CATALOG.topology(cell.topology_key)
        for facet in topology.facets:
            node_ids = tuple(cell.node_ids[index] for index in facet.node_indices)
            key = frozenset(node_ids)
            counts[key] = counts.get(key, 0) + 1
            ordered[key] = (cell.key, node_ids)
    return {key: ordered[key] for key, count in counts.items() if count == 1}


def _extract_pressures(
    member: object,
    mesh: MeshSnapshot,
    fem_mesh: object,
    document: str,
    bag: DiagnosticBag,
) -> list[LoadCondition]:
    facets = boundary_facets(mesh)
    conditions: list[LoadCondition] = []
    for index, femobj in enumerate(getattr(member, "cons_pressure", ()) or (), start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        if bool(getattr(obj, "EnableAmplitude", False)):
            bag.warning(
                "freecad.amplitude.unsupported",
                f"pressure {getattr(obj, 'Label', index)!r} has an amplitude enabled, but "
                "pressure amplitudes are not supported; the pressure will use the default ramp",
                origin,
            )
        pressure = float(FreeCAD.Units.Quantity(obj.Pressure).getValueAs("Pa"))
        reversed_ = bool(getattr(obj, "Reversed", False))
        signed = pressure if reversed_ else -pressure
        surface_loads: list[SurfaceLoad] = []
        seen: set[tuple[str, frozenset[str]]] = set()
        for target, names in _references(obj):
            for name in names:
                node_set = _face_node_set(fem_mesh, target, name)
                matched = False
                for facet_nodes, (cell_id, ordered) in facets.items():
                    if not facet_nodes <= node_set:
                        continue
                    identity = (cell_id, facet_nodes)
                    if identity in seen:
                        matched = True
                        continue
                    seen.add(identity)
                    surface_loads.append(
                        SurfaceLoad(
                            cell_id,
                            ordered,
                            signed,
                            _origin(document, obj, name),
                        )
                    )
                    matched = True
                if not matched:
                    bag.error(
                        "freecad.pressure.region",
                        f"pressure {getattr(obj, 'Label', index)!r} face {name} matches no "
                        "boundary facet",
                        _origin(document, obj, name),
                    )
        if not surface_loads:
            bag.error("freecad.pressure.empty", "pressure resolves to no mesh facets", origin)
        else:
            conditions.append(
                LoadCondition(
                    EntityRef("load", str(getattr(obj, "Name", index)), origin),
                    "surface_pressure",
                    (),
                    origin,
                    tuple(surface_loads),
                )
            )
    return conditions


def _references(obj: object) -> list[tuple[object, tuple[str, ...]]]:
    pairs: list[tuple[object, tuple[str, ...]]] = []
    for reference in getattr(obj, "References", ()) or ():
        target, sub = reference
        names = (sub,) if isinstance(sub, str | bytes) else tuple(str(name) for name in sub)
        pairs.append((target, names))
    return pairs
