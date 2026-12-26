"""Deterministic solver-tag allocation."""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["TagAllocation", "TagAllocator"]


@dataclass(frozen=True, slots=True)
class TagAllocation:
    """A solver tag assigned to a stable framework key inside a namespace."""

    namespace: str
    key: str
    tag: int


@dataclass
class TagAllocator:
    """Allocate solver tags by namespace in first-request order.

    The same key always receives the same tag within one allocator, so repeated allocation is
    idempotent. Namespaces are independent: a node and an element may share the integer ``1``.
    """

    _tags: dict[str, dict[str, int]] = field(default_factory=dict)
    _order: list[TagAllocation] = field(default_factory=list)

    def allocate(self, namespace: str, key: str) -> int:
        """Return the tag for *key*, assigning the next integer when unseen."""
        namespace_tags = self._tags.setdefault(namespace, {})
        if key in namespace_tags:
            return namespace_tags[key]
        tag = len(namespace_tags) + 1
        namespace_tags[key] = tag
        self._order.append(TagAllocation(namespace, key, tag))
        return tag

    def tag_of(self, namespace: str, key: str) -> int:
        """Return the existing tag, raising :class:`KeyError` when unknown."""
        return self._tags[namespace][key]

    def namespace(self, namespace: str) -> dict[str, int]:
        """Return a copy of the key-to-tag map for *namespace*."""
        return dict(self._tags.get(namespace, {}))

    @property
    def allocations(self) -> tuple[TagAllocation, ...]:
        """Return all allocations in assignment order."""
        return tuple(self._order)
