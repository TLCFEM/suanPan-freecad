"""Explicit capability registry and startup validation."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import product

from ..framework.diagnostics import Diagnostic, DiagnosticBag
from ..framework.fields import REQUIRED, CommandDefinition, FieldDefinition, ValueType
from ..framework.units import TIME
from .analysis import ANALYSES, AnalysisDefinition, AnalysisKind, ControlDefinition
from .commands import AMPLITUDE_TABULAR, NODE_COMMAND, PLOT_SAVE_COMMAND
from .conditions import CONDITIONS, ConditionDefinition, dof_name, dof_token
from .constraints import CONSTRAINTS, ConstraintDefinition
from .convergers import CONVERGERS, ConvergerDefinition
from .formulations import FORMULATIONS, FormulationDefinition, default_formulation
from .integrators import INTEGRATORS, IntegratorDefinition
from .materials import MATERIALS, MaterialLawDefinition
from .orientations import ORIENTATIONS, OrientationDefinition
from .outputs import OUTPUT_DEFINITIONS, OutputDefinition
from .sections import SECTIONS, SectionDefinition
from .topology import (
    HEXA8,
    HEXA20,
    LINE2,
    QUAD4,
    QUAD8,
    TETRA4,
    TRIA3,
    TRIA6,
    TopologyDefinition,
)

__all__ = ["CATALOG", "CapabilityCatalog"]

_TOPOLOGIES: Mapping[str, TopologyDefinition] = {
    topology.key: topology
    for topology in (LINE2, TRIA3, TRIA6, QUAD4, QUAD8, TETRA4, HEXA8, HEXA20)
}


def _validate_variant_command(
    bag: DiagnosticBag,
    key: str,
    formulation: FormulationDefinition,
    selectors: tuple[FieldDefinition, ...],
    choice_sets: list[tuple[object, ...]],
    variant_key: object,
    variant: CommandDefinition,
) -> None:
    """Validate one selector-keyed command variant against its formulation."""
    values = (
        (variant_key,)
        if len(selectors) == 1
        else variant_key
        if isinstance(variant_key, tuple)
        else ()
    )
    if len(values) != len(selectors) or any(
        value not in choices for value, choices in zip(values, choice_sets, strict=True)
    ):
        bag.error(
            "catalog.formulation.variant",
            f"formulation {key!r} command variant {variant_key!r} is not a valid selector "
            "combination",
        )
    if variant.tag_namespace != formulation.command.tag_namespace:
        bag.error(
            "catalog.formulation.variant",
            f"formulation {key!r} command variant {variant_key!r} uses a different tag namespace",
        )
    if (
        len(variant.tokens) != len(formulation.command.tokens)
        or variant.tokens[:-1] != formulation.command.tokens[:-1]
    ):
        bag.error(
            "catalog.formulation.variant",
            f"formulation {key!r} command variant {variant_key!r} does not match the default "
            "command token prefix",
        )


@dataclass(frozen=True, slots=True)
class CapabilityCatalog:
    """The complete, explicitly registered solver capability set."""

    topologies: Mapping[str, TopologyDefinition]
    formulations: Mapping[str, FormulationDefinition]
    materials: Mapping[str, MaterialLawDefinition]
    sections: Mapping[str, SectionDefinition]
    orientations: Mapping[str, OrientationDefinition]
    conditions: Mapping[str, ConditionDefinition]
    constraints: Mapping[str, ConstraintDefinition]
    convergers: Mapping[str, ConvergerDefinition]
    integrators: Mapping[str, IntegratorDefinition]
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

    def orientation(self, key: str) -> OrientationDefinition:
        """Return an orientation declaration."""
        return self.orientations[key]

    def condition(self, key: str) -> ConditionDefinition:
        """Return a condition declaration."""
        return self.conditions[key]

    def constraint(self, key: str) -> ConstraintDefinition:
        """Return a generic constraint declaration."""
        return self.constraints[key]

    def converger(self, key: str) -> ConvergerDefinition:
        """Return a scalar converger declaration."""
        return self.convergers[key]

    def integrator(self, key: str) -> IntegratorDefinition:
        """Return an integrator declaration."""
        return self.integrators[key]

    def analysis(self, key: str) -> AnalysisDefinition:
        """Return an analysis declaration."""
        return self.analyses[key]

    def output(self, key: str, formulations: Iterable[str] = ()) -> OutputDefinition:
        """Resolve a single compatible record layout for a solver output token."""
        default = self.outputs[key]
        layouts = {
            self.formulation(name).output_overrides.get(key, default) for name in formulations
        }
        if len(layouts) > 1:
            raise ValueError(f"output {key!r} mixes incompatible result layouts")
        return next(iter(layouts), default)

    def command(self, key: str) -> CommandDefinition:
        """Return a standalone command declaration."""
        return self.commands[key]

    def dof_token(self, dof: str) -> str:
        """Return the solver degree-of-freedom token for a framework name."""
        return dof_token(dof)

    def dof_name(self, token: str) -> str:
        """Return the framework degree-of-freedom name for a solver or host token."""
        return dof_name(token)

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
        self._validate_orientations(bag)
        self._validate_conditions(bag)
        self._validate_constraints(bag)
        self._validate_convergers(bag)
        self._validate_integrators(bag)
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
            if formulation.traits.material_dimension not in (1, 2, 3):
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
            for family in formulation.traits.section_families:
                section = self.sections.get(family)
                if section is None:
                    bag.error(
                        "catalog.formulation.section",
                        f"formulation {key!r} references unknown section family {family!r}",
                    )
                elif (
                    section.compatible_families
                    and formulation.traits.kinematic_family not in section.compatible_families
                ):
                    bag.error(
                        "catalog.formulation.section",
                        f"formulation {key!r} kinematic family "
                        f"{formulation.traits.kinematic_family!r} is incompatible with section "
                        f"{family!r}",
                    )
            selectors = formulation.variant_fields
            if not selectors:
                if formulation.command_variants:
                    bag.error(
                        "catalog.formulation.variant",
                        f"formulation {key!r} declares command variants without a selector field",
                    )
                continue
            choice_sets: list[tuple[object, ...]] = []
            variant_commands = (
                formulation.command,
                *formulation.command_variants.values(),
                *(
                    variant
                    for variants in formulation.parameter_variants.values()
                    for variant in variants.values()
                ),
            )
            for selector in selectors:
                if any(
                    selector.key in command.field_names and command.field(selector.key).required
                    for command in variant_commands
                ):
                    bag.error(
                        "catalog.formulation.variant",
                        f"formulation {key!r} selector field {selector.key!r} collides with a "
                        "required command field",
                    )
                choices = (
                    (True, False) if selector.value_type is ValueType.FLAG else selector.choices
                )
                if not choices:
                    bag.error(
                        "catalog.formulation.variant",
                        f"formulation {key!r} selector field {selector.key!r} has no choices",
                    )
                if selector.default is REQUIRED or selector.default not in choices:
                    bag.error(
                        "catalog.formulation.variant",
                        f"formulation {key!r} selector default {selector.default!r} is not a "
                        f"declared value of {selector.key!r}",
                    )
                choice_sets.append(tuple(choices))
            if not formulation.command_variants:
                bag.error(
                    "catalog.formulation.variant",
                    f"formulation {key!r} declares a selector field without command variants",
                )
                continue
            expected_keys = {
                values[0] if len(selectors) == 1 else values for values in product(*choice_sets)
            }
            for variant_key in sorted(expected_keys, key=repr):
                if variant_key not in formulation.command_variants:
                    bag.error(
                        "catalog.formulation.variant",
                        f"formulation {key!r} has no command variant for {variant_key!r}",
                    )

            for variant_key, variant in formulation.command_variants.items():
                _validate_variant_command(
                    bag, key, formulation, selectors, choice_sets, variant_key, variant
                )
            for trigger, variants in formulation.parameter_variants.items():
                if trigger not in {field.key for field in formulation.option_fields}:
                    bag.error(
                        "catalog.formulation.parameter_variant",
                        f"formulation {key!r} parameter variant trigger {trigger!r} is not "
                        "an element option",
                    )
                for variant_key, variant in variants.items():
                    _validate_variant_command(
                        bag, key, formulation, selectors, choice_sets, variant_key, variant
                    )
            selector_by_key = {declaration.key: declaration for declaration in selectors}
            for field_key, overrides in formulation.selector_defaults.items():
                if field_key not in selector_by_key:
                    bag.error(
                        "catalog.formulation.selector_default",
                        f"formulation {key!r} selector default references unknown field "
                        f"{field_key!r}",
                    )
                    continue
                if not isinstance(overrides, Mapping):
                    bag.error(
                        "catalog.formulation.selector_default",
                        f"formulation {key!r} selector defaults for {field_key!r} must be a map",
                    )
                    continue
                declarations = selector_by_key[field_key]
                choices = (
                    (True, False)
                    if declarations.value_type is ValueType.FLAG
                    else declarations.choices
                )
                index = selectors.index(declarations)
                if index == 0:
                    bag.error(
                        "catalog.formulation.selector_default",
                        f"formulation {key!r} cannot override the default of first selector "
                        f"{field_key!r}",
                    )
                    continue
                prior_choices = [
                    (True, False) if item.value_type is ValueType.FLAG else item.choices
                    for item in selectors[:index]
                ]
                for condition, value in overrides.items():
                    condition_key = (
                        condition
                        if index == 1
                        else condition
                        if isinstance(condition, tuple)
                        else ()
                    )
                    values = (condition_key,) if index == 1 else condition_key
                    if len(values) != index or any(
                        item not in choices_for_prior
                        for item, choices_for_prior in zip(values, prior_choices, strict=True)
                    ):
                        bag.error(
                            "catalog.formulation.selector_default",
                            f"formulation {key!r} selector default condition {condition!r} "
                            f"for {field_key!r} is not a valid selector combination",
                        )
                    if value not in choices:
                        bag.error(
                            "catalog.formulation.selector_default",
                            f"formulation {key!r} selector default {value!r} for "
                            f"{field_key!r} is not a declared choice",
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
            if section.command is None:
                if section.material_reference is not None:
                    bag.error(
                        "catalog.section.material",
                        f"section {key!r} declares a material reference without a command",
                    )
                continue
            if section.command.tag_namespace != "section":
                bag.error(
                    "catalog.section.namespace",
                    f"section {key!r} command {section.command.key!r} does not use the "
                    "section tag namespace",
                )
            parameter_names = {declaration.key for declaration in section.parameters}
            for declaration in section.command.fields:
                if declaration.key == "tag":
                    continue
                if section.material_reference == declaration.key:
                    continue
                if declaration.key not in parameter_names:
                    bag.error(
                        "catalog.section.parameter",
                        f"section {key!r} command field {declaration.key!r} has no parameter "
                        "declaration",
                    )
            if (
                section.material_reference is not None
                and section.material_reference not in section.command.field_names
            ):
                bag.error(
                    "catalog.section.material",
                    f"section {key!r} material reference "
                    f"{section.material_reference!r} is not a command field",
                )

    def _validate_orientations(self, bag: DiagnosticBag) -> None:
        for key, orientation in self.orientations.items():
            if key != orientation.key:
                bag.error(
                    "catalog.orientation.key",
                    f"orientation registered as {key!r} declares {orientation.key!r}",
                )
            for command in (orientation.linear_command, orientation.nonlinear_command):
                if command.tag_namespace != "orientation":
                    bag.error(
                        "catalog.orientation.namespace",
                        f"orientation {key!r} command {command.key!r} does not use the "
                        "orientation tag namespace",
                    )
                if orientation.vector_field not in command.field_names:
                    bag.error(
                        "catalog.orientation.vector",
                        f"orientation {key!r} command {command.key!r} has no "
                        f"{orientation.vector_field!r} field",
                    )

    def _validate_conditions(self, bag: DiagnosticBag) -> None:
        for key, condition in self.conditions.items():
            if key != condition.key:
                bag.error(
                    "catalog.condition.key",
                    f"condition registered as {key!r} declares {condition.key!r}",
                )

    def _validate_constraints(self, bag: DiagnosticBag) -> None:
        for key, constraint in self.constraints.items():
            if key != constraint.key:
                bag.error(
                    "catalog.constraint.key",
                    f"constraint registered as {key!r} declares {constraint.key!r}",
                )
            if constraint.command.tag_namespace != "constraint":
                bag.error(
                    "catalog.constraint.namespace",
                    f"constraint {key!r} command {constraint.command.key!r} does not use the "
                    "constraint tag namespace",
                )
            if "tag" not in constraint.command.field_names:
                bag.error(
                    "catalog.constraint.tag",
                    f"constraint {key!r} command {constraint.command.key!r} has no tag field",
                )
            if constraint.amplitude_field is not None:
                if constraint.amplitude_field not in constraint.command.field_names:
                    bag.error(
                        "catalog.constraint.amplitude",
                        f"constraint {key!r} amplitude field "
                        f"{constraint.amplitude_field!r} is not a command field",
                    )
                elif constraint.amplitude_field == "tag":
                    bag.error(
                        "catalog.constraint.amplitude",
                        f"constraint {key!r} amplitude field cannot be the tag field",
                    )
            seen: set[str] = set()
            for parameter in constraint.parameters:
                if parameter.key in seen:
                    bag.error(
                        "catalog.constraint.parameter",
                        f"constraint {key!r} repeats parameter {parameter.key!r}",
                    )
                seen.add(parameter.key)
                if parameter.key not in constraint.command.field_names:
                    bag.error(
                        "catalog.constraint.parameter",
                        f"constraint {key!r} parameter {parameter.key!r} is not a command field",
                    )
            for field_key in constraint.term_fields:
                if field_key not in constraint.command.field_names:
                    bag.error(
                        "catalog.constraint.term",
                        f"constraint {key!r} term field {field_key!r} is not a command field",
                    )

    def _validate_convergers(self, bag: DiagnosticBag) -> None:
        for key, converger in self.convergers.items():
            if key != converger.key:
                bag.error(
                    "catalog.converger.key",
                    f"converger registered as {key!r} declares {converger.key!r}",
                )
            if converger.command.tag_namespace != "converger":
                bag.error(
                    "catalog.converger.namespace",
                    f"converger {key!r} command {converger.command.key!r} does not use the "
                    "converger tag namespace",
                )
            if "tag" not in converger.command.field_names:
                bag.error(
                    "catalog.converger.tag",
                    f"converger {key!r} command {converger.command.key!r} has no tag field",
                )
            if len(converger.command.tokens) < 2 or converger.command.tokens[0] != "converger":
                bag.error(
                    "catalog.converger.command",
                    f"converger {key!r} command {converger.command.key!r} must start with "
                    "'converger' and a solver type token",
                )
            seen: set[str] = set()
            for declaration in converger.command.fields:
                if declaration.key in seen:
                    bag.error(
                        "catalog.converger.field",
                        f"converger {key!r} repeats field {declaration.key!r}",
                    )
                seen.add(declaration.key)

    def _validate_integrators(self, bag: DiagnosticBag) -> None:
        for key, integrator in self.integrators.items():
            if key != integrator.key:
                bag.error(
                    "catalog.integrator.key",
                    f"integrator registered as {key!r} declares {integrator.key!r}",
                )
            if integrator.command.tag_namespace != "integrator":
                bag.error(
                    "catalog.integrator.namespace",
                    f"integrator {key!r} command {integrator.command.key!r} does not use the "
                    "integrator tag namespace",
                )
            if "tag" not in integrator.command.field_names:
                bag.error(
                    "catalog.integrator.tag",
                    f"integrator {key!r} command {integrator.command.key!r} has no tag field",
                )
            if len(integrator.command.tokens) < 2 or integrator.command.tokens[0] != "integrator":
                bag.error(
                    "catalog.integrator.command",
                    f"integrator {key!r} command {integrator.command.key!r} must start with "
                    "'integrator' and a solver type token",
                )
            seen: set[str] = set()
            for parameter in integrator.parameters:
                if parameter.key in seen:
                    bag.error(
                        "catalog.integrator.parameter",
                        f"integrator {key!r} repeats parameter {parameter.key!r}",
                    )
                seen.add(parameter.key)

    def _validate_analyses(self, bag: DiagnosticBag) -> None:
        for key, analysis in self.analyses.items():
            if key != analysis.key:
                bag.error(
                    "catalog.analysis.key",
                    f"analysis registered as {key!r} declares {analysis.key!r}",
                )
            if not isinstance(analysis.kind, AnalysisKind):
                bag.error(
                    "catalog.analysis.kind",
                    f"analysis {key!r} declares unknown kind {analysis.kind!r}",
                )
            if not analysis.controls:
                bag.error("catalog.analysis.controls", f"analysis {key!r} declares no controls")
            if (
                analysis.default_integrator is not None
                and analysis.default_integrator not in self.integrators
            ):
                bag.error(
                    "catalog.analysis.integrator",
                    f"analysis {key!r} references unknown default integrator "
                    f"{analysis.default_integrator!r}",
                )
            self._validate_analysis_step(key, analysis, bag)
            self._validate_analysis_recorder(key, analysis, bag)
            seen_controls: set[str] = set()
            for control in analysis.controls:
                if control.key in seen_controls:
                    bag.error(
                        "catalog.analysis.control_key",
                        f"analysis {key!r} repeats control {control.key!r}",
                    )
                seen_controls.add(control.key)
                self._validate_analysis_control(key, control, bag)

    def _validate_analysis_control(
        self, key: str, control: ControlDefinition, bag: DiagnosticBag
    ) -> None:
        if control.variant_field is None:
            if control.variants:
                bag.error(
                    "catalog.analysis.control_variant",
                    f"analysis {key!r} control {control.key!r} declares variants without a "
                    "variant selector field",
                )
            selected_command = control.command
        else:
            if not control.variants:
                bag.error(
                    "catalog.analysis.control_variant",
                    f"analysis {key!r} control {control.key!r} declares a variant selector "
                    "without variant commands",
                )
            selected_key = control.default.get(control.variant_field)
            if selected_key is None:
                bag.error(
                    "catalog.analysis.control_variant",
                    f"analysis {key!r} control {control.key!r} has no default "
                    f"{control.variant_field!r} variant selector",
                )
                selected_command = control.command
            elif selected_key not in control.variants:
                bag.error(
                    "catalog.analysis.control_variant",
                    f"analysis {key!r} control {control.key!r} selects unknown default "
                    f"variant {selected_key!r}",
                )
                selected_command = control.command
            else:
                selected_command = control.variants[selected_key]
                if selected_command != control.command:
                    bag.error(
                        "catalog.analysis.control_variant",
                        f"analysis {key!r} control {control.key!r} default variant command "
                        f"does not match its declared command {control.command.key!r}",
                    )
            for variant_key, variant_command in control.variants.items():
                if not isinstance(variant_key, str) or not variant_key:
                    bag.error(
                        "catalog.analysis.control_variant",
                        f"analysis {key!r} control {control.key!r} has an invalid variant key",
                    )
                if variant_command.tag_namespace != control.command.tag_namespace:
                    bag.error(
                        "catalog.analysis.control_variant",
                        f"analysis {key!r} control {control.key!r} variant {variant_key!r} "
                        "uses a different tag namespace",
                    )

        field_names = set(selected_command.field_names)
        for default_key in control.default:
            if default_key == control.variant_field:
                continue
            if default_key not in field_names:
                bag.error(
                    "catalog.analysis.control_field",
                    f"analysis {key!r} control {control.key!r} declares default "
                    f"field {default_key!r} that is not a command field",
                )
        if control.value_field is not None and control.value_field not in field_names:
            bag.error(
                "catalog.analysis.control_field",
                f"analysis {key!r} control {control.key!r} declares value field "
                f"{control.value_field!r} that is not a command field",
            )
        commands = tuple(control.variants.values()) if control.variants else (control.command,)
        for command in commands:
            if command.tag_namespace is not None and "tag" not in command.field_names:
                bag.error(
                    "catalog.analysis.control_tag",
                    f"analysis {key!r} control {control.key!r} uses tag namespace "
                    f"{command.tag_namespace!r} without a tag field",
                )

    def _validate_analysis_step(
        self, key: str, analysis: AnalysisDefinition, bag: DiagnosticBag
    ) -> None:
        if analysis.step_time_field is None:
            return
        if analysis.step_time_field not in analysis.step_command.field_names:
            bag.error(
                "catalog.analysis.step_time",
                f"analysis {key!r} step time field {analysis.step_time_field!r} is not a "
                f"{analysis.step_command.key!r} field",
            )
            return
        field = analysis.step_command.field(analysis.step_time_field)
        if field.required:
            bag.error(
                "catalog.analysis.step_time",
                f"analysis {key!r} step time field {analysis.step_time_field!r} must be optional",
            )
        if field.value_type is not ValueType.QUANTITY or field.dimension != TIME:
            bag.error(
                "catalog.analysis.step_time",
                f"analysis {key!r} step time field {analysis.step_time_field!r} must be a "
                "time quantity",
            )

    def _validate_analysis_recorder(
        self, key: str, analysis: AnalysisDefinition, bag: DiagnosticBag
    ) -> None:
        if analysis.kind is AnalysisKind.EIGEN:
            tag = analysis.recorder_values.get("tag")
            save_tag = analysis.save_values.get("tag")
            if (
                analysis.recorder_command is None
                or analysis.save_command is None
                or type(tag) is not int
                or tag <= 0
                or type(save_tag) is not int
                or save_tag != tag
            ):
                bag.error(
                    "catalog.analysis.recorder",
                    f"analysis {key!r} requires matching positive modal recorder and save tags",
                )
        for label, command, values in (
            ("recorder", analysis.recorder_command, analysis.recorder_values),
            ("save", analysis.save_command, analysis.save_values),
        ):
            if command is None:
                if values:
                    bag.error(
                        "catalog.analysis.recorder",
                        f"analysis {key!r} declares {label} values without a command",
                    )
                continue
            field_names = set(command.field_names)
            for name in values:
                if name not in field_names:
                    bag.error(
                        "catalog.analysis.recorder",
                        f"analysis {key!r} {label} value {name!r} is not a {command.key!r} field",
                    )

    def _validate_outputs(self, bag: DiagnosticBag) -> None:
        kinds = {analysis.kind for analysis in self.analyses.values()}
        declarations = list(self.outputs.items())
        for formulation in self.formulations.values():
            for key, override in formulation.output_overrides.items():
                if key not in self.outputs or key not in formulation.traits.output_capabilities:
                    bag.error(
                        "catalog.output.override",
                        f"unsupported override {key!r} on {formulation.key}",
                    )
                declarations.append((key, override))
        for key, output in declarations:
            if output.recovery == "element_node" and (
                len(output.component_units) != len(output.components)
                or output.grouping != "element"
                or output.adaptive_grouping
            ):
                bag.error("catalog.output.local", f"invalid local record for {key!r}")
            for kind in output.analysis_kinds:
                if kind not in kinds:
                    bag.error(
                        "catalog.output.analysis",
                        f"output {key!r} references unknown analysis kind {kind!r}",
                    )
            for law in output.material_laws:
                if law not in self.materials:
                    bag.error(
                        "catalog.output.material", f"output {key!r} references unknown law {law!r}"
                    )
            if key != output.key:
                bag.error(
                    "catalog.output.key",
                    f"output registered as {key!r} declares {output.key!r}",
                )
            if (
                not output.components
                or len(output.components) != len(output.source_component_indices)
                or len(set(output.components)) != len(output.components)
            ):
                bag.error(
                    "catalog.output.components",
                    f"output {key!r} needs unique component names and one index per component",
                )
            if output.storage_components < len(output.components):
                bag.error(
                    "catalog.output.storage",
                    f"output {key!r} declares fewer storage components than semantic components",
                )
            indices = output.source_component_indices
            if any(
                type(index) is not int or not 0 <= index < output.storage_components
                for index in indices
            ) or len(set(indices)) != len(indices):
                bag.error(
                    "catalog.output.source_index",
                    f"output {key!r} requires unique source indices inside the storage width",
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
            for _, output in sorted(self.formulations[key].output_overrides.items()):
                digest.update(f"{key}|{output.result_contract()}|{output.grouping}\n".encode())
            digest.update(
                (
                    f"F|{key}|{traits.topology_key}|{traits.kinematic_family}|"
                    f"{traits.analysis_dimension}|{traits.material_dimension}|"
                    f"{traits.nodal_dofs}|{traits.constitutive_requirements}|"
                    f"{traits.output_capabilities}|{traits.supports_nlgeom}\n"
                ).encode()
            )
        for key in sorted(self.materials):
            law = self.materials[key]
            digest.update(
                (
                    f"M|{key}|"
                    + ",".join(sorted(law.realizations))
                    + f"|{law.supported_responses}|{law.requires_nlgeom}|"
                    + f"{tuple(declaration.key for declaration in law.parameters)}\n"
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
            section = self.sections[key]
            digest.update(
                (
                    f"S|{key}|{tuple(sorted(section.default_parameters))}|"
                    f"{section.command.key if section.command else ''}|"
                    f"{section.material_reference}\n"
                ).encode()
            )
        for key in sorted(self.orientations):
            orientation = self.orientations[key]
            digest.update(
                (
                    f"D|{key}|{orientation.linear_command.key}|"
                    f"{orientation.nonlinear_command.key}|{orientation.vector_field}\n"
                ).encode()
            )
        for key in sorted(self.constraints):
            constraint = self.constraints[key]
            parameters = ",".join(
                f"{parameter.key}={parameter.value_type}:{parameter.required}:"
                f"{parameter.default}:{parameter.dimension}"
                for parameter in constraint.parameters
            )
            digest.update(
                (
                    f"C|{key}|{constraint.solver_token}|{constraint.command.key}|"
                    f"{constraint.amplitude_field}|{constraint.term_fields}|"
                    f"{parameters}\n"
                ).encode()
            )
        for key in sorted(self.convergers):
            converger = self.convergers[key]
            fields = ",".join(
                f"{field.key}={field.value_type}:{field.required}"
                for field in converger.command.fields
            )
            digest.update(
                (f"V|{key}|{converger.solver_token}|{converger.command.key}|{fields}\n").encode()
            )
        for key in sorted(self.integrators):
            integrator = self.integrators[key]
            parameters = ",".join(
                f"{parameter.key}={parameter.value_type}:{parameter.required}:"
                f"{parameter.default}:{parameter.dimension}"
                for parameter in integrator.parameters
            )
            digest.update(
                (
                    f"I|{key}|{integrator.solver_token}|{integrator.implicit}|"
                    f"{integrator.command.key}|{parameters}\n"
                ).encode()
            )
        for key in sorted(self.outputs):
            output = self.outputs[key]
            digest.update(
                (
                    f"O|{key}|{output.result_contract()}|{output.grouping}|"
                    f"{output.adaptive_grouping}|{output.strategy}|{output.material_laws}|"
                    f"{output.supported_kinematics}|{output.analysis_kinds}\n"
                ).encode()
            )
        for key in sorted(self.analyses):
            analysis = self.analyses[key]
            control_keys = ",".join(
                f"{control.key}={control.command.key}:{tuple(sorted(control.default))}:"
                f"{control.variant_field}:{tuple(sorted(control.variants))}"
                for control in analysis.controls
            )
            digest.update(
                (
                    f"A|{key}|{analysis.kind}|{analysis.procedure}|"
                    f"{analysis.step_command.key}|{analysis.step_time_field}|"
                    f"{analysis.default_integrator}|{control_keys}\n"
                ).encode()
            )
        return digest.hexdigest()


CATALOG = CapabilityCatalog(
    topologies=_TOPOLOGIES,
    formulations=FORMULATIONS,
    materials=MATERIALS,
    sections=SECTIONS,
    orientations=ORIENTATIONS,
    conditions=CONDITIONS,
    constraints=CONSTRAINTS,
    convergers=CONVERGERS,
    integrators=INTEGRATORS,
    analyses=ANALYSES,
    outputs=OUTPUT_DEFINITIONS,
    commands={
        NODE_COMMAND.key: NODE_COMMAND,
        PLOT_SAVE_COMMAND.key: PLOT_SAVE_COMMAND,
        AMPLITUDE_TABULAR.key: AMPLITUDE_TABULAR,
    },
)
