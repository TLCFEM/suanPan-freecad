"""Native FreeCAD material and section object adapters."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import FreeCAD

from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import (
    MaterialAssignment,
    OrientationAssignment,
    SectionAssignment,
    Vector3,
)
from ...framework.units import (
    kilogram_per_cubic_metre,
    metre,
    pascal,
    square_metre,
)

__all__ = ["extract_materials", "extract_orientations", "extract_sections"]


def _origin(document: str, obj: object) -> OriginRef:
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
    )


def _quantity(value: object, unit: str) -> float:
    return float(FreeCAD.Units.Quantity(value).getValueAs(unit))


def _number(value: object) -> float:
    if isinstance(value, int | float):
        return float(value)
    return float(FreeCAD.Units.Quantity(value).Value)


def _reference_pairs(obj: object) -> list[tuple[object, tuple[str, ...]]]:
    pairs: list[tuple[object, tuple[str, ...]]] = []
    for reference in getattr(obj, "References", ()) or ():
        target, sub = reference
        names = (sub,) if isinstance(sub, str | bytes) else tuple(str(name) for name in sub)
        pairs.append((target, names))
    return pairs


def _element_ids(femobj: Mapping[str, object], key: str) -> list[str]:
    """Collect element identifiers from a MeshSetsGetter element-set record."""
    identifiers: list[str] = []
    entries = femobj.get(key)
    if not isinstance(entries, Sequence):
        return identifiers
    for entry in entries:
        if not isinstance(entry, tuple | list):
            continue
        element_list = entry[1] if len(entry) >= 2 else ()
        for item in element_list or ():
            if isinstance(item, tuple | list):
                identifiers.append(str(item[0]))
            else:
                identifiers.append(str(item))
    return identifiers


def _material_parameters(obj: object) -> dict[str, object]:
    material: Mapping[str, object] = dict(getattr(obj, "Material", {}) or {})
    parameters: dict[str, object] = {}
    if "YoungsModulus" in material:
        young = FreeCAD.Units.Quantity(material["YoungsModulus"]).getValueAs("Pa")
        parameters["young_modulus"] = pascal.quantity(young)
    if "PoissonRatio" in material:
        parameters["poissons_ratio"] = _number(material["PoissonRatio"])
    density = material.get("Density")
    if density not in (None, ""):
        rho = FreeCAD.Units.Quantity(density).getValueAs("kg/m^3")
        parameters["density"] = kilogram_per_cubic_metre.quantity(rho)
    return parameters


def extract_materials(
    member: object,
    mesh_cells: Sequence[str],
    document: str,
    plane_type: int | None = None,
) -> tuple[tuple[MaterialAssignment, ...], tuple]:
    """Convert FreeCAD material objects into framework material assignments.

    When *plane_type* is supplied, it records the 2D stress state selected by the analysis model
    space for every extracted material assignment.
    """
    bag = DiagnosticBag()
    entries = list(getattr(member, "mats_linear", ()) or ())
    known_cells = set(mesh_cells)
    assignments: list[MaterialAssignment] = []
    covered: set[str] = set()
    deferred: list[tuple[object, dict[str, object]]] = []

    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        parameters = _material_parameters(obj)
        if plane_type is not None:
            parameters["plane_type"] = plane_type
        if not parameters.get("young_modulus"):
            bag.error(
                "freecad.material.elastic",
                f"material {getattr(obj, 'Label', index)!r} has no Young's modulus",
                origin,
            )
            continue
        if _reference_pairs(obj):
            cells = [
                cell for cell in _element_ids(femobj, "MaterialElements") if cell in known_cells
            ]
            if not cells:
                bag.error(
                    "freecad.material.region",
                    f"material {getattr(obj, 'Label', index)!r} has references but no "
                    "supported elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append((obj, parameters))
            continue

        assignment_id = EntityRef("material", f"{getattr(obj, 'Name', index)}", origin)
        assignments.append(
            MaterialAssignment(
                assignment_id,
                "linear_elastic",
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    remaining = sorted(known_cells - covered)
    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.material.ambiguous",
                f"{len(deferred)} materials have empty references; only one may apply to the "
                "remaining region",
            )
        obj, parameters = deferred[0]
        origin = _origin(document, obj)
        assignment_id = EntityRef("material", str(getattr(obj, "Name", "material")), origin)
        assignments.append(
            MaterialAssignment(
                assignment_id,
                "linear_elastic",
                parameters,
                tuple(remaining),
                origin,
            )
        )
    elif remaining:
        bag.error(
            "freecad.material.unassigned",
            f"{len(remaining)} elements have no material assignment",
        )

    return tuple(assignments), bag.items


def extract_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    *,
    line_behavior: str = "beam",
) -> tuple[tuple[SectionAssignment, ...], tuple]:
    """Convert FreeCAD shell and line geometry objects into section assignments."""
    bag = DiagnosticBag()
    assignments: list[SectionAssignment] = []
    assignments.extend(_extract_shell_sections(member, mesh_cells, dimension, document, bag))
    assignments.extend(
        _extract_line_sections(member, mesh_cells, dimension, document, line_behavior, bag)
    )
    return tuple(assignments), bag.items


def _extract_shell_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    bag: DiagnosticBag,
) -> list[SectionAssignment]:
    known_cells = set(mesh_cells)
    entries = list(getattr(member, "geos_shellthickness", ()) or ())
    if not entries:
        return []

    assignments: list[SectionAssignment] = []
    covered: set[str] = set()
    deferred: list[object] = []
    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        thickness = metre.quantity(FreeCAD.Units.Quantity(obj.Thickness).getValueAs("m"))
        parameters = {"thickness": thickness}
        if _reference_pairs(obj):
            cells = [cell for cell in _element_ids(femobj, "ShellElements") if cell in known_cells]
            if not cells:
                bag.error(
                    "freecad.section.region",
                    f"section {getattr(obj, 'Label', index)!r} has references but no supported "
                    "elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append(obj)
            continue
        assignment_id = EntityRef("section", str(getattr(obj, "Name", index)), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                "shell_thickness",
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.section.ambiguous",
                f"{len(deferred)} section objects have empty references",
            )
        obj = deferred[0]
        origin = _origin(document, obj)
        thickness = metre.quantity(FreeCAD.Units.Quantity(obj.Thickness).getValueAs("m"))
        assignment_id = EntityRef("section", str(getattr(obj, "Name", "section")), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                "shell_thickness",
                {"thickness": thickness},
                tuple(sorted(known_cells - covered)),
                origin,
            )
        )
    elif dimension == 2 and not assignments:
        bag.warning(
            "freecad.section.none",
            "the 2D analysis has no shell-thickness object; a declared default section "
            "will be used",
        )
    return assignments


def _extract_line_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    line_behavior: str,
    bag: DiagnosticBag,
) -> list[SectionAssignment]:
    entries = list(getattr(member, "geos_beamsection", ()) or ())
    if not entries:
        return []
    known_cells = set(mesh_cells)
    assignments: list[SectionAssignment] = []
    covered: set[str] = set()
    deferred: list[object] = []
    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        resolved = _line_section_parameters(obj, dimension, line_behavior, bag, origin)
        if resolved is None:
            continue
        section_key, parameters = resolved
        if _reference_pairs(obj):
            cells = [cell for cell in _element_ids(femobj, "BeamElements") if cell in known_cells]
            if not cells:
                bag.error(
                    "freecad.section.region",
                    f"section {getattr(obj, 'Label', index)!r} has references but no supported "
                    "line elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append(obj)
            continue
        assignment_id = EntityRef("section", str(getattr(obj, "Name", index)), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                section_key,
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.section.ambiguous",
                f"{len(deferred)} line-section objects have empty references",
            )
        obj = deferred[0]
        origin = _origin(document, obj)
        resolved = _line_section_parameters(obj, dimension, line_behavior, bag, origin)
        if resolved is not None:
            section_key, parameters = resolved
            assignment_id = EntityRef("section", str(getattr(obj, "Name", "section")), origin)
            assignments.append(
                SectionAssignment(
                    assignment_id,
                    section_key,
                    parameters,
                    tuple(sorted(known_cells - covered)),
                    origin,
                )
            )
    return assignments


def _length_metres(obj: object, attribute: str) -> float:
    return float(FreeCAD.Units.Quantity(getattr(obj, attribute)).getValueAs("m"))


def _line_section_parameters(
    obj: object,
    dimension: int,
    line_behavior: str,
    bag: DiagnosticBag,
    origin: OriginRef,
) -> tuple[str, dict[str, object]] | None:
    if line_behavior == "truss":
        area = float(FreeCAD.Units.Quantity(obj.TrussArea).getValueAs("m^2"))
        if area <= 0.0:
            bag.error(
                "freecad.section.area",
                f"truss section {getattr(obj, 'Label', '')!r} has no positive area",
                origin,
            )
            return None
        return "truss_area", {"area": square_metre.quantity(area)}

    section_type = str(getattr(obj, "SectionType", "Rectangular"))
    suffix = "2d" if dimension == 2 else "3d"
    if section_type == "Rectangular":
        width = _length_metres(obj, "RectWidth")
        height = _length_metres(obj, "RectHeight")
        if width <= 0.0 or height <= 0.0:
            bag.error(
                "freecad.section.dimensions",
                f"rectangular section {getattr(obj, 'Label', '')!r} needs positive width and "
                "height",
                origin,
            )
            return None
        return f"rectangle_{suffix}", {
            "width": metre.quantity(width),
            "height": metre.quantity(height),
        }
    if section_type == "Circular":
        radius = 0.5 * _length_metres(obj, "CircDiameter")
        if radius <= 0.0:
            bag.error(
                "freecad.section.dimensions",
                f"circular section {getattr(obj, 'Label', '')!r} needs a positive diameter",
                origin,
            )
            return None
        return f"circle_{suffix}", {"radius": metre.quantity(radius)}
    bag.error(
        "freecad.section.type",
        f"section {getattr(obj, 'Label', '')!r} uses unsupported type {section_type!r}; "
        "only Rectangular and Circular line sections are supported",
        origin,
    )
    return None


def extract_orientations(
    member: object,
    mesh: object,
    dimension: int,
    document: str,
    *,
    line_behavior: str = "beam",
) -> tuple[tuple[OrientationAssignment, ...], tuple]:
    """Build per-direction beam orientations from FreeCAD rotation objects."""
    bag = DiagnosticBag()
    if line_behavior != "beam" or dimension != 3:
        return (), bag.items
    line_cells = [cell for cell in mesh.cells if cell.topology_key == "line2"]
    if not line_cells:
        return (), bag.items

    entries = list(getattr(member, "geos_beamrotation", ()) or ())
    default_angle = 0.0
    rotation_object = None
    axis_map: dict[tuple[float, float, float], tuple[float, float, float]] = {}
    if entries:
        if len(entries) > 1:
            bag.error(
                "freecad.orientation.multiple",
                "multiple beam-rotation objects are not supported; use a single rotation object",
            )
        rotation_object = entries[0].get("Object")
        if rotation_object is not None:
            default_angle = float(
                FreeCAD.Units.Quantity(rotation_object.Rotation).getValueAs("deg")
            )
        for entry in entries:
            for rotation in entry.get("FEMRotations1D", ()) or ():
                direction = rotation.get("direction")
                axis = rotation.get("beam_axis_m")
                if direction is None or axis is None:
                    continue
                key = _direction_key(
                    Vector3(float(direction.x), float(direction.y), float(direction.z))
                )
                axis_map[key] = (float(axis.x), float(axis.y), float(axis.z))

    coordinates = {node.key: Vector3(*node.coordinates) for node in mesh.nodes}
    groups: dict[tuple[float, float, float], list[str]] = {}
    for cell in line_cells:
        start = coordinates.get(cell.node_ids[0])
        end = coordinates.get(cell.node_ids[1])
        if start is None or end is None:
            continue
        direction = end - start
        if direction.norm() == 0.0:
            bag.error(
                "freecad.orientation.edge",
                f"line element {cell.key!r} has zero length",
                cell.origin,
            )
            continue
        main_axis = axis_map.get(_direction_key(direction))
        if main_axis is None:
            main_axis = _main_axis(direction, default_angle)
        reference = direction.cross(Vector3(*main_axis))
        if reference.norm() == 0.0:
            bag.error(
                "freecad.orientation.edge",
                f"line element {cell.key!r} has no stable orientation",
                cell.origin,
            )
            continue
        reference = reference / reference.norm()
        vector = (reference.x, reference.y, reference.z)
        groups.setdefault(vector, []).append(cell.key)

    assignments: list[OrientationAssignment] = []
    for index, vector in enumerate(sorted(groups), start=1):
        cell_keys = groups[vector]
        origin = _origin(document, rotation_object) if rotation_object else line_cells[0].origin
        assignments.append(
            OrientationAssignment(
                EntityRef("orientation", f"rotation{index}", origin),
                "beam_3d",
                vector,
                tuple(sorted(cell_keys)),
                origin,
            )
        )
    return tuple(assignments), bag.items


def _direction_key(vector: Vector3) -> tuple[float, float, float]:
    normalized = vector / vector.norm()
    return (
        round(normalized.x, 9),
        round(normalized.y, 9),
        round(normalized.z, 9),
    )


def _main_axis(direction: Vector3, angle_degrees: float) -> tuple[float, float, float]:
    """Return FreeCAD's beam main-axis vector for an edge direction and rotation angle."""
    axis = direction / direction.norm()
    if axis.z == 0.0:
        normal = Vector3(0.0, 0.0, -1.0)
    elif axis.x == 0.0 and axis.y == 0.0:
        normal = Vector3(-1.0, 0.0, 0.0)
    else:
        normal = Vector3(axis.x, axis.y, -(axis.x * axis.x + axis.y * axis.y) / axis.z)
    sign = -1.0 if axis.z > 0.0 else 1.0
    normal = normal * sign
    normal = normal / normal.norm()
    angle = math.radians(angle_degrees + 90.0)
    rotated = normal * math.cos(angle) + axis.cross(normal) * math.sin(angle)
    return (
        rotated.x if abs(rotated.x) > 1e-15 else 0.0,
        rotated.y if abs(rotated.y) > 1e-15 else 0.0,
        rotated.z if abs(rotated.z) > 1e-15 else 0.0,
    )
