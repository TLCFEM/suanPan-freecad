"""Stable diagnostic types and aggregation."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from .identity import OriginRef

__all__ = [
    "Diagnostic",
    "DiagnosticBag",
    "DiagnosticError",
    "Severity",
    "has_errors",
]


class Severity(StrEnum):
    """Diagnostic severity."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A single validation or execution issue with a stable code."""

    severity: Severity
    code: str
    message: str
    origin: OriginRef | None = None
    hint: str | None = None

    def render(self) -> str:
        """Return a single-line human-readable representation."""
        location = f" at {self.origin.describe()}" if self.origin else ""
        hint = f" ({self.hint})" if self.hint else ""
        return f"[{self.severity.value}] {self.code}: {self.message}{location}{hint}"

    def to_dict(self) -> dict[str, object]:
        """Serialize the diagnostic to a plain mapping."""
        return {
            "severity": self.severity.value,
            "code": self.code,
            "message": self.message,
            "origin": None if self.origin is None else self.origin.describe(),
            "hint": self.hint,
        }


def has_errors(diagnostics: Iterable[Diagnostic]) -> bool:
    """Return whether any diagnostic blocks further processing."""
    return any(item.severity is Severity.ERROR for item in diagnostics)


class DiagnosticError(Exception):
    """Raised when a stage cannot continue because of error diagnostics."""

    def __init__(self, diagnostics: Iterable[Diagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        message = "; ".join(d.message for d in self.diagnostics) or "compilation failed"
        super().__init__(message)


class DiagnosticBag:
    """An ordered, de-duplicated collection of diagnostics."""

    def __init__(self, diagnostics: Iterable[Diagnostic] = ()) -> None:
        self._items: dict[Diagnostic, None] = dict.fromkeys(diagnostics)

    def add(self, diagnostic: Diagnostic) -> None:
        """Add a diagnostic unless an identical one is already present."""
        self._items[diagnostic] = None

    def error(
        self,
        code: str,
        message: str,
        origin: OriginRef | None = None,
        hint: str | None = None,
    ) -> None:
        """Record an error diagnostic."""
        self.add(Diagnostic(Severity.ERROR, code, message, origin, hint))

    def warning(
        self,
        code: str,
        message: str,
        origin: OriginRef | None = None,
        hint: str | None = None,
    ) -> None:
        """Record a warning diagnostic."""
        self.add(Diagnostic(Severity.WARNING, code, message, origin, hint))

    def info(
        self,
        code: str,
        message: str,
        origin: OriginRef | None = None,
        hint: str | None = None,
    ) -> None:
        """Record an informational diagnostic."""
        self.add(Diagnostic(Severity.INFO, code, message, origin, hint))

    def extend(self, diagnostics: Iterable[Diagnostic]) -> None:
        """Add every diagnostic from *diagnostics*."""
        for diagnostic in diagnostics:
            self.add(diagnostic)

    @property
    def items(self) -> tuple[Diagnostic, ...]:
        """Return the diagnostics in insertion order."""
        return tuple(self._items)

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        """Return only error diagnostics."""
        return tuple(d for d in self._items if d.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        """Return only warning diagnostics."""
        return tuple(d for d in self._items if d.severity is Severity.WARNING)

    def has_errors(self) -> bool:
        """Return whether any error diagnostic is present."""
        return has_errors(self._items)

    def raise_if_errors(self) -> None:
        """Raise :class:`DiagnosticError` when errors are present."""
        if self.has_errors():
            raise DiagnosticError(self.errors)
