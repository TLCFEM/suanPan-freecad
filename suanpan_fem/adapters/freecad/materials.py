"""Native FreeCAD material and section object adapters."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

import FreeCAD

from ...framework.diagnostics import DiagnosticBag
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import (
    MaterialAssignment,
    OrientationAssignment,
    SectionAssignment,
    Vector3,
)
from ...framework.units import (
    DENSITY,
    PRESSURE,
    Quantity,
    kilogram_per_cubic_metre,
    metre,
    pascal,
    square_metre,
)

__all__ = [
    "extract_materials",
    "extract_orientations",
    "extract_sections",
    "read_material_definition",
    "write_material_definition",
]


def _origin(document: str, obj: object) -> OriginRef:
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
    )


def _quantity(value: object, unit: str) -> float:
    return float(FreeCAD.Units.Quantity(value).getValueAs(unit))


def _number(value: object) -> float:
    if isinstance(value, int | float):
        return float(value)
    return float(FreeCAD.Units.Quantity(value).Value)


def _reference_pairs(obj: object) -> list[tuple[object, tuple[str, ...]]]:
    pairs: list[tuple[object, tuple[str, ...]]] = []
    for reference in getattr(obj, "References", ()) or ():
        target, sub = reference
        names = (sub,) if isinstance(sub, str | bytes) else tuple(str(name) for name in sub)
        pairs.append((target, names))
    return pairs


def _element_ids(femobj: Mapping[str, object], key: str) -> list[str]:
    """Collect element identifiers from a MeshSetsGetter element-set record."""
    identifiers: list[str] = []
    entries = femobj.get(key)
    if not isinstance(entries, Sequence):
        return identifiers
    for entry in entries:
        if not isinstance(entry, tuple | list):
            continue
        element_list = entry[1] if len(entry) >= 2 else ()
        for item in element_list or ():
            if isinstance(item, tuple | list):
                identifiers.append(str(item[0]))
            else:
                identifiers.append(str(item))
    return identifiers


_INVERSE_PRESSURE = "1/Pa"

_LAW_ALIASES = {
    "linear": "linear_elastic",
    "linearelastic": "linear_elastic",
    "bilinearj2": "bilinear_j2",
    "j2": "bilinear_j2",
    "blatzko": "blatz_ko",
    "blatz": "blatz_ko",
    "cdp": "cdp",
    "concretedamageplasticity": "cdp",
    "concretedamagedplasticity": "cdp",
    "mooneyrivlin": "mooney_rivlin",
    "mooney": "mooney_rivlin",
    "yeoh": "yeoh",
}

_HYPERELASTIC_LAWS = {"blatz_ko", "mooney_rivlin", "yeoh"}

_REQUIRED_PARAMETERS = {
    "linear_elastic": ("young_modulus",),
    "bilinear_j2": ("young_modulus", "poissons_ratio", "yield_stress"),
    "blatz_ko": ("young_modulus", "poissons_ratio"),
    "cdp": (
        "young_modulus",
        "poissons_ratio",
        "crack_stress",
        "crush_stress",
        "crack_energy",
        "crush_energy",
        "tension_hardening",
        "compression_hardening",
        "tension_stiffness_ratio",
        "compression_stiffness_ratio",
        "dilatancy",
        "biaxial_ratio",
        "stiffness_recovery",
    ),
    "mooney_rivlin": ("bulk_modulus", "a10", "a01"),
    "yeoh": ("a0", "a1"),
}


def _normalise_token(value: object) -> str:
    return "".join(character for character in str(value).lower() if character.isalnum())


def _material_label(obj: object, fallback: object) -> str:
    return str(getattr(obj, "Label", None) or getattr(obj, "Name", None) or fallback)


def _lookup(material: Mapping[str, object], keys: Sequence[str]) -> tuple[str, object] | None:
    for key in keys:
        if key in material:
            return key, material[key]
    normalised = {_normalise_token(key): key for key in material}
    for key in keys:
        candidate = normalised.get(_normalise_token(key))
        if candidate is not None:
            return candidate, material[candidate]
    return None


def _quantity_parameter(
    material: Mapping[str, object],
    keys: Sequence[str],
    unit: str,
    dimension: object,
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
    *,
    required: bool,
) -> Quantity | None:
    pair = _lookup(material, keys)
    if pair is None or pair[1] in (None, ""):
        if required:
            bag.error(
                "freecad.material.parameter",
                f"material {label!r} requires parameter {keys[0]!r}",
                origin,
            )
        return None
    key, raw = pair
    try:
        value = float(FreeCAD.Units.Quantity(raw).getValueAs(unit))
    except Exception:
        bag.error(
            "freecad.material.parameter",
            f"material {label!r} parameter {key!r} must be a quantity in {unit!r}",
            origin,
        )
        return None
    return Quantity(value, dimension)


def _real_parameter(
    material: Mapping[str, object],
    keys: Sequence[str],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
    *,
    required: bool,
) -> float | None:
    pair = _lookup(material, keys)
    if pair is None or pair[1] in (None, ""):
        if required:
            bag.error(
                "freecad.material.parameter",
                f"material {label!r} requires parameter {keys[0]!r}",
                origin,
            )
        return None
    key, raw = pair
    try:
        return _number(raw)
    except Exception:
        bag.error(
            "freecad.material.parameter",
            f"material {label!r} parameter {key!r} must be a real number",
            origin,
        )
        return None


def _density_parameter(
    material: Mapping[str, object],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> Quantity | None:
    density = _quantity_parameter(
        material,
        ("Density", "density"),
        "kg/m^3",
        DENSITY,
        label,
        origin,
        bag,
        required=False,
    )
    if density is None:
        return None
    return kilogram_per_cubic_metre.quantity(density.value)


def _elastic_parameters(
    material: Mapping[str, object],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
    *,
    required: bool,
) -> dict[str, object]:
    parameters: dict[str, object] = {}
    young = _quantity_parameter(
        material,
        ("YoungsModulus", "young_modulus"),
        "Pa",
        PRESSURE,
        label,
        origin,
        bag,
        required=required,
    )
    if young is not None:
        parameters["young_modulus"] = pascal.quantity(young.value)
    poisson = _real_parameter(
        material,
        ("PoissonRatio", "poissons_ratio"),
        label,
        origin,
        bag,
        required=required,
    )
    if poisson is not None:
        parameters["poissons_ratio"] = poisson
    density = _density_parameter(material, label, origin, bag)
    if density is not None:
        parameters["density"] = density
    return parameters


def _yield_point(
    entry: str, label: str, origin: OriginRef, bag: DiagnosticBag
) -> tuple[float, float] | None:
    parts = [part.strip() for part in entry.split(",")]
    if len(parts) != 2 or not all(parts):
        bag.error(
            "freecad.material.yield",
            f"material {label!r} yield point {entry!r} must be 'stress, plastic strain'",
            origin,
        )
        return None
    stress_text, strain_text = parts
    try:
        quantity = FreeCAD.Units.Quantity(stress_text)
        stress = float(quantity.getValueAs("Pa"))
    except Exception:
        try:
            stress = float(stress_text) * 1.0e6
        except ValueError:
            bag.error(
                "freecad.material.yield",
                f"material {label!r} yield stress {stress_text!r} is not a pressure",
                origin,
            )
            return None
        bag.warning(
            "freecad.material.units",
            f"material {label!r} yield stress {stress_text!r} has no unit; assumed MPa",
            origin,
        )
    try:
        strain = _number(strain_text)
    except Exception:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} plastic strain {strain_text!r} is not a number",
            origin,
        )
        return None
    return stress, strain


def _bilinear_parameters(
    material: Mapping[str, object],
    nonlinear: object | None,
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> dict[str, object]:
    parameters = _elastic_parameters(material, label, origin, bag, required=True)
    if nonlinear is None:
        yield_stress = _quantity_parameter(
            material,
            ("YieldStress", "yield_stress"),
            "Pa",
            PRESSURE,
            label,
            origin,
            bag,
            required=True,
        )
        if yield_stress is not None:
            parameters["yield_stress"] = pascal.quantity(yield_stress.value)
        hardening = _real_parameter(
            material,
            ("HardeningRatio", "hardening_ratio"),
            label,
            origin,
            bag,
            required=False,
        )
        if hardening is not None:
            parameters["hardening_ratio"] = hardening
        beta = _real_parameter(
            material,
            ("HardeningBeta", "Beta", "beta"),
            label,
            origin,
            bag,
            required=False,
        )
        if beta is not None:
            parameters["beta"] = beta
        return parameters

    model = str(getattr(nonlinear, "MaterialModelNonlinearity", "") or "")
    if model == "isotropic hardening":
        parameters["beta"] = 1.0
    elif model == "kinematic hardening":
        parameters["beta"] = 0.0
    else:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} has unsupported nonlinear model {model!r}",
            origin,
        )

    entries = [
        str(entry).strip()
        for entry in getattr(nonlinear, "YieldPoints", ()) or ()
        if str(entry).strip()
    ]
    points = [point for entry in entries if (point := _yield_point(entry, label, origin, bag))]
    if not points:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} has no usable yield points",
            origin,
        )
        return parameters
    if len(points) > 2:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} has {len(points)} yield points; BilinearJ2 supports one "
            "initial yield point and at most one hardening point",
            origin,
        )
        return parameters

    if abs(points[0][1]) > 1.0e-12:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} initial yield point must have zero plastic strain",
            origin,
        )
        return parameters
    if len(points) == 1:
        yield_stress, hardening_modulus = points[0][0], 0.0
    else:
        (stress_a, _), (stress_b, strain_b) = points
        if strain_b <= 0.0:
            bag.error(
                "freecad.material.yield",
                f"material {label!r} yield points must have increasing plastic strain",
                origin,
            )
            return parameters
        hardening_modulus = (stress_b - stress_a) / strain_b
        yield_stress = stress_a
    if hardening_modulus < 0.0:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} yield points imply softening, which BilinearJ2 cannot represent",
            origin,
        )
        return parameters
    if yield_stress <= 0.0:
        bag.error(
            "freecad.material.yield",
            f"material {label!r} yield points imply a non-positive initial yield stress",
            origin,
        )
        return parameters

    parameters["yield_stress"] = pascal.quantity(yield_stress)
    young = parameters.get("young_modulus")
    if isinstance(young, Quantity):
        ratio = hardening_modulus / (young.value + hardening_modulus)
        parameters["hardening_ratio"] = ratio
    return parameters


def _cdp_parameters(
    material: Mapping[str, object],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> dict[str, object]:
    parameters: dict[str, object] = {}
    young = _quantity_parameter(
        material,
        ("YoungsModulus", "young_modulus"),
        "Pa",
        PRESSURE,
        label,
        origin,
        bag,
        required=True,
    )
    if young is not None:
        parameters["young_modulus"] = pascal.quantity(young.value)
    poisson = _real_parameter(
        material,
        ("PoissonRatio", "poissons_ratio"),
        label,
        origin,
        bag,
        required=True,
    )
    if poisson is not None:
        parameters["poissons_ratio"] = poisson

    quantity_parameters = (
        (
            "crack_stress",
            ("CrackStress", "crack_stress", "TensileStrength", "Ft", "f_t"),
        ),
        (
            "crush_stress",
            ("CrushStress", "crush_stress", "CompressiveStrength", "Fc", "f_c"),
        ),
        (
            "crack_energy",
            ("CrackEnergy", "crack_energy", "NormalizedCrackEnergy", "Gt", "g_t"),
        ),
        (
            "crush_energy",
            ("CrushEnergy", "crush_energy", "NormalizedCrushEnergy", "Gc", "g_c"),
        ),
    )
    for key, aliases in quantity_parameters:
        value = _quantity_parameter(
            material,
            aliases,
            "Pa",
            PRESSURE,
            label,
            origin,
            bag,
            required=True,
        )
        if value is not None:
            parameters[key] = pascal.quantity(value.value)

    real_parameters = (
        (
            "tension_hardening",
            ("TensionHardening", "tension_hardening", "At", "a_t"),
        ),
        (
            "compression_hardening",
            ("CompressionHardening", "compression_hardening", "Ac", "a_c"),
        ),
        (
            "tension_stiffness_ratio",
            (
                "TensionStiffnessRatio",
                "tension_stiffness_ratio",
                "OneMinusDt",
                "1-d_t",
                "Dt",
                "d_t",
            ),
        ),
        (
            "compression_stiffness_ratio",
            (
                "CompressionStiffnessRatio",
                "compression_stiffness_ratio",
                "OneMinusDc",
                "1-d_c",
                "Dc",
                "d_c",
            ),
        ),
        (
            "dilatancy",
            ("Dilatancy", "dilatancy", "DilatancyParameter", "AlphaP", "alpha_p"),
        ),
        (
            "biaxial_ratio",
            (
                "BiaxialRatio",
                "biaxial_ratio",
                "BiaxialCompressionRatio",
                "Bc",
                "b_c",
            ),
        ),
        (
            "stiffness_recovery",
            (
                "StiffnessRecovery",
                "stiffness_recovery",
                "StiffnessRecoveryFactor",
                "Recovery",
                "recovery",
            ),
        ),
    )
    for key, aliases in real_parameters:
        value = _real_parameter(
            material,
            aliases,
            label,
            origin,
            bag,
            required=True,
        )
        if value is not None:
            parameters[key] = value

    density = _density_parameter(material, label, origin, bag)
    if density is not None:
        parameters["density"] = density
    return parameters


def _has_value(material: Mapping[str, object], keys: Sequence[str]) -> bool:
    pair = _lookup(material, keys)
    return pair is not None and pair[1] not in (None, "")


def _first_present(material: Mapping[str, object], keys: Sequence[str]) -> bool:
    return any(_lookup(material, (key,)) is not None for key in keys)


def _declared_law(
    material: Mapping[str, object],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> str | None:
    pair = _lookup(material, ("MaterialLaw", "ConstitutiveLaw", "SuanPanMaterialLaw"))
    if pair is not None and pair[1] not in (None, ""):
        key, raw = pair
        law = _LAW_ALIASES.get(_normalise_token(raw))
        if law is None:
            bag.error(
                "freecad.material.model",
                f"material {label!r} parameter {key!r} selects unsupported law {raw!r}",
                origin,
            )
        return law
    pair = _lookup(material, ("HyperelasticModel",))
    if pair is not None and pair[1] not in (None, ""):
        key, raw = pair
        law = _LAW_ALIASES.get(_normalise_token(raw))
        if law not in _HYPERELASTIC_LAWS:
            bag.error(
                "freecad.material.model",
                f"material {label!r} parameter {key!r} selects unsupported hyperelastic "
                f"model {raw!r}",
                origin,
            )
            return None
        return law
    elastic = _has_value(material, ("YoungsModulus", "young_modulus"))
    for key in material:
        law = _LAW_ALIASES.get(_normalise_token(key))
        if law in _HYPERELASTIC_LAWS and (not elastic or _has_value(material, (key,))):
            return law
    if any(
        _has_value(material, (key,))
        for key in (
            "CrackStress",
            "crack_stress",
            "TensileStrength",
            "Ft",
            "f_t",
            "CrushStress",
            "crush_stress",
            "CompressiveStrength",
            "Fc",
            "f_c",
            "CrackEnergy",
            "crack_energy",
            "NormalizedCrackEnergy",
            "Gt",
            "g_t",
            "CrushEnergy",
            "crush_energy",
            "NormalizedCrushEnergy",
            "Gc",
            "g_c",
        )
    ):
        return "cdp"
    if _first_present(material, ("C01", "a01")):
        return "mooney_rivlin"
    if _first_present(material, ("C20", "C30", "a20", "a30")):
        return "yeoh"
    return "linear_elastic"


def _constant_list(
    material: Mapping[str, object],
    keys: Sequence[str],
    unit: str,
    dimension: object,
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
    *,
    required: bool,
    inverse: bool = False,
) -> list[Quantity]:
    values: list[Quantity] = []
    missing_seen = False
    for key in keys:
        pair = _lookup(material, (key,))
        if pair is None or pair[1] in (None, ""):
            missing_seen = True
            continue
        if missing_seen:
            bag.error(
                "freecad.material.parameter",
                f"material {label!r} supplies {key!r} while an earlier constant is missing",
                origin,
            )
            return values
        raw = pair[1]
        try:
            number = float(FreeCAD.Units.Quantity(raw).getValueAs(unit))
        except Exception:
            bag.error(
                "freecad.material.parameter",
                f"material {label!r} parameter {key!r} must be a quantity in {unit!r}",
                origin,
            )
            return values
        if inverse:
            if number <= 0.0:
                bag.error(
                    "freecad.material.parameter",
                    f"material {label!r} parameter {key!r} must be positive",
                    origin,
                )
                return values
            values.append(Quantity(1.0 / number, dimension))
        else:
            values.append(Quantity(number, dimension))
    if required and not values:
        bag.error(
            "freecad.material.parameter",
            f"material {label!r} requires at least one of {tuple(keys)!r}",
            origin,
        )
    return values


def _hyperelastic_parameters(
    law: str,
    material: Mapping[str, object],
    label: str,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> dict[str, object]:
    if law == "blatz_ko":
        return _elastic_parameters(material, label, origin, bag, required=True)
    parameters: dict[str, object] = {}
    if law == "mooney_rivlin":
        c10 = _quantity_parameter(
            material, ("C10", "a10"), "Pa", PRESSURE, label, origin, bag, required=True
        )
        c01 = _quantity_parameter(
            material, ("C01", "a01"), "Pa", PRESSURE, label, origin, bag, required=True
        )
        d1 = _quantity_parameter(
            material,
            ("D1",),
            _INVERSE_PRESSURE,
            PRESSURE,
            label,
            origin,
            bag,
            required=True,
        )
        if c10 is not None:
            parameters["a10"] = pascal.quantity(c10.value)
        if c01 is not None:
            parameters["a01"] = pascal.quantity(c01.value)
        if d1 is not None and d1.value > 0.0:
            parameters["bulk_modulus"] = pascal.quantity(2.0 / d1.value)
        elif d1 is not None:
            bag.error(
                "freecad.material.parameter",
                f"material {label!r} parameter 'D1' must be positive",
                origin,
            )
        density = _density_parameter(material, label, origin, bag)
        if density is not None:
            parameters["density"] = density
        return parameters

    a0 = _constant_list(
        material,
        ("C10", "C20", "C30"),
        "Pa",
        PRESSURE,
        label,
        origin,
        bag,
        required=True,
    )
    a1 = _constant_list(
        material,
        ("D1", "D2", "D3"),
        _INVERSE_PRESSURE,
        PRESSURE,
        label,
        origin,
        bag,
        required=True,
        inverse=True,
    )
    if a0:
        parameters["a0"] = tuple(a0)
    if a1:
        parameters["a1"] = tuple(a1)
    density = _density_parameter(material, label, origin, bag)
    if density is not None:
        parameters["density"] = density
    return parameters


_GENERATED_CONSTANT = re.compile(r"^[CD][1-9][0-9]*0$|^[CD][1-9][0-9]*$")


def _managed_material_key(key: str) -> bool:
    """Return whether *key* is a flat material-map entry managed by this adapter."""
    return key in _MANAGED_MATERIAL_KEYS or bool(_GENERATED_CONSTANT.match(key))


_MANAGED_MATERIAL_KEYS = frozenset(
    {
        "MaterialLaw",
        "ConstitutiveLaw",
        "SuanPanMaterialLaw",
        "HyperelasticModel",
        "BlatzKo",
        "MooneyRivlin",
        "Yeoh",
        "CDP",
        "J2",
        "YoungsModulus",
        "young_modulus",
        "PoissonRatio",
        "poissons_ratio",
        "Density",
        "density",
        "YieldStress",
        "yield_stress",
        "HardeningRatio",
        "hardening_ratio",
        "HardeningBeta",
        "Beta",
        "beta",
        "CrackStress",
        "crack_stress",
        "TensileStrength",
        "Ft",
        "f_t",
        "CrushStress",
        "crush_stress",
        "CompressiveStrength",
        "Fc",
        "f_c",
        "CrackEnergy",
        "crack_energy",
        "NormalizedCrackEnergy",
        "Gt",
        "g_t",
        "CrushEnergy",
        "crush_energy",
        "NormalizedCrushEnergy",
        "Gc",
        "g_c",
        "TensionHardening",
        "tension_hardening",
        "At",
        "a_t",
        "CompressionHardening",
        "compression_hardening",
        "Ac",
        "a_c",
        "TensionStiffnessRatio",
        "tension_stiffness_ratio",
        "OneMinusDt",
        "1-d_t",
        "Dt",
        "d_t",
        "CompressionStiffnessRatio",
        "compression_stiffness_ratio",
        "OneMinusDc",
        "1-d_c",
        "Dc",
        "d_c",
        "Dilatancy",
        "dilatancy",
        "DilatancyParameter",
        "AlphaP",
        "alpha_p",
        "BiaxialRatio",
        "biaxial_ratio",
        "BiaxialCompressionRatio",
        "Bc",
        "b_c",
        "StiffnessRecovery",
        "stiffness_recovery",
        "StiffnessRecoveryFactor",
        "Recovery",
        "recovery",
        "C10",
        "C01",
        "C20",
        "C30",
        "C40",
        "D1",
        "D2",
        "D3",
        "D4",
        "a10",
        "a01",
        "a0",
        "a1",
    }
)


def read_material_definition(obj: object) -> tuple[str, dict[str, object]]:
    """Return the catalog material law and SI parameters stored on a FreeCAD object."""
    document = getattr(getattr(obj, "Document", None), "Name", "")
    origin = _origin(str(document), obj)
    bag = DiagnosticBag()
    resolved = _material_law_and_parameters(obj, None, origin, bag)
    if resolved is None:
        return "linear_elastic", {}
    law, parameters = resolved
    parameters.pop("plane_type", None)
    return law, parameters


def _format_pressure(value: Quantity) -> str:
    return f"{_format_float(value.value / 1.0e6)} MPa"


def _format_density(value: Quantity) -> str:
    return f"{_format_float(value.value)} kg/m^3"


def _format_float(value: float) -> str:
    number = float(value)
    if number == 0.0:
        return "0"
    if number.is_integer() and abs(number) < 1.0e16:
        return str(int(number))
    return repr(number)


def _store_quantity(mapping: dict[str, str], key: str, value: object) -> None:
    if isinstance(value, Quantity):
        if value.dimension == PRESSURE:
            mapping[key] = _format_pressure(value)
        elif value.dimension == DENSITY:
            mapping[key] = _format_density(value)
        else:
            mapping[key] = f"{_format_float(value.value)}"
    elif isinstance(value, int | float):
        mapping[key] = _format_float(float(value))


def write_material_definition(
    obj: object,
    law_key: str,
    parameters: Mapping[str, object],
) -> dict[str, str]:
    """Store a catalog material law and SI parameters on *obj*'s ``Material`` map."""
    existing = dict(getattr(obj, "Material", {}) or {})
    updated = {
        str(key): value for key, value in existing.items() if not _managed_material_key(str(key))
    }
    updated["MaterialLaw"] = law_key
    if law_key == "linear_elastic":
        _store_quantity(updated, "YoungsModulus", parameters.get("young_modulus"))
        _store_quantity(updated, "PoissonRatio", parameters.get("poissons_ratio"))
        _store_quantity(updated, "Density", parameters.get("density"))
    elif law_key == "bilinear_j2":
        _store_quantity(updated, "YoungsModulus", parameters.get("young_modulus"))
        _store_quantity(updated, "PoissonRatio", parameters.get("poissons_ratio"))
        _store_quantity(updated, "YieldStress", parameters.get("yield_stress"))
        _store_quantity(updated, "HardeningRatio", parameters.get("hardening_ratio"))
        _store_quantity(updated, "HardeningBeta", parameters.get("beta"))
        _store_quantity(updated, "Density", parameters.get("density"))
    elif law_key == "blatz_ko":
        _store_quantity(updated, "YoungsModulus", parameters.get("young_modulus"))
        _store_quantity(updated, "PoissonRatio", parameters.get("poissons_ratio"))
        _store_quantity(updated, "Density", parameters.get("density"))
    elif law_key == "cdp":
        _store_quantity(updated, "YoungsModulus", parameters.get("young_modulus"))
        _store_quantity(updated, "PoissonRatio", parameters.get("poissons_ratio"))
        for parameter, key in (
            ("crack_stress", "CrackStress"),
            ("crush_stress", "CrushStress"),
            ("crack_energy", "CrackEnergy"),
            ("crush_energy", "CrushEnergy"),
            ("tension_hardening", "TensionHardening"),
            ("compression_hardening", "CompressionHardening"),
            ("tension_stiffness_ratio", "TensionStiffnessRatio"),
            ("compression_stiffness_ratio", "CompressionStiffnessRatio"),
            ("dilatancy", "Dilatancy"),
            ("biaxial_ratio", "BiaxialRatio"),
            ("stiffness_recovery", "StiffnessRecovery"),
        ):
            _store_quantity(updated, key, parameters.get(parameter))
        _store_quantity(updated, "Density", parameters.get("density"))
    elif law_key == "mooney_rivlin":
        _store_quantity(updated, "C10", parameters.get("a10"))
        _store_quantity(updated, "C01", parameters.get("a01"))
        bulk = parameters.get("bulk_modulus")
        if isinstance(bulk, Quantity):
            updated["D1"] = f"{_format_float(2.0 / bulk.value)} 1/Pa"
        _store_quantity(updated, "Density", parameters.get("density"))
    elif law_key == "yeoh":
        constants = parameters.get("a0")
        stiffnesses = parameters.get("a1")
        if isinstance(constants, tuple | list):
            for index, value in enumerate(constants, start=1):
                _store_quantity(updated, f"C{index}0", value)
        if isinstance(stiffnesses, tuple | list):
            for index, value in enumerate(stiffnesses, start=1):
                if isinstance(value, Quantity) and value.value > 0.0:
                    updated[f"D{index}"] = f"{_format_float(1.0 / value.value)} 1/Pa"
        _store_quantity(updated, "Density", parameters.get("density"))
    else:
        raise ValueError(f"unknown material law {law_key!r}")
    # Remove blank optional entries so extraction does not confuse empty strings with data.
    updated = {key: value for key, value in updated.items() if value not in (None, "")}
    obj.Material = updated
    return updated


def _material_law_and_parameters(
    obj: object,
    plane_type: int | None,
    origin: OriginRef,
    bag: DiagnosticBag,
) -> tuple[str, dict[str, object]] | None:
    material: Mapping[str, object] = dict(getattr(obj, "Material", {}) or {})
    label = _material_label(obj, origin.label)
    nonlinear = getattr(obj, "Nonlinear", None)
    if nonlinear is not None and not bool(getattr(nonlinear, "Suppressed", False)):
        law = "bilinear_j2"
        parameters = _bilinear_parameters(material, nonlinear, label, origin, bag)
    else:
        declared = _declared_law(material, label, origin, bag)
        if declared is None:
            return None
        law = declared
        if law == "linear_elastic":
            parameters = _elastic_parameters(material, label, origin, bag, required=True)
        elif law == "bilinear_j2":
            parameters = _bilinear_parameters(material, None, label, origin, bag)
        elif law == "cdp":
            parameters = _cdp_parameters(material, label, origin, bag)
        else:
            parameters = _hyperelastic_parameters(law, material, label, origin, bag)
    if plane_type is not None:
        parameters["plane_type"] = plane_type
    return law, parameters


def extract_materials(
    member: object,
    mesh_cells: Sequence[str],
    document: str,
    plane_type: int | None = None,
) -> tuple[tuple[MaterialAssignment, ...], tuple]:
    """Convert FreeCAD material objects into framework material assignments.

    When *plane_type* is supplied, it records the 2D stress state selected by the analysis model
    space for every extracted material assignment.
    """
    bag = DiagnosticBag()
    entries = list(getattr(member, "mats_linear", ()) or ())
    known_cells = set(mesh_cells)
    assignments: list[MaterialAssignment] = []
    covered: set[str] = set()
    deferred: list[tuple[object, str, dict[str, object]]] = []

    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        resolved = _material_law_and_parameters(obj, plane_type, origin, bag)
        if resolved is None:
            continue
        law, parameters = resolved
        missing = [
            key for key in _REQUIRED_PARAMETERS.get(law, ()) if parameters.get(key) in (None, "")
        ]
        if missing:
            if law == "linear_elastic":
                bag.error(
                    "freecad.material.elastic",
                    f"material {getattr(obj, 'Label', index)!r} has no Young's modulus",
                    origin,
                )
            continue
        if _reference_pairs(obj):
            cells = [
                cell for cell in _element_ids(femobj, "MaterialElements") if cell in known_cells
            ]
            if not cells:
                bag.error(
                    "freecad.material.region",
                    f"material {getattr(obj, 'Label', index)!r} has references but no "
                    "supported elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append((obj, law, parameters))
            continue

        assignment_id = EntityRef("material", f"{getattr(obj, 'Name', index)}", origin)
        assignments.append(
            MaterialAssignment(
                assignment_id,
                law,
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    remaining = sorted(known_cells - covered)
    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.material.ambiguous",
                f"{len(deferred)} materials have empty references; only one may apply to the "
                "remaining region",
            )
        obj, law, parameters = deferred[0]
        origin = _origin(document, obj)
        assignment_id = EntityRef("material", str(getattr(obj, "Name", "material")), origin)
        assignments.append(
            MaterialAssignment(
                assignment_id,
                law,
                parameters,
                tuple(remaining),
                origin,
            )
        )
    elif remaining:
        bag.error(
            "freecad.material.unassigned",
            f"{len(remaining)} elements have no material assignment",
        )

    return tuple(assignments), bag.items


def extract_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    *,
    line_behavior: str = "beam",
) -> tuple[tuple[SectionAssignment, ...], tuple]:
    """Convert FreeCAD shell and line geometry objects into section assignments."""
    bag = DiagnosticBag()
    assignments: list[SectionAssignment] = []
    assignments.extend(_extract_shell_sections(member, mesh_cells, dimension, document, bag))
    assignments.extend(
        _extract_line_sections(member, mesh_cells, dimension, document, line_behavior, bag)
    )
    return tuple(assignments), bag.items


def _extract_shell_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    bag: DiagnosticBag,
) -> list[SectionAssignment]:
    known_cells = set(mesh_cells)
    entries = list(getattr(member, "geos_shellthickness", ()) or ())
    if not entries:
        return []

    assignments: list[SectionAssignment] = []
    covered: set[str] = set()
    deferred: list[object] = []
    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        thickness = metre.quantity(FreeCAD.Units.Quantity(obj.Thickness).getValueAs("m"))
        parameters = {"thickness": thickness}
        if _reference_pairs(obj):
            cells = [cell for cell in _element_ids(femobj, "ShellElements") if cell in known_cells]
            if not cells:
                bag.error(
                    "freecad.section.region",
                    f"section {getattr(obj, 'Label', index)!r} has references but no supported "
                    "elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append(obj)
            continue
        assignment_id = EntityRef("section", str(getattr(obj, "Name", index)), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                "shell_thickness",
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.section.ambiguous",
                f"{len(deferred)} section objects have empty references",
            )
        obj = deferred[0]
        origin = _origin(document, obj)
        thickness = metre.quantity(FreeCAD.Units.Quantity(obj.Thickness).getValueAs("m"))
        assignment_id = EntityRef("section", str(getattr(obj, "Name", "section")), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                "shell_thickness",
                {"thickness": thickness},
                tuple(sorted(known_cells - covered)),
                origin,
            )
        )
    elif dimension == 2 and not assignments:
        bag.warning(
            "freecad.section.none",
            "the 2D analysis has no shell-thickness object; a declared default section "
            "will be used",
        )
    return assignments


def _extract_line_sections(
    member: object,
    mesh_cells: Sequence[str],
    dimension: int,
    document: str,
    line_behavior: str,
    bag: DiagnosticBag,
) -> list[SectionAssignment]:
    entries = list(getattr(member, "geos_beamsection", ()) or ())
    if not entries:
        return []
    known_cells = set(mesh_cells)
    assignments: list[SectionAssignment] = []
    covered: set[str] = set()
    deferred: list[object] = []
    for index, femobj in enumerate(entries, start=1):
        obj = femobj.get("Object")
        if obj is None:
            continue
        origin = _origin(document, obj)
        resolved = _line_section_parameters(obj, dimension, line_behavior, bag, origin)
        if resolved is None:
            continue
        section_key, parameters = resolved
        if _reference_pairs(obj):
            cells = [cell for cell in _element_ids(femobj, "BeamElements") if cell in known_cells]
            if not cells:
                bag.error(
                    "freecad.section.region",
                    f"section {getattr(obj, 'Label', index)!r} has references but no supported "
                    "line elements resolved",
                    origin,
                )
                continue
        else:
            deferred.append(obj)
            continue
        assignment_id = EntityRef("section", str(getattr(obj, "Name", index)), origin)
        assignments.append(
            SectionAssignment(
                assignment_id,
                section_key,
                parameters,
                tuple(sorted(set(cells))),
                origin,
            )
        )
        covered.update(cells)

    if deferred:
        if len(deferred) > 1:
            bag.error(
                "freecad.section.ambiguous",
                f"{len(deferred)} line-section objects have empty references",
            )
        obj = deferred[0]
        origin = _origin(document, obj)
        resolved = _line_section_parameters(obj, dimension, line_behavior, bag, origin)
        if resolved is not None:
            section_key, parameters = resolved
            assignment_id = EntityRef("section", str(getattr(obj, "Name", "section")), origin)
            assignments.append(
                SectionAssignment(
                    assignment_id,
                    section_key,
                    parameters,
                    tuple(sorted(known_cells - covered)),
                    origin,
                )
            )
    return assignments


def _length_metres(obj: object, attribute: str) -> float:
    return float(FreeCAD.Units.Quantity(getattr(obj, attribute)).getValueAs("m"))


def _line_section_parameters(
    obj: object,
    dimension: int,
    line_behavior: str,
    bag: DiagnosticBag,
    origin: OriginRef,
) -> tuple[str, dict[str, object]] | None:
    if line_behavior == "truss":
        area = float(FreeCAD.Units.Quantity(obj.TrussArea).getValueAs("m^2"))
        if area <= 0.0:
            bag.error(
                "freecad.section.area",
                f"truss section {getattr(obj, 'Label', '')!r} has no positive area",
                origin,
            )
            return None
        return "truss_area", {"area": square_metre.quantity(area)}

    section_type = str(getattr(obj, "SectionType", "Rectangular"))
    suffix = "2d" if dimension == 2 else "3d"
    if section_type == "Rectangular":
        width = _length_metres(obj, "RectWidth")
        height = _length_metres(obj, "RectHeight")
        if width <= 0.0 or height <= 0.0:
            bag.error(
                "freecad.section.dimensions",
                f"rectangular section {getattr(obj, 'Label', '')!r} needs positive width and "
                "height",
                origin,
            )
            return None
        return f"rectangle_{suffix}", {
            "width": metre.quantity(width),
            "height": metre.quantity(height),
        }
    if section_type == "Circular":
        radius = 0.5 * _length_metres(obj, "CircDiameter")
        if radius <= 0.0:
            bag.error(
                "freecad.section.dimensions",
                f"circular section {getattr(obj, 'Label', '')!r} needs a positive diameter",
                origin,
            )
            return None
        return f"circle_{suffix}", {"radius": metre.quantity(radius)}
    bag.error(
        "freecad.section.type",
        f"section {getattr(obj, 'Label', '')!r} uses unsupported type {section_type!r}; "
        "only Rectangular and Circular line sections are supported",
        origin,
    )
    return None


def extract_orientations(
    member: object,
    mesh: object,
    dimension: int,
    document: str,
    *,
    line_behavior: str = "beam",
) -> tuple[tuple[OrientationAssignment, ...], tuple]:
    """Build per-direction beam orientations from FreeCAD rotation objects."""
    bag = DiagnosticBag()
    if line_behavior != "beam" or dimension != 3:
        return (), bag.items
    line_cells = [cell for cell in mesh.cells if cell.topology_key == "line2"]
    if not line_cells:
        return (), bag.items

    entries = list(getattr(member, "geos_beamrotation", ()) or ())
    default_angle = 0.0
    rotation_object = None
    axis_map: dict[tuple[float, float, float], tuple[float, float, float]] = {}
    if entries:
        if len(entries) > 1:
            bag.error(
                "freecad.orientation.multiple",
                "multiple beam-rotation objects are not supported; use a single rotation object",
            )
        rotation_object = entries[0].get("Object")
        if rotation_object is not None:
            default_angle = float(
                FreeCAD.Units.Quantity(rotation_object.Rotation).getValueAs("deg")
            )
        for entry in entries:
            for rotation in entry.get("FEMRotations1D", ()) or ():
                direction = rotation.get("direction")
                axis = rotation.get("beam_axis_m")
                if direction is None or axis is None:
                    continue
                key = _direction_key(
                    Vector3(float(direction.x), float(direction.y), float(direction.z))
                )
                axis_map[key] = (float(axis.x), float(axis.y), float(axis.z))

    coordinates = {node.key: Vector3(*node.coordinates) for node in mesh.nodes}
    groups: dict[tuple[float, float, float], list[str]] = {}
    for cell in line_cells:
        start = coordinates.get(cell.node_ids[0])
        end = coordinates.get(cell.node_ids[1])
        if start is None or end is None:
            continue
        direction = end - start
        if direction.norm() == 0.0:
            bag.error(
                "freecad.orientation.edge",
                f"line element {cell.key!r} has zero length",
                cell.origin,
            )
            continue
        main_axis = axis_map.get(_direction_key(direction))
        if main_axis is None:
            main_axis = _main_axis(direction, default_angle)
        reference = direction.cross(Vector3(*main_axis))
        if reference.norm() == 0.0:
            bag.error(
                "freecad.orientation.edge",
                f"line element {cell.key!r} has no stable orientation",
                cell.origin,
            )
            continue
        reference = reference / reference.norm()
        vector = (reference.x, reference.y, reference.z)
        groups.setdefault(vector, []).append(cell.key)

    assignments: list[OrientationAssignment] = []
    for index, vector in enumerate(sorted(groups), start=1):
        cell_keys = groups[vector]
        origin = _origin(document, rotation_object) if rotation_object else line_cells[0].origin
        assignments.append(
            OrientationAssignment(
                EntityRef("orientation", f"rotation{index}", origin),
                "beam_3d",
                vector,
                tuple(sorted(cell_keys)),
                origin,
            )
        )
    return tuple(assignments), bag.items


def _direction_key(vector: Vector3) -> tuple[float, float, float]:
    normalized = vector / vector.norm()
    return (
        round(normalized.x, 9),
        round(normalized.y, 9),
        round(normalized.z, 9),
    )


def _main_axis(direction: Vector3, angle_degrees: float) -> tuple[float, float, float]:
    """Return FreeCAD's beam main-axis vector for an edge direction and rotation angle."""
    axis = direction / direction.norm()
    if axis.z == 0.0:
        normal = Vector3(0.0, 0.0, -1.0)
    elif axis.x == 0.0 and axis.y == 0.0:
        normal = Vector3(-1.0, 0.0, 0.0)
    else:
        normal = Vector3(axis.x, axis.y, -(axis.x * axis.x + axis.y * axis.y) / axis.z)
    sign = -1.0 if axis.z > 0.0 else 1.0
    normal = normal * sign
    normal = normal / normal.norm()
    angle = math.radians(angle_degrees + 90.0)
    rotated = normal * math.cos(angle) + axis.cross(normal) * math.sin(angle)
    return (
        rotated.x if abs(rotated.x) > 1e-15 else 0.0,
        rotated.y if abs(rotated.y) > 1e-15 else 0.0,
        rotated.z if abs(rotated.z) > 1e-15 else 0.0,
    )
