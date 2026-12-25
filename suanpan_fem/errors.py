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

"""Shared exception types for the suanPan FreeCAD integration."""

from __future__ import annotations


class PluginError(RuntimeError):
    """Base class for all errors raised by the plugin."""


class UnsupportedElementError(PluginError):
    """Raised when the mesh contains an element suanPan cannot solve."""


class InputError(PluginError):
    """Raised when the FreeCAD model cannot be converted into solver input."""


class SolverError(PluginError):
    """Raised when the suanPan executable cannot be found or fails."""


class ResultError(PluginError):
    """Raised when suanPan result files cannot be read."""
