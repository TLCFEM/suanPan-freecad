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

"""Convert FreeCAD solid materials into suanPan ``Elastic3D`` materials."""

from __future__ import annotations

from dataclasses import dataclass

import FreeCAD

from .errors import InputError


def _as_float(value, unit: str, description: str) -> float:
    """Convert a FreeCAD material value into *unit*.

    FreeCAD material dictionaries store values as human readable strings such
    as ``"210000 MPa"``.  Plain numbers are accepted as well and interpreted in
    the requested unit.
    """

    if value is None or value == "":
        raise InputError(f"Material property {description} is missing")

    if isinstance(value, (int, float)):
        return float(value)

    if hasattr(value, "Value") and not isinstance(value, str):
        try:
            if not unit:
                return float(value.Value)
            return float(value.getValueAs(unit).Value)
        except Exception as error:
            raise InputError(
                f"Material property {description} cannot be converted to {unit}"
            ) from error

    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass

    try:
        quantity = FreeCAD.Units.Quantity(text)
        if not unit:
            return float(quantity.Value)
        return quantity.getValueAs(unit).Value
    except Exception as error:
        target = unit or "a dimensionless number"
        raise InputError(
            f"Material property {description} = {text!r} cannot be converted to {target}"
        ) from error


def _optional_density(material: dict, label: str) -> float:
    value = material.get("Density")
    if value is None or value == "":
        return 0.0
    try:
        density = _as_float(value, "t/mm^3", "Density")
    except InputError as error:
        # A missing density is harmless for a static analysis.  Invalid values
        # are reported as a warning rather than a hard failure.
        FreeCAD.Console.PrintWarning(
            f"FEM suanPan: material {label}: {error}; using zero density.\n"
        )
        return 0.0
    if density < 0.0:
        FreeCAD.Console.PrintWarning(
            f"FEM suanPan: material {label} has a negative density; using zero density.\n"
        )
        return 0.0
    return density


@dataclass(frozen=True)
class MaterialDefinition:
    """A suanPan material and the elements it applies to."""

    tag: int
    name: str
    label: str
    youngs_modulus: float
    poisson_ratio: float
    density: float
    element_tags: tuple[int, ...]


@dataclass(frozen=True)
class MaterialCollection:
    """All materials of an analysis and the element-to-material mapping."""

    materials: tuple[MaterialDefinition, ...]
    element_material: dict[int, int]

    def material_for_element(self, element_tag: int) -> MaterialDefinition:
        tag = self.element_material[element_tag]
        for material in self.materials:
            if material.tag == tag:
                return material
        raise InputError(f"No material is defined for element {element_tag}")


class MaterialCollector:
    """Read material data from FreeCAD and assign it to volume elements."""

    def __init__(self, analysis_member, mesh_getter, element_tags):
        self.member = analysis_member
        self.mesh_getter = mesh_getter
        self.element_tags = tuple(sorted(element_tags))

    def collect(self) -> MaterialCollection:
        material_objects = [entry["Object"] for entry in self.member.mats_linear]
        if not material_objects:
            raise InputError("The analysis contains no material")

        elements = set(self.element_tags)
        if not elements:
            raise InputError("The analysis mesh contains no volume elements")

        mat_geo_sets = getattr(self.mesh_getter, "mat_geo_sets", [])

        definitions: list[MaterialDefinition] = []
        element_material: dict[int, int] = {}

        if len(material_objects) == 1:
            material = self._build_definition(1, material_objects[0], tuple(sorted(elements)))
            definitions.append(material)
            element_material = dict.fromkeys(elements, 1)
        else:
            if not mat_geo_sets:
                raise InputError("Multiple materials require material references or mesh groups")

            by_name = {entry["mat_obj_name"]: entry for entry in mat_geo_sets}
            for index, material_object in enumerate(material_objects, start=1):
                entry = by_name.get(material_object.Name)
                if entry is None:
                    raise InputError(
                        f"Material {material_object.Label} is not assigned to any element"
                    )

                raw_elements = entry.get("ccx_elset")
                if isinstance(raw_elements, str) or raw_elements is None:
                    raise InputError(
                        f"Material {material_object.Label} does not reference any element"
                    )

                assigned = tuple(sorted(tag for tag in raw_elements if tag in elements))
                if not assigned:
                    FreeCAD.Console.PrintWarning(
                        f"FEM suanPan: material {material_object.Label} is not assigned "
                        "to any volume element and will be ignored.\n"
                    )
                    continue

                for tag in assigned:
                    if tag in element_material:
                        raise InputError(f"Element {tag} is assigned to more than one material")
                    element_material[tag] = index

                definitions.append(self._build_definition(index, material_object, assigned))

            missing = elements.difference(element_material)
            if missing:
                sample = ", ".join(str(tag) for tag in sorted(missing)[:5])
                raise InputError(
                    f"{len(missing)} element(s) have no material assigned, for example {sample}"
                )

            if not definitions:
                raise InputError("No material is assigned to the volume elements")

        return MaterialCollection(
            materials=tuple(definitions),
            element_material=element_material,
        )

    @staticmethod
    def _build_definition(tag: int, material_object, element_tags) -> MaterialDefinition:
        material = dict(getattr(material_object, "Material", {}) or {})
        youngs_modulus = _as_float(material.get("YoungsModulus"), "MPa", "YoungsModulus")
        poisson_ratio = _as_float(material.get("PoissonRatio"), "", "PoissonRatio")

        if youngs_modulus <= 0.0:
            raise InputError(f"Material {material_object.Label} has a non-positive Young's modulus")
        if not -1.0 < poisson_ratio < 0.5:
            raise InputError(
                f"Material {material_object.Label} has an invalid Poisson's ratio "
                f"({poisson_ratio}); 3D isotropic elasticity requires -1 < nu < 0.5"
            )

        name = str(material.get("Name") or material_object.Label or material_object.Name)
        return MaterialDefinition(
            tag=tag,
            name=name,
            label=material_object.Label,
            youngs_modulus=youngs_modulus,
            poisson_ratio=poisson_ratio,
            density=_optional_density(material, material_object.Label),
            element_tags=tuple(sorted(element_tags)),
        )
