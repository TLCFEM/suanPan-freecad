"""Final validation of a resolved and lowered model."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from ..amplitude import validate_amplitude_points
from ..diagnostics import Diagnostic, DiagnosticBag
from ..model import CellRecord, ResolvedModel
from ..units import Quantity

__all__ = ["validate"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog


def validate(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
) -> tuple[Diagnostic, ...]:
    """Validate structural completeness and internal consistency."""
    bag = DiagnosticBag()
    mesh_cells = {cell.key: cell for cell in model.snapshot.mesh.cells}
    mesh_nodes = {node.key: node for node in model.snapshot.mesh.nodes}

    if not mesh_cells:
        bag.error("validate.mesh.empty", "the analysis mesh contains no cells")
    if not mesh_nodes:
        bag.error("validate.mesh.nodes", "the analysis mesh contains no nodes")

    resolved_ids = {cell.cell_id for cell in model.cells}
    for cell in mesh_cells.values():
        if cell.key not in resolved_ids:
            bag.error(
                "validate.cell.unresolved",
                f"mesh cell {cell.key!r} has no resolved formulation and material",
                cell.origin,
            )
        if len(set(cell.node_ids)) != len(cell.node_ids):
            bag.error(
                "validate.cell.duplicate_nodes",
                f"mesh cell {cell.key!r} contains duplicate nodes",
                cell.origin,
            )
        for node_id in cell.node_ids:
            if node_id not in mesh_nodes:
                bag.error(
                    "validate.cell.node",
                    f"mesh cell {cell.key!r} references unknown node {node_id!r}",
                    cell.origin,
                )

    materials = {material.id: material for material in model.materials}
    sections = {section.id: section for section in model.sections}
    orientations = {orientation.id: orientation for orientation in model.orientations}
    for cell in model.cells:
        formulation = catalog.formulation(cell.formulation_key)
        parameters = model.snapshot.analysis.element_parameters.get(cell.formulation_key, {})
        command = formulation.command_for_parameters(parameters) or formulation.command
        if cell.material_id not in materials:
            bag.error(
                "validate.cell.material",
                f"cell {cell.cell_id!r} references unknown material {cell.material_id!r}",
            )
        if formulation.traits.requires_section and cell.section_id is None:
            bag.error(
                "validate.cell.section",
                f"cell {cell.cell_id!r} requires a section but none is assigned",
            )
        if cell.section_id is not None and cell.section_id not in sections:
            bag.error(
                "validate.cell.section",
                f"cell {cell.cell_id!r} references unknown section {cell.section_id!r}",
            )
        if "orientation" in command.field_names:
            if cell.orientation_id is None:
                bag.error(
                    "validate.cell.orientation",
                    f"cell {cell.cell_id!r} requires an orientation but none is assigned",
                )
            elif cell.orientation_id not in orientations:
                bag.error(
                    "validate.cell.orientation",
                    f"cell {cell.cell_id!r} references unknown orientation {cell.orientation_id!r}",
                )
        for requirement in formulation.traits.constitutive_requirements:
            material = materials.get(cell.material_id)
            if material is None:
                continue
            law = catalog.material(material.law_key)
            if requirement not in law.supported_responses:
                bag.error(
                    "validate.material.response",
                    f"material {material.id!r} does not provide required response "
                    f"{requirement!r} for cell {cell.cell_id!r}",
                )
            if law.requires_nlgeom and not model.snapshot.analysis.nlgeom:
                bag.error(
                    "validate.material.nlgeom",
                    f"material {material.id!r} law {law.key!r} requires geometrically "
                    f"nonlinear kinematics for cell {cell.cell_id!r}; enable nlgeom",
                )
        if model.snapshot.analysis.nlgeom and not formulation.traits.supports_nlgeom:
            bag.error(
                "validate.formulation.nlgeom",
                f"cell {cell.cell_id!r} formulation {formulation.key!r} does not support "
                "geometrically nonlinear kinematics; disable nlgeom",
            )

    declaration = catalog.analyses.get(model.snapshot.analysis.procedure)
    analysis_kind = str(declaration.kind) if declaration is not None else None
    is_eigen = analysis_kind == "eigen"
    is_dynamic = analysis_kind == "dynamic"

    if not model.outputs and not is_eigen:
        bag.warning(
            "validate.outputs.empty",
            "no result outputs were requested; the run will not produce a dataset",
        )
    if is_eigen:
        _check_mass_density(model, bag, code="validate.eigen.density", analysis="frequency")
    if is_dynamic:
        _check_mass_density(model, bag, code="validate.dynamic.density", analysis="dynamic")

    _check_amplitudes(model, bag)
    _check_constraints(model, bag)
    _check_fully_constrained(model, catalog, mesh_cells, bag)

    mesh = model.snapshot.mesh
    for kind, records in (("node", mesh.nodes), ("cell", mesh.cells)):
        seen_keys: set[str] = set()
        seen_hosts: set[int] = set()
        for record in records:
            if record.key in seen_keys:
                bag.error(
                    f"validate.{kind}.duplicate",
                    f"duplicate {kind} identifier {record.key!r}",
                    record.origin,
                )
            if record.host_index in seen_hosts:
                bag.error(
                    f"validate.{kind}.host_index",
                    f"duplicate {kind} host index {record.host_index}",
                    record.origin,
                )
            seen_keys.add(record.key)
            seen_hosts.add(record.host_index)

    for node in mesh.nodes:
        if not all(math.isfinite(value) for value in node.coordinates):
            bag.error(
                "validate.node.coordinates",
                f"node {node.key!r} has a non-finite coordinate",
                node.origin,
            )

    return bag.items


def _check_amplitudes(model: ResolvedModel, bag: DiagnosticBag) -> None:
    """Validate tabular amplitude definitions and their load/support references."""
    amplitudes: dict[str, object] = {}
    for amplitude in model.snapshot.amplitudes:
        key = amplitude.id.key
        if key in amplitudes:
            bag.error(
                "validate.amplitude.duplicate",
                f"duplicate amplitude identifier {key!r}",
                amplitude.origin,
            )
        amplitudes[key] = amplitude
        for problem in validate_amplitude_points(amplitude.points):
            bag.error(
                "validate.amplitude.points",
                f"amplitude {key!r} is invalid: {problem}",
                amplitude.origin,
            )
    for support in model.snapshot.supports:
        if support.amplitude is not None and support.amplitude not in amplitudes:
            bag.error(
                "validate.amplitude.reference",
                f"support {support.id.key!r} references unknown amplitude {support.amplitude!r}",
                support.origin,
            )
    for condition in model.snapshot.loads:
        if condition.amplitude is not None and condition.amplitude not in amplitudes:
            bag.error(
                "validate.amplitude.reference",
                f"load {condition.id.key!r} references unknown amplitude {condition.amplitude!r}",
                condition.origin,
            )
    for constraint in model.snapshot.constraints:
        if constraint.amplitude is not None and constraint.amplitude not in amplitudes:
            bag.error(
                "validate.amplitude.reference",
                f"constraint {constraint.id.key!r} references unknown amplitude "
                f"{constraint.amplitude!r}",
                constraint.origin,
            )


def _check_constraints(model: ResolvedModel, bag: DiagnosticBag) -> None:
    """Validate generic constraint identifiers and required host fields."""
    seen: set[str] = set()
    for constraint in model.snapshot.constraints:
        key = constraint.id.key
        if not key:
            bag.error(
                "validate.constraint.id",
                "generic constraint has an empty identifier",
                constraint.origin,
            )
        elif key in seen:
            bag.error(
                "validate.constraint.duplicate",
                f"duplicate constraint identifier {key!r}",
                constraint.origin,
            )
        seen.add(key)


def _check_mass_density(
    model: ResolvedModel,
    bag: DiagnosticBag,
    *,
    code: str,
    analysis: str,
) -> None:
    """Require a positive mass density for every material in a mass-bearing analysis."""
    for material in model.materials:
        raw = material.parameters.get("density")
        if raw is None:
            bag.error(
                code,
                f"material {material.id!r} has no density; a {analysis} analysis needs a "
                "positive mass density",
                hint="set the material Density property",
            )
            continue
        value = raw.value if isinstance(raw, Quantity) else raw
        try:
            mass = float(value)
        except (TypeError, ValueError):
            bag.error(
                code,
                f"material {material.id!r} has a non-numeric density {raw!r}",
            )
            continue
        if not math.isfinite(mass) or mass <= 0.0:
            bag.error(
                code,
                f"material {material.id!r} has invalid density {mass!r}; a {analysis} "
                "analysis needs a finite positive mass density",
            )


def _check_fully_constrained(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    mesh_cells: dict[str, CellRecord],
    bag: DiagnosticBag,
) -> None:
    """Warn when the model leaves no free degree of freedom under active loading."""
    active: dict[str, set[str]] = {}
    for cell in model.cells:
        formulation = catalog.formulation(cell.formulation_key)
        record = mesh_cells.get(cell.cell_id)
        if record is None:
            continue
        for node in record.node_ids:
            active.setdefault(node, set()).update(formulation.traits.nodal_dofs)
    if not active:
        return
    constrained: dict[str, set[str]] = {}
    for support in model.snapshot.supports:
        for node in support.node_ids:
            constrained.setdefault(node, set()).update(dof.dof for dof in support.dofs)
    if any(active.get(node, set()) - constrained.get(node, set()) for node in active):
        return
    if not model.snapshot.loads:
        return
    bag.warning(
        "validate.support.fully_constrained",
        "every active degree of freedom is constrained; a static solve may return a "
        "degenerate displacement field instead of the prescribed deformation",
        hint="leave at least one free degree of freedom or verify the exported displacement field",
    )
