"""FreeCAD object provenance for snapshot records and diagnostics."""

from ...framework.identity import OriginRef


def object_origin(document: str, obj: object, subelement: str | None = None) -> OriginRef:
    """Capture stable object metadata without retaining a host reference."""
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
        subelement=subelement,
    )
