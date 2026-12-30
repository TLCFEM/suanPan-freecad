"""Parsing, validation, and deterministic serialization of tabular amplitudes."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable, Sequence

from .model import AmplitudePoint
from .units import format_number

__all__ = [
    "amplitude_relative_path",
    "format_amplitude_values",
    "parse_amplitude_rows",
    "parse_amplitude_text",
    "render_amplitude_file",
    "validate_amplitude_points",
]

_COLUMN_SEPARATOR = re.compile(r"[\s,;]+")
_UNSAFE_FILE_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]+")


def parse_amplitude_rows(
    rows: Iterable[str],
) -> tuple[tuple[AmplitudePoint, ...], tuple[str, ...]]:
    """Parse two-column amplitude rows such as FreeCAD ``AmplitudeValues`` entries."""
    points: list[AmplitudePoint] = []
    issues: list[str] = []
    for index, raw in enumerate(rows, start=1):
        point, issue = _parse_row(str(raw), f"row {index}")
        if issue is not None:
            issues.append(issue)
        elif point is not None:
            points.append(point)
    if issues:
        return (), tuple(issues)
    structural = validate_amplitude_points(points)
    if structural:
        return (), structural
    return tuple(points), ()


def parse_amplitude_text(text: str) -> tuple[tuple[AmplitudePoint, ...], tuple[str, ...]]:
    """Parse a two-column text file, skipping blank lines and ``#`` comments."""
    points: list[AmplitudePoint] = []
    issues: list[str] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        content = raw.split("#", 1)[0].strip()
        if not content:
            continue
        point, issue = _parse_row(content, f"line {number}")
        if issue is not None:
            issues.append(issue)
        elif point is not None:
            points.append(point)
    if issues:
        return (), tuple(issues)
    structural = validate_amplitude_points(points)
    if structural:
        return (), structural
    return tuple(points), ()


def validate_amplitude_points(points: Sequence[AmplitudePoint]) -> tuple[str, ...]:
    """Validate parsed amplitude rows and return human-readable problems."""
    if len(points) < 2:
        return (f"at least two amplitude rows are required, got {len(points)}",)
    issues: list[str] = []
    previous: float | None = None
    for index, point in enumerate(points, start=1):
        if not math.isfinite(point.time) or not math.isfinite(point.value):
            issues.append(f"row {index}: time and value must be finite numbers")
            continue
        if previous is not None and point.time <= previous:
            issues.append(
                f"row {index}: time {format_number(point.time)} must be greater than "
                f"the previous time {format_number(previous)}"
            )
        previous = point.time
    return tuple(issues)


def render_amplitude_file(points: Sequence[AmplitudePoint]) -> str:
    """Return deterministic two-column text understood by suanPan's ``Tabular`` amplitude."""
    if not points:
        return ""
    return (
        "\n".join(f"{format_number(point.time)} {format_number(point.value)}" for point in points)
        + "\n"
    )


def format_amplitude_values(points: Sequence[AmplitudePoint]) -> tuple[str, ...]:
    """Return FreeCAD ``AmplitudeValues`` rows for *points*."""
    return tuple(f"{format_number(point.time)}, {format_number(point.value)}" for point in points)


def amplitude_relative_path(key: str) -> str:
    """Return a deterministic, traversal-safe amplitude file path for *key*."""
    safe = _UNSAFE_FILE_CHARACTERS.sub("_", key).strip("._") or "amplitude"
    if safe != key or len(safe) > 80:
        safe = f"{safe[:64]}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:8]}"
    return f"amplitudes/{safe}.txt"


def _parse_row(raw: str, label: str) -> tuple[AmplitudePoint | None, str | None]:
    text = raw.strip()
    if not text:
        return None, f"{label}: expected two numeric columns"
    columns = [part for part in _COLUMN_SEPARATOR.split(text) if part]
    if len(columns) != 2:
        return None, f"{label}: expected two numeric columns, got {text!r}"
    try:
        time = float(columns[0])
        value = float(columns[1])
    except ValueError:
        return None, f"{label}: expected two numeric columns, got {text!r}"
    if not math.isfinite(time) or not math.isfinite(value):
        return None, f"{label}: time and value must be finite numbers"
    return AmplitudePoint(time, value), None
