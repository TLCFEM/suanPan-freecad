"""Host-independent compilation pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..diagnostics import DiagnosticBag
from ..model import (
    CompilationResult,
    CompiledModel,
    DocumentSnapshot,
    source_mesh_fingerprint,
)
from .allocate import allocate_tags
from .lower import lower
from .manifest import build_manifest
from .render import render_deck
from .resolve import resolve
from .validate import validate

__all__ = ["CompilationService", "compile_snapshot"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog


@dataclass(frozen=True, slots=True)
class CompilationService:
    """Compile a host-independent snapshot against a capability catalog."""

    catalog: CapabilityCatalog

    def compile(self, snapshot: DocumentSnapshot) -> CompilationResult:
        """Run resolve, lower, validate, allocate, render, and manifest stages."""
        return compile_snapshot(snapshot, self.catalog)


def compile_snapshot(
    snapshot: DocumentSnapshot,
    catalog: CapabilityCatalog,
) -> CompilationResult:
    """Compile *snapshot* into canonical text, manifest, and diagnostics.

    All error diagnostics are aggregated. An error raises :class:`DiagnosticError` after the
    resolution, lowering, and validation stages so an invalid model is never rendered or published.
    """
    model, resolve_diagnostics = resolve(snapshot, catalog)
    lowered = lower(model, catalog)
    validate_diagnostics = validate(model, catalog)

    bag = DiagnosticBag()
    bag.extend(resolve_diagnostics)
    bag.extend(lowered.diagnostics)
    bag.extend(validate_diagnostics)
    bag.raise_if_errors()

    allocations, tag_lookup = allocate_tags(model, lowered.commands)
    deck, render_diagnostics = render_deck(lowered.commands, lowered.definitions, tag_lookup)
    bag.extend(render_diagnostics)
    bag.raise_if_errors()

    manifest = build_manifest(
        model,
        lowered.commands,
        lowered.outputs,
        lowered.controls,
        allocations,
        deck,
        catalog,
        modal=lowered.modal,
        integrator=lowered.integrator,
        constraints=lowered.constraints,
    )
    compiled = CompiledModel(
        resolved=model,
        commands=lowered.commands,
        definitions=lowered.definitions,
        allocations=allocations,
        outputs=lowered.outputs,
        controls=lowered.controls,
        modal=lowered.modal,
        auxiliary_files=lowered.auxiliary_files,
        integrator=lowered.integrator,
        constraints=lowered.constraints,
    )
    return CompilationResult(
        deck=deck,
        compiled=compiled,
        manifest=manifest,
        fingerprint=source_mesh_fingerprint(model),
        diagnostics=bag.items,
    )
