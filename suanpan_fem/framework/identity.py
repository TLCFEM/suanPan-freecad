"""Stable provenance records for framework entities."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["EntityRef", "OriginRef"]


@dataclass(frozen=True, slots=True)
class OriginRef:
    """Provenance of a value extracted from the host document.

    Attributes:
        document: Stable document identity (file name or the in-memory document name).
        object_id: Host object internal identifier.
        label: Human-readable host label captured at extraction time.
        object_type: Host object type identifier.
        subelement: Optional host subelement reference, such as a face or edge name.
    """

    document: str
    object_id: int
    label: str
    object_type: str
    subelement: str | None = None

    def describe(self) -> str:
        """Return a compact human-readable provenance string."""
        if self.subelement:
            return f"{self.label} ({self.object_type}) [{self.subelement}]"
        return f"{self.label} ({self.object_type})"


@dataclass(frozen=True, slots=True)
class EntityRef:
    """A stable framework identity independent of solver tags and host objects."""

    kind: str
    key: str
    origin: OriginRef | None = None

    def __str__(self) -> str:
        return f"{self.kind}:{self.key}"
