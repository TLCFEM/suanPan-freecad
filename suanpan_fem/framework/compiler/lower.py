"""Lower resolved supports, loads, analysis, and outputs into generic commands."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..amplitude import amplitude_relative_path, render_amplitude_file
from ..diagnostics import Diagnostic, DiagnosticBag
from ..fields import REQUIRED, CommandDefinition, CommandEntity, TagRef
from ..identity import OriginRef
from ..model import (
    AuxiliaryFile,
    CellRecord,
    CompiledConstraint,
    CompiledIntegrator,
    CompiledModal,
    CompiledOutput,
    ConstraintTerm,
    LoadCondition,
    NodeRecord,
    ResolvedCell,
    ResolvedModel,
    SupportCondition,
    SurfaceLoad,
    Vector3,
    format_number,
)
from ..units import FORCE, LENGTH, Quantity

__all__ = ["LoweredModel", "facet_nodal_forces", "lower"]

if TYPE_CHECKING:
    from ...catalog.analysis import AnalysisDefinition, ControlDefinition
    from ...catalog.registry import CapabilityCatalog
    from ...catalog.topology import FacetDefinition, TopologyDefinition

Emit = Callable[[CommandDefinition, Mapping[str, object], OriginRef | None], None]


@dataclass(frozen=True, slots=True)
class LoweredModel:
    """Commands and result-export metadata produced by the lowering stage."""

    commands: tuple[CommandEntity, ...]
    definitions: Mapping[str, CommandDefinition]
    outputs: tuple[CompiledOutput, ...]
    controls: Mapping[str, object] = field(default_factory=dict)
    modal: CompiledModal | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    auxiliary_files: tuple[AuxiliaryFile, ...] = ()
    integrator: CompiledIntegrator | None = None
    constraints: tuple[CompiledConstraint, ...] = ()


@dataclass(frozen=True, slots=True)
class _LoweringMesh:
    """Per-compilation lookups shared by elements, supports, constraints and loads."""

    nodes: Mapping[str, NodeRecord]
    records: Mapping[str, CellRecord]
    cells: Mapping[str, ResolvedCell]
    active_dofs: Mapping[str, set[str]]

    @classmethod
    def build(cls, model: ResolvedModel, catalog: CapabilityCatalog) -> _LoweringMesh:
        """Build the connectivity and degree-of-freedom maps only when needed."""
        snapshot = model.snapshot
        records = {cell.key: cell for cell in snapshot.mesh.cells}
        needs_dofs = snapshot.constraints or snapshot.loads
        needs_cells = any(load.surface_loads for load in snapshot.loads)
        return cls(
            nodes={node.key: node for node in snapshot.mesh.nodes},
            records=records,
            cells={cell.cell_id: cell for cell in model.cells} if needs_cells else {},
            active_dofs=_node_active_dofs(model, catalog, records) if needs_dofs else {},
        )


def lower(model: ResolvedModel, catalog: CapabilityCatalog) -> LoweredModel:
    """Lower the resolved model into deterministic command entities."""
    bag = DiagnosticBag()
    commands: list[CommandEntity] = []
    definitions: dict[str, CommandDefinition] = {}

    def emit(
        definition: CommandDefinition,
        values: Mapping[str, object],
        origin: OriginRef | None = None,
    ) -> None:
        definitions[definition.key] = definition
        commands.append(
            CommandEntity(
                definition_key=definition.key,
                values=tuple(values.items()),
                origin=origin,
            )
        )

    _emit_mesh_commands(model, catalog, emit, bag)
    _emit_material_commands(model, catalog, emit, bag)
    _emit_section_commands(model, catalog, emit, bag)
    _emit_orientation_commands(model, catalog, emit, bag)
    mesh = _LoweringMesh.build(model, catalog)
    _emit_element_commands(model, mesh, catalog, emit, bag)
    auxiliary_files = _emit_amplitude_commands(model, catalog, emit)
    _emit_support_commands(model, mesh, catalog, emit, bag)
    constraints = _emit_constraint_commands(model, mesh, catalog, emit, bag)
    _emit_load_commands(model, mesh, catalog, emit, bag)
    declaration = catalog.analyses.get(model.snapshot.analysis.procedure)
    controls, integrator = _emit_analysis_commands(model, catalog, emit, bag)
    outputs, modal = _emit_output_commands(model, catalog, emit, declaration)
    if declaration is not None:
        emit(declaration.exit_command, {})

    return LoweredModel(
        commands=tuple(commands),
        definitions=definitions,
        outputs=outputs,
        controls=controls,
        modal=modal,
        diagnostics=bag.items,
        auxiliary_files=auxiliary_files,
        integrator=integrator,
        constraints=constraints,
    )


# --------------------------------------------------------------------------------------------------
# mesh, materials, and elements


def _emit_mesh_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    node_command = catalog.command("node")

    for node in model.snapshot.mesh.nodes:
        x, y, z = node.coordinates
        if not all(value == value for value in (x, y, z)):
            bag.error(
                "lower.node.coordinates",
                f"node {node.key!r} has a non-finite coordinate",
                node.origin,
            )
            continue
        emit(
            node_command,
            {
                "tag": TagRef("node", node.key),
                "x": Quantity(x, LENGTH),
                "y": Quantity(y, LENGTH),
                "z": Quantity(z, LENGTH),
            },
            node.origin,
        )


def _emit_material_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    for material in model.materials:
        law = catalog.material(material.law_key)
        realization = law.realizations[material.realization_key]
        model_key = realization.underlying_key(material.id)
        parameters = material.parameters
        values: dict[str, object] = {"tag": TagRef("material", model_key)}
        for declaration in realization.model_command.fields[1:]:
            if declaration.key in parameters:
                values[declaration.key] = parameters[declaration.key]
        _materialize_optional_defaults(realization.model_command, values)
        missing = [
            declaration.key
            for declaration in realization.model_command.fields[1:]
            if declaration.required and declaration.key not in values
        ]
        if missing:
            bag.error(
                "lower.material.missing",
                f"material {material.id!r} is missing parameters {missing}",
            )
            continue
        emit(realization.model_command, values)
        if not realization.is_wrapped:
            continue
        wrapper = realization.wrapper_for(law, parameters)
        if wrapper is None:
            bag.error(
                "lower.material.wrapper",
                f"material {material.id!r} selects no declared "
                f"{realization.wrapper_parameter!r} wrapper",
            )
            continue
        emit(
            wrapper,
            {
                "tag": TagRef("material", material.id),
                realization.reference_field: TagRef("material", model_key),
            },
        )


def _emit_section_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    for section in model.sections:
        declaration = catalog.section(section.section_key)
        command = declaration.command
        if command is None:
            continue
        values: dict[str, object] = {"tag": TagRef("section", section.id)}
        for name, value in section.parameters.items():
            if name in command.field_names:
                values[name] = value
        if declaration.material_reference is not None:
            if section.material_id is None:
                bag.error(
                    "lower.section.material",
                    f"section {section.id!r} requires a material reference",
                )
                continue
            values[declaration.material_reference] = TagRef("material", section.material_id)
        _materialize_optional_defaults(command, values)
        emit(command, values)


def _emit_orientation_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    for orientation in model.orientations:
        definition = catalog.orientation(orientation.orientation_key)
        command = definition.command(model.snapshot.analysis.nlgeom)
        vector = Vector3(*orientation.vector)
        if vector.norm() == 0.0:
            bag.error(
                "lower.orientation.vector",
                f"orientation {orientation.id!r} is the zero vector",
            )
            continue
        emit(
            command,
            {
                "tag": TagRef("orientation", orientation.id),
                definition.vector_field: vector,
            },
        )


def _emit_element_commands(
    model: ResolvedModel,
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    sections_by_id = {section.id: section for section in model.sections}
    for cell in model.cells:
        formulation = catalog.formulation(cell.formulation_key)
        topology = catalog.topology(cell.topology_key)
        parameters = model.snapshot.analysis.element_parameters.get(cell.formulation_key, {})
        command = formulation.command_for_parameters(parameters)
        if command is None:
            selector = (
                parameters.get(formulation.selector_field.key, formulation.selector_field.default)
                if formulation.selector_field is not None
                else None
            )
            bag.error(
                "lower.element.variant",
                f"formulation {formulation.key!r} selects unknown variant {selector!r}",
            )
            continue
        record = mesh.records.get(cell.cell_id)
        if record is None:
            bag.error(
                "lower.element.unknown",
                f"resolved cell {cell.cell_id!r} is absent from the mesh snapshot",
            )
            continue
        if len(record.node_ids) != topology.node_count:
            bag.error(
                "lower.element.connectivity",
                f"cell {cell.cell_id!r} has {len(record.node_ids)} nodes but topology "
                f"{topology.key!r} requires {topology.node_count}",
                record.origin,
            )
            continue
        identity = tuple(range(topology.node_count))
        solver_connectivity = topology.connectivity_to_solver(identity)
        node_keys = [record.node_ids[index] for index in solver_connectivity]
        values: dict[str, object] = {
            "tag": TagRef("element", cell.cell_id),
            "nodes": tuple(TagRef("node", key) for key in node_keys),
        }
        if "material" in command.field_names:
            values["material"] = TagRef("material", cell.material_id)
        if "section" in command.field_names:
            if cell.section_id is None:
                bag.error(
                    "lower.element.section",
                    f"cell {cell.cell_id!r} requires a section",
                    record.origin,
                )
            else:
                values["section"] = TagRef("section", cell.section_id)
        if "orientation" in command.field_names:
            if cell.orientation_id is None:
                bag.error(
                    "lower.element.orientation",
                    f"cell {cell.cell_id!r} requires an orientation",
                    record.origin,
                )
            else:
                values["orientation"] = TagRef("orientation", cell.orientation_id)
        reserved = {
            "tag",
            "nodes",
            "material",
            "section",
            "orientation",
            "nlgeom",
            "nonlinear",
        }
        section = sections_by_id.get(cell.section_id) if cell.section_id is not None else None
        if section is not None and not catalog.section(section.section_key).emits_command:
            for name, value in cell.section_parameters.items():
                if name in command.field_names and name not in reserved:
                    values[name] = value
        for name, value in parameters.items():
            if name in command.field_names and name not in reserved:
                values[name] = value
        if model.snapshot.analysis.nlgeom:
            if "nlgeom" in command.field_names:
                values["nlgeom"] = True
            if "nonlinear" in command.field_names:
                values["nonlinear"] = True
        _materialize_optional_defaults(command, values)
        emit(command, values, record.origin)


def _materialize_optional_defaults(
    command: CommandDefinition,
    values: dict[str, object],
) -> None:
    """Fill omitted fields that precede a supplied positional field with their defaults."""
    last = max(
        (index for index, declaration in enumerate(command.fields) if declaration.key in values),
        default=-1,
    )
    for declaration in command.fields[:last]:
        if declaration.key in values:
            continue
        if declaration.default is not REQUIRED and declaration.default is not None:
            values[declaration.key] = declaration.default


# --------------------------------------------------------------------------------------------------
# amplitudes


def _emit_amplitude_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
) -> tuple[AuxiliaryFile, ...]:
    command = catalog.command("amplitude.tabular")
    files: list[AuxiliaryFile] = []
    seen: set[str] = set()
    for amplitude in model.snapshot.amplitudes:
        key = amplitude.id.key
        if key in seen:
            continue
        seen.add(key)
        relative_path = amplitude_relative_path(key)
        emit(
            command,
            {
                "tag": TagRef("amplitude", key),
                "file": relative_path,
            },
            amplitude.origin,
        )
        files.append(AuxiliaryFile(relative_path, render_amplitude_file(amplitude.points)))
    return tuple(files)


# --------------------------------------------------------------------------------------------------
# supports


class _ConstraintLedger:
    """Track constrained degrees of freedom for conflict detection."""

    def __init__(self) -> None:
        self._fixed: set[tuple[str, str]] = set()
        self._prescribed: dict[tuple[str, str], float] = {}

    def fix(self, node: str, dof: str, origin: OriginRef, bag: DiagnosticBag) -> bool:
        """Record a fixed degree of freedom."""
        key = (node, dof)
        if key in self._prescribed:
            bag.error(
                "lower.support.conflict",
                f"node {node!r} degree of freedom {dof!r} is both fixed and prescribed",
                origin,
            )
            return False
        self._fixed.add(key)
        return True

    def prescribe(
        self, node: str, dof: str, value: float, origin: OriginRef, bag: DiagnosticBag
    ) -> bool:
        """Record a prescribed degree of freedom, rejecting conflicts."""
        key = (node, dof)
        if key in self._fixed:
            bag.error(
                "lower.support.conflict",
                f"node {node!r} degree of freedom {dof!r} is both fixed and prescribed",
                origin,
            )
            return False
        existing = self._prescribed.get(key)
        if existing is not None and existing != value:
            bag.error(
                "lower.support.value_conflict",
                f"node {node!r} degree of freedom {dof!r} has conflicting prescribed values "
                f"{format_number(existing)} and {format_number(value)}",
                origin,
            )
            return False
        self._prescribed[key] = value
        return True


def _emit_support_commands(
    model: ResolvedModel,
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    ledger = _ConstraintLedger()
    dirichlet_definition = catalog.condition("dirichlet").command
    displacement_definition = catalog.condition("prescribed_displacement").command

    for support in model.snapshot.supports:
        if support.kind == "dirichlet":
            if support.amplitude is not None or any(dof.value != 0 for dof in support.dofs):
                bag.error(
                    "lower.support.dirichlet",
                    "Dirichlet supports require constant zero values",
                    support.origin,
                )
                continue
            _emit_dirichlet(mesh.nodes, catalog, support, dirichlet_definition, ledger, emit, bag)
        elif support.kind == "prescribed_displacement":
            _emit_prescribed(
                mesh.nodes, catalog, support, displacement_definition, ledger, emit, bag
            )
        else:
            bag.error(
                "lower.support.unsupported",
                f"unsupported support kind {support.kind!r}",
                support.origin,
            )


def _emit_dirichlet(
    nodes: Mapping[str, NodeRecord],
    catalog: CapabilityCatalog,
    support: SupportCondition,
    definition: CommandDefinition,
    ledger: _ConstraintLedger,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    constrained = {dof.dof for dof in support.dofs}
    existing_nodes = _existing_nodes(nodes, support.node_ids, support.origin, bag)
    if not existing_nodes:
        return

    if _is_complete(support, constrained):
        for node in existing_nodes:
            for dof in constrained:
                ledger.fix(node, dof, support.origin, bag)
        emit(
            definition,
            {
                "tag": TagRef("constraint", f"{support.id.key}:E"),
                "dof": "E",
                "nodes": tuple(TagRef("node", node) for node in existing_nodes),
            },
            support.origin,
        )
        return

    for dof in sorted(constrained):
        selected = [node for node in existing_nodes if ledger.fix(node, dof, support.origin, bag)]
        if not selected:
            continue
        try:
            token = catalog.dof_token(dof)
        except KeyError:
            bag.error(
                "lower.support.dof",
                f"unsupported degree of freedom {dof!r}",
                support.origin,
            )
            continue
        emit(
            definition,
            {
                "tag": TagRef("constraint", f"{support.id.key}:{dof}"),
                "dof": token,
                "nodes": tuple(TagRef("node", node) for node in selected),
            },
            support.origin,
        )


def _is_complete(support: SupportCondition, constrained: set[str]) -> bool:
    if not constrained:
        return False
    if support.active_dofs:
        return set(support.active_dofs).issubset(constrained)
    return constrained == {"UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"}


def _emit_prescribed(
    nodes: Mapping[str, NodeRecord],
    catalog: CapabilityCatalog,
    support: SupportCondition,
    definition: CommandDefinition,
    ledger: _ConstraintLedger,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    existing_nodes = _existing_nodes(nodes, support.node_ids, support.origin, bag)
    for dof in support.dofs:
        try:
            token = catalog.dof_token(dof.dof)
        except KeyError:
            bag.error(
                "lower.support.dof",
                f"unsupported degree of freedom {dof.dof!r}",
                support.origin,
            )
            continue
        selected = [
            node
            for node in existing_nodes
            if ledger.prescribe(node, dof.dof, dof.value, support.origin, bag)
        ]
        if not selected:
            continue
        emit(
            definition,
            {
                "tag": TagRef("load", f"{support.id.key}:{dof.dof}"),
                "amplitude": (
                    TagRef("amplitude", support.amplitude) if support.amplitude is not None else 0
                ),
                "magnitude": Quantity(dof.value, LENGTH),
                "dof": token,
                "nodes": tuple(TagRef("node", node) for node in selected),
            },
            support.origin,
        )


def _existing_nodes(
    known: Mapping[str, NodeRecord],
    node_ids: tuple[str, ...],
    origin: OriginRef,
    bag: DiagnosticBag,
) -> list[str]:
    existing: list[str] = []
    seen: set[str] = set()
    for node in node_ids:
        if node not in known:
            bag.error(
                "lower.support.node",
                f"condition references unknown node {node!r}",
                origin,
            )
            continue
        if node not in seen:
            existing.append(node)
            seen.add(node)
    return existing


# --------------------------------------------------------------------------------------------------
# generic constraints


def _emit_constraint_commands(
    model: ResolvedModel,
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> tuple[CompiledConstraint, ...]:
    compiled: list[CompiledConstraint] = []

    for constraint in model.snapshot.constraints:
        definition = catalog.constraints.get(constraint.kind)
        if definition is None:
            bag.error(
                "lower.constraint.unknown",
                f"unknown constraint kind {constraint.kind!r}",
                constraint.origin,
            )
            continue
        if not isinstance(constraint.parameters, Mapping):
            bag.error(
                "lower.constraint.parameter",
                f"constraint {constraint.id.key!r} parameters must be a mapping",
                constraint.origin,
            )
            continue

        valid = True
        supplied = constraint.parameters
        known = set(definition.parameter_names)
        for name in sorted(set(supplied) - known):
            bag.error(
                "lower.constraint.parameter",
                f"unknown parameter {name!r} for constraint {definition.key!r}",
                constraint.origin,
            )
            valid = False

        resolved: dict[str, object] = {}
        for declaration in definition.parameters:
            if declaration.key in supplied:
                raw = supplied[declaration.key]
            elif not declaration.required and declaration.default is not REQUIRED:
                raw = declaration.default
            else:
                if declaration.required:
                    bag.error(
                        "lower.constraint.parameter",
                        f"constraint {definition.key!r} requires parameter {declaration.key!r}",
                        constraint.origin,
                    )
                    valid = False
                continue
            if raw is None and not declaration.required:
                continue
            if declaration.key in definition.term_fields:
                terms, problems = _normalize_constraint_terms(
                    raw, mesh.nodes, mesh.active_dofs, catalog
                )
                for code, message in problems:
                    bag.error(code, message, constraint.origin)
                if problems:
                    valid = False
                if not problems:
                    for validator in declaration.validators:
                        problem = validator(terms)
                        if problem is not None:
                            bag.error(
                                "lower.constraint.value",
                                f"constraint {constraint.id.key!r}: field "
                                f"{declaration.key!r}: {problem}",
                                constraint.origin,
                            )
                            valid = False
                resolved[declaration.key] = terms
                continue
            problems = declaration.validate(raw)
            for problem in problems:
                bag.error(
                    "lower.constraint.value",
                    f"constraint {constraint.id.key!r}: {problem}",
                    constraint.origin,
                )
            if problems:
                valid = False
            resolved[declaration.key] = raw

        for validator in definition.validators:
            for problem in validator(resolved):
                bag.error("lower.constraint.value", problem, constraint.origin)
                valid = False

        if definition.amplitude_field is None and constraint.amplitude is not None:
            bag.error(
                "lower.constraint.amplitude",
                f"constraint {definition.key!r} does not accept an amplitude",
                constraint.origin,
            )
            valid = False
        if not valid:
            continue

        values: dict[str, object] = {"tag": TagRef("constraint", constraint.id.key)}
        if definition.amplitude_field is not None:
            values[definition.amplitude_field] = (
                TagRef("amplitude", constraint.amplitude) if constraint.amplitude else 0
            )
        for declaration in definition.command.fields:
            key = declaration.key
            if key in values:
                continue
            if key not in resolved:
                continue
            value = resolved[key]
            if key in definition.term_fields:
                value = tuple(
                    (
                        TagRef("node", term.node_id),
                        catalog.dof_token(term.dof),
                        term.weight,
                    )
                    for term in value  # type: ignore[union-attr]
                )
            values[key] = value
        _materialize_optional_defaults(definition.command, values)
        emit(definition.command, values, constraint.origin)
        compiled.append(
            CompiledConstraint(
                id=constraint.id.key,
                kind=definition.key,
                solver_token=definition.solver_token,
                parameters=resolved,
                origin=constraint.origin,
                amplitude=constraint.amplitude,
            )
        )
    return tuple(compiled)


def _node_active_dofs(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    records: Mapping[str, CellRecord],
) -> dict[str, set[str]]:
    active: dict[str, set[str]] = {}
    for cell in model.cells:
        record = records.get(cell.cell_id)
        if record is None:
            continue
        nodal_dofs = catalog.formulation(cell.formulation_key).traits.nodal_dofs
        for node in record.node_ids:
            active.setdefault(node, set()).update(nodal_dofs)
    return active


def _normalize_constraint_terms(
    raw: object,
    node_records: Mapping[str, object],
    active_dofs: Mapping[str, set[str]],
    catalog: CapabilityCatalog,
) -> tuple[tuple[ConstraintTerm, ...], list[tuple[str, str]]]:
    problems: list[tuple[str, str]] = []
    if not isinstance(raw, tuple | list):
        return (), [("lower.constraint.term", "constraint terms must be a sequence")]
    if not raw:
        return (), [("lower.constraint.value", "field 'terms' must not be empty")]
    terms: list[ConstraintTerm] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(raw, start=1):
        node: object
        dof: object
        weight: object
        if isinstance(item, ConstraintTerm):
            node, dof, weight = item.node_id, item.dof, item.weight
        elif isinstance(item, Mapping):
            node = item.get("node", item.get("node_id"))
            dof = item.get("dof")
            weight = item.get("weight")
        elif isinstance(item, tuple | list) and len(item) == 3:
            node, dof, weight = item
        else:
            problems.append(
                (
                    "lower.constraint.term",
                    f"constraint term {index} must be a node, dof, and weight triple",
                )
            )
            continue
        if isinstance(node, bool):
            node_key = ""
        elif isinstance(node, int):
            node_key = str(node)
        else:
            node_key = str(node).strip()
        if node_key not in node_records:
            problems.append(
                (
                    "lower.constraint.node",
                    f"constraint term {index} references unknown node {node!r}",
                )
            )
            continue
        try:
            dof_name = catalog.dof_name(str(dof))
        except KeyError:
            problems.append(
                (
                    "lower.constraint.dof",
                    f"constraint term {index} references unsupported degree of freedom {dof!r}",
                )
            )
            continue
        if dof_name not in active_dofs.get(node_key, set()):
            problems.append(
                (
                    "lower.constraint.dof",
                    f"constraint term {index} references degree of freedom {dof_name!r} "
                    f"that is not active on node {node_key!r}",
                )
            )
            continue
        if isinstance(weight, Quantity):
            number = weight.value
        elif isinstance(weight, bool):
            number = float("nan")
        else:
            number = weight
        if not isinstance(number, int | float) or not math.isfinite(number):
            problems.append(
                ("lower.constraint.value", f"constraint term {index} weight must be finite")
            )
            continue
        if float(number) == 0.0:
            problems.append(
                ("lower.constraint.value", f"constraint term {index} weight must be non-zero")
            )
            continue
        identity = (node_key, dof_name)
        if identity in seen:
            problems.append(
                (
                    "lower.constraint.term",
                    f"constraint repeats node {node_key!r} degree of freedom {dof_name!r}",
                )
            )
            continue
        seen.add(identity)
        terms.append(ConstraintTerm(node_key, dof_name, float(number)))
    return tuple(terms), problems


# --------------------------------------------------------------------------------------------------
# loads


def _emit_load_commands(
    model: ResolvedModel,
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> None:
    forces: dict[tuple[str, int, str], float] = {}
    if not model.snapshot.loads:
        return
    for condition in model.snapshot.loads:
        _accumulate_condition(mesh, catalog, condition, forces, bag)

    definition = catalog.condition("nodal_force").command
    for node_key, dof, amplitude_key in sorted(forces):
        magnitude = forces[(node_key, dof, amplitude_key)]
        if magnitude == 0.0:
            continue
        node = mesh.nodes[node_key]
        dof_name = ("UX", "UY", "UZ")[dof - 1]
        if dof_name not in mesh.active_dofs.get(node_key, ()):
            bag.error(
                "lower.load.dof",
                f"force acts on inactive {dof_name} at node {node_key!r}",
                node.origin,
            )
            continue
        tag_key = f"{node_key}:{dof}"
        if amplitude_key:
            tag_key = f"{tag_key}:{amplitude_key}"
        emit(
            definition,
            {
                "tag": TagRef("load", tag_key),
                "amplitude": (TagRef("amplitude", amplitude_key) if amplitude_key else 0),
                "magnitude": Quantity(magnitude, FORCE),
                "dof": catalog.dof_token(dof_name),
                "nodes": (TagRef("node", node_key),),
            },
            node.origin,
        )


def _accumulate_condition(
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    condition: LoadCondition,
    forces: dict[tuple[str, int, str], float],
    bag: DiagnosticBag,
) -> None:
    amplitude = condition.amplitude or ""
    for load in condition.loads:
        if load.node_id not in mesh.nodes:
            bag.error(
                "lower.load.node",
                f"nodal load references unknown node {load.node_id!r}",
                load.origin or condition.origin,
            )
            continue
        for dof, value in enumerate(load.force.components(), start=1):
            key = (load.node_id, dof, amplitude)
            forces[key] = forces.get(key, 0.0) + value

    for surface in condition.surface_loads:
        _accumulate_surface(mesh, catalog, surface, amplitude, forces, bag)


def _accumulate_surface(
    mesh: _LoweringMesh,
    catalog: CapabilityCatalog,
    surface: SurfaceLoad,
    amplitude: str,
    forces: dict[tuple[str, int, str], float],
    bag: DiagnosticBag,
) -> None:
    cell = mesh.cells.get(surface.cell_id)
    if cell is None:
        bag.error(
            "lower.surface.cell",
            f"surface load references cell {surface.cell_id!r} without a resolved formulation",
            surface.origin,
        )
        return
    record = mesh.records.get(surface.cell_id)
    if record is None:
        bag.error(
            "lower.surface.cell",
            f"surface load references unknown cell {surface.cell_id!r}",
            surface.origin,
        )
        return
    topology = catalog.topology(cell.topology_key)
    # Invalid source cells are diagnosed by element lowering and validation.
    if len(record.node_ids) != topology.node_count or any(
        key not in mesh.nodes for key in record.node_ids
    ):
        return
    facet = _match_facet(topology, record.node_ids, surface.node_ids)
    if facet is None:
        bag.error(
            "lower.surface.facet",
            f"surface load on cell {surface.cell_id!r} does not match any declared facet",
            surface.origin,
        )
        return
    facet_nodes = [record.node_ids[index] for index in facet.node_indices]
    coordinates = [Vector3(*mesh.nodes[key].coordinates) for key in facet_nodes]
    formulation = catalog.formulation(cell.formulation_key)
    reference = None
    if formulation.traits.kinematic_family == "solid":
        reference = _centroid([Vector3(*mesh.nodes[key].coordinates) for key in record.node_ids])
    try:
        loads = facet_nodal_forces(facet, coordinates, surface.pressure, reference)
    except ValueError as error:
        bag.error("lower.surface.invalid", f"cell {surface.cell_id!r}: {error}", surface.origin)
        return
    for node_key, vector in zip(facet_nodes, loads, strict=True):
        for dof, value in enumerate(vector.components(), start=1):
            key = (node_key, dof, amplitude)
            forces[key] = forces.get(key, 0.0) + value


def _match_facet(
    topology: TopologyDefinition,
    cell_node_ids: tuple[str, ...],
    facet_node_ids: tuple[str, ...],
) -> FacetDefinition | None:
    requested = set(facet_node_ids)
    if len(requested) != len(facet_node_ids):
        return None
    for facet in topology.facets:
        candidate = {cell_node_ids[index] for index in facet.node_indices}
        if candidate == requested:
            return facet
    return None


def _centroid(points: list[Vector3]) -> Vector3:
    total = Vector3.zero()
    for point in points:
        total = total + point
    return total / len(points)


def facet_nodal_forces(
    facet: FacetDefinition,
    coordinates: list[Vector3],
    pressure: float,
    outward_reference: Vector3 | None = None,
) -> tuple[Vector3, ...]:
    """Integrate uniform pressure over a facet and return consistent nodal forces.

    The facet's declared shape functions and quadrature rule integrate the traction field over
    the reference domain. Using the vector area element ``dA = (dx/dr x dx/ds) dr ds`` makes the
    resultant and moment exact for flat facets and a consistent approximation for curved
    quadratic facets.
    """
    if len(coordinates) != facet.node_count:
        raise ValueError(
            f"facet {facet.key!r} expects {facet.node_count} coordinates, got {len(coordinates)}"
        )
    if not math.isfinite(pressure):
        raise ValueError("pressure must be finite")
    forces = [Vector3.zero() for _ in coordinates]
    for reference, weight in facet.integration_points():
        shape = facet.shape_values(reference)
        derivatives = facet.shape_derivatives(reference)
        point = Vector3.zero()
        tangent_r = Vector3.zero()
        tangent_s = Vector3.zero()
        for coordinate, value, (d_r, d_s) in zip(coordinates, shape, derivatives, strict=True):
            point = point + coordinate * value
            tangent_r = tangent_r + coordinate * d_r
            tangent_s = tangent_s + coordinate * d_s
        cross = tangent_r.cross(tangent_s)
        jacobian = cross.norm()
        if not math.isfinite(jacobian) or jacobian == 0.0:
            raise ValueError(f"degenerate pressure facet {facet.key!r} at {reference}")
        area_traction = cross * (pressure * weight)
        if outward_reference is not None and cross.dot(point - outward_reference) < 0.0:
            area_traction = area_traction * -1.0
        for index, value in enumerate(shape):
            forces[index] = forces[index] + area_traction * value
    return tuple(forces)


# --------------------------------------------------------------------------------------------------
# analysis and outputs


def _emit_analysis_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    bag: DiagnosticBag,
) -> tuple[Mapping[str, object], CompiledIntegrator | None]:
    declaration = catalog.analyses.get(model.snapshot.analysis.procedure)
    if declaration is None:
        bag.error(
            "lower.analysis.unknown",
            f"unknown analysis procedure {model.snapshot.analysis.procedure!r}",
        )
        return {}, None

    step_time = model.snapshot.analysis.step_time
    step_values: dict[str, object] = {"tag": TagRef("analysis", declaration.key)}
    if declaration.step_time_field is not None:
        field = declaration.step_command.field(declaration.step_time_field)
        for problem in field.validate(step_time):
            bag.error("lower.analysis.step_time", problem)
        if field.default is REQUIRED or step_time != field.default:
            step_values[declaration.step_time_field] = step_time
    step_values.update(
        _step_parameter_values(declaration, model.snapshot.analysis.step_parameters, bag)
    )
    emit(declaration.step_command, step_values)
    integrator = _emit_integrator_command(model, catalog, declaration, emit, bag)

    if declaration.recorder_command is not None:
        emit(declaration.recorder_command, dict(declaration.recorder_values))

    supplied = dict(model.snapshot.analysis.controls)
    known = {control.key for control in declaration.controls}
    for key in sorted(set(supplied) - known):
        bag.error(
            "lower.control.unknown",
            f"unknown analysis control {key!r} for procedure {declaration.key!r}",
        )

    controls: dict[str, object] = {}
    for control in declaration.controls:
        values = dict(control.default)
        raw = supplied.get(control.key)
        command = control.command
        if control.variant_field is not None:
            selector = values.get(control.variant_field)
            if isinstance(raw, Mapping) and control.variant_field in raw:
                selector = raw[control.variant_field]
            selected = control.command_for(selector)
            if selected is None:
                bag.error(
                    "lower.control.invalid",
                    f"control {control.key!r} selects unknown variant {selector!r}",
                )
                continue
            command = selected
            fields = set(command.field_names)
            values = {
                key: value
                for key, value in values.items()
                if key == control.variant_field or key in fields
            }
            values[control.variant_field] = selector
        if raw is not None:
            problem = _apply_supplied_control(control, command, values, raw)
            if problem is not None:
                bag.error("lower.control.value", problem)
        values = _materialize_control(control, command, values)
        for problem in _validate_control_values(command, values):
            bag.error("lower.control.invalid", problem)
        if "tag" in command.field_names:
            values["tag"] = TagRef(command.tag_namespace or "control", control.key)
        emit(command, values)
        controls[control.key] = {key: value for key, value in values.items() if key != "tag"}

    for validator in declaration.validators:
        for code, message in validator({"step_time": step_time, **controls}):
            bag.error(code, message)

    emit(declaration.analyze_command, {})
    if declaration.save_command is not None:
        emit(declaration.save_command, dict(declaration.save_values))
    return controls, integrator


def _emit_integrator_command(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    declaration: AnalysisDefinition,
    emit: Emit,
    bag: DiagnosticBag,
) -> CompiledIntegrator | None:
    """Emit the selected integrator after the step and return its resolved metadata."""
    selection = model.snapshot.analysis.integrator
    supplied = model.snapshot.analysis.integrator_parameters
    if declaration.default_integrator is None:
        if selection is not None:
            bag.error(
                "lower.integrator.unsupported",
                f"analysis procedure {declaration.key!r} does not accept an integrator",
            )
        if supplied:
            bag.error(
                "lower.integrator.unsupported",
                f"analysis procedure {declaration.key!r} does not accept integrator parameters",
            )
        return None

    key = selection if selection is not None else declaration.default_integrator
    definition = catalog.integrators.get(key)
    if definition is None:
        bag.error("lower.integrator.unknown", f"unknown integrator {key!r}")
        return None
    if (
        declaration.kind is not None
        and str(declaration.kind) == "dynamic"
        and not definition.implicit
    ):
        bag.error(
            "lower.integrator.compatibility",
            f"integrator {definition.key!r} cannot be used with dynamic analysis "
            f"{declaration.key!r}",
        )
        return None

    resolved: dict[str, object] = {}
    known = set(definition.parameter_names)
    for name in sorted(set(supplied) - known):
        bag.error(
            "lower.integrator.parameter",
            f"unknown parameter {name!r} for integrator {definition.key!r}",
        )
    for parameter in definition.parameters:
        if parameter.key in supplied:
            value = supplied[parameter.key]
        elif not parameter.required and parameter.default is not REQUIRED:
            value = parameter.default
        else:
            bag.error(
                "lower.integrator.parameter",
                f"integrator {definition.key!r} requires parameter {parameter.key!r}",
            )
            continue
        for problem in parameter.validate(value):
            bag.error("lower.integrator.value", problem)
        resolved[parameter.key] = value

    for validator in definition.validators:
        for problem in validator(resolved):
            bag.error("lower.integrator.value", problem)

    command_values: dict[str, object] = {"tag": TagRef("integrator", definition.key)}
    changed = any(
        parameter.key in resolved
        and (
            not parameter.required
            and (parameter.default is REQUIRED or resolved[parameter.key] != parameter.default)
        )
        for parameter in definition.parameters
    )
    for parameter in definition.parameters:
        value = resolved.get(parameter.key, REQUIRED)
        if value is REQUIRED:
            continue
        if changed or parameter.required:
            # Newmark and the GSSSS schemes consume all positional parameters once any
            # parameter is supplied, so emit the complete resolved parameter set together.
            command_values[parameter.key] = value
    _materialize_optional_defaults(definition.command, command_values)
    emit(definition.command, command_values)
    return CompiledIntegrator(
        key=definition.key,
        solver_token=definition.solver_token,
        parameters=resolved,
    )


def _step_parameter_values(
    declaration: AnalysisDefinition,
    supplied: Mapping[str, object],
    bag: DiagnosticBag,
) -> dict[str, object]:
    """Validate and fill the non-time fields of a step command."""
    fields = {field.key: field for field in declaration.step_command.fields}
    reserved = {"tag", declaration.step_time_field}
    values: dict[str, object] = {}
    for name, value in supplied.items():
        if name in reserved:
            bag.error(
                "lower.analysis.step_parameter",
                f"step parameter {name!r} is managed by the compiler",
            )
            continue
        field = fields.get(name)
        if field is None:
            bag.error(
                "lower.analysis.step_parameter",
                f"unknown step parameter {name!r} for procedure {declaration.key!r}",
            )
            continue
        for problem in field.validate(value):
            bag.error("lower.analysis.step_parameter", problem)
        values[name] = value

    for name, field in fields.items():
        if name in reserved or name in values:
            continue
        if field.required:
            bag.error(
                "lower.analysis.step_parameter",
                f"procedure {declaration.key!r} requires step parameter {name!r}",
            )
        elif field.default is not REQUIRED and field.default is not None:
            values[name] = field.default
    return values


def _apply_supplied_control(
    control: ControlDefinition,
    command: CommandDefinition,
    values: dict[str, object],
    raw: object,
) -> str | None:
    if isinstance(raw, Mapping):
        allowed = set(command.field_names) | {"tag"}
        if control.variant_field is not None:
            allowed.add(control.variant_field)
        unknown = set(raw) - allowed
        if unknown:
            return (
                f"control {control.key!r} has unknown fields "
                f"{sorted(str(field) for field in unknown)!r}"
            )
        values.update({key: value for key, value in raw.items() if key != "tag"})
        return None
    field = control.value_field or _single_control_field(command)
    if field is None:
        return f"control {control.key!r} requires a mapping of field values"
    values[field] = raw
    return None


def _single_control_field(command: CommandDefinition) -> str | None:
    names = tuple(name for name in command.field_names if name != "tag")
    return names[0] if len(names) == 1 else None


def _materialize_control(
    control: ControlDefinition,
    command: CommandDefinition,
    values: dict[str, object],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for declaration in command.fields:
        if declaration.key == "tag":
            continue
        if declaration.key in values:
            result[declaration.key] = values[declaration.key]
        elif declaration.default is not None:
            result[declaration.key] = declaration.default
    if control.variant_field is not None and control.variant_field in values:
        result[control.variant_field] = values[control.variant_field]
    return result


def _validate_control_values(
    command: CommandDefinition, values: Mapping[str, object]
) -> tuple[str, ...]:
    problems: list[str] = []
    for declaration in command.fields:
        if declaration.key not in values:
            continue
        problems.extend(declaration.validate(values[declaration.key]))
    return tuple(problems)


def _emit_output_commands(
    model: ResolvedModel,
    catalog: CapabilityCatalog,
    emit: Emit,
    declaration: AnalysisDefinition | None,
) -> tuple[tuple[CompiledOutput, ...], CompiledModal | None]:
    if declaration is not None and str(declaration.kind) == "eigen":
        return (), _emit_modal_artifact(model, declaration)

    export_command = catalog.command("output.plot_save")
    material_ids = {cell.material_id for cell in model.cells}
    adaptive_grouping = "shared" if len(material_ids) <= 1 else "material"
    formulations = {cell.formulation_key for cell in model.cells}
    outputs: list[CompiledOutput] = []
    for request in model.outputs:
        output = catalog.output(request.key, formulations)
        grouping = adaptive_grouping if output.adaptive_grouping else output.grouping
        relative_path = f"results/{output.solver_token}.vtm"
        values: dict[str, object] = {
            "path": relative_path,
            "type": output.solver_token,
            "scale": 0.0,
        }
        if grouping != "shared":
            values["grouping"] = grouping
        emit(export_command, values)
        outputs.append(
            CompiledOutput(
                key=output.key,
                solver_token=output.solver_token,
                vtk_array_name=output.vtk_array_name,
                association=output.association,
                components=output.components,
                relative_path=relative_path,
                recovery=output.recovery,
                grouping=grouping,
            )
        )
    return tuple(outputs), None


def _emit_modal_artifact(model: ResolvedModel, declaration: AnalysisDefinition) -> CompiledModal:
    """Describe the HDF5 modal recorder file produced by an eigen analysis."""
    num_mode = model.snapshot.analysis.step_parameters.get("num_mode", 1)
    eigen_type = str(model.snapshot.analysis.step_parameters.get("type", "S"))
    return CompiledModal(
        relative_path=declaration.modal_result_name,
        num_modes=int(num_mode),
        eigen_type=eigen_type,
        dofs=tuple(str(item) for item in declaration.recorder_values.get("dofs", ())),
    )
