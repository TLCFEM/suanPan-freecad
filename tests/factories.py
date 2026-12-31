"""Shared builders for framework tests."""

from __future__ import annotations

from suanpan_fem.framework.identity import EntityRef, OriginRef
from suanpan_fem.framework.model import (
    AnalysisSettings,
    CellRecord,
    DocumentIdentity,
    DocumentSnapshot,
    DofValue,
    FormulationAssignment,
    LoadCondition,
    MaterialAssignment,
    MeshSnapshot,
    NodalLoad,
    NodeRecord,
    OrientationAssignment,
    OutputRequest,
    SectionAssignment,
    SolverPreferences,
    SupportCondition,
    SurfaceLoad,
    Vector3,
)
from suanpan_fem.framework.units import megapascal, millimetre, square_millimetre

ORIGIN = OriginRef("doc", 1, "Test", "Part::Feature", None)


def ref(kind: str, key: str) -> EntityRef:
    """Build an entity reference with a stable test origin."""
    return EntityRef(kind, key, ORIGIN)


def hexa8_snapshot(
    *,
    outputs: tuple[str, ...] = ("U", "S"),
    with_support: bool = True,
    with_loads: bool = True,
    material_cells: tuple[str, ...] = ("1",),
) -> DocumentSnapshot:
    """Build a single-hexahedron solid snapshot in SI units."""
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
    }
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cells = (
        CellRecord(
            ref("cell", "1"),
            "hexa8",
            1,
            ("1", "2", "3", "4", "5", "6", "7", "8"),
            ORIGIN,
        ),
    )
    mesh = MeshSnapshot("mesh", 3, nodes, cells)
    material = MaterialAssignment(
        ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
        },
        material_cells,
        ORIGIN,
    )
    dofs = tuple(DofValue(dof, 0.0) for dof in ("UX", "UY", "UZ"))
    supports = (
        (
            SupportCondition(
                ref("support", "fix"),
                "dirichlet",
                ("1", "4", "5", "8"),
                dofs,
                ORIGIN,
                ("UX", "UY", "UZ"),
            ),
        )
        if with_support
        else ()
    )
    loads = (
        (
            LoadCondition(
                ref("load", "1"),
                "nodal_force",
                (
                    NodalLoad("2", Vector3(0.0, 0.0, -1000.0), ORIGIN),
                    NodalLoad("3", Vector3(0.0, 0.0, -1000.0), ORIGIN),
                ),
                ORIGIN,
            ),
        )
        if with_loads
        else ()
    )
    analysis = AnalysisSettings(
        "linear_static",
        tuple(OutputRequest(key) for key in outputs),
        3,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Document", "26.3"),
        mesh,
        (),
        (material,),
        (),
        supports,
        loads,
        analysis,
        SolverPreferences("suanPan"),
    )


def quad4_snapshot(
    *,
    outputs: tuple[str, ...] = ("U", "S"),
    with_section: bool = True,
    plane_type: int | None = 0,
) -> DocumentSnapshot:
    """Build a single-quad membrane snapshot with an explicit thickness section."""
    coordinates = {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
    }
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cells = (CellRecord(ref("cell", "1"), "quad4", 1, ("1", "2", "3", "4"), ORIGIN),)
    mesh = MeshSnapshot("mesh", 2, nodes, cells)
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(210_000.0),
        "poissons_ratio": 0.3,
    }
    if plane_type is not None:
        parameters["plane_type"] = plane_type
    material = MaterialAssignment(
        ref("material", "1"),
        "linear_elastic",
        parameters,
        ("1",),
        ORIGIN,
    )
    sections = (
        (
            SectionAssignment(
                ref("section", "1"),
                "shell_thickness",
                {"thickness": millimetre.quantity(2.0)},
                ("1",),
                ORIGIN,
            ),
        )
        if with_section
        else ()
    )
    dofs = tuple(DofValue(dof, 0.0) for dof in ("UX", "UY"))
    supports = (
        SupportCondition(
            ref("support", "fix"),
            "dirichlet",
            ("1", "2"),
            dofs,
            ORIGIN,
            ("UX", "UY"),
        ),
    )
    loads = (
        LoadCondition(
            ref("load", "1"),
            "nodal_force",
            (NodalLoad("3", Vector3(1000.0, 0.0, 0.0), ORIGIN),),
            ORIGIN,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        tuple(OutputRequest(key) for key in outputs),
        2,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Document", "26.3"),
        mesh,
        (),
        (material,),
        sections,
        supports,
        loads,
        analysis,
        SolverPreferences("suanPan"),
    )


def line_snapshot(
    *,
    behavior: str = "beam",
    analysis_dimension: int = 3,
    section_key: str | None = None,
    formulation_key: str | None = None,
    outputs: tuple[str, ...] = ("U", "S", "E"),
    nlgeom: bool = False,
    with_orientation: bool = True,
) -> DocumentSnapshot:
    """Build a single two-node line snapshot for trusses or beams."""
    coordinates = {"1": (0.0, 0.0, 0.0), "2": (1.0, 0.0, 0.0)}
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cell = CellRecord(ref("cell", "1"), "line2", 1, ("1", "2"), ORIGIN)
    mesh = MeshSnapshot("mesh", analysis_dimension, nodes, (cell,))
    material = MaterialAssignment(
        ref("material", "1"),
        "linear_elastic",
        {
            "young_modulus": megapascal.quantity(210_000.0),
            "poissons_ratio": 0.3,
        },
        ("1",),
        ORIGIN,
    )
    if section_key is None:
        if behavior == "truss":
            section_key = "truss_area"
        else:
            section_key = "rectangle_2d" if analysis_dimension == 2 else "rectangle_3d"
    if section_key == "truss_area":
        parameters: dict[str, object] = {"area": square_millimetre.quantity(100.0)}
        active_dofs = ("UX", "UY") if analysis_dimension == 2 else ("UX", "UY", "UZ")
    else:
        parameters = {
            "width": millimetre.quantity(20.0),
            "height": millimetre.quantity(30.0),
        }
        active_dofs = (
            ("UX", "UY", "ROTZ")
            if analysis_dimension == 2
            else ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
        )
    sections = (SectionAssignment(ref("section", "1"), section_key, parameters, ("1",), ORIGIN),)
    orientations = (
        (
            OrientationAssignment(
                ref("orientation", "1"),
                "beam_3d",
                (0.0, 0.0, 1.0),
                ("1",),
                ORIGIN,
            ),
        )
        if with_orientation and behavior == "beam" and analysis_dimension == 3
        else ()
    )
    formulations = (
        (
            FormulationAssignment(
                ref("formulation", "1"),
                formulation_key,
                ("1",),
                ORIGIN,
            ),
        )
        if formulation_key is not None
        else ()
    )
    supports = (
        SupportCondition(
            ref("support", "fix"),
            "dirichlet",
            ("1",),
            tuple(DofValue(dof, 0.0) for dof in active_dofs),
            ORIGIN,
            active_dofs,
        ),
    )
    loads = (
        LoadCondition(
            ref("load", "1"),
            "nodal_force",
            (NodalLoad("2", Vector3(1000.0, 0.0, 0.0), ORIGIN),),
            ORIGIN,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        tuple(OutputRequest(key) for key in outputs),
        analysis_dimension,
        nlgeom=nlgeom,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Document", "26.3"),
        mesh,
        formulations,
        (material,),
        sections,
        supports,
        loads,
        analysis,
        SolverPreferences("suanPan"),
        orientations=orientations,
    )


def surface_load_condition(
    cell_id: str, node_ids: tuple[str, ...], pressure: float
) -> LoadCondition:
    """Build a load condition containing a single surface pressure."""
    return LoadCondition(
        ref("load", "pressure"),
        "surface_pressure",
        (),
        ORIGIN,
        (SurfaceLoad(cell_id, node_ids, pressure, ORIGIN),),
    )


TOPOLOGY_COORDINATES: dict[str, dict[str, tuple[float, float, float]]] = {
    "tria3": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (0.0, 1.0, 0.0),
    },
    "tria6": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (0.0, 1.0, 0.0),
        "4": (0.5, 0.0, 0.0),
        "5": (0.5, 0.5, 0.0),
        "6": (0.0, 0.5, 0.0),
    },
    "quad4": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
    },
    "quad8": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.5, 0.0, 0.0),
        "6": (1.0, 0.5, 0.0),
        "7": (0.5, 1.0, 0.0),
        "8": (0.0, 0.5, 0.0),
    },
    "tetra4": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (0.0, 1.0, 0.0),
        "4": (0.0, 0.0, 1.0),
    },
    "hexa8": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
    },
    "hexa20": {
        "1": (0.0, 0.0, 0.0),
        "2": (1.0, 0.0, 0.0),
        "3": (1.0, 1.0, 0.0),
        "4": (0.0, 1.0, 0.0),
        "5": (0.0, 0.0, 1.0),
        "6": (1.0, 0.0, 1.0),
        "7": (1.0, 1.0, 1.0),
        "8": (0.0, 1.0, 1.0),
        "9": (0.5, 0.0, 0.0),
        "10": (1.0, 0.5, 0.0),
        "11": (0.5, 1.0, 0.0),
        "12": (0.0, 0.5, 0.0),
        "13": (0.5, 0.0, 1.0),
        "14": (1.0, 0.5, 1.0),
        "15": (0.5, 1.0, 1.0),
        "16": (0.0, 0.5, 1.0),
        "17": (0.0, 0.0, 0.5),
        "18": (1.0, 0.0, 0.5),
        "19": (1.0, 1.0, 0.5),
        "20": (0.0, 1.0, 0.5),
    },
}


def element_snapshot(
    topology_key: str,
    *,
    analysis_dimension: int | None = None,
    formulation_key: str | None = None,
    outputs: tuple[str, ...] = ("U", "S", "E"),
    nlgeom: bool = False,
    plane_type: int | None = None,
) -> DocumentSnapshot:
    """Build a single-element snapshot for any catalog topology."""
    coordinates = TOPOLOGY_COORDINATES[topology_key]
    mesh_dimension = 3 if topology_key in {"tetra4", "hexa8", "hexa20"} else 2
    dimension = mesh_dimension if analysis_dimension is None else analysis_dimension
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cell = CellRecord(
        ref("cell", "1"),
        topology_key,
        1,
        tuple(coordinates),
        ORIGIN,
    )
    mesh = MeshSnapshot("mesh", mesh_dimension, nodes, (cell,))
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(210_000.0),
        "poissons_ratio": 0.3,
    }
    if plane_type is not None:
        parameters["plane_type"] = plane_type
    material = MaterialAssignment(
        ref("material", "1"),
        "linear_elastic",
        parameters,
        ("1",),
        ORIGIN,
    )
    sections = (
        (
            SectionAssignment(
                ref("section", "1"),
                "shell_thickness",
                {"thickness": millimetre.quantity(10.0)},
                ("1",),
                ORIGIN,
            ),
        )
        if mesh_dimension == 2
        else ()
    )
    formulations = (
        (
            FormulationAssignment(
                ref("formulation", "1"),
                formulation_key,
                ("1",),
                ORIGIN,
            ),
        )
        if formulation_key is not None
        else ()
    )
    analysis = AnalysisSettings(
        "linear_static",
        tuple(OutputRequest(key) for key in outputs),
        dimension,
        nlgeom=nlgeom,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Document", "26.3"),
        mesh,
        formulations,
        (material,),
        sections,
        (),
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


def cdp_parameters(**overrides: object) -> dict[str, object]:
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(32_800.0),
        "poissons_ratio": 0.2,
        "crack_stress": megapascal.quantity(3.0),
        "crush_stress": megapascal.quantity(38.4),
        "crack_energy": megapascal.quantity(8.0e-3),
        "crush_energy": megapascal.quantity(0.8),
        "tension_hardening": 0.5,
        "compression_hardening": 4.0,
        "tension_stiffness_ratio": 0.6,
        "compression_stiffness_ratio": 0.9,
        "dilatancy": 0.2,
        "biaxial_ratio": 1.16,
        "stiffness_recovery": 0.2,
    }
    parameters.update(overrides)
    return parameters
