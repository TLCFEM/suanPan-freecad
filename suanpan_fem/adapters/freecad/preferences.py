"""FreeCAD preference storage for the suanPan backend."""

from __future__ import annotations

__all__ = ["executable_preference", "set_executable_preference"]

_PARAMETER_GROUP = "User parameter:BaseApp/Preferences/Mod/SuanPan"


def _group() -> object:
    import FreeCAD

    return FreeCAD.ParamGet(_PARAMETER_GROUP)


def executable_preference() -> str | None:
    """Return the configured suanPan executable path, when one is stored."""
    value = str(_group().GetString("Executable", "")).strip()
    return value or None


def set_executable_preference(path: str) -> None:
    """Store the suanPan executable path used when a solver object has none."""
    _group().SetString("Executable", path.strip())
