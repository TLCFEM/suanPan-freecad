"""FreeCAD FEM solver object for the suanPan backend."""

from __future__ import annotations

from pathlib import Path

from femsolver import run, solverbase

from . import tasks

__all__ = [
    "ANALYSIS_TYPES",
    "LINE_BEHAVIORS",
    "MODEL_SPACES",
    "OUTPUT_REQUESTS",
    "Proxy",
    "ViewProxy",
    "create",
]

ANALYSIS_TYPES = ("static",)
MODEL_SPACES = ("3D", "plane stress", "plane strain")
LINE_BEHAVIORS = ("beam", "truss")
OUTPUT_REQUESTS = ("U", "S", "U,S", "U,S,E")
ICON = str(Path(__file__).resolve().parents[2] / "resources" / "icons" / "suanpan.svg")


def create(doc: object, name: str = "SolverSuanPan") -> object:
    """Create a suanPan solver object in *doc* through the host object factory."""
    from femtools import femutils

    return femutils.createObject(doc, name, Proxy, ViewProxy)


class Proxy(solverbase.Proxy):
    """The ``Fem::FemSolverObjectPython`` proxy carrying suanPan-wide settings."""

    Type = "Fem::SolverSuanPan"

    def __init__(self, obj: object) -> None:
        super().__init__(obj)
        obj.Proxy = self

        obj.addProperty(
            "App::PropertyEnumeration",
            "AnalysisType",
            "suanPan",
            "Analysis procedure executed by suanPan",
            locked=True,
        )
        obj.AnalysisType = list(ANALYSIS_TYPES)
        obj.AnalysisType = ANALYSIS_TYPES[0]

        obj.addProperty(
            "App::PropertyEnumeration",
            "ModelSpace",
            "suanPan",
            "Geometric model space: 3D uses solids for volume meshes and shells for face meshes",
        )
        obj.ModelSpace = list(MODEL_SPACES)
        obj.ModelSpace = MODEL_SPACES[0]

        obj.addProperty(
            "App::PropertyEnumeration",
            "LineBehavior",
            "suanPan",
            "Interpret line elements as beams with rotational degrees of freedom or as "
            "two-node trusses",
        )
        obj.LineBehavior = list(LINE_BEHAVIORS)
        obj.LineBehavior = LINE_BEHAVIORS[0]

        obj.addProperty(
            "App::PropertyBool",
            "nlgeom",
            "suanPan",
            "Use geometrically nonlinear kinematics; disabled runs linear small-strain analysis",
        )
        obj.nlgeom = False

        obj.addProperty(
            "App::PropertyFile",
            "Executable",
            "suanPan",
            "Path to the suanPan executable; empty searches the environment and PATH",
        )
        obj.Executable = ""

        obj.addProperty(
            "App::PropertyEnumeration",
            "Output",
            "suanPan",
            "Result fields exported as final-state VTK snapshots",
        )
        obj.Output = list(OUTPUT_REQUESTS)
        obj.Output = "U,S"

        obj.addProperty(
            "App::PropertyBool",
            "KeepResults",
            "suanPan",
            "Retain result objects from earlier runs in the analysis",
        )
        obj.KeepResults = True

    def createMachine(self, obj: object, directory: str, testmode: bool = False) -> run.Machine:
        """Return the solver-framework machine executing the run tasks."""
        return tasks.create_machine(obj, directory, testmode)

    def execute(self, obj: object) -> None:
        """Document recomputation performs no solver work."""
        return


class ViewProxy(solverbase.ViewProxy):
    """View provider for the suanPan solver object."""

    def getIcon(self) -> str:
        """Return the solver icon path."""
        return ICON
