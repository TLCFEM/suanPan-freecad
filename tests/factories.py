"""Shared builders for framework tests."""

from __future__ import annotations

from suanpan_fem.framework.identity import EntityRef, OriginRef
from suanpan_fem.framework.model import (
    AnalysisSettings,
    CellRecord,
    DocumentIdentity,
    DocumentSnapshot,
    DofValue,
    LoadCondition,
    MaterialAssignment,
    MeshSnapshot,
    NodalLoad,
    NodeRecord,
    OutputRequest,
    SectionAssignment,
    SolverPreferences,
    SupportCondition,
    SurfaceLoad,
    Vector3,
)
from suanpan_fem.framework.units import megapascal, millimetre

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
                "fixed",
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
            "fixed",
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
