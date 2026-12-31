"""Output-variable declarations and recovery metadata."""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.units import DIMENSIONLESS, LENGTH, PRESSURE, Dimension

__all__ = [
    "ADAPTIVE_GROUPING_OUTPUTS",
    "OUTPUT_DEFINITIONS",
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
    dimension: Dimension
    frame: str
    recovery: str
    supported_kinematics: tuple[str, ...]
    strategy: str
    grouping: str
    adaptive_grouping: bool = False
    description: str = ""
    requires_continuity: bool = False
    material_laws: tuple[str, ...] = ()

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
            "dimension": str(self.dimension),
            "recovery": self.recovery,
            "requires_continuity": self.requires_continuity,
        }

    @property
    def component_count(self) -> int:
        """Return the number of semantic components."""
        return len(self.components)


def _scalar(
    token: str,
    description: str,
    dimension: Dimension = DIMENSIONLESS,
    laws: tuple[str, ...] = (),
) -> OutputDefinition:
    # suanPan pads even scalar point arrays to six components.
    return OutputDefinition(
        key=token,
        solver_token=token,
        vtk_array_name=token,
        association="PointData",
        storage_components=6,
        components=(token,),
        source_component_indices=(0,),
        dimension=dimension,
        frame="global",
        recovery="point_direct",
        supported_kinematics=("membrane", "solid"),
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        adaptive_grouping=True,
        requires_continuity=True,
        description=description,
        material_laws=laws,
    )


_SCALARS = (
    _scalar("DT", "Tensile damage (CDP)", laws=("cdp",)),
    _scalar("DC", "Compressive damage (CDP)", laws=("cdp",)),
    _scalar("PEEQ", "Equivalent plastic strain (J2, CDP)", laws=("bilinear_j2", "cdp")),
    _scalar("EEQ", "Equivalent total strain"),
    _scalar("EEEQ", "Equivalent elastic strain", laws=("linear_elastic", "bilinear_j2", "cdp")),
    _scalar("MISES", "Von Mises stress", PRESSURE),
    _scalar("HYDRO", "Mean normal stress", PRESSURE),
)
SCALAR_OUTPUTS = tuple(field.key for field in _SCALARS)


OUTPUT_DEFINITIONS: dict[str, OutputDefinition] = {
    "U": OutputDefinition(
        key="U",
        solver_token="U",
        vtk_array_name="U",
        association="PointData",
        storage_components=6,
        components=("UX", "UY", "UZ"),
        source_component_indices=(0, 1, 2),
        dimension=LENGTH,
        frame="global",
        recovery="point_direct",
        supported_kinematics=("line", "membrane", "solid", "shell"),
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        description="Nodal displacement",
        requires_continuity=True,
    ),
    "S": OutputDefinition(
        key="S",
        solver_token="S",
        vtk_array_name="S",
        association="PointData",
        storage_components=6,
        components=("SXX", "SYY", "SZZ", "SXY", "SXZ", "SYZ"),
        source_component_indices=(0, 1, 2, 3, 5, 4),
        dimension=PRESSURE,
        frame="global",
        recovery="point_reorder",
        supported_kinematics=("line", "membrane", "solid", "shell"),
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        adaptive_grouping=True,
        description="Nodal stress in FreeCAD component order",
    ),
    "E": OutputDefinition(
        key="E",
        solver_token="E",
        vtk_array_name="E",
        association="PointData",
        storage_components=6,
        components=("EXX", "EYY", "EZZ", "EXY", "EXZ", "EYZ"),
        source_component_indices=(0, 1, 2, 3, 5, 4),
        dimension=DIMENSIONLESS,
        frame="global",
        recovery="point_reorder",
        supported_kinematics=("line", "membrane", "solid", "shell"),
        strategy=OutputStrategyKey.FINAL_SNAPSHOT,
        grouping=OutputGrouping.SHARED,
        adaptive_grouping=True,
        description="Nodal strain in FreeCAD component order",
    ),
    **{field.key: field for field in _SCALARS},
}

# Outputs whose continuity must be preserved across material or formulation boundaries.
ADAPTIVE_GROUPING_OUTPUTS: tuple[str, ...] = ("S", "E", *SCALAR_OUTPUTS)
