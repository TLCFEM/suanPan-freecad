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

"""Locate the suanPan executable.

The search order is deliberately explicit:

1. ``SUANPAN_BINARY`` environment variable.
2. ``BinaryPath`` on the solver object, if set.
3. The FreeCAD preference ``Mod/Fem/suanPan/BinaryPath``.
4. ``suanPan``, ``suanpan``, ``sp`` or their ``.exe`` variants on ``PATH``.
5. Common build locations in the plugin directory, its parent and a sibling
   ``suanPan`` checkout.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import FreeCAD

PREFERENCE_PATH = "User parameter:BaseApp/Preferences/Mod/Fem/suanPan"
PREFERENCE_BINARY_PATH = "BinaryPath"
BINARY_NAMES = (
    "suanPan",
    "suanpan",
    "sp",
    "suanPan.exe",
    "suanpan.exe",
    "sp.exe",
)


class BinaryLocator:
    """Resolve a usable suanPan executable."""

    def __init__(self, solver=None):
        self.solver = solver
        self.last_problem = ""

    def find(self) -> Path | None:
        """Return the first executable that exists, otherwise ``None``."""

        self.last_problem = ""
        for source, candidate in self._candidate_entries():
            if self._is_executable(candidate):
                return Path(candidate).expanduser().resolve()
            if source is not None and not self.last_problem:
                path = Path(candidate).expanduser()
                if not path.exists():
                    self.last_problem = f"{source} points to a missing path: {path}"
                elif path.is_dir():
                    self.last_problem = f"{source} points to a directory: {path}"
                elif not os.access(path, os.X_OK):
                    self.last_problem = f"{source} points to a file that is not executable: {path}"
        return None

    def describe(self) -> str:
        """Return a human readable description of the search result."""

        binary = self.find()
        if binary is None:
            if self.last_problem:
                return f"suanPan executable was not found ({self.last_problem})"
            return "suanPan executable was not found"
        return f"suanPan executable: {binary}"

    def _candidates(self):
        for _source, candidate in self._candidate_entries():
            yield candidate

    def _candidate_entries(self):
        environment = os.environ.get("SUANPAN_BINARY", "").strip()
        if environment:
            yield "SUANPAN_BINARY", environment

        if self.solver is not None and hasattr(self.solver, "BinaryPath"):
            configured = str(self.solver.BinaryPath).strip()
            if configured:
                yield "BinaryPath", configured

        try:
            preference = FreeCAD.ParamGet(PREFERENCE_PATH).GetString(PREFERENCE_BINARY_PATH, "")
        except Exception:
            preference = ""
        if preference.strip():
            yield "the suanPan BinaryPath preference", preference.strip()

        for name in BINARY_NAMES:
            found = shutil.which(name)
            if found:
                yield None, found

        # ``binary.py`` lives in ``<plugin>/suanpan_fem``.  Check the plugin
        # directory, its parent and a sibling ``suanPan`` checkout.  This covers
        # a standalone plugin checkout, a plugin inside a suanPan checkout and
        # the common ``suanPan``/``suanPan-freecad`` sibling layout.
        source = Path(__file__).resolve()
        for repository in (source.parents[1], source.parents[2]):
            for directory in (repository, repository / "suanPan"):
                for relative in (
                    "build/suanPan",
                    "build/Release/suanPan",
                    "build/Debug/suanPan",
                    "build/RelWithDebInfo/suanPan",
                    "build/dist/bin/suanPan",
                    "build/bin/suanPan",
                ):
                    yield None, str(directory / relative)

    @staticmethod
    def _is_executable(candidate: str) -> bool:
        path = Path(candidate).expanduser()
        return path.is_file() and os.access(path, os.X_OK)
