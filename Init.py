# Copyright (C) 2017-2027 Theodore Chang
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""FreeCAD module initialisation for the suanPan FEM plugin.

FreeCAD adds the addon directory to ``sys.path`` and executes this file.  The
solver, task and GUI modules are imported lazily, so this file only needs to
announce that the plugin has been found.
"""

from __future__ import annotations

import FreeCAD

FreeCAD.Console.PrintLog("Loading the FreeCAD FEM suanPan plugin.\n")
