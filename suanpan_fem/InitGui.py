"""suanPan FreeCAD module GUI initialisation."""

__title__ = "suanPan FEM module GUI"
__author__ = "TLCFEM"
__url__ = "https://github.com/TLCFEM/suanPan"

import sys
from pathlib import Path

import FreeCADGui

# Support linking this package directory directly into FreeCAD's Mod folder.
for _entry in sys.path:
    _candidate = Path(_entry)
    if _candidate.name == "suanpan_fem" and (_candidate / "__init__.py").is_file():
        _parent = str(_candidate.parent)
        if _parent not in sys.path:
            sys.path.insert(0, _parent)
        break

from suanpan_fem.gui.workbench import SuanPanWorkbench  # noqa: E402

FreeCADGui.addWorkbench(SuanPanWorkbench())
