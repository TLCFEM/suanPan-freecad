"""Resolve snapshot assignments into a validated resolved model."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING

from ..diagnostics import Diagnostic, DiagnosticBag
from ..model import (
    CellRecord,
    DocumentSnapshot,
    OutputRequest,
    OutputStrategy,
    ResolvedCell,
    ResolvedMaterial,
    ResolvedModel,
    ResolvedOrientation,
    ResolvedSection,
)

__all__ = ["resolve"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog

_DEFAULT_SECTION_PREFIX = "default:"


def resolve(
    snapshot: DocumentSnapshot,
    catalog: CapabilityCatalog,
) -> tuple[ResolvedModel, tuple[Diagnostic, ...]]:
    """Resolve regions, formulations, sections, materials, and outputs."""
    bag = DiagnosticBag()
    dimension = snapshot.analysis.dimension
    if dimension not in (2, 3):
        bag.error(
            "resolve.analysis.dimension",
            f"analysis dimension {dimension!r} is not supported; expected 2 or 3",
        )
        dimension = 3

    mesh_cells = {cell.key: cell for cell in snapshot.mesh.cells}
    if not mesh_cells:
        bag.error("resolve.mesh.empty", "the analysis mesh contains no cells")
    _validate_element_parameters(snapshot, catalog, bag)

    sections, section_of_cell = _resolve_sections(snapshot, mesh_cells, catalog, bag)
    formulations = _resolve_formulations(
        snapshot, mesh_cells, catalog, dimension, section_of_cell, bag
    )
    sections, section_of_cell = _materialize_default_sections(
        snapshot, catalog, formulations, sections, section_of_cell, bag
    )
    materials, material_of_cell = _resolve_materials(
        snapshot, mesh_cells, catalog, formulations, bag
    )
    sections, section_of_cell = _materialize_section_materials(
        catalog, sections, section_of_cell, material_of_cell, bag
    )
    orientations, orientation_of_cell = _resolve_orientations(
        snapshot, mesh_cells, catalog, formulations, bag
    )
    outputs = _resolve_outputs(snapshot, catalog, formulations, bag)
    sections_by_id = {section.id: section for section in sections}

    cells: list[ResolvedCell] = []
    for cell_key in sorted(mesh_cells):
        record = mesh_cells[cell_key]
        formulation_key = formulations.get(cell_key)
        if formulation_key is None:
            continue
        formulation = catalog.formulation(formulation_key)
        if formulation.traits.topology_key != record.topology_key:
            bag.error(
                "resolve.formulation.topology",
                f"cell {cell_key!r} has topology {record.topology_key!r} but formulation "
                f"{formulation_key!r} requires {formulation.traits.topology_key!r}",
                record.origin,
            )
        material_id = material_of_cell.get(cell_key)
        if material_id is None:
            continue
        section_id = section_of_cell.get(cell_key)
        section_parameters: Mapping[str, object] = {}
        if section_id is not None:
            section = sections_by_id.get(section_id)
            if section is None:
                bag.error(
                    "resolve.section.unknown",
                    f"cell {cell_key!r} references unresolved section {section_id!r}",
                    record.origin,
                )
            else:
                section_parameters = section.parameters
                _check_section_compatibility(
                    catalog, formulation_key, section.section_key, cell_key, record, bag
                )
        cells.append(
            ResolvedCell(
                cell_id=cell_key,
                topology_key=record.topology_key,
                formulation_key=formulation_key,
                material_id=material_id,
                section_id=section_id,
                section_parameters=section_parameters,
                orientation_id=orientation_of_cell.get(cell_key),
            )
        )

    model = ResolvedModel(
        snapshot=snapshot,
        cells=tuple(cells),
        materials=materials,
        sections=sections,
        outputs=outputs,
        dimension=dimension,
        orientations=orientations,
    )
    return model, bag.items


def _validate_element_parameters(
    snapshot: DocumentSnapshot,
    catalog: CapabilityCatalog,
    bag: DiagnosticBag,
) -> None:
    """Validate solver-selected element options against catalog declarations."""
    for formulation_key, parameters in snapshot.analysis.element_parameters.items():
        definition = catalog.formulations.get(str(formulation_key))
        if definition is None:
            bag.error(
                "resolve.element_parameters.unknown",
                f"element parameters reference unknown formulation {formulation_key!r}",
            )
            continue
        if not isinstance(parameters, Mapping):
            bag.error(
                "resolve.element_parameters.parameters",
                f"element parameters for formulation {formulation_key!r} must be a mapping",
            )
            continue
        declared = {declaration.key: declaration for declaration in definition.option_fields}
        for name, value in parameters.items():
            declaration = declared.get(str(name))
            if declaration is None:
                bag.error(
                    "resolve.element_parameters.field",
                    f"formulation {formulation_key!r} has no element option {name!r}",
                )
                continue
            for problem in declaration.validate(value):
                bag.error(
                    "resolve.element_parameters.value",
                    f"element option {formulation_key}.{name}: {problem}",
                )


def _check_section_compatibility(
    catalog: CapabilityCatalog,
    formulation_key: str,
    section_key: str,
    cell_key: str,
    record: CellRecord,
    bag: DiagnosticBag,
) -> None:
    traits = catalog.formulation(formulation_key).traits
    declaration = catalog.section(section_key)
    if traits.section_families and section_key not in traits.section_families:
        bag.error(
            "resolve.section.incompatible",
            f"cell {cell_key!r} formulation {formulation_key!r} does not accept section "
            f"{section_key!r}",
            record.origin,
        )
    elif (
        declaration.compatible_families
        and traits.kinematic_family not in declaration.compatible_families
    ):
        bag.error(
            "resolve.section.incompatible",
            f"section {section_key!r} is not compatible with kinematic family "
            f"{traits.kinematic_family!r}",
            record.origin,
        )


# --------------------------------------------------------------------------------------------------
# sections


def _resolve_sections(
    snapshot: DocumentSnapshot,
    cells: Mapping[str, CellRecord],
    catalog: CapabilityCatalog,
    bag: DiagnosticBag,
) -> tuple[tuple[ResolvedSection, ...], dict[str, str]]:
    resolved: list[ResolvedSection] = []
    by_cell: dict[str, str] = {}
    for assignment in snapshot.sections:
        declaration = catalog.sections.get(assignment.section_key)
        if declaration is None:
            bag.error(
                "resolve.section.unknown",
                f"unknown section {assignment.section_key!r}",
                assignment.origin,
            )
            continue
        parameters, problems = declaration.resolve_parameters(assignment.parameters)
        for problem in problems:
            bag.error("resolve.section.invalid", problem, assignment.origin)
        section_id = f"section:{assignment.id.key}"
        for cell_key in assignment.cell_ids:
            if cell_key not in cells:
                bag.error(
                    "resolve.section.cell",
                    f"section assignment references unknown cell {cell_key!r}",
                    assignment.origin,
                )
                continue
            if cell_key in by_cell and by_cell[cell_key] != section_id:
                bag.error(
                    "resolve.section.overlap",
                    f"cell {cell_key!r} receives more than one section assignment",
                    assignment.origin,
                )
                continue
            by_cell[cell_key] = section_id
        resolved.append(
            ResolvedSection(
                id=section_id,
                section_key=declaration.key,
                parameters=parameters,
                cell_ids=assignment.cell_ids,
            )
        )

    return tuple(resolved), by_cell


def _single_default_section(catalog: CapabilityCatalog) -> str | None:
    families = [
        section.key
        for section in catalog.sections.values()
        if section.default_is_approximation and section.default_parameters
    ]
    return families[0] if len(families) == 1 else None


def _materialize_default_sections(
    snapshot: DocumentSnapshot,
    catalog: CapabilityCatalog,
    formulations: Mapping[str, str],
    sections: tuple[ResolvedSection, ...],
    section_of_cell: Mapping[str, str],
    bag: DiagnosticBag,
) -> tuple[tuple[ResolvedSection, ...], dict[str, str]]:
    """Assign a declared approximation to cells whose formulation requires a section."""
    groups: dict[str, list[str]] = {}
    unresolved: list[str] = []
    for cell in snapshot.mesh.cells:
        if cell.key not in formulations or cell.key in section_of_cell:
            continue
        traits = catalog.formulation(formulations[cell.key]).traits
        if not traits.requires_section:
            continue
        families = [
            family
            for family in traits.section_families
            if (declaration := catalog.sections.get(family)) is not None
            and declaration.default_is_approximation
            and declaration.default_parameters
        ]
        if len(families) != 1:
            unresolved.append(cell.key)
            continue
        groups.setdefault(families[0], []).append(cell.key)

    if unresolved:
        bag.error(
            "resolve.section.missing",
            f"cells {sorted(unresolved)} require a section but no section assignment or "
            "declared default is available",
        )
    if not groups:
        return sections, dict(section_of_cell)

    by_cell = dict(section_of_cell)
    resolved = list(sections)
    for family, cell_keys in sorted(groups.items()):
        declaration = catalog.section(family)
        parameters, problems = declaration.resolve_parameters({})
        for problem in problems:
            bag.error("resolve.section.default", problem)
        if problems:
            continue
        section_id = f"section:{_DEFAULT_SECTION_PREFIX}{family}"
        for cell_key in cell_keys:
            by_cell[cell_key] = section_id
        resolved.append(
            ResolvedSection(
                id=section_id,
                section_key=declaration.key,
                parameters=parameters,
                cell_ids=tuple(sorted(cell_keys)),
                is_default=True,
            )
        )
        bag.warning(
            "resolve.section.default",
            f"cells {len(cell_keys)} use the declared default {family!r} section; "
            "assign an explicit section to remove this warning",
        )
    return tuple(resolved), by_cell


def _materialize_section_materials(
    catalog: CapabilityCatalog,
    sections: tuple[ResolvedSection, ...],
    section_of_cell: Mapping[str, str],
    material_of_cell: Mapping[str, str],
    bag: DiagnosticBag,
) -> tuple[tuple[ResolvedSection, ...], dict[str, str]]:
    """Split sections that own a material reference into one record per material."""
    by_cell = dict(section_of_cell)
    resolved: list[ResolvedSection] = []
    for section in sections:
        declaration = catalog.section(section.section_key)
        if declaration.material_reference is None:
            resolved.append(section)
            continue
        groups: dict[str, list[str]] = {}
        for cell_key in section.cell_ids:
            material_id = material_of_cell.get(cell_key)
            if material_id is None:
                continue
            groups.setdefault(material_id, []).append(cell_key)
        if not groups:
            bag.error(
                "resolve.section.material",
                f"section {section.id!r} has no cell with a resolved material",
            )
            resolved.append(section)
            continue
        for material_id, cell_keys in sorted(groups.items()):
            section_id = f"{section.id}:{material_id}"
            for cell_key in cell_keys:
                by_cell[cell_key] = section_id
            resolved.append(
                ResolvedSection(
                    id=section_id,
                    section_key=section.section_key,
                    parameters=section.parameters,
                    cell_ids=tuple(sorted(cell_keys)),
                    is_default=section.is_default,
                    material_id=material_id,
                )
            )
    return tuple(resolved), by_cell


# --------------------------------------------------------------------------------------------------
# orientations


def _resolve_orientations(
    snapshot: DocumentSnapshot,
    cells: Mapping[str, CellRecord],
    catalog: CapabilityCatalog,
    formulations: Mapping[str, str],
    bag: DiagnosticBag,
) -> tuple[tuple[ResolvedOrientation, ...], dict[str, str]]:
    """Validate orientation assignments and map them onto their cells."""
    resolved: list[ResolvedOrientation] = []
    by_cell: dict[str, str] = {}
    for assignment in snapshot.orientations:
        definition = catalog.orientations.get(assignment.orientation_key)
        if definition is None:
            bag.error(
                "resolve.orientation.unknown",
                f"unknown orientation {assignment.orientation_key!r}",
                assignment.origin,
            )
            continue
        vector = tuple(float(value) for value in assignment.vector)
        if len(vector) != 3 or not all(math.isfinite(value) for value in vector):
            bag.error(
                "resolve.orientation.vector",
                "orientation vector must contain three finite components",
                assignment.origin,
            )
            continue
        if all(value == 0.0 for value in vector):
            bag.error(
                "resolve.orientation.vector",
                "orientation vector must not be the zero vector",
                assignment.origin,
            )
            continue
        orientation_id = f"orientation:{assignment.id.key}"
        used: list[str] = []
        for cell_key in assignment.cell_ids:
            if cell_key not in cells:
                bag.error(
                    "resolve.orientation.cell",
                    f"orientation assignment references unknown cell {cell_key!r}",
                    assignment.origin,
                )
                continue
            formulation_key = formulations.get(cell_key)
            if formulation_key is None:
                continue
            if "orientation" not in catalog.formulation(formulation_key).command.field_names:
                bag.warning(
                    "resolve.orientation.ignored",
                    f"cell {cell_key!r} formulation {formulation_key!r} does not use an "
                    "orientation; the assignment is ignored",
                    assignment.origin,
                )
                continue
            if cell_key in by_cell and by_cell[cell_key] != orientation_id:
                bag.error(
                    "resolve.orientation.overlap",
                    f"cell {cell_key!r} receives more than one orientation assignment",
                    assignment.origin,
                )
                continue
            by_cell[cell_key] = orientation_id
            used.append(cell_key)
        if not used:
            continue
        resolved.append(
            ResolvedOrientation(
                id=orientation_id,
                orientation_key=definition.key,
                vector=vector,
                cell_ids=tuple(sorted(used)),
            )
        )

    for cell_key, formulation_key in formulations.items():
        command = catalog.formulation(formulation_key).command
        if "orientation" in command.field_names and cell_key not in by_cell:
            bag.error(
                "resolve.orientation.missing",
                f"cell {cell_key!r} formulation {formulation_key!r} requires an orientation",
            )
    return tuple(resolved), by_cell


# --------------------------------------------------------------------------------------------------
# formulations


def _resolve_formulations(
    snapshot: DocumentSnapshot,
    cells: Mapping[str, CellRecord],
    catalog: CapabilityCatalog,
    dimension: int,
    section_of_cell: Mapping[str, str],
    bag: DiagnosticBag,
) -> dict[str, str]:
    assigned: dict[str, str] = {}
    for assignment in snapshot.formulations:
        if assignment.formulation_key not in catalog.formulations:
            bag.error(
                "resolve.formulation.unknown",
                f"unknown formulation {assignment.formulation_key!r}",
                assignment.origin,
            )
            continue
        for cell_key in assignment.cell_ids:
            if cell_key not in cells:
                bag.error(
                    "resolve.formulation.cell",
                    f"formulation assignment references unknown cell {cell_key!r}",
                    assignment.origin,
                )
                continue
            existing = assigned.get(cell_key)
            if existing is not None and existing != assignment.formulation_key:
                bag.error(
                    "resolve.formulation.overlap",
                    f"cell {cell_key!r} is assigned formulations {existing!r} and "
                    f"{assignment.formulation_key!r}",
                    assignment.origin,
                )
                continue
            assigned[cell_key] = assignment.formulation_key

    section_keys = _section_family_by_id(snapshot, catalog)
    result: dict[str, str] = {}
    for cell_key, cell in cells.items():
        if cell_key in assigned:
            result[cell_key] = assigned[cell_key]
            continue
        section_id = section_of_cell.get(cell_key)
        section_key = (
            section_keys.get(section_id) if section_id else _single_default_section(catalog)
        )
        default = catalog.default_formulation(cell.topology_key, section_key, dimension)
        if default is None:
            bag.error(
                "resolve.formulation.unresolved",
                f"cell {cell_key!r} with topology {cell.topology_key!r} has no formulation "
                "assignment and no declared default",
                cell.origin,
            )
            continue
        result[cell_key] = default
    return result


def _section_family_by_id(snapshot: DocumentSnapshot, catalog: CapabilityCatalog) -> dict[str, str]:
    families: dict[str, str] = {}
    for assignment in snapshot.sections:
        families[f"section:{assignment.id.key}"] = assignment.section_key
    for family in catalog.sections:
        families[f"section:{_DEFAULT_SECTION_PREFIX}{family}"] = family
    return families


# --------------------------------------------------------------------------------------------------
# materials


def _resolve_materials(
    snapshot: DocumentSnapshot,
    cells: Mapping[str, CellRecord],
    catalog: CapabilityCatalog,
    formulations: Mapping[str, str],
    bag: DiagnosticBag,
) -> tuple[tuple[ResolvedMaterial, ...], dict[str, str]]:
    resolved: list[ResolvedMaterial] = []
    by_cell: dict[str, str] = {}
    for assignment in snapshot.materials:
        law = catalog.materials.get(assignment.law_key)
        if law is None:
            bag.error(
                "resolve.material.unknown",
                f"unknown material law {assignment.law_key!r}",
                assignment.origin,
            )
            continue
        problems = law.validate_parameters(assignment.parameters)
        for problem in problems:
            bag.error("resolve.material.invalid", problem, assignment.origin)

        dimensions: set[int] = set()
        for cell_key in assignment.cell_ids:
            if cell_key not in cells:
                bag.error(
                    "resolve.material.cell",
                    f"material assignment references unknown cell {cell_key!r}",
                    assignment.origin,
                )
                continue
            formulation_key = formulations.get(cell_key)
            if formulation_key is None:
                continue
            dimensions.add(catalog.formulation(formulation_key).traits.material_dimension)
        if len(dimensions) > 1:
            bag.error(
                "resolve.material.dimension",
                f"material {assignment.law_key!r} spans formulation material dimensions "
                f"{sorted(dimensions)}; split the material region",
                assignment.origin,
            )
            continue
        material_dimension = dimensions.pop() if dimensions else 3
        realization_key = f"{material_dimension}d"
        if realization_key not in law.realizations:
            bag.error(
                "resolve.material.realization",
                f"material law {assignment.law_key!r} has no {realization_key!r} realization",
                assignment.origin,
            )
            continue

        material_id = f"material:{assignment.id.key}:{realization_key}"
        for cell_key in assignment.cell_ids:
            if cell_key in by_cell and by_cell[cell_key] != material_id:
                bag.error(
                    "resolve.material.overlap",
                    f"cell {cell_key!r} receives more than one material assignment",
                    assignment.origin,
                )
                continue
            by_cell[cell_key] = material_id
        resolved.append(
            ResolvedMaterial(
                id=material_id,
                source_id=assignment.id.key,
                law_key=law.key,
                realization_key=realization_key,
                material_dimension=material_dimension,
                parameters=assignment.parameters,
                cell_ids=assignment.cell_ids,
            )
        )

    for cell_key in formulations:
        if cell_key not in by_cell:
            bag.error(
                "resolve.material.missing",
                f"cell {cell_key!r} has no material assignment",
            )
    return tuple(resolved), by_cell


# --------------------------------------------------------------------------------------------------
# outputs


def _resolve_outputs(
    snapshot: DocumentSnapshot,
    catalog: CapabilityCatalog,
    formulations: Mapping[str, str],
    bag: DiagnosticBag,
) -> tuple[OutputRequest, ...]:
    contributing = {key: catalog.formulation(key) for key in formulations.values()}
    analysis = catalog.analyses.get(snapshot.analysis.procedure)
    laws = {item.law_key for item in snapshot.materials if item.cell_ids}
    supported: list[OutputRequest] = []
    seen: set[str] = set()
    for request in snapshot.analysis.outputs:
        if request.key in seen:
            bag.error("resolve.output.duplicate", f"duplicate output request {request.key!r}")
            continue
        seen.add(request.key)
        declaration = catalog.outputs.get(request.key)
        if declaration is None:
            bag.error(
                "resolve.output.unknown",
                f"unknown output request {request.key!r}",
            )
            continue
        if request.strategy is not OutputStrategy.FINAL_SNAPSHOT:
            bag.error(
                "resolve.output.strategy",
                f"output {request.key!r} uses unsupported strategy {request.strategy.value!r}",
            )
            continue
        missing = sorted(
            formulation.key
            for formulation in contributing.values()
            if request.key not in formulation.traits.output_capabilities
        )
        incompatible = (
            sorted(laws.difference(declaration.material_laws)) if declaration.material_laws else []
        )
        if (
            declaration.analysis_kinds
            and analysis
            and analysis.kind not in declaration.analysis_kinds
        ):
            report = bag.error if request.required else bag.warning
            report(
                "resolve.output.unsupported",
                f"output {request.key!r} requires analysis kind {declaration.analysis_kinds}",
            )
            continue
        if missing or incompatible:
            reason = f"formulations {missing}" if missing else f"material laws {incompatible}"
            message = (
                f"output {request.key!r} is not supported by {reason}; "
                "split the request into compatible output groups"
            )
            if request.required:
                bag.error("resolve.output.unsupported", message)
            else:
                bag.warning("resolve.output.unsupported", message)
            continue
        try:
            catalog.output(request.key, contributing)
        except ValueError as error:
            report = bag.error if request.required else bag.warning
            report("resolve.output.unsupported", str(error))
            continue
        supported.append(request)
    return tuple(supported)
