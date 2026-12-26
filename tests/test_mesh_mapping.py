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
    DKTS3,
    SUPPORTED_ELEMENTS,
    MeshConverter,
    add_face_in_abaqus_order,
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

    def test_dkts3_mapping(self):
        self.assertEqual(DKTS3.name, "DKTS3")
        self.assertEqual(DKTS3.material_type, "Elastic2D")
        self.assertTrue(DKTS3.is_shell)
        self.assertFalse(C3D8.is_shell)
        self.assertEqual(DKTS3.to_abaqus([7, 8, 9]), [7, 8, 9])
        self.assertEqual(DKTS3.to_freecad([7, 8, 9]), [7, 8, 9])

    def test_mapping_by_node_count(self):
        self.assertIs(mapping_for_node_count(4), C3D4)
        self.assertIs(mapping_for_node_count(8), C3D8)
        self.assertIs(mapping_for_node_count(20), C3D20)
        self.assertIs(mapping_for_node_count(3), DKTS3)
        self.assertIs(mapping_for_node_count(3, shell=True), DKTS3)
        self.assertIs(mapping_for_node_count(8, shell=False), C3D8)

    def test_shell_mapping_rejects_solid_and_unknown_counts(self):
        with self.assertRaises(UnsupportedElementError):
            mapping_for_node_count(8, shell=True)
        with self.assertRaises(UnsupportedElementError):
            mapping_for_node_count(3, shell=False)

    def test_unsupported_node_count(self):
        with self.assertRaises(UnsupportedElementError):
            mapping_for_node_count(10)

    def test_wrong_node_count_is_rejected(self):
        with self.assertRaises(UnsupportedElementError):
            C3D8.to_abaqus([1, 2, 3])


class _Vector:
    def __init__(self, x, y, z):
        self.x = x
        self.y = y
        self.z = z


class _FemMesh:
    def __init__(self, faces, volumes=None):
        self.Faces = faces
        self.Volumes = volumes or {}
        node_tags = {
            tag for element in [*self.Faces.values(), *self.Volumes.values()] for tag in element
        }
        self.Nodes = {tag: _Vector(float(tag), 0.0, 0.0) for tag in node_tags}
        self._elements = {**self.Faces, **self.Volumes}

    def getElementNodes(self, tag):
        return self._elements[tag]

    def addFace(self, nodes, tag):
        self.Faces[tag] = list(nodes)


class MeshConverterTest(unittest.TestCase):
    def test_face_only_mesh_uses_dkts3(self):
        femmesh = _FemMesh({7: [10, 11, 12]})
        converter = MeshConverter(femmesh)
        elements = converter.elements()

        self.assertTrue(converter.is_shell)
        self.assertEqual(converter.element_count(), 1)
        self.assertEqual(len(elements), 1)
        self.assertEqual(elements[0].tag, 7)
        self.assertEqual(elements[0].nodes, (10, 11, 12))
        self.assertIs(elements[0].mapping, DKTS3)
        self.assertTrue(elements[0].is_shell)

    def test_solid_mesh_ignores_boundary_faces_when_volumes_exist(self):
        femmesh = _FemMesh(
            {1: [1, 2, 3]},
            {5: [1, 2, 3, 4]},
        )
        converter = MeshConverter(femmesh)
        elements = converter.elements()

        self.assertFalse(converter.is_shell)
        self.assertEqual(converter.element_count(), 1)
        self.assertEqual([(item.tag, item.mapping.name) for item in elements], [(5, "C3D4")])

    def test_add_face_in_abaqus_order(self):
        femmesh = _FemMesh({})
        add_face_in_abaqus_order(femmesh, [4, 5, 6], 12)
        self.assertEqual(femmesh.Faces[12], [4, 5, 6])
        with self.assertRaises(UnsupportedElementError):
            add_face_in_abaqus_order(femmesh, [1, 2, 3, 4], 13)


if __name__ == "__main__":
    unittest.main()
