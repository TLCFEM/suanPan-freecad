"""suanPan workbench registration."""

from __future__ import annotations

from pathlib import Path

import FreeCADGui
from FreeCADGui import Workbench

from . import commands

__all__ = ["ICON", "SuanPanWorkbench"]

ICON = str(Path(__file__).resolve().parents[1] / "resources" / "icons" / "suanpan.svg")


class SuanPanWorkbench(Workbench):
    """The suanPan analysis workbench."""

    Icon = ICON
    MenuText = "suanPan"
    ToolTip = "suanPan finite-element analysis"

    def Initialize(self) -> None:
        """Register commands, toolbar, menu, and the preference page."""
        commands.register()
        self.appendToolbar("suanPan", list(commands.COMMANDS))
        self.appendMenu("suanPan", list(commands.COMMANDS))

        from .preferences import DlgSettingsSuanPan

        FreeCADGui.addPreferencePage(DlgSettingsSuanPan, "suanPan")

    def Activated(self) -> None:
        """Nothing needs to happen when the workbench becomes active."""

    def Deactivated(self) -> None:
        """Nothing needs to happen when the workbench is left."""
