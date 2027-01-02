"""Immutable stage models produced by extraction, resolution, and compilation."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from .diagnostics import Diagnostic
from .fields import CommandDefinition, CommandEntity
from .identity import EntityRef, OriginRef
from .units import TIME, Quantity, Vector3, format_number

__all__ = [
    "AmplitudeDefinition",
    "AmplitudePoint",
    "AnalysisMemberRecord",
    "AnalysisSettings",
    "AuxiliaryFile",
    "CellRecord",
    "CompilationResult",
    "CompiledConstraint",
    "CompiledIntegrator",
    "CompiledModal",
    "CompiledModel",
    "CompiledOutput",
    "ConstraintCondition",
    "ConstraintTerm",
    "DocumentIdentity",
    "DocumentSnapshot",
    "DofValue",
    "FormulationAssignment",
    "LoadCondition",
    "MaterialAssignment",
    "MeshSnapshot",
    "NodalLoad",
    "NodeRecord",
    "OrientationAssignment",
    "OutputRequest",
    "OutputStrategy",
    "ResolvedCell",
    "ResolvedMaterial",
    "ResolvedModel",
    "ResolvedOrientation",
    "ResolvedSection",
    "SectionAssignment",
    "SolverPreferences",
    "SupportCondition",
    "SurfaceLoad",
    "source_mesh_fingerprint",
]


# --------------------------------------------------------------------------------------------------
# snapshot stage


@dataclass(frozen=True, slots=True)
class DocumentIdentity:
    """Host document identity captured before extraction leaves the host thread."""

    document: str
    label: str
    host_version: str


@dataclass(frozen=True, slots=True)
class NodeRecord:
    """A mesh node with SI coordinates and stable framework identity."""

    id: EntityRef
    coordinates: tuple[float, float, float]
    host_index: int
    origin: OriginRef

    @property
    def key(self) -> str:
        """Return the stable node key."""
        return self.id.key


@dataclass(frozen=True, slots=True)
class CellRecord:
    """A mesh cell in canonical node order (positive orientation for volumes)."""

    id: EntityRef
    topology_key: str
    host_index: int
    node_ids: tuple[str, ...]
    origin: OriginRef

    @property
    def key(self) -> str:
        """Return the stable cell key."""
        return self.id.key


@dataclass(frozen=True, slots=True)
class MeshSnapshot:
    """Host-independent mesh data in SI units."""

    name: str
    dimension: int
    nodes: tuple[NodeRecord, ...]
    cells: tuple[CellRecord, ...]
    node_sets: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    cell_sets: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AmplitudePoint:
    """One time and magnitude multiplier row of a tabular amplitude."""

    time: float
    value: float


@dataclass(frozen=True, slots=True)
class AmplitudeDefinition:
    """A source-defined two-column amplitude table in SI time units."""

    id: EntityRef
    points: tuple[AmplitudePoint, ...]
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class FormulationAssignment:
    """Assignment of a formulation to a set of cells."""

    id: EntityRef
    formulation_key: str
    cell_ids: tuple[str, ...]
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class MaterialAssignment:
    """Assignment of a material law and its parameters to a set of cells."""

    id: EntityRef
    law_key: str
    parameters: Mapping[str, object]
    cell_ids: tuple[str, ...]
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class SectionAssignment:
    """Assignment of section parameters to a set of cells."""

    id: EntityRef
    section_key: str
    parameters: Mapping[str, object]
    cell_ids: tuple[str, ...]
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class OrientationAssignment:
    """Assignment of a reference axis to a set of line cells.

    The vector is the local section-orientation reference in global coordinates. It is not a
    normalized direction; adapters supply the vector produced by the host beam-rotation object.
    """

    id: EntityRef
    orientation_key: str
    vector: tuple[float, float, float]
    cell_ids: tuple[str, ...]
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class DofValue:
    """A degree-of-freedom and its prescribed SI value (metres or radians)."""

    dof: str
    value: float


@dataclass(frozen=True, slots=True)
class SupportCondition:
    """A Dirichlet boundary or prescribed-displacement condition on mesh nodes.

    A Dirichlet support constrains each listed degree of freedom to zero. A prescribed
    displacement carries the imposed value. ``active_dofs`` records the DOFs at the selected nodes
    so partial supports can be lowered without inventing rotational constraints on solid nodes.
    """

    id: EntityRef
    kind: str
    node_ids: tuple[str, ...]
    dofs: tuple[DofValue, ...]
    origin: OriginRef
    active_dofs: tuple[str, ...] = ()
    amplitude: str | None = None


@dataclass(frozen=True, slots=True)
class NodalLoad:
    """A concentrated force in newtons at one node."""

    node_id: str
    force: Vector3
    origin: OriginRef | None = None


@dataclass(frozen=True, slots=True)
class SurfaceLoad:
    """A uniform pressure acting on one cell facet.

    ``node_ids`` stores the global framework identifiers of the facet nodes in the source facet
    order. ``pressure`` is stored in pascals and acts along the outward facet normal; a negative
    value reverses the direction.
    """

    cell_id: str
    node_ids: tuple[str, ...]
    pressure: float
    origin: OriginRef


@dataclass(frozen=True, slots=True)
class ConstraintTerm:
    """One weighted degree-of-freedom term of a generic constraint."""

    node_id: str
    dof: str
    weight: float


@dataclass(frozen=True, slots=True)
class ConstraintCondition:
    """A generic host-independent constraint definition.

    ``kind`` selects a catalog constraint declaration and ``parameters`` carries its declared
    generic parameter values. An optional ``amplitude`` names a tabular amplitude definition.
    """

    id: EntityRef
    kind: str
    parameters: Mapping[str, object]
    origin: OriginRef
    amplitude: str | None = None


@dataclass(frozen=True, slots=True)
class LoadCondition:
    """A group of loads sharing one source object and provenance kind."""

    id: EntityRef
    kind: str
    loads: tuple[NodalLoad, ...]
    origin: OriginRef
    surface_loads: tuple[SurfaceLoad, ...] = ()
    amplitude: str | None = None


class OutputStrategy(StrEnum):
    """Supported result-output strategies."""

    FINAL_SNAPSHOT = "final_snapshot"
    HISTORY = "history"


@dataclass(frozen=True, slots=True)
class OutputRequest:
    """A logical result request in the source model."""

    key: str
    strategy: OutputStrategy = OutputStrategy.FINAL_SNAPSHOT
    required: bool = True


@dataclass(frozen=True, slots=True)
class AnalysisSettings:
    """Host-independent analysis intent and controls.

    ``step_time`` is the analysis step period in SI seconds. ``controls`` carries solver-control
    values keyed by catalog control names, so procedures can add controls without changing the
    snapshot shape. ``nlgeom`` requests geometrically nonlinear kinematics; it defaults to off so
    every formulation runs in the linear small-strain regime unless explicitly opted in.
    ``integrator`` selects a dynamic integrator key and ``integrator_parameters`` carries its
    declared parameter values; procedures with no declared integrator reject both.
    ``element_parameters`` maps formulation keys to catalog-declared optional element fields.
    """

    procedure: str
    outputs: tuple[OutputRequest, ...]
    dimension: int = 3
    controls: Mapping[str, object] = field(default_factory=dict)
    nlgeom: bool = False
    step_time: Quantity = field(default_factory=lambda: Quantity(1.0, TIME))
    step_parameters: Mapping[str, object] = field(default_factory=dict)
    integrator: str | None = None
    integrator_parameters: Mapping[str, object] = field(default_factory=dict)
    element_parameters: Mapping[str, Mapping[str, object]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SolverPreferences:
    """Solver-wide preferences captured from the host solver object."""

    name: str
    executable: str | None = None
    keep_results: bool = False


@dataclass(frozen=True, slots=True)
class AnalysisMemberRecord:
    """Accounting record for one member found in the analysis container."""

    id: EntityRef
    label: str
    object_type: str
    disposition: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class DocumentSnapshot:
    """Plain, immutable extraction result. Contains no live host objects."""

    document: DocumentIdentity
    mesh: MeshSnapshot
    formulations: tuple[FormulationAssignment, ...]
    materials: tuple[MaterialAssignment, ...]
    sections: tuple[SectionAssignment, ...]
    supports: tuple[SupportCondition, ...]
    loads: tuple[LoadCondition, ...]
    analysis: AnalysisSettings
    solver: SolverPreferences
    members: tuple[AnalysisMemberRecord, ...] = ()
    orientations: tuple[OrientationAssignment, ...] = ()
    amplitudes: tuple[AmplitudeDefinition, ...] = ()
    constraints: tuple[ConstraintCondition, ...] = ()


# --------------------------------------------------------------------------------------------------
# resolved stage


@dataclass(frozen=True, slots=True)
class ResolvedMaterial:
    """A material realization with validated parameters and chosen dimension."""

    id: str
    source_id: str
    law_key: str
    realization_key: str
    material_dimension: int
    parameters: Mapping[str, object]
    cell_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResolvedSection:
    """A section assignment with validated parameters.

    ``material_id`` is set when the section is emitted as a standalone solver section that owns
    its material reference. A section spanning several materials is split into one record per
    material during resolution.
    """

    id: str
    section_key: str
    parameters: Mapping[str, object]
    cell_ids: tuple[str, ...]
    is_default: bool = False
    material_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedOrientation:
    """An orientation reference vector shared by one or more line cells."""

    id: str
    orientation_key: str
    vector: tuple[float, float, float]
    cell_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResolvedCell:
    """A cell with exactly one formulation, material, and optional section."""

    cell_id: str
    topology_key: str
    formulation_key: str
    material_id: str
    section_id: str | None = None
    section_parameters: Mapping[str, object] = field(default_factory=dict)
    orientation_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """A snapshot whose regions, formulations, materials, and outputs are validated."""

    snapshot: DocumentSnapshot
    cells: tuple[ResolvedCell, ...]
    materials: tuple[ResolvedMaterial, ...]
    sections: tuple[ResolvedSection, ...]
    outputs: tuple[OutputRequest, ...]
    dimension: int
    orientations: tuple[ResolvedOrientation, ...] = ()


# --------------------------------------------------------------------------------------------------
# compiled stage


@dataclass(frozen=True, slots=True)
class AuxiliaryFile:
    """A deterministic input file written alongside the compiled solver deck."""

    relative_path: str
    content: str


@dataclass(frozen=True, slots=True)
class CompiledOutput:
    """A compiled output request with backend and VTK semantics."""

    key: str
    solver_token: str
    vtk_array_name: str
    association: str
    components: tuple[str, ...]
    relative_path: str
    recovery: str
    grouping: str


@dataclass(frozen=True, slots=True)
class CompiledModal:
    """The modal-recorder artifact of an eigen analysis."""

    relative_path: str
    num_modes: int
    eigen_type: str
    dofs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CompiledIntegrator:
    """The selected time integrator and its fully resolved parameters."""

    key: str
    solver_token: str
    parameters: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class CompiledConstraint:
    """A generic constraint lowered with fully resolved parameters."""

    id: str
    kind: str
    solver_token: str
    parameters: Mapping[str, object]
    origin: OriginRef
    amplitude: str | None = None

    @property
    def key(self) -> str:
        """Return the declared constraint kind."""
        return self.kind


@dataclass(frozen=True, slots=True)
class CompiledModel:
    """The resolved model after tag allocation and command construction."""

    resolved: ResolvedModel
    commands: tuple[CommandEntity, ...]
    definitions: Mapping[str, CommandDefinition]
    allocations: tuple[tuple[str, str, int], ...]
    outputs: tuple[CompiledOutput, ...]
    controls: Mapping[str, object] = field(default_factory=dict)
    modal: CompiledModal | None = None
    auxiliary_files: tuple[AuxiliaryFile, ...] = ()
    integrator: CompiledIntegrator | None = None
    constraints: tuple[CompiledConstraint, ...] = ()

    def tag_of(self, namespace: str, key: str) -> int:
        """Return an allocated tag by namespace and stable key."""
        for item_namespace, item_key, tag in self.allocations:
            if item_namespace == namespace and item_key == key:
                return tag
        raise KeyError(f"no tag allocated for {namespace}:{key}")


@dataclass(frozen=True, slots=True)
class CompilationResult:
    """Canonical deck, manifest, diagnostics, and fingerprints for one run."""

    deck: str
    compiled: CompiledModel
    manifest: Mapping[str, object]
    fingerprint: str
    diagnostics: tuple[Diagnostic, ...] = ()


# --------------------------------------------------------------------------------------------------
# fingerprints


def source_mesh_fingerprint(model: DocumentSnapshot | ResolvedModel) -> str:
    """Return a deterministic fingerprint of mesh geometry, topology, and region membership."""
    snapshot = model.snapshot if isinstance(model, ResolvedModel) else model
    digest = hashlib.sha256()
    digest.update(b"suanpan-fem-mesh-v1\n")

    for node in snapshot.mesh.nodes:
        x, y, z = node.coordinates
        digest.update(
            f"N|{node.key}|{format_number(x)}|{format_number(y)}|{format_number(z)}\n".encode()
        )

    for cell in snapshot.mesh.cells:
        connectivity = ",".join(cell.node_ids)
        digest.update(f"C|{cell.key}|{cell.topology_key}|{connectivity}\n".encode())

    if isinstance(model, ResolvedModel):
        for cell in model.cells:
            digest.update(
                (
                    f"A|{cell.cell_id}|{cell.topology_key}|{cell.formulation_key}|"
                    f"{cell.material_id}|{cell.section_id or ''}|{cell.orientation_id or ''}\n"
                ).encode()
            )
    else:
        for assignment in (*snapshot.formulations, *snapshot.materials, *snapshot.sections):
            digest.update((f"A|{assignment.id.key}|{','.join(assignment.cell_ids)}\n").encode())
        for orientation in snapshot.orientations:
            vector = ",".join(format_number(value) for value in orientation.vector)
            digest.update(
                (
                    f"O|{orientation.id.key}|{orientation.orientation_key}|{vector}|"
                    f"{','.join(orientation.cell_ids)}\n"
                ).encode()
            )

    return digest.hexdigest()
