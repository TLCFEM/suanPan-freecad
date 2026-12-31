"""Unit tests for diagnostics aggregation and rendering."""

from __future__ import annotations

import pytest
from suanpan_fem.framework.diagnostics import (
    Diagnostic,
    DiagnosticBag,
    DiagnosticError,
    Severity,
)
from suanpan_fem.framework.identity import OriginRef

ORIGIN = OriginRef("doc", 7, "Load", "Fem::ConstraintForce", "Face1")


def test_bag_collects_and_deduplicates() -> None:
    bag = DiagnosticBag()
    bag.error("a.b", "first", ORIGIN)
    bag.error("a.b", "first", ORIGIN)
    bag.warning("a.c", "second")
    assert len(bag.items) == 2
    assert len(bag.errors) == 1
    assert len(bag.warnings) == 1


def test_bag_raise_if_errors() -> None:
    bag = DiagnosticBag()
    bag.warning("w", "only warning")
    bag.raise_if_errors()
    bag.error("e", "failure")
    with pytest.raises(DiagnosticError) as info:
        bag.raise_if_errors()
    assert info.value.diagnostics[0].code == "e"


def test_diagnostic_render_and_dict() -> None:
    diagnostic = Diagnostic(Severity.ERROR, "code", "message", ORIGIN, "fix it")
    rendered = diagnostic.render()
    assert "message" in rendered
    assert "Load" in rendered
    assert "fix it" in rendered
    payload = diagnostic.to_dict()
    assert payload["severity"] == "error"
    assert payload["origin"] == "Load (Fem::ConstraintForce) [Face1]"
    assert payload["hint"] == "fix it"


def test_origin_describe_without_subelement() -> None:
    origin = OriginRef("doc", 1, "Material", "App::MaterialObjectPython")
    assert origin.describe() == "Material (App::MaterialObjectPython)"


def test_bag_preserves_first_occurrence_and_distinct_provenance() -> None:
    first = Diagnostic(Severity.ERROR, "load", "missing", ORIGIN)
    other = Diagnostic(Severity.ERROR, "load", "missing", OriginRef("doc", 8, "Load", "Force"))
    warning = Diagnostic(Severity.WARNING, "load", "missing", ORIGIN)
    bag = DiagnosticBag([first, other, first])
    bag.extend([warning, other])
    assert bag.items == (first, other, warning)
    assert bag.errors == (first, other)
    assert bag.warnings == (warning,)
