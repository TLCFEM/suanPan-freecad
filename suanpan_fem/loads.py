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

"""Translate FreeCAD boundary conditions and loads into suanPan commands."""

from __future__ import annotations

from dataclasses import dataclass

import FreeCAD
from femmesh.meshtools import sub_shape_at_global_placement

from .errors import InputError


def _scalar(value) -> float:
    """Return the numeric value of a FreeCAD quantity."""

    if hasattr(value, "Value"):
        return float(value.Value)
    return float(value)


def _quantity_in(value, unit: str) -> float:
    """Return a FreeCAD property value converted to *unit*."""

    if hasattr(value, "getValueAs"):
        return float(value.getValueAs(unit).Value)
    if isinstance(value, str):
        return float(FreeCAD.Units.Quantity(value).getValueAs(unit).Value)
    return float(value)


@dataclass(frozen=True)
class PrescribedDisplacement:
    """A displacement component prescribed on a node set."""

    nodes: tuple[int, ...]
    dof: int
    value: float


@dataclass(frozen=True)
class LoadCase:
    """Boundary conditions of a static analysis."""

    fixed_nodes: tuple[int, ...]
    nodal_loads: tuple[tuple[int, int, float], ...]
    prescribed_displacements: tuple[PrescribedDisplacement, ...] = ()

    @property
    def has_loads(self) -> bool:
        return bool(self.nodal_loads or self.prescribed_displacements)


class LoadCollector:
    """Read nodal constraints, forces and pressures from a populated mesh set."""

    def __init__(self, analysis_member, mesh_getter):
        self.member = analysis_member
        self.mesh_getter = mesh_getter
        self.femmesh = mesh_getter.femmesh

    def collect(self) -> LoadCase:
        fixed_nodes = self._collect_fixed_nodes()
        if not fixed_nodes:
            raise InputError(
                "The analysis has no fixed nodes; a static analysis requires at "
                "least one fixed constraint with a valid reference"
            )
        loads = self._collect_forces()
        self._add_pressure_loads(loads)
        prescribed = self._collect_displacements()

        return LoadCase(
            fixed_nodes=tuple(sorted(fixed_nodes)),
            nodal_loads=tuple(
                (node, dof, value) for (node, dof), value in sorted(loads.items()) if value != 0.0
            ),
            prescribed_displacements=prescribed,
        )

    def _collect_fixed_nodes(self) -> set[int]:
        nodes: set[int] = set()
        for entry in self.member.cons_fixed:
            nodes.update(int(tag) for tag in entry.get("Nodes", ()))
        return nodes

    def _collect_displacements(self) -> tuple[PrescribedDisplacement, ...]:
        prescribed: list[PrescribedDisplacement] = []
        components = (
            ("xFree", "xDisplacement", 1, "mm"),
            ("yFree", "yDisplacement", 2, "mm"),
            ("zFree", "zDisplacement", 3, "mm"),
            ("rotxFree", "xRotation", 4, "rad"),
            ("rotyFree", "yRotation", 5, "rad"),
            ("rotzFree", "zRotation", 6, "rad"),
        )

        for entry in getattr(self.member, "cons_displacement", ()):
            constraint = entry["Object"]
            if not getattr(constraint, "References", ()):
                raise InputError(
                    f"Displacement constraint {constraint.Label} does not reference any geometry"
                )
            nodes = tuple(sorted(int(tag) for tag in entry.get("Nodes", ())))
            if not nodes:
                raise InputError(
                    f"Displacement constraint {constraint.Label} has no mesh nodes to constrain"
                )
            for free_property, value_property, dof, unit in components:
                if getattr(constraint, free_property, True):
                    continue
                value = _quantity_in(getattr(constraint, value_property), unit)
                prescribed.append(PrescribedDisplacement(nodes=nodes, dof=dof, value=value))

        return tuple(prescribed)

    def _collect_forces(self) -> dict[tuple[int, int], float]:
        loads: dict[tuple[int, int], float] = {}

        for entry in self.member.cons_force:
            constraint = entry["Object"]
            if not getattr(constraint, "References", ()):
                raise InputError(
                    f"Force constraint {constraint.Label} does not reference any geometry"
                )
            direction = FreeCAD.Vector(constraint.DirectionVector)
            if direction.Length <= 0.0:
                raise InputError(f"Force constraint {constraint.Label} has a zero direction vector")
            direction.normalize()

            # ``Reversed`` is already folded into ``DirectionVector`` by
            # FreeCAD when a direction edge is used, so it must not be applied
            # a second time here.
            load_table = tuple(entry.get("NodeLoadTable", ()))
            if not load_table:
                raise InputError(f"Force constraint {constraint.Label} has no mesh nodes to load")
            for _label, table in load_table:
                for node, magnitude in table.items():
                    # FreeCAD already distributes the total force over the
                    # referenced nodes.  The table value is the per-node force
                    # in N, not a fraction of the total force.
                    value = _scalar(magnitude)
                    for dof in range(1, 4):
                        component = direction[dof - 1]
                        if component != 0.0:
                            key = (int(node), dof)
                            loads[key] = loads.get(key, 0.0) + value * component

        return loads

    def _add_pressure_loads(self, loads: dict[tuple[int, int], float]) -> None:
        for entry in self.member.cons_pressure:
            constraint = entry["Object"]
            if not getattr(constraint, "References", ()):
                raise InputError(
                    f"Pressure constraint {constraint.Label} does not reference any face"
                )
            magnitude = constraint.Pressure.getValueAs("MPa").Value
            if magnitude == 0.0:
                continue

            # FreeCAD defines a positive pressure as acting into the referenced
            # face, i.e. opposite the outward face normal.  ``Reversed`` flips
            # it, which matches the CalculiX writer's ``rev`` factor.
            sign = 1.0 if constraint.Reversed else -1.0
            for reference in constraint.References:
                feature, element_names = reference
                for element_name in element_names:
                    shape = sub_shape_at_global_placement(feature, element_name)
                    if shape.ShapeType != "Face":
                        raise InputError(
                            f"Pressure constraint {constraint.Label} references "
                            f"{element_name}, which is not a face"
                        )

                    nodes = tuple(sorted(self.femmesh.getNodesByFace(shape)))
                    if not nodes:
                        raise InputError(
                            f"No mesh nodes were found on {feature.Name}.{element_name}"
                        )

                    normal = shape.normalAt(0, 0)
                    if normal.Length <= 0.0:
                        raise InputError(f"Face {feature.Name}.{element_name} has no valid normal")
                    normal.normalize()

                    total = magnitude * shape.Area * sign / len(nodes)
                    for node in nodes:
                        for dof in range(1, 4):
                            component = normal[dof - 1]
                            if component != 0.0:
                                key = (int(node), dof)
                                loads[key] = loads.get(key, 0.0) + total * component
