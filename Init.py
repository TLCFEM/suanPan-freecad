"""suanPan FreeCAD module application initialisation."""

__title__ = "suanPan FEM module"
__author__ = "TLCFEM"
__url__ = "https://github.com/TLCFEM/suanPan"

import FreeCAD

# Load the package during startup so document restore can import its persisted
# proxy classes even when this addon directory is a symbolic link.
import suanpan_fem
