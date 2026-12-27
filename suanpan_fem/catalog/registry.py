"""Explicit capability registry and startup validation."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from ..framework.diagnostics import Diagnostic, DiagnosticBag
from ..framework.fields import CommandDefinition
from .analysis import ANALYSES, AnalysisDefinition
from .commands import NODE_COMMAND, PLOT_SAVE_COMMAND
from .conditions import CONDITIONS, ConditionDefinition, dof_token
from .formulations import FORMULATIONS, FormulationDefinition, default_formulation
from .materials import MATERIALS, MaterialLawDefinition
from .outputs import OUTPUT_DEFINITIONS, OutputDefinition
from .sections import SECTIONS, SectionDefinition
from .topology import (
    HEXA8,
    HEXA20,
    QUAD4,
    QUAD8,
    TETRA4,
    TRIA3,
    TRIA6,
    TopologyDefinition,
)

__all__ = ["CATALOG", "CapabilityCatalog"]

_TOPOLOGIES: Mapping[str, TopologyDefinition] = {
    topology.key: topology for topology in (TRIA3, TRIA6, QUAD4, QUAD8, TETRA4, HEXA8, HEXA20)
}


@dataclass(frozen=True, slots=True)
class CapabilityCatalog:
    """The complete, explicitly registered solver capability set."""

    topologies: Mapping[str, TopologyDefinition]
    formulations: Mapping[str, FormulationDefinition]
    materials: Mapping[str, MaterialLawDefinition]
    sections: Mapping[str, SectionDefinition]
    conditions: Mapping[str, ConditionDefinition]
    analyses: Mapping[str, AnalysisDefinition]
    outputs: Mapping[str, OutputDefinition]
    commands: Mapping[str, CommandDefinition]

    # ---------------------------------------------------------------------------------------------
    # lookups

    def topology(self, key: str) -> TopologyDefinition:
        """Return a topology declaration."""
        return self.topologies[key]

    def formulation(self, key: str) -> FormulationDefinition:
        """Return a formulation declaration."""
        return self.formulations[key]

    def material(self, key: str) -> MaterialLawDefinition:
        """Return a material-law declaration."""
        return self.materials[key]

    def section(self, key: str) -> SectionDefinition:
        """Return a section declaration."""
        return self.sections[key]

    def condition(self, key: str) -> ConditionDefinition:
        """Return a condition declaration."""
        return self.conditions[key]

    def analysis(self, key: str) -> AnalysisDefinition:
        """Return an analysis declaration."""
        return self.analyses[key]

    def output(self, key: str) -> OutputDefinition:
        """Return an output declaration."""
        return self.outputs[key]

    def command(self, key: str) -> CommandDefinition:
        """Return a standalone command declaration."""
        return self.commands[key]

    def dof_token(self, dof: str) -> str:
        """Return the solver degree-of-freedom token for a framework name."""
        return dof_token(dof)

    def default_formulation(
        self, topology_key: str, section_key: str | None, analysis_dimension: int
    ) -> str | None:
        """Return the default formulation key for a topology and analysis dimension."""
        return default_formulation(topology_key, section_key, analysis_dimension)

    def topology_for_vtk_cell_type(self, vtk_cell_type: int) -> tuple[str, ...]:
        """Return topology keys that accept a standard VTK cell type."""
        return tuple(
            topology.key
            for topology in self.topologies.values()
            if vtk_cell_type in topology.vtk_cell_types
        )

    # ---------------------------------------------------------------------------------------------
    # validation

    def validate(self) -> tuple[Diagnostic, ...]:
        """Validate the full catalog and return all diagnostics."""
        bag = DiagnosticBag()
        self._validate_topologies(bag)
        self._validate_formulations(bag)
        self._validate_materials(bag)
        self._validate_sections(bag)
        self._validate_conditions(bag)
        self._validate_analyses(bag)
        self._validate_outputs(bag)
        self._validate_commands(bag)
        return bag.items

    def _validate_topologies(self, bag: DiagnosticBag) -> None:
        for key, topology in self.topologies.items():
            if key != topology.key:
                bag.error(
                    "catalog.topology.key",
                    f"topology registered as {key!r} declares {topology.key!r}",
                )
            for problem in topology.validate():
                bag.error("catalog.topology.invalid", problem)

    def _validate_formulations(self, bag: DiagnosticBag) -> None:
        for key, formulation in self.formulations.items():
            if key != formulation.key:
                bag.error(
                    "catalog.formulation.key",
                    f"formulation registered as {key!r} declares {formulation.key!r}",
                )
            topology = self.topologies.get(formulation.traits.topology_key)
            if topology is None:
                bag.error(
                    "catalog.formulation.topology",
                    f"formulation {key!r} references unknown topology "
                    f"{formulation.traits.topology_key!r}",
                )
            if formulation.traits.material_dimension not in (2, 3):
                bag.error(
                    "catalog.formulation.material_dimension",
                    f"formulation {key!r} has invalid material dimension",
                )
            if formulation.traits.analysis_dimension not in (2, 3):
                bag.error(
                    "catalog.formulation.analysis_dimension",
                    f"formulation {key!r} has invalid analysis dimension",
                )
            for requirement in formulation.traits.constitutive_requirements:
                if not any(
                    requirement in law.supported_responses for law in self.materials.values()
                ):
                    bag.error(
                        "catalog.formulation.constitutive",
                        f"formulation {key!r} requires unsupported response {requirement!r}",
                    )
            parameter_names = {
                declaration.key
                for section in self.sections.values()
                for declaration in section.parameters
            }
            for requirement in formulation.traits.section_requirements:
                if requirement not in parameter_names:
                    bag.error(
                        "catalog.formulation.section",
                        f"formulation {key!r} requires unknown section parameter {requirement!r}",
                    )

    def _validate_materials(self, bag: DiagnosticBag) -> None:
        for key, law in self.materials.items():
            if key != law.key:
                bag.error(
                    "catalog.material.key",
                    f"material registered as {key!r} declares {law.key!r}",
                )
            if not law.realizations:
                bag.error("catalog.material.realization", f"material {key!r} has no realization")
            for realization_key, realization in law.realizations.items():
                commands = [realization.model_command]
                if realization.is_wrapped:
                    commands.extend(realization.wrapper_commands.values())
                    if realization.wrapper_parameter is None:
                        bag.error(
                            "catalog.material.wrapper",
                            f"material {key!r} realization {realization_key!r} has wrappers "
                            "but no wrapper parameter",
                        )
                    else:
                        try:
                            parameter = law.parameter(realization.wrapper_parameter)
                        except KeyError:
                            bag.error(
                                "catalog.material.wrapper",
                                f"material {key!r} realization {realization_key!r} references "
                                f"unknown wrapper parameter {realization.wrapper_parameter!r}",
                            )
                        else:
                            if parameter.choices and any(
                                choice not in realization.wrapper_commands
                                for choice in parameter.choices
                            ):
                                bag.error(
                                    "catalog.material.wrapper",
                                    f"material {key!r} realization {realization_key!r} does not "
                                    f"declare wrappers for every {parameter.key!r} choice",
                                )
                            if (
                                not parameter.required
                                and parameter.default is not None
                                and parameter.default not in realization.wrapper_commands
                            ):
                                bag.error(
                                    "catalog.material.wrapper",
                                    f"material {key!r} realization {realization_key!r} has no "
                                    f"wrapper for default {parameter.key!r}",
                                )
                    for wrapper in realization.wrapper_commands.values():
                        if realization.reference_field not in wrapper.field_names:
                            bag.error(
                                "catalog.material.wrapper",
                                f"material {key!r} wrapper {wrapper.key!r} has no "
                                f"{realization.reference_field!r} reference field",
                            )
                elif realization.wrapper_parameter is not None:
                    bag.error(
                        "catalog.material.wrapper",
                        f"material {key!r} realization {realization_key!r} declares a "
                        "wrapper parameter without wrapper commands",
                    )
                for command in commands:
                    if command.tag_namespace != "material":
                        bag.error(
                            "catalog.material.namespace",
                            f"material {key!r} realization {realization_key!r} command "
                            f"{command.key!r} does not use the material tag namespace",
                        )

    def _validate_sections(self, bag: DiagnosticBag) -> None:
        for key, section in self.sections.items():
            if key != section.key:
                bag.error(
                    "catalog.section.key",
                    f"section registered as {key!r} declares {section.key!r}",
                )

    def _validate_conditions(self, bag: DiagnosticBag) -> None:
        for key, condition in self.conditions.items():
            if key != condition.key:
                bag.error(
                    "catalog.condition.key",
                    f"condition registered as {key!r} declares {condition.key!r}",
                )

    def _validate_analyses(self, bag: DiagnosticBag) -> None:
        for key, analysis in self.analyses.items():
            if key != analysis.key:
                bag.error(
                    "catalog.analysis.key",
                    f"analysis registered as {key!r} declares {analysis.key!r}",
                )
            if not analysis.controls:
                bag.error("catalog.analysis.controls", f"analysis {key!r} declares no controls")

    def _validate_outputs(self, bag: DiagnosticBag) -> None:
        for key, output in self.outputs.items():
            if key != output.key:
                bag.error(
                    "catalog.output.key",
                    f"output registered as {key!r} declares {output.key!r}",
                )
            if len(output.components) != len(output.source_component_indices):
                bag.error(
                    "catalog.output.components",
                    f"output {key!r} component and source-index counts differ",
                )
            if output.storage_components < len(output.components):
                bag.error(
                    "catalog.output.storage",
                    f"output {key!r} declares fewer storage components than semantic components",
                )
            if max(output.source_component_indices, default=-1) >= output.storage_components:
                bag.error(
                    "catalog.output.source_index",
                    f"output {key!r} source component index exceeds storage width",
                )
            if output.association not in ("PointData", "CellData", "FieldData"):
                bag.error(
                    "catalog.output.association",
                    f"output {key!r} has unsupported association {output.association!r}",
                )

    def _validate_commands(self, bag: DiagnosticBag) -> None:
        for key, command in self.commands.items():
            if key != command.key:
                bag.error(
                    "catalog.command.key",
                    f"command registered as {key!r} declares {command.key!r}",
                )

    # ---------------------------------------------------------------------------------------------
    # fingerprint

    def fingerprint(self) -> str:
        """Return a deterministic fingerprint of the declared capability set."""
        digest = hashlib.sha256()
        digest.update(b"suanpan-fem-catalog-v1\n")
        for key in sorted(self.topologies):
            topology = self.topologies[key]
            digest.update(
                (
                    f"T|{key}|{topology.node_count}|{topology.domain_dimension}|"
                    f"{topology.vtk_cell_types}|"
                    f"{topology.host_to_canonical}|{topology.solver_to_canonical}|"
                    f"{topology.vtk_to_canonical}\n"
                ).encode()
            )
        for key in sorted(self.formulations):
            traits = self.formulations[key].traits
            digest.update(
                (
                    f"F|{key}|{traits.topology_key}|{traits.kinematic_family}|"
                    f"{traits.analysis_dimension}|{traits.material_dimension}|"
                    f"{traits.nodal_dofs}|{traits.output_capabilities}\n"
                ).encode()
            )
        for key in sorted(self.materials):
            law = self.materials[key]
            digest.update(
                (
                    f"M|{key}|"
                    + ",".join(sorted(law.realizations))
                    + f"|{law.supported_responses}\n"
                ).encode()
            )
            for realization_key in sorted(law.realizations):
                realization = law.realizations[realization_key]
                wrappers = ",".join(
                    f"{choice}={command.key}"
                    for choice, command in sorted(realization.wrapper_commands.items())
                )
                digest.update(
                    (
                        f"R|{realization_key}|{realization.model_command.key}|"
                        f"{realization.wrapper_parameter}|{wrappers}|"
                        f"{realization.reference_field}\n"
                    ).encode()
                )
        for key in sorted(self.sections):
            digest.update(
                f"S|{key}|{tuple(sorted(self.sections[key].default_parameters))}\n".encode()
            )
        for key in sorted(self.outputs):
            output = self.outputs[key]
            digest.update(
                (
                    f"O|{key}|{output.solver_token}|{output.association}|"
                    f"{output.components}|{output.source_component_indices}|"
                    f"{output.recovery}\n"
                ).encode()
            )
        return digest.hexdigest()


CATALOG = CapabilityCatalog(
    topologies=_TOPOLOGIES,
    formulations=FORMULATIONS,
    materials=MATERIALS,
    sections=SECTIONS,
    conditions=CONDITIONS,
    analyses=ANALYSES,
    outputs=OUTPUT_DEFINITIONS,
    commands={NODE_COMMAND.key: NODE_COMMAND, PLOT_SAVE_COMMAND.key: PLOT_SAVE_COMMAND},
)
