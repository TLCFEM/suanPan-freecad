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

"""FreeCAD FEM integration for the suanPan finite element solver.

The package is intentionally split into a small number of independent
components:

``binary``
    Locate the suanPan executable.
``mesh``
    Convert FreeCAD element ordering into the Abaqus ordering used by suanPan.
``materials``
    Convert FreeCAD material objects into suanPan ``Elastic3D`` materials.
``loads``
    Convert FreeCAD boundary conditions and loads into suanPan commands.
``writer``
    Write a complete suanPan input deck.
``results``
    Read suanPan VTK visualisation output back into FreeCAD result objects.
``constants``
    Shared input/log names and recorder identifiers.
``tasks``
    Validate the model, write the input deck and import the results.
``runner``
    Execute suanPan with ``QProcess`` and keep the FreeCAD GUI responsive.
``status``
    Track backend information and the lifecycle of each suanPan run.
``statusgui``
    Show the live run status in a dockable FreeCAD panel.
``solver``
    Provide the ``Fem::Solver_suanPan`` solver proxy and factory.
"""

__title__ = "FreeCAD FEM suanPan solver"
__author__ = "The suanPan developers"
__url__ = "https://github.com/TLCFEM/suanPan-freecad"

__version__ = "0.2.0"

__all__ = ["__version__"]
