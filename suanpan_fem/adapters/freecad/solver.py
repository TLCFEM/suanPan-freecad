"""FreeCAD FEM solver object for the suanPan backend."""

from __future__ import annotations

from pathlib import Path

from femsolver import run, solverbase

from ...catalog.analysis import ANALYSIS_TYPES
from ...catalog.formulations import FORMULATIONS
from ...catalog.integrators import DEFAULT_INTEGRATOR, INTEGRATOR_TYPES
from . import tasks

__all__ = [
    "ANALYSIS_TYPES",
    "EIGEN_MODE_TYPES",
    "INTEGRATOR_TYPES",
    "LINE_BEHAVIORS",
    "MEMBRANE_FORMULATIONS",
    "MODEL_SPACES",
    "OUTPUT_REQUESTS",
    "Proxy",
    "ViewProxy",
    "create",
]

MODEL_SPACES = ("3D", "plane stress", "plane strain")
LINE_BEHAVIORS = ("beam", "truss")
MEMBRANE_FORMULATIONS = (
    "default",
    *sorted(key for key in FORMULATIONS if key.startswith("membrane.")),
)
OUTPUT_REQUESTS = ("U", "S", "U,S", "U,S,E")
ICON = str(Path(__file__).resolve().parents[2] / "resources" / "icons" / "suanpan.svg")

_DEFAULT_STEP_TIME = 1.0
_DEFAULT_MIN_STEP_SIZE = 1.0e-8
_DEFAULT_MAX_STEP_SIZE = 0.0
_DEFAULT_INITIAL_STEP_SIZE = 0.0
_DEFAULT_MAX_SUBSTEPS = 1000
_DEFAULT_TOLERANCE = 1.0e-10
_DEFAULT_MAX_ITERATIONS = 20
_DEFAULT_EIGEN_MODE_COUNT = 4
EIGEN_MODE_TYPES = ("S", "L")


def create(doc: object, name: str = "SolverSuanPan") -> object:
    """Create a suanPan solver object in *doc* through the host object factory."""
    from femtools import femutils

    return femutils.createObject(doc, name, Proxy, ViewProxy)


def _ensure_float(
    obj: object, name: str, description: str, value: float, *, locked: bool = False
) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyFloat", name, "suanPan", description, locked=locked)
    setattr(obj, name, value)


def _ensure_integer(
    obj: object, name: str, description: str, value: int, *, locked: bool = False
) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyInteger", name, "suanPan", description, locked=locked)
    setattr(obj, name, value)


def _ensure_bool(
    obj: object, name: str, description: str, value: bool, *, locked: bool = False
) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyBool", name, "suanPan", description, locked=locked)
    setattr(obj, name, value)


def _ensure_file(obj: object, name: str, description: str, value: str) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyFile", name, "suanPan", description)
    setattr(obj, name, value)


def _ensure_map(obj: object, name: str, description: str) -> None:
    if hasattr(obj, name):
        return
    obj.addProperty("App::PropertyMap", name, "suanPan", description)
    setattr(obj, name, {})


def _ensure_enum(
    obj: object,
    name: str,
    description: str,
    choices: tuple[str, ...],
    value: str,
    *,
    locked: bool = False,
) -> None:
    choices = tuple(choices)
    if hasattr(obj, name):
        current = str(getattr(obj, name))
        setattr(obj, name, list(choices))
        setattr(obj, name, current if current in choices else choices[0])
        return
    obj.addProperty("App::PropertyEnumeration", name, "suanPan", description, locked=locked)
    setattr(obj, name, list(choices))
    setattr(obj, name, value)


class Proxy(solverbase.Proxy):
    """The ``Fem::FemSolverObjectPython`` proxy carrying suanPan-wide settings."""

    Type = "Fem::SolverSuanPan"

    def __init__(self, obj: object) -> None:
        super().__init__(obj)
        obj.Proxy = self
        self._ensure_properties(obj)

    def _ensure_properties(self, obj: object) -> None:
        """Add any missing solver properties without disturbing saved values."""
        _ensure_enum(
            obj,
            "AnalysisType",
            "Analysis procedure executed by suanPan",
            ANALYSIS_TYPES,
            "static",
            locked=True,
        )
        _ensure_enum(
            obj,
            "ModelSpace",
            "Geometric model space: 3D uses solids for volume meshes and shells for face meshes",
            MODEL_SPACES,
            MODEL_SPACES[0],
        )
        _ensure_enum(
            obj,
            "LineBehavior",
            "Interpret line elements as beams with rotational degrees of freedom or as "
            "two-node trusses",
            LINE_BEHAVIORS,
            LINE_BEHAVIORS[0],
        )
        _ensure_enum(
            obj,
            "MembraneFormulation",
            "Element formulation for planar face meshes in plane stress or plane strain; "
            "default selects CP3 or CP4 by topology",
            MEMBRANE_FORMULATIONS,
            MEMBRANE_FORMULATIONS[0],
        )
        _ensure_bool(
            obj,
            "nlgeom",
            "Use geometrically nonlinear kinematics; disabled runs linear small-strain analysis",
            False,
        )
        _ensure_float(
            obj,
            "StepTime",
            "Analysis step period in seconds (suanPan pseudo-time for a static step)",
            _DEFAULT_STEP_TIME,
        )
        _ensure_bool(
            obj,
            "FixedStepSize",
            "Use a constant step size instead of adaptive substepping",
            False,
        )
        _ensure_float(
            obj,
            "InitialStepSize",
            "Initial step size in seconds; zero follows the step time",
            _DEFAULT_INITIAL_STEP_SIZE,
        )
        _ensure_float(
            obj,
            "MinimumStepSize",
            "Smallest step size in seconds before the analysis aborts",
            _DEFAULT_MIN_STEP_SIZE,
        )
        _ensure_float(
            obj,
            "MaximumStepSize",
            "Largest step size in seconds; zero follows the step time",
            _DEFAULT_MAX_STEP_SIZE,
        )
        _ensure_integer(
            obj,
            "MaxSubsteps",
            "Maximum number of substeps in one analysis step",
            _DEFAULT_MAX_SUBSTEPS,
        )
        _ensure_bool(
            obj,
            "SparseMatrix",
            "Use sparse matrix storage; disabled uses dense banded storage",
            False,
        )
        _ensure_bool(
            obj,
            "SymmetricMatrix",
            "Store only the symmetric part of the system matrix",
            False,
        )
        _ensure_bool(
            obj,
            "PenaltyZeroDisplacements",
            "Enforce constant zero displacement and rotation supports with penalty constraints",
            False,
        )
        _ensure_float(
            obj,
            "ConvergenceTolerance",
            "Relative incremental displacement convergence tolerance",
            _DEFAULT_TOLERANCE,
        )
        _ensure_integer(
            obj,
            "MaxIterations",
            "Maximum iterations per substep",
            _DEFAULT_MAX_ITERATIONS,
        )
        _ensure_bool(
            obj,
            "ConvergerPrint",
            "Print convergence information for every iteration",
            True,
        )
        _ensure_file(
            obj,
            "Executable",
            "Path to the suanPan executable; empty searches the environment and PATH",
            "",
        )
        _ensure_enum(
            obj,
            "Output",
            "Result fields exported as final-state VTK snapshots",
            OUTPUT_REQUESTS,
            "U,S",
        )
        _ensure_bool(
            obj,
            "KeepResults",
            "Retain result objects from earlier runs in the analysis",
            True,
        )
        _ensure_integer(
            obj,
            "EigenModeCount",
            "Number of eigenpairs requested by a frequency analysis",
            _DEFAULT_EIGEN_MODE_COUNT,
        )
        _ensure_enum(
            obj,
            "EigenModeType",
            "Eigenvalue target: S for smallest magnitude, L for largest magnitude",
            EIGEN_MODE_TYPES,
            "S",
        )
        _ensure_enum(
            obj,
            "Integrator",
            "Time integrator for a dynamic analysis",
            INTEGRATOR_TYPES,
            DEFAULT_INTEGRATOR,
        )
        _ensure_map(
            obj,
            "IntegratorParameters",
            "Integrator parameter map; keys and defaults are declared by the integrator catalog",
        )

    def onDocumentRestored(self, obj: object) -> None:
        """Add configuration properties introduced after a document was saved."""
        self._ensure_properties(obj)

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
