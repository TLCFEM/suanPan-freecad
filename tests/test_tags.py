"""Unit tests for deterministic tag allocation."""

from __future__ import annotations

from suanpan_fem.framework.tags import TagAllocator


def test_allocation_is_deterministic_and_idempotent() -> None:
    allocator = TagAllocator()
    assert allocator.allocate("node", "a") == 1
    assert allocator.allocate("node", "b") == 2
    assert allocator.allocate("node", "a") == 1
    assert allocator.namespace("node") == {"a": 1, "b": 2}


def test_namespaces_are_independent() -> None:
    allocator = TagAllocator()
    assert allocator.allocate("node", "n1") == 1
    assert allocator.allocate("element", "e1") == 1
    assert allocator.allocate("material", "m1") == 1
    assert allocator.tag_of("node", "n1") == 1
    assert allocator.tag_of("element", "e1") == 1


def test_allocations_preserve_request_order() -> None:
    allocator = TagAllocator()
    allocator.allocate("node", "b")
    allocator.allocate("node", "a")
    assert [(item.namespace, item.key, item.tag) for item in allocator.allocations] == [
        ("node", "b", 1),
        ("node", "a", 2),
    ]
