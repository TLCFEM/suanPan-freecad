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

"""Pure-Python tests for shell materials, constraints, decks and stress data."""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
except ImportError:  # pragma: no cover - CI installs only the Python runtime
    np = None


def _install_freecad_stubs() -> None:
    """Provide the small FreeCAD surface needed by the importer modules."""

    if "FreeCAD" not in sys.modules:
        freecad = types.ModuleType("FreeCAD")

        class Console:
            @staticmethod
            def PrintWarning(message):
                pass

            @staticmethod
            def PrintMessage(message):
                pass

            @staticmethod
            def PrintError(message):
                pass

        class Quantity:
            def __init__(self, value):
                if isinstance(value, Quantity):
                    self.Value = value.Value
                    self.unit = value.unit
                    return
                parts = str(value).strip().split()
                self.Value = float(parts[0])
                self.unit = parts[1] if len(parts) > 1 else ""

            def getValueAs(self, unit):
                if unit and self.unit and self.unit != unit:
                    raise ValueError(f"cannot convert {self.unit} to {unit}")
                return Quantity(self)

        units = types.ModuleType("FreeCAD.Units")
        units.Quantity = Quantity
        freecad.Console = Console
        freecad.Units = units
        sys.modules["FreeCAD"] = freecad
        sys.modules["FreeCAD.Units"] = units

    if "femmesh" not in sys.modules:
        femmesh = types.ModuleType("femmesh")
        meshtools = types.ModuleType("femmesh.meshtools")
        meshtools.sub_shape_at_global_placement = lambda feature, name: None
        femmesh.meshtools = meshtools
        sys.modules["femmesh"] = femmesh
        sys.modules["femmesh.meshtools"] = meshtools

    if "ObjectsFem" not in sys.modules:
        sys.modules["ObjectsFem"] = types.ModuleType("ObjectsFem")

    if "femresult" not in sys.modules:
        femresult = types.ModuleType("femresult")
        resulttools = types.ModuleType("femresult.resulttools")
        femresult.resulttools = resulttools
        sys.modules["femresult"] = femresult
        sys.modules["femresult.resulttools"] = resulttools


_install_freecad_stubs()

from suanpan_fem.errors import InputError  # noqa: E402
from suanpan_fem.loads import LoadCollector, PrescribedDisplacement  # noqa: E402
from suanpan_fem.materials import (  # noqa: E402
    MaterialCollection,
    MaterialCollector,
    MaterialDefinition,
)
from suanpan_fem.mesh import MeshConverter  # noqa: E402
from suanpan_fem.writer import InputWriter  # noqa: E402


class _Vector:
    def __init__(self, x, y, z):
        self.x = x
        self.y = y
        self.z = z


class _FemMesh:
    def __init__(self, nodes, faces=None, volumes=None):
        self.Nodes = {tag: _Vector(*coords) for tag, coords in nodes.items()}
        self.Faces = faces or {}
        self.Volumes = volumes or {}

    def getElementNodes(self, tag):
        if tag in self.Faces:
            return self.Faces[tag]
        return self.Volumes[tag]

    def addFace(self, nodes, tag):
        self.Faces[tag] = list(nodes)


class _Simple:
    def __init__(self, **values):
        self.__dict__.update(values)


class LoadCollectorTest(unittest.TestCase):
    def test_prescribed_displacement_is_collected(self):
        displacement = _Simple(
            Label="EndDisplacement",
            References=[("Revolution", ("Edge1",))],
            xFree=True,
            yFree=True,
            zFree=False,
            rotxFree=True,
            rotyFree=True,
            rotzFree=True,
            xDisplacement=0,
            yDisplacement=0,
            zDisplacement="-5 mm",
            xRotation=0,
            yRotation=0,
            zRotation=0,
        )
        member = _Simple(
            cons_fixed=[{"Nodes": [5, 1, 3]}],
            cons_displacement=[{"Object": displacement, "Nodes": [20, 10]}],
            cons_force=[],
            cons_pressure=[],
        )
        load_case = LoadCollector(member, _Simple(femmesh=None)).collect()

        self.assertEqual(load_case.fixed_nodes, (1, 3, 5))
        self.assertEqual(
            load_case.prescribed_displacements,
            (PrescribedDisplacement(nodes=(10, 20), dof=3, value=-5.0),),
        )
        self.assertTrue(load_case.has_loads)

    def test_displacement_reference_is_required(self):
        displacement = _Simple(
            Label="EndDisplacement",
            References=[],
            xFree=True,
            yFree=True,
            zFree=False,
            zDisplacement="-5 mm",
        )
        member = _Simple(
            cons_fixed=[{"Nodes": [1]}],
            cons_displacement=[{"Object": displacement, "Nodes": [2]}],
            cons_force=[],
            cons_pressure=[],
        )
        with self.assertRaises(InputError):
            LoadCollector(member, _Simple(femmesh=None)).collect()


class MaterialCollectorTest(unittest.TestCase):
    def _material(self):
        return _Simple(
            Name="Material",
            Label="Elastic2D",
            Material={
                "Name": "Elastic2D",
                "YoungsModulus": "100000 MPa",
                "PoissonRatio": "0.2",
                "Density": "0 t/mm^3",
            },
        )

    def test_shell_material_and_thickness(self):
        thickness = _Simple(Label="Thickness", Thickness="0.01 mm")
        member = _Simple(
            mats_linear=[{"Object": self._material()}],
            geos_shellthickness=[{"Object": thickness}],
        )
        collection = MaterialCollector(
            member, _Simple(mat_geo_sets=[]), [7, 3], "Elastic2D"
        ).collect()

        self.assertEqual(len(collection.materials), 1)
        material = collection.materials[0]
        self.assertEqual(material.material_type, "Elastic2D")
        self.assertEqual(material.youngs_modulus, 100000.0)
        self.assertAlmostEqual(material.poisson_ratio, 0.2)
        self.assertEqual(material.density, 0.0)
        self.assertEqual(collection.thickness_for_element(3), 0.01)
        self.assertEqual(collection.thickness_for_element(7), 0.01)

    def test_shell_material_requires_thickness(self):
        member = _Simple(
            mats_linear=[{"Object": self._material()}],
            geos_shellthickness=[],
        )
        with self.assertRaises(InputError):
            MaterialCollector(member, _Simple(mat_geo_sets=[]), [1], "Elastic2D").collect()

    def test_solid_material_does_not_require_thickness(self):
        member = _Simple(
            mats_linear=[{"Object": self._material()}],
            geos_shellthickness=[],
        )
        collection = MaterialCollector(member, _Simple(mat_geo_sets=[]), [1]).collect()
        self.assertEqual(collection.materials[0].material_type, "Elastic3D")
        self.assertEqual(collection.thicknesses, {})


class InputWriterTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def test_shell_deck(self):
        femmesh = _FemMesh(
            {10: (0, 0, 0), 11: (1, 0, 0), 12: (0, 1, 0)},
            faces={7: [10, 11, 12]},
        )
        mesh = MeshConverter(femmesh)
        materials = MaterialCollection(
            materials=(
                MaterialDefinition(
                    tag=1,
                    name="Elastic2D",
                    label="Elastic2D",
                    youngs_modulus=100000.0,
                    poisson_ratio=0.2,
                    density=0.0,
                    material_type="Elastic2D",
                    element_tags=(7,),
                ),
            ),
            element_material={7: 1},
            thicknesses={7: 0.01},
        )
        load_case = _Simple(
            fixed_nodes=(1, 2),
            nodal_loads=(),
            prescribed_displacements=(PrescribedDisplacement(nodes=(3, 4), dof=3, value=-5.0),),
        )
        path = InputWriter(
            Path(self.directory.name) / "model.supan", mesh, materials, load_case
        ).write()
        lines = path.read_text(encoding="utf-8").splitlines()

        self.assertIn("material Elastic2D 1 100000 0.20000000000000001 0", lines)
        self.assertIn("element DKTS3 7 10 11 12 1 0.01", lines)
        self.assertIn("fix2 1 E 1 2", lines)
        self.assertIn("displacement 1 0 -5 3 3 4", lines)
        self.assertNotIn("fix 1 P 1 2", lines)

    def test_solid_deck_keeps_existing_commands(self):
        femmesh = _FemMesh(
            {1: (0, 0, 0), 2: (1, 0, 0), 3: (0, 1, 0), 4: (0, 0, 1)},
            volumes={9: [1, 2, 3, 4]},
        )
        mesh = MeshConverter(femmesh)
        materials = MaterialCollection(
            materials=(
                MaterialDefinition(
                    tag=1,
                    name="Steel",
                    label="Steel",
                    youngs_modulus=210000.0,
                    poisson_ratio=0.3,
                    density=7.85e-9,
                    material_type="Elastic3D",
                    element_tags=(9,),
                ),
            ),
            element_material={9: 1},
        )
        load_case = _Simple(
            fixed_nodes=(1,),
            nodal_loads=((2, 3, -1000.0),),
            prescribed_displacements=(),
        )
        path = InputWriter(
            Path(self.directory.name) / "model.supan", mesh, materials, load_case
        ).write()
        text = path.read_text(encoding="utf-8")

        self.assertIn("material Elastic3D 1 210000 0.29999999999999999", text)
        self.assertIn("element C3D4 9 2 1 3 4 1", text)
        self.assertIn("fix 1 P 1", text)
        self.assertIn("cload 1 0 -1000 3 2", text)
        self.assertNotIn("fix2", text)


@unittest.skipIf(np is None, "numpy is needed to exercise the result importer")
class ShellStressImportTest(unittest.TestCase):
    def test_four_component_shell_stress_is_padded(self):
        from suanpan_fem.errors import ResultError
        from suanpan_fem.results import _stress_components

        stress = np.asarray([[1.0, 2.0, 0.0, 4.0], [5.0, 6.0, 0.0, 8.0]])
        converted = _stress_components(stress, Path("stress.vtm"))
        self.assertEqual(
            converted.tolist(),
            [[1.0, 2.0, 0.0, 4.0, 0.0, 0.0], [5.0, 6.0, 0.0, 8.0, 0.0, 0.0]],
        )

        full = np.arange(12.0).reshape(2, 6)
        self.assertTrue(np.array_equal(_stress_components(full, Path("stress.vtm")), full))
        with self.assertRaises(ResultError):
            _stress_components(np.ones((2, 3)), Path("stress.vtm"))


if __name__ == "__main__":
    unittest.main()
