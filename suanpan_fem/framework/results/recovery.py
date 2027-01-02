"""Final validation and packaging of mapped result fields."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from ..diagnostics import DiagnosticBag
from .model import MappedResult, RecoveredField, RecoveredResult

__all__ = ["recover"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog


def recover(
    mapped: MappedResult,
    manifest: Mapping[str, object],
    catalog: CapabilityCatalog,
) -> RecoveredResult:
    """Validate mapped fields against their declarations and package a recovered result."""
    bag = DiagnosticBag(mapped.diagnostics)
    formulations = {
        cell["formulation"] for cell in manifest.get("cells", ()) if "formulation" in cell
    }
    fields: dict[str, RecoveredField] = {}
    for key, field in mapped.fields.items():
        if key not in catalog.outputs:
            bag.error(
                "recover.output.unknown",
                f"mapped field {key!r} has no catalog declaration",
            )
            continue
        declaration = catalog.output(key, formulations)
        values: dict[str, tuple[float, ...]] = {}
        for identity, item in field.values.items():
            if item.value is None and item.block_values:
                continue
            if item.value is None:
                bag.error("recover.field.missing", f"missing {key!r} at {identity!r}")
                continue
            if len(item.value) != len(declaration.components):
                bag.error(
                    "recover.field.components",
                    f"field {key!r} has {len(item.value)} components at {identity!r} but "
                    f"{len(declaration.components)} are declared",
                )
                continue
            values[identity] = item.value
        if not field.values:
            bag.error(
                "recover.field.empty",
                f"field {key!r} contains no values",
            )
            continue
        fields[key] = RecoveredField(
            key=key,
            association=field.association,
            components=declaration.components,
            values=values,
            grouping=field.grouping,
            recovery=field.recovery,
            dimension=str(declaration.dimension) if declaration.dimension is not None else "mixed",
            component_units=declaration.component_units,
            frame=declaration.frame,
            block_values={
                node: item.block_values for node, item in field.values.items() if item.block_values
            },
        )

    source_mesh = manifest.get("source_mesh")
    fingerprint = ""
    if isinstance(source_mesh, Mapping):
        fingerprint = str(source_mesh.get("fingerprint", ""))

    return RecoveredResult(
        fields=fields,
        node_count=mapped.node_count,
        cell_count=mapped.cell_count,
        fingerprint=fingerprint,
        diagnostics=bag.items,
    )
