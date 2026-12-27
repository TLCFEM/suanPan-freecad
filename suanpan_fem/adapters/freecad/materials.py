"""Native FreeCAD material and section object adapters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import FreeCAD

from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import MaterialAssignment, SectionAssignment
from ...framework.units import kilogram_per_cubic_metre, metre, pascal

__all__ = ["extract_materials", "extract_sections"]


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
) -> tuple[tuple[SectionAssignment, ...], tuple]:
    """Convert FreeCAD shell-thickness geometry into framework section assignments."""
    bag = DiagnosticBag()
    known_cells = set(mesh_cells)
    entries = list(getattr(member, "geos_shellthickness", ()) or ())
    if not entries:
        return (), bag.items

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
    return tuple(assignments), bag.items
