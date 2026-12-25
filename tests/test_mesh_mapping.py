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

"""Tests for the FreeCAD/Abaqus node-ordering conversion."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from suanpan_fem.errors import UnsupportedElementError  # noqa: E402
from suanpan_fem.mesh import (  # noqa: E402
    C3D4,
    C3D8,
    C3D20,
    SUPPORTED_ELEMENTS,
    mapping_for_node_count,
)


class ElementMappingTest(unittest.TestCase):
    def test_permutations_are_inverse(self):
        for mapping in SUPPORTED_ELEMENTS:
            with self.subTest(element=mapping.name):
                self.assertEqual(len(mapping.abaqus_to_freecad), mapping.node_count)
                self.assertEqual(len(mapping.freecad_to_abaqus), mapping.node_count)
                for index, abaqus_index in enumerate(mapping.abaqus_to_freecad, start=1):
                    self.assertEqual(mapping.freecad_to_abaqus[abaqus_index - 1], index)

    def test_round_trip(self):
        for mapping in SUPPORTED_ELEMENTS:
            with self.subTest(element=mapping.name):
                nodes = list(range(101, 101 + mapping.node_count))
                self.assertEqual(
                    mapping.to_freecad(mapping.to_abaqus(nodes)),
                    nodes,
                )

    def test_known_c3d8_order(self):
        freecad_order = [1, 2, 3, 4, 5, 6, 7, 8]
        # Matches the ``hexa8`` order in FreeCAD's ``FemMesh.cpp``.
        self.assertEqual(C3D8.to_abaqus(freecad_order), [6, 7, 8, 5, 2, 3, 4, 1])
        self.assertEqual(C3D8.to_freecad(freecad_order), [8, 5, 6, 7, 4, 1, 2, 3])

    def test_known_c3d20_order(self):
        freecad_order = list(range(1, 21))
        # Matches the ``hexa20`` order in FreeCAD's ``FemMesh.cpp``.
        self.assertEqual(
            C3D20.to_abaqus(freecad_order),
            [6, 7, 8, 5, 2, 3, 4, 1, 14, 15, 16, 13, 10, 11, 12, 9, 18, 19, 20, 17],
        )
        self.assertEqual(
            C3D20.to_freecad(freecad_order),
            [8, 5, 6, 7, 4, 1, 2, 3, 16, 13, 14, 15, 12, 9, 10, 11, 20, 17, 18, 19],
        )

    def test_known_c3d4_order(self):
        self.assertEqual(C3D4.to_abaqus([1, 2, 3, 4]), [2, 1, 3, 4])
        self.assertEqual(C3D4.to_freecad([1, 2, 3, 4]), [2, 1, 3, 4])

    def test_c3d20_uses_fully_integrated_scheme(self):
        self.assertEqual(C3D20.name, "C3D20")
        self.assertEqual(C3D20.options, "false")

    def test_mapping_by_node_count(self):
        self.assertIs(mapping_for_node_count(4), C3D4)
        self.assertIs(mapping_for_node_count(8), C3D8)
        self.assertIs(mapping_for_node_count(20), C3D20)

    def test_unsupported_node_count(self):
        with self.assertRaises(UnsupportedElementError):
            mapping_for_node_count(10)

    def test_wrong_node_count_is_rejected(self):
        with self.assertRaises(UnsupportedElementError):
            C3D8.to_abaqus([1, 2, 3])


if __name__ == "__main__":
    unittest.main()
