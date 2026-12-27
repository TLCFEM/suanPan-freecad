"""suanPan FreeCAD module GUI initialisation."""

__title__ = "suanPan FEM module GUI"
__author__ = "TLCFEM"
__url__ = "https://github.com/TLCFEM/suanPan"

import FreeCAD
import FreeCADGui

from suanpan_fem.gui.workbench import SuanPanWorkbench

FreeCADGui.addWorkbench(SuanPanWorkbench())
