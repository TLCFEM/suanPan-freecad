"""suanPan FreeCAD module application initialisation."""

__title__ = "suanPan FEM module"
__author__ = "TLCFEM"
__url__ = "https://github.com/TLCFEM/suanPan"

import sys
from pathlib import Path

import FreeCAD

# FreeCAD adds a linked addon's resolved directory to sys.path. When this
# package directory itself is linked into Mod, its parent must be importable
# for the ``suanpan_fem`` package name to resolve.
for _entry in sys.path:
    _candidate = Path(_entry)
    if _candidate.name == "suanpan_fem" and (_candidate / "__init__.py").is_file():
        _parent = str(_candidate.parent)
        if _parent not in sys.path:
            sys.path.insert(0, _parent)
        break

# Ensure the top-level package is loaded during startup so document restore
# can import its persisted proxy classes.
import suanpan_fem  # noqa: E402
