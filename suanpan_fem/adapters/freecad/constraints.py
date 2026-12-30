"""Generic FreeCAD constraint object creation and extraction.

The constraint object is a ``Fem::ConstraintPython`` document object whose proxy exposes the
catalog constraint type, a generic string parameter map, term-entry rows, and an optional tabular
amplitude.  Additional constraint kinds can be added to the catalog without changing the host
object or the extraction pipeline.
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Mapping, Sequence

from ...catalog.conditions import dof_name
from ...catalog.constraints import CONSTRAINT_KEYS, CONSTRAINT_TYPES
from ...catalog.registry import CATALOG
from ...framework.diagnostics import DiagnosticBag
from ...framework.fields import ValueType
from ...framework.identity import EntityRef
from ...framework.model import (
    AmplitudeDefinition,
    ConstraintCondition,
    ConstraintTerm,
    MeshSnapshot,
)
from .conditions import _extract_amplitude, _origin

__all__ = [
    "CONSTRAINT_TYPES",
    "ConstraintProxy",
    "GenericConstraint",
    "GenericConstraintProxy",
    "Proxy",
    "create",
    "create_constraint",
    "create_generic_constraint",
    "extract_constraints",
    "is_generic_constraint",
    "resolve_constraint_key",
]

_DEFAULT_TYPE = CONSTRAINT_KEYS[0]
_DEFAULT_PARAMETERS = {
    "Magnitude": 0.0,
}
_TYPE_ALIASES = {
    "multipoint": "mpc",
    "multipointconstraint": "mpc",
}


def _ensure_enum(
    obj: object,
    name: str,
    description: str,
    choices: tuple[str, ...],
    value: str,
) -> None:
    choices = tuple(choices)
    if hasattr(obj, name):
        current = str(getattr(obj, name))
        setattr(obj, name, list(choices))
        setattr(obj, name, current if current in choices else choices[0])
        return
    obj.addProperty("App::PropertyEnumeration", name, "suanPan", description)
    setattr(obj, name, list(choices))
    setattr(obj, name, value)


def _ensure_map(obj: object, name: str, description: str) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyMap", name, "suanPan", description)
    setattr(obj, name, {})


def _ensure_string_list(obj: object, name: str, description: str) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyStringList", name, "suanPan", description)
    setattr(obj, name, [])


def _ensure_float(
    obj: object,
    name: str,
    description: str,
    value: float,
) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyFloat", name, "suanPan", description)
    setattr(obj, name, value)


def _ensure_bool(
    obj: object,
    name: str,
    description: str,
    value: bool,
) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyBool", name, "suanPan", description)
    setattr(obj, name, value)


class Proxy:
    """Generic constraint proxy attached to a ``Fem::ConstraintPython`` object."""

    BaseType = "Fem::ConstraintPython"
    Type = "Fem::ConstraintSuanPan"

    def __init__(self, obj: object) -> None:
        obj.Proxy = self
        self._ensure_properties(obj)

    def _ensure_properties(self, obj: object) -> None:
        _ensure_enum(
            obj,
            "ConstraintType",
            "Catalog constraint kind emitted by the suanPan input compiler",
            CONSTRAINT_TYPES,
            _DEFAULT_TYPE,
        )
        _ensure_map(
            obj,
            "Parameters",
            "Generic constraint parameter map declared by the selected catalog constraint",
        )
        _ensure_map(
            obj,
            "ConstraintParameters",
            "Alias parameter map for the selected catalog constraint",
        )
        _ensure_string_list(
            obj,
            "Entries",
            "Constraint term rows formatted as 'node, dof, weight'",
        )
        _ensure_string_list(
            obj,
            "Terms",
            "Alias term rows formatted as 'node, dof, weight'",
        )
        _ensure_float(
            obj,
            "Magnitude",
            "Right-hand-side magnitude for constraint types that accept one",
            _DEFAULT_PARAMETERS["Magnitude"],
        )
        _ensure_bool(
            obj,
            "EnableAmplitude",
            "Scale the constraint's right-hand side with a tabular amplitude",
            False,
        )
        _ensure_string_list(
            obj,
            "AmplitudeValues",
            "Time and magnitude multiplier rows for the constraint amplitude",
        )

    def onDocumentRestored(self, obj: object) -> None:
        """Restore any properties introduced after the document was saved."""
        self._ensure_properties(obj)

    def execute(self, obj: object) -> None:
        """Nothing is executed in the host document."""

    def dumps(self) -> None:
        """No additional proxy state is stored outside document properties."""
        return None

    def loads(self, state: object) -> None:
        """Restore no state beyond document properties."""
        _ = state
        return None


GenericConstraintProxy = Proxy
ConstraintProxy = Proxy
GenericConstraint = Proxy


class ViewProxy:
    """Minimal view provider for the generic constraint object."""

    def __init__(self, vobj: object) -> None:
        vobj.Proxy = self

    def attach(self, vobj: object) -> None:
        """Remember the represented document object."""
        self.Object = getattr(vobj, "Object", None)

    def updateData(self, obj: object, prop: str) -> None:
        """Property changes require no view update."""

    def onChanged(self, vobj: object, prop: str) -> None:
        """View property changes require no update."""

    def getDisplayModes(self, vobj: object) -> list[str]:
        """Return the default display mode."""
        return ["Default"]

    def getDefaultDisplayMode(self) -> str:
        """Return the default display mode."""
        return "Default"

    def setDisplayMode(self, mode: str) -> str:
        """Set the display mode."""
        return mode


def resolve_constraint_key(raw: object) -> str | None:
    """Resolve a catalog constraint key from a key, solver token, or alias."""
    text = str(raw).strip()
    if not text:
        return None
    lowered = text.lower()
    normalized = lowered.replace(" ", "").replace("-", "").replace("_", "")
    for key, definition in CATALOG.constraints.items():
        key_lower = key.lower()
        candidates = {
            key_lower,
            definition.solver_token.lower(),
            _TYPE_ALIASES.get(key_lower, ""),
        }
        if lowered in candidates or normalized in {
            candidate.replace(" ", "").replace("-", "").replace("_", "") for candidate in candidates
        }:
            return key
    return _TYPE_ALIASES.get(normalized)


def create(
    doc: object,
    name: str = "ConstraintSuanPan",
    constraint_type: str = _DEFAULT_TYPE,
    *,
    parameters: Mapping[str, object] | None = None,
    entries: Sequence[str] | str | None = None,
    magnitude: float | None = None,
) -> object:
    """Create a generic constraint object in *doc*."""
    import FreeCAD as App

    key = resolve_constraint_key(constraint_type)
    if key is None:
        raise ValueError(f"unknown constraint type {constraint_type!r}")
    obj = doc.addObject("Fem::ConstraintPython", name)
    Proxy(obj)
    obj.ConstraintType = key
    if parameters is not None:
        obj.Parameters = {str(key): str(value) for key, value in parameters.items()}
    if entries is not None:
        rows = [entries] if isinstance(entries, str) else [str(row) for row in entries]
        obj.Entries = rows
    if magnitude is not None:
        obj.Magnitude = float(magnitude)
    if App.GuiUp and getattr(obj, "ViewObject", None) is not None:
        with contextlib.suppress(Exception):
            ViewProxy(obj.ViewObject)
    return obj


create_constraint = create
create_generic_constraint = create


def is_generic_constraint(obj: object) -> bool:
    """Return whether *obj* is a supported generic suanPan constraint object."""
    if not getattr(obj, "isDerivedFrom", lambda _name: False)("Fem::ConstraintPython"):
        return False
    proxy = getattr(obj, "Proxy", None)
    module = type(proxy).__module__ if proxy is not None else ""
    if module == __name__ or type(proxy).__name__ in {
        "Proxy",
        "GenericConstraint",
        "ConstraintProxy",
        "GenericConstraintProxy",
    }:
        return True
    if str(getattr(proxy, "Type", "")).startswith("Fem::ConstraintSuanPan"):
        return True
    return hasattr(obj, "ConstraintType")


def _property_map(obj: object) -> dict[str, object]:
    combined: dict[str, object] = {}
    for name in ("Parameters", "ConstraintParameters"):
        raw = getattr(obj, name, None)
        if not isinstance(raw, Mapping):
            continue
        for key, value in raw.items():
            text = str(key).strip()
            if text and text not in combined:
                combined[text] = value
    return combined


def _entry_rows(obj: object) -> list[str]:
    for name in ("Entries", "Terms"):
        raw = getattr(obj, name, None)
        if raw is None:
            continue
        if isinstance(raw, str):
            values = [raw]
        else:
            try:
                values = [str(item) for item in raw]
            except TypeError:
                values = [str(raw)]
        if values and any(item.strip() for item in values):
            return values
    return []


def _parse_bool(raw: object) -> bool | None:
    if isinstance(raw, bool):
        return raw
    token = str(raw).strip().lower()
    if token in {"true", "1", "yes", "on"}:
        return True
    if token in {"false", "0", "no", "off"}:
        return False
    return None


def _parse_parameter(raw: object, declaration: object) -> object | None:
    kind = getattr(declaration, "value_type", None)
    try:
        if kind is ValueType.FLAG:
            return _parse_bool(raw)
        if kind is ValueType.INTEGER:
            if isinstance(raw, bool):
                return None
            if isinstance(raw, int):
                return raw
            return int(str(raw).strip())
        if kind in (ValueType.REAL, ValueType.QUANTITY):
            if isinstance(raw, bool):
                return None
            if isinstance(raw, int | float):
                return float(raw)
            return float(str(raw).strip())
        if kind in (ValueType.TEXT, ValueType.KEYWORD, ValueType.CHOICE):
            return str(raw).strip()
    except (TypeError, ValueError):
        return None
    return str(raw).strip()


def _parse_terms(
    raw: object,
    bag: DiagnosticBag,
    origin: object,
    obj: object,
) -> tuple[ConstraintTerm, ...]:
    if isinstance(raw, str):
        rows = [part for part in raw.replace(";", "\n").splitlines() if part.strip()]
    elif isinstance(raw, tuple | list):
        rows = [str(row) for row in raw]
    else:
        rows = [str(raw)]
    terms: list[ConstraintTerm] = []
    for index, row in enumerate(rows, start=1):
        text = str(row).strip()
        if not text:
            continue
        parts = [part.strip() for part in text.split(",")] if "," in text else text.split()
        if len(parts) != 3 or any(not part for part in parts):
            bag.error(
                "freecad.constraint.entry",
                f"constraint {getattr(obj, 'Label', index)!r} entry {index} must be formatted "
                "as 'node, dof, weight'",
                origin,
            )
            continue
        node_text, dof_text, weight_text = parts
        try:
            node = str(int(node_text))
        except ValueError:
            node = node_text.strip()
        try:
            dof = dof_name(dof_text)
        except KeyError:
            bag.error(
                "freecad.constraint.entry",
                f"constraint {getattr(obj, 'Label', index)!r} entry {index} references "
                f"unsupported degree of freedom {dof_text!r}",
                origin,
            )
            continue
        try:
            weight = float(weight_text)
        except ValueError:
            bag.error(
                "freecad.constraint.entry",
                f"constraint {getattr(obj, 'Label', index)!r} entry {index} has a non-numeric "
                f"weight {weight_text!r}",
                origin,
            )
            continue
        if not math.isfinite(weight):
            bag.error(
                "freecad.constraint.entry",
                f"constraint {getattr(obj, 'Label', index)!r} entry {index} weight must be finite",
                origin,
            )
            continue
        terms.append(ConstraintTerm(node, dof, weight))
    return tuple(terms)


def _constraint_objects(analysis: object) -> list[object]:
    owner = getattr(analysis, "analysis", analysis)
    group = getattr(owner, "Group", None)
    if group is not None:
        return [obj for obj in group if is_generic_constraint(obj)]
    if isinstance(analysis, Mapping):
        return [obj for obj in analysis.get("Group", ()) if is_generic_constraint(obj)]
    return []


def extract_constraints(
    analysis: object,
    mesh: MeshSnapshot,
    active_dofs: Sequence[str],
    document: str,
) -> tuple[tuple[ConstraintCondition, ...], tuple[AmplitudeDefinition, ...], tuple]:
    """Convert generic FreeCAD constraint objects into framework constraints."""
    del active_dofs
    bag = DiagnosticBag()
    constraints: list[ConstraintCondition] = []
    amplitudes: dict[str, AmplitudeDefinition] = {}
    _ = mesh

    for index, obj in enumerate(_constraint_objects(analysis), start=1):
        origin = _origin(document, obj)
        label = str(getattr(obj, "Label", getattr(obj, "Name", index)))
        raw_type = getattr(obj, "ConstraintType", "")
        key = resolve_constraint_key(raw_type)
        if key is None:
            bag.error(
                "freecad.constraint.type",
                f"constraint {label!r} has unsupported constraint type {raw_type!r}",
                origin,
            )
            continue
        definition = CATALOG.constraints[key]

        raw_parameters = _property_map(obj)
        known = {name.lower(): name for name in definition.parameter_names}
        parameters: dict[str, object] = {}
        for raw_name, raw_value in raw_parameters.items():
            name = known.get(raw_name.lower())
            if name is None:
                parameters[raw_name] = raw_value
                continue
            declaration = definition.parameter(name)
            if name in definition.term_fields:
                parameters[name] = _parse_terms(raw_value, bag, origin, obj)
                continue
            parsed = _parse_parameter(raw_value, declaration)
            if parsed is None:
                bag.error(
                    "freecad.constraint.parameter",
                    f"constraint {label!r} parameter {raw_name!r} has an invalid value "
                    f"{raw_value!r}",
                    origin,
                )
                continue
            parameters[name] = parsed

        for declaration in definition.parameters:
            name = declaration.key
            if name in parameters:
                continue
            if name in definition.term_fields:
                rows = _entry_rows(obj)
                terms = _parse_terms(rows, bag, origin, obj)
                if not terms and not rows:
                    bag.error(
                        "freecad.constraint.entries",
                        f"constraint {label!r} has no term entries; add rows formatted as "
                        "'node, dof, weight'",
                        origin,
                    )
                parameters[name] = terms
                continue
            if name == "magnitude" and hasattr(obj, "Magnitude"):
                try:
                    parameters[name] = float(obj.Magnitude)
                except (TypeError, ValueError):
                    bag.error(
                        "freecad.constraint.parameter",
                        f"constraint {label!r} has a non-numeric magnitude",
                        origin,
                    )

        amplitude = _extract_amplitude(obj, document, bag, amplitudes)
        constraints.append(
            ConstraintCondition(
                EntityRef(
                    "constraint",
                    str(getattr(obj, "Name", index)),
                    origin,
                ),
                definition.key,
                parameters,
                origin,
                amplitude,
            )
        )

    return tuple(constraints), tuple(amplitudes.values()), bag.items
