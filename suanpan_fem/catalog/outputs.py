"""Output-variable declarations and recovery metadata."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..framework.units import DIMENSIONLESS, LENGTH, PRESSURE, TIME, Dimension

__all__ = [
    "ADAPTIVE_GROUPING_OUTPUTS",
    "DYNAMIC_OUTPUTS",
    "MATERIAL_OUTPUTS",
    "OUTPUT_DEFINITIONS",
    "OUTPUT_GROUPS",
    "SCALAR_OUTPUTS",
    "OutputDefinition",
    "OutputGrouping",
    "OutputStrategyKey",
]


class OutputStrategyKey:
    """String constants for declared output strategies."""

    FINAL_SNAPSHOT = "final_snapshot"
    HISTORY = "history"


class OutputGrouping:
    """String constants for exporter grouping policies."""

    SHARED = "shared"
    ELEMENT = "element"
    MATERIAL = "material"
    SECTION = "section"


@dataclass(frozen=True, slots=True)
class OutputDefinition:
    """A logical result field and its suanPan/VTK export contract."""

    key: str
    solver_token: str
    vtk_array_name: str
    association: str
    storage_components: int
    components: tuple[str, ...]
    source_component_indices: tuple[int, ...]
    dimension: Dimension | None
    frame: str
    recovery: str
    supported_kinematics: tuple[str, ...]
    strategy: str
    grouping: str
    adaptive_grouping: bool = False
    description: str = ""
    requires_continuity: bool = False
    material_laws: tuple[str, ...] = ()
    analysis_kinds: tuple[str, ...] = ()
    component_units: tuple[str, ...] = ()

    def result_contract(self) -> dict[str, object]:
        """Describe the stored and recovered components shared by export and import."""
        return {
            "key": self.key,
            "solver_token": self.solver_token,
            "vtk_array_name": self.vtk_array_name,
            "association": self.association,
            "components": list(self.components),
            "storage_components": self.storage_components,
            "source_component_indices": list(self.source_component_indices),
            "frame": self.frame,
            "dimension": str(self.dimension) if self.dimension is not None else "mixed",
            **({"component_units": list(self.component_units)} if self.component_units else {}),
            "recovery": self.recovery,
            "requires_continuity": self.requires_continuity,
        }

    @property
    def component_count(self) -> int:
        """Return the number of semantic components."""
        return len(self.components)


_ALL = ("line", "membrane", "solid", "shell")
_CONTINUUM = ("membrane", "solid")
_PLASTIC = ("bilinear_j2", "cdp")
_ELASTIC = ("linear_elastic", *_PLASTIC)


def _motion(token: str, description: str, dimension: Dimension) -> OutputDefinition:
    return OutputDefinition(
        key=token,
        solver_token=token,
        vtk_array_name=token,
        association="PointData",
        storage_components=6,
        components=tuple(token + axis for axis in "XYZ"),
        source_component_indices=(0, 1, 2),
        dimension=dimension,
        frame="global",
        recovery="point_direct",
        supported_kinematics=_ALL,
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        description=description,
        requires_continuity=True,
        analysis_kinds=() if token == "U" else ("dynamic",),
    )


def _material(
    token: str,
    description: str,
    dimension: Dimension = DIMENSIONLESS,
    *,
    laws: tuple[str, ...] = (),
    principal: bool = False,
    tensor: bool = False,
) -> OutputDefinition:
    # suanPan pads all point arrays to six components. Principal values are
    # eigenvalues in ascending order, not Cartesian vector components.
    if tensor:
        suffixes = ("XX", "YY", "ZZ", "XY", "XZ", "YZ")
        indices = (0, 1, 2, 3, 5, 4)
    elif principal:
        suffixes = ("1", "2", "3")
        indices = (0, 1, 2)
    else:
        suffixes = ("",)
        indices = (0,)
    native = token in ("S", "E")
    return OutputDefinition(
        key=token,
        solver_token=token,
        vtk_array_name=token,
        association="PointData",
        storage_components=6,
        components=tuple(token + suffix for suffix in suffixes),
        source_component_indices=indices,
        dimension=dimension,
        frame="principal" if principal else "global",
        recovery="point_reorder" if tensor else "point_direct",
        supported_kinematics=_ALL if native else _CONTINUUM,
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        adaptive_grouping=True,
        requires_continuity=not native,
        description=description,
        material_laws=laws,
    )


OUTPUT_GROUPS = {
    "Motion": (
        _motion("U", "Nodal displacement", LENGTH),
        _motion("V", "Nodal velocity (dynamic)", LENGTH / TIME),
        _motion("A", "Nodal acceleration (dynamic)", LENGTH / TIME**2),
    ),
    "Stress": (
        _material("S", "Stress tensor or local member forces/stress", PRESSURE, tensor=True),
        _material("SP", "Principal stresses", PRESSURE, principal=True),
        _material("MISES", "Von Mises stress", PRESSURE),
        _material("HYDRO", "Mean normal stress", PRESSURE),
    ),
    "Total strain": (
        _material("E", "Total strain tensor or local member deformation", tensor=True),
        _material("EP", "Principal total strains", principal=True),
        _material("EEQ", "Equivalent total strain"),
    ),
    "Elastic strain": (
        _material("EE", "Elastic strain tensor", tensor=True, laws=_ELASTIC),
        _material("EEP", "Principal elastic strains", principal=True, laws=_ELASTIC),
        _material("EEEQ", "Equivalent elastic strain", laws=_ELASTIC),
    ),
    "Plasticity": (
        _material("PE", "Plastic strain tensor", tensor=True, laws=_PLASTIC),
        _material("PEP", "Principal plastic strains", principal=True, laws=_PLASTIC),
        _material("PEEQ", "Equivalent plastic strain", laws=_PLASTIC),
        _material("YF", "Yield flag (nonzero material history)", laws=_PLASTIC),
    ),
    "Damage": (
        _material("DT", "Tensile damage (CDP)", laws=("cdp",)),
        _material("DC", "Compressive damage (CDP)", laws=("cdp",)),
    ),
}

OUTPUT_DEFINITIONS = {field.key: field for group in OUTPUT_GROUPS.values() for field in group}
DYNAMIC_OUTPUTS = tuple(
    key for key, field in OUTPUT_DEFINITIONS.items() if "dynamic" in field.analysis_kinds
)
MATERIAL_OUTPUTS = tuple(
    key for key, field in OUTPUT_DEFINITIONS.items() if field.supported_kinematics == _CONTINUUM
)
SCALAR_OUTPUTS = tuple(
    key for key, field in OUTPUT_DEFINITIONS.items() if field.component_count == 1
)
ADAPTIVE_GROUPING_OUTPUTS = tuple(
    key for key, field in OUTPUT_DEFINITIONS.items() if field.adaptive_grouping
)


def local_outputs(family: str, dimension: int) -> dict[str, OutputDefinition]:
    """Keep local material and section records separate at shared nodes."""
    if family == "shell":
        components = {
            key: (OUTPUT_DEFINITIONS[key].components, (unit,) * 6)
            for key, unit in (("S", "Pa"), ("E", "1"))
        }
    elif family == "beam":
        # Section::record returns resistance and deformation, in B21/B31 section order.
        components = {
            "S": (
                ("AxialForce", "MomentZ", "MomentY")[:dimension],
                ("N", "N m", "N m")[:dimension],
            ),
            "E": (
                ("AxialStrain", "CurvatureZ", "CurvatureY")[:dimension],
                ("1", "1/m", "1/m")[:dimension],
            ),
        }
    elif family == "truss":
        components = {"S": (("AxialStress",), ("Pa",)), "E": (("AxialStrain",), ("1",))}
    else:
        raise ValueError(f"unknown local output family {family!r}")
    return {
        key: replace(
            OUTPUT_DEFINITIONS[key],
            components=names,
            source_component_indices=OUTPUT_DEFINITIONS[key].source_component_indices[: len(names)],
            dimension=None if family == "beam" else OUTPUT_DEFINITIONS[key].dimension,
            component_units=units,
            grouping=OutputGrouping.ELEMENT,
            adaptive_grouping=False,
            frame="shell" if family == "shell" else "member",
            recovery="element_node",
            supported_kinematics=(family,),
            description=", ".join(names),
        )
        for key, (names, units) in components.items()
    }
