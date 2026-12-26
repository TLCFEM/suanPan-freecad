"""Deterministic solver-tag allocation for a compiled model."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..fields import CommandEntity, TagRef
from ..model import ResolvedModel
from ..tags import TagAllocator

__all__ = ["allocate_tags", "iter_tag_refs"]


def allocate_tags(
    model: ResolvedModel,
    commands: tuple[CommandEntity, ...],
) -> tuple[tuple[tuple[str, str, int], ...], Callable[[str, str], int]]:
    """Allocate node and element tags in mesh order, then command-order tags."""
    allocator = TagAllocator()
    for node in model.snapshot.mesh.nodes:
        allocator.allocate("node", node.key)
    resolved_cells = {cell.cell_id for cell in model.cells}
    for cell in model.snapshot.mesh.cells:
        if cell.key in resolved_cells:
            allocator.allocate("element", cell.key)
    for cell in model.cells:
        allocator.allocate("element", cell.cell_id)
    for command in commands:
        for value in command.as_mapping().values():
            for reference in iter_tag_refs(value):
                allocator.allocate(reference.namespace, reference.key)

    allocations = tuple(
        (allocation.namespace, allocation.key, allocation.tag)
        for allocation in allocator.allocations
    )

    def lookup(namespace: str, key: str) -> int:
        return allocator.tag_of(namespace, key)

    return allocations, lookup


def iter_tag_refs(value: object) -> Iterable[TagRef]:
    """Yield every tag reference nested in *value*."""
    if isinstance(value, TagRef):
        yield value
    elif isinstance(value, tuple | list):
        for item in value:
            yield from iter_tag_refs(item)
