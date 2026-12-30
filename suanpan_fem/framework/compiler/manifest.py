"""Versioned run-manifest construction."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from ..amplitude import amplitude_relative_path
from ..fields import CommandEntity
from ..identity import OriginRef
from ..model import (
    CompiledConstraint,
    CompiledIntegrator,
    CompiledModal,
    CompiledOutput,
    ConstraintTerm,
    ResolvedModel,
    source_mesh_fingerprint,
)
from ..units import AREA, DENSITY, DIMENSIONLESS, LENGTH, PRESSURE, TIME, Quantity

__all__ = ["MANIFEST_SCHEMA_VERSION", "build_manifest"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog

MANIFEST_SCHEMA_VERSION = 1
PLUGIN_VERSION = "0.1.0"


def build_manifest(
    model: ResolvedModel,
    commands: tuple[CommandEntity, ...],
    outputs: tuple[CompiledOutput, ...],
    controls: Mapping[str, object],
    allocations: tuple[tuple[str, str, int], ...],
    deck: str,
    catalog: CapabilityCatalog,
    *,
    modal: CompiledModal | None = None,
    integrator: CompiledIntegrator | None = None,
    constraints: tuple[CompiledConstraint, ...] = (),
    input_filename: str = "model.supan",
) -> dict[str, object]:
    """Build the complete, JSON-serializable run manifest."""
    tag_of = _tag_lookup(allocations)
    snapshot = model.snapshot
    mesh = snapshot.mesh
    cell_by_key = {cell.key: cell for cell in mesh.cells}

    nodes = [
        {
            "tag": tag_of("node", node.key),
            "framework_id": node.key,
            "host_index": node.host_index,
            "coordinates": [node.coordinates[0], node.coordinates[1], node.coordinates[2]],
            "origin": _origin(node.origin),
        }
        for node in mesh.nodes
    ]

    cells = []
    for cell in model.cells:
        record = cell_by_key[cell.cell_id]
        connectivity = [tag_of("node", node_id) for node_id in record.node_ids]
        cells.append(
            {
                "tag": tag_of("element", cell.cell_id),
                "framework_id": cell.cell_id,
                "host_index": record.host_index,
                "topology": cell.topology_key,
                "formulation": cell.formulation_key,
                "material": cell.material_id,
                "section": cell.section_id,
                "orientation": cell.orientation_id,
                "connectivity": connectivity,
                "origin": _origin(record.origin),
            }
        )

    material_entries = []
    for material in model.materials:
        law = catalog.material(material.law_key)
        realization = law.realizations[material.realization_key]
        wrapper = realization.wrapper_for(law, material.parameters)
        material_entries.append(
            {
                "tag": tag_of("material", material.id),
                "model_tag": tag_of("material", realization.underlying_key(material.id)),
                "id": material.id,
                "source_id": material.source_id,
                "law": material.law_key,
                "realization": material.realization_key,
                "model_command": realization.model_command.key,
                "wrapper": None if wrapper is None else wrapper.key,
                "dimension": material.material_dimension,
                "parameters": {
                    key: _serialize_value(value) for key, value in material.parameters.items()
                },
                "cells": list(material.cell_ids),
            }
        )

    section_entries = []
    for section in model.sections:
        declaration = catalog.section(section.section_key)
        section_entries.append(
            {
                "id": section.id,
                "family": section.section_key,
                "command": declaration.command.key if declaration.command else None,
                "material": section.material_id,
                "parameters": {
                    key: _serialize_value(value) for key, value in section.parameters.items()
                },
                "is_default": section.is_default,
                "cells": list(section.cell_ids),
            }
        )

    orientation_entries = [
        {
            "id": orientation.id,
            "family": orientation.orientation_key,
            "vector": list(orientation.vector),
            "cells": list(orientation.cell_ids),
        }
        for orientation in model.orientations
    ]

    amplitude_entries = [
        {
            "tag": tag_of("amplitude", amplitude.id.key),
            "id": amplitude.id.key,
            "framework_id": amplitude.id.key,
            "relative_path": amplitude_relative_path(amplitude.id.key),
            "points": [{"time": point.time, "value": point.value} for point in amplitude.points],
            "origin": _origin(amplitude.origin),
        }
        for amplitude in snapshot.amplitudes
    ]

    constraint_entries = [
        {
            "tag": tag_of("constraint", constraint.id),
            "id": constraint.id,
            "framework_id": constraint.id,
            "kind": constraint.kind,
            "solver_token": constraint.solver_token,
            "amplitude": constraint.amplitude,
            "parameters": {
                key: _serialize_value(value) for key, value in constraint.parameters.items()
            },
            "origin": _origin(constraint.origin),
        }
        for constraint in constraints
    ]

    output_entries = []
    for output in outputs:
        declaration = catalog.output(output.key)
        output_entries.append(
            {
                "key": output.key,
                "solver_token": output.solver_token,
                "vtk_array_name": output.vtk_array_name,
                "association": output.association,
                "components": list(output.components),
                "storage_components": declaration.storage_components,
                "source_component_indices": list(declaration.source_component_indices),
                "frame": declaration.frame,
                "dimension": str(declaration.dimension),
                "grouping": output.grouping,
                "relative_path": output.relative_path,
                "recovery": output.recovery,
            }
        )

    topology_keys = sorted({cell.topology_key for cell in model.cells})
    vtk_cell_types = {key: list(catalog.topology(key).vtk_cell_types) for key in topology_keys}

    analysis = catalog.analyses.get(snapshot.analysis.procedure)

    return {
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "plugin": {"name": "suanpan-fem", "version": PLUGIN_VERSION},
        "host": {
            "document": snapshot.document.document,
            "label": snapshot.document.label,
            "version": snapshot.document.host_version,
        },
        "solver": {
            "name": snapshot.solver.name,
            "executable": snapshot.solver.executable,
            "version": "unknown",
        },
        "catalog": {"fingerprint": catalog.fingerprint()},
        "input": {
            "filename": input_filename,
            "encoding": "utf-8",
            "sha256": hashlib.sha256(deck.encode("utf-8")).hexdigest(),
            "bytes": len(deck.encode("utf-8")),
            "commands": len(commands),
        },
        "analysis": {
            "kind": analysis.kind if analysis is not None else "unknown",
            "procedure": snapshot.analysis.procedure,
            "step": analysis.procedure if analysis is not None else None,
            "step_time": _serialize_value(snapshot.analysis.step_time),
            "step_parameters": {
                key: _serialize_value(value)
                for key, value in snapshot.analysis.step_parameters.items()
            },
            "dimension": model.dimension,
            "nlgeom": bool(snapshot.analysis.nlgeom),
            "controls": {key: _serialize_value(value) for key, value in controls.items()},
            "integrator": None
            if integrator is None
            else {
                "key": integrator.key,
                "type": integrator.solver_token,
                "tag": tag_of("integrator", integrator.key),
                "parameters": {
                    key: _serialize_value(value) for key, value in integrator.parameters.items()
                },
            },
            "modal": None
            if modal is None
            else {
                "relative_path": modal.relative_path,
                "num_modes": modal.num_modes,
                "eigen_type": modal.eigen_type,
                "dofs": list(modal.dofs),
            },
        },
        "units": {
            "system": "SI",
            "length": "m",
            "force": "N",
            "stress": "Pa",
            "density": "kg/m^3",
            "time": "s",
        },
        "source_mesh": {
            "fingerprint": source_mesh_fingerprint(model),
            "nodes": len(mesh.nodes),
            "cells": len(mesh.cells),
            "node_sets": {key: list(value) for key, value in mesh.node_sets.items()},
            "cell_sets": {key: list(value) for key, value in mesh.cell_sets.items()},
        },
        "nodes": nodes,
        "cells": cells,
        "materials": material_entries,
        "sections": section_entries,
        "orientations": orientation_entries,
        "amplitudes": amplitude_entries,
        "constraints": constraint_entries,
        "outputs": output_entries,
        "vtk": {
            "cell_types": vtk_cell_types,
            "connectivity": "vtk-standard",
            "geometry": "undeformed",
            "geometry_scale": 0.0,
            "coordinates": "m",
            "array_association": "PointData",
            "storage_components": 6,
        },
        "artifacts": {
            "expected": [
                *(output.relative_path for output in outputs),
                *(() if modal is None else (modal.relative_path,)),
            ],
            "inventory": [],
        },
        "completion": {"status": "compiled"},
    }


def _tag_lookup(
    allocations: tuple[tuple[str, str, int], ...],
) -> Callable[[str, str], int]:
    table = {(namespace, key): tag for namespace, key, tag in allocations}

    def lookup(namespace: str, key: str) -> int:
        return table[(namespace, key)]

    return lookup


def _origin(origin: OriginRef) -> dict[str, object]:
    return {
        "document": origin.document,
        "object_id": origin.object_id,
        "label": origin.label,
        "object_type": origin.object_type,
        "subelement": origin.subelement,
    }


def _serialize_value(value: object) -> object:
    if isinstance(value, ConstraintTerm):
        return {
            "node": value.node_id,
            "dof": value.dof,
            "weight": value.weight,
        }
    if isinstance(value, Quantity):
        return {
            "value": value.value,
            "dimension": _dimension_name(value),
            "si": True,
        }
    if isinstance(value, Mapping):
        return {str(key): _serialize_value(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_serialize_value(item) for item in value]
    return value


def _dimension_name(value: Quantity) -> str:
    if value.dimension == LENGTH:
        return "m"
    if value.dimension == AREA:
        return "m^2"
    if value.dimension == PRESSURE:
        return "Pa"
    if value.dimension == DENSITY:
        return "kg/m^3"
    if value.dimension == TIME:
        return "s"
    if value.dimension == DIMENSIONLESS:
        return "1"
    return str(value.dimension)
