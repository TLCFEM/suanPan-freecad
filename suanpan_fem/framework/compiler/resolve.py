"""Resolve snapshot assignments into a validated resolved model."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ..diagnostics import Diagnostic, DiagnosticBag
from ..model import (
    DocumentSnapshot,
    OutputRequest,
    OutputStrategy,
    ResolvedCell,
    ResolvedMaterial,
    ResolvedModel,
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

    sections, section_of_cell = _resolve_sections(snapshot, catalog, bag)
    formulations = _resolve_formulations(snapshot, catalog, dimension, section_of_cell, bag)
    sections, section_of_cell = _materialize_default_sections(
        snapshot, catalog, formulations, sections, section_of_cell, bag
    )
    materials, material_of_cell = _resolve_materials(snapshot, catalog, formulations, bag)
    outputs = _resolve_outputs(snapshot, catalog, formulations, bag)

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
            for section in sections:
                if section.id == section_id:
                    section_parameters = section.parameters
                    break
        cells.append(
            ResolvedCell(
                cell_id=cell_key,
                topology_key=record.topology_key,
                formulation_key=formulation_key,
                material_id=material_id,
                section_id=section_id,
                section_parameters=section_parameters,
            )
        )

    model = ResolvedModel(
        snapshot=snapshot,
        cells=tuple(cells),
        materials=materials,
        sections=sections,
        outputs=outputs,
        dimension=dimension,
    )
    return model, bag.items


# --------------------------------------------------------------------------------------------------
# sections


def _resolve_sections(
    snapshot: DocumentSnapshot,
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
            if cell_key not in {cell.key for cell in snapshot.mesh.cells}:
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
    needed = [
        cell.key
        for cell in snapshot.mesh.cells
        if cell.key in formulations
        and catalog.formulation(formulations[cell.key]).traits.section_requirements
        and cell.key not in section_of_cell
    ]
    if not needed:
        return sections, dict(section_of_cell)

    default_family = _single_default_section(catalog)
    if default_family is None:
        bag.error(
            "resolve.section.missing",
            f"cells {sorted(needed)} require a section but no section assignment or unique "
            "declared default is available",
        )
        return sections, dict(section_of_cell)

    declaration = catalog.section(default_family)
    parameters, problems = declaration.resolve_parameters({})
    for problem in problems:
        bag.error("resolve.section.default", problem)
    if problems:
        return sections, dict(section_of_cell)

    section_id = f"section:{_DEFAULT_SECTION_PREFIX}{default_family}"
    by_cell = dict(section_of_cell)
    for cell_key in needed:
        by_cell[cell_key] = section_id
    resolved = list(sections)
    resolved.append(
        ResolvedSection(
            id=section_id,
            section_key=declaration.key,
            parameters=parameters,
            cell_ids=tuple(sorted(needed)),
            is_default=True,
        )
    )
    bag.warning(
        "resolve.section.default",
        f"cells {len(needed)} use the declared default {default_family!r} section; "
        "assign an explicit section to remove this warning",
    )
    return tuple(resolved), by_cell


# --------------------------------------------------------------------------------------------------
# formulations


def _resolve_formulations(
    snapshot: DocumentSnapshot,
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

    cells = {cell.key: cell for cell in snapshot.mesh.cells}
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
    contributing = {catalog.formulation(key) for key in formulations.values()}
    supported: list[OutputRequest] = []
    for request in snapshot.analysis.outputs:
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
            for formulation in contributing
            if request.key not in formulation.traits.output_capabilities
        )
        if missing:
            message = (
                f"output {request.key!r} is not supported by formulations {missing}; "
                "split the request into compatible output groups"
            )
            if request.required:
                bag.error("resolve.output.unsupported", message)
            else:
                bag.warning("resolve.output.unsupported", message)
            continue
        supported.append(request)
    return tuple(supported)
