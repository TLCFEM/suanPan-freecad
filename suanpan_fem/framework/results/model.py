"""Normalized VTK dataset records and mapped result containers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..diagnostics import Diagnostic

__all__ = [
    "DatasetCell",
    "FieldArray",
    "MappedField",
    "MappedResult",
    "MappedValue",
    "ModalMode",
    "ModalResult",
    "NormalizedBlock",
    "NormalizedDataset",
    "RecoveredField",
    "RecoveredResult",
]


@dataclass(frozen=True, slots=True)
class FieldArray:
    """A raw data array from a VTK dataset with association and component metadata."""

    name: str
    association: str
    components: tuple[str, ...]
    values: tuple[tuple[float, ...], ...]
    source: str | None = None

    @property
    def component_count(self) -> int:
        """Return the number of stored components per tuple."""
        return len(self.components)


@dataclass(frozen=True, slots=True)
class DatasetCell:
    """A VTK cell as a standard cell type plus local point indices."""

    vtk_cell_type: int
    point_indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NormalizedBlock:
    """One unstructured-grid block normalized from a VTK multiblock dataset."""

    block_id: str
    block_name: str | None
    points: tuple[tuple[float, float, float], ...]
    cells: tuple[DatasetCell, ...]
    point_fields: Mapping[str, FieldArray] = field(default_factory=dict)
    cell_fields: Mapping[str, FieldArray] = field(default_factory=dict)
    field_data: Mapping[str, FieldArray] = field(default_factory=dict)
    field_metadata: Mapping[str, object] = field(default_factory=dict)
    block_metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NormalizedDataset:
    """A normalized VTK file preserving block hierarchy and provenance."""

    path: str
    blocks: tuple[NormalizedBlock, ...]
    field_data: Mapping[str, FieldArray] = field(default_factory=dict)
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MappedValue:
    """A per-node or per-cell recovered value with its source blocks."""

    value: tuple[float, ...] | None
    blocks: tuple[str, ...] = ()
    block_values: Mapping[str, tuple[float, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MappedField:
    """One recovered field indexed by framework node or cell identity."""

    key: str
    association: str
    components: tuple[str, ...]
    values: Mapping[str, MappedValue]
    grouping: str
    recovery: str
    unavailability: str | None = None


@dataclass(frozen=True, slots=True)
class MappedResult:
    """A complete recovered result ready for host publication."""

    fields: Mapping[str, MappedField]
    node_count: int
    cell_count: int
    diagnostics: tuple[Diagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class ModalMode:
    """One eigenmode with its frequency, shape, and modal properties."""

    number: int
    eigenvalue: float | None
    frequency: float | None
    displacement: Mapping[str, tuple[float, float, float]]
    participation: Mapping[str, float] = field(default_factory=dict)
    effective_mass: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModalResult:
    """A complete eigen analysis result keyed by framework node identity."""

    modes: tuple[ModalMode, ...]
    node_count: int
    cell_count: int
    fingerprint: str
    num_modes: int
    eigen_type: str
    diagnostics: tuple[Diagnostic, ...] = ()

    def mode(self, number: int) -> ModalMode:
        """Return a mode by its one-based number."""
        for item in self.modes:
            if item.number == number:
                return item
        raise KeyError(number)


@dataclass(frozen=True, slots=True)
class RecoveredField:
    """One validated result field ready for host publication."""

    key: str
    association: str
    components: tuple[str, ...]
    values: Mapping[str, tuple[float, ...]]
    grouping: str
    recovery: str
    dimension: str = ""
    frame: str = "global"
    block_values: Mapping[str, Mapping[str, tuple[float, ...]]] = field(default_factory=dict)
    component_units: tuple[str, ...] = ()

    @property
    def discontinuous(self) -> bool:
        """Return whether any interface node has no single representative value."""
        return any(node not in self.values for node in self.block_values)


@dataclass(frozen=True, slots=True)
class RecoveredResult:
    """A complete, validated result with fields keyed by framework identity."""

    fields: Mapping[str, RecoveredField]
    node_count: int
    cell_count: int
    fingerprint: str
    diagnostics: tuple[Diagnostic, ...] = ()

    def field(self, key: str) -> RecoveredField:
        """Return a recovered field by logical key."""
        return self.fields[key]
