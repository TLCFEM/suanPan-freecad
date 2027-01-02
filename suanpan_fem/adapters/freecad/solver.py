"""FreeCAD FEM solver object for the suanPan backend."""

from __future__ import annotations

from pathlib import Path

from femsolver import run, solverbase

from ...catalog.analysis import ANALYSIS_TYPES
from ...catalog.convergers import CONVERGER_TYPES, CONVERGERS, DEFAULT_CONVERGER
from ...catalog.integrators import INTEGRATOR_TYPES
from . import tasks
from .settings import (
    DEFAULTS,
    EIGEN_MODE_TYPES,
    LINE_BEHAVIORS,
    MEMBRANE_FORMULATIONS,
    MODEL_SPACES,
)

__all__ = [
    "ANALYSIS_TYPES",
    "CONVERGER_TYPES",
    "EIGEN_MODE_TYPES",
    "INTEGRATOR_TYPES",
    "LINE_BEHAVIORS",
    "MEMBRANE_FORMULATIONS",
    "MODEL_SPACES",
    "Proxy",
    "ViewProxy",
    "create",
]

ICON = str(Path(__file__).resolve().parents[2] / "resources" / "icons" / "suanpan.svg")

# Property groups form a tiered editor: analysis procedure, element selection, numerical step
# and solver controls, procedure-specific settings, and execution/output preferences.
GROUP_ANALYSIS = "Analysis"
GROUP_ELEMENT = "Element selection"
GROUP_STEP = "Step control"
GROUP_SOLVER = "Linear solver"
GROUP_CONVERGENCE = "Convergence"
GROUP_DYNAMIC = "Dynamic"
GROUP_EIGEN = "Eigen"
GROUP_OUTPUT = "Execution and output"

_STEP_PROPERTIES = (
    "StepTime",
    "FixedStepSize",
    "InitialStepSize",
    "MinimumStepSize",
    "MaximumStepSize",
    "MaxSubsteps",
)
_CONVERGENCE_PROPERTIES = (
    "ConvergerType",
    "ConvergenceTolerance",
    "MaxIterations",
    "ConvergerPrint",
)
_DYNAMIC_PROPERTIES = ("Integrator", "IntegratorParameters")
_EIGEN_PROPERTIES = ("EigenModeCount", "EigenModeType")

_PROPERTY_TYPES = {
    "bool": "App::PropertyBool",
    "enum": "App::PropertyEnumeration",
    "file": "App::PropertyFile",
    "float": "App::PropertyFloat",
    "integer": "App::PropertyInteger",
    "string": "App::PropertyString",
    "map": "App::PropertyMap",
}


def create(doc: object, name: str = "SolverSuanPan") -> object:
    """Create a suanPan solver object in *doc* through the host object factory."""
    from femtools import femutils

    return femutils.createObject(doc, name, Proxy, ViewProxy)


def _add(
    obj: object,
    kind: str,
    name: str,
    description: str,
    group: str,
    *,
    choices: tuple[str, ...] = (),
    locked: bool = False,
    value: object | None = None,
) -> None:
    """Create one solver property in *group*, preserving restored values."""
    if value is None:
        value = DEFAULTS[name]
    if hasattr(obj, name):
        if choices:
            current = getattr(obj, name)
            setattr(obj, name, list(choices))
            setattr(obj, name, current if current in choices else value)
        return
    obj.addProperty(_PROPERTY_TYPES[kind], name, group, description, locked=locked)
    if choices:
        setattr(obj, name, list(choices))
    setattr(obj, name, value)


def _set_hidden(obj: object, names: tuple[str, ...], hidden: bool) -> None:
    """Show or hide *names* in the property editor without changing their values."""
    for name in names:
        if hasattr(obj, name):
            obj.setPropertyStatus(name, "Hidden" if hidden else "-Hidden")


def _update_visibility(obj: object) -> None:
    """Expose only the settings that apply to the selected analysis procedure."""
    procedure = str(getattr(obj, "AnalysisType", "static"))
    dynamic = procedure == "dynamic"
    eigen = procedure == "frequency"
    converger_key = str(getattr(obj, "ConvergerType", DEFAULT_CONVERGER))
    converger = CONVERGERS.get(converger_key)
    uses_tolerance = converger is None or converger.has_tolerance

    # Dynamic integration is only meaningful for a dynamic step.
    _set_hidden(obj, _DYNAMIC_PROPERTIES, not dynamic)
    # Mode count and target only apply to an eigen step; eigen steps also skip time stepping.
    _set_hidden(obj, _EIGEN_PROPERTIES, not eigen)
    _set_hidden(obj, (*_STEP_PROPERTIES, *_CONVERGENCE_PROPERTIES), eigen)
    _set_hidden(obj, ("ConvergenceTolerance",), eigen or not uses_tolerance)


class Proxy(solverbase.Proxy):
    """The ``Fem::FemSolverObjectPython`` proxy carrying suanPan-wide settings."""

    Type = "Fem::SolverSuanPan"

    def __init__(self, obj: object) -> None:
        super().__init__(obj)
        self._add_properties(obj)

    def _add_properties(self, obj: object) -> None:
        """Create the solver properties and their editor tiers."""
        _add(
            obj,
            "enum",
            "AnalysisType",
            "Analysis procedure executed by suanPan",
            GROUP_ANALYSIS,
            choices=ANALYSIS_TYPES,
            locked=True,
        )
        _add(
            obj,
            "enum",
            "ModelSpace",
            "Geometric model space: 3D uses solids for volume meshes and shells for face meshes",
            GROUP_ELEMENT,
            choices=MODEL_SPACES,
        )
        _add(
            obj,
            "enum",
            "LineBehavior",
            "Interpret line elements as beams with rotational degrees of freedom or as "
            "two-node trusses",
            GROUP_ELEMENT,
            choices=LINE_BEHAVIORS,
        )
        _add(
            obj,
            "enum",
            "MembraneFormulation",
            "Element formulation for planar face meshes in plane stress or plane strain; "
            "default selects CP3 or CP4 by topology",
            GROUP_ELEMENT,
            choices=MEMBRANE_FORMULATIONS,
        )
        _add(
            obj,
            "bool",
            "nlgeom",
            "Use geometrically nonlinear kinematics; disabled runs linear small-strain analysis",
            GROUP_ELEMENT,
        )
        _add(
            obj,
            "map",
            "ElementParameters",
            "Element option overrides keyed by '<formulation>.<option>', for example "
            "membrane.cp4.reduced_scheme",
            GROUP_ELEMENT,
        )
        _add(
            obj,
            "float",
            "StepTime",
            "Analysis step period in seconds (suanPan pseudo-time for a static step)",
            GROUP_STEP,
        )
        _add(
            obj,
            "bool",
            "FixedStepSize",
            "Use a constant step size instead of adaptive substepping",
            GROUP_STEP,
        )
        _add(
            obj,
            "float",
            "InitialStepSize",
            "Initial step size in seconds; zero follows the step time",
            GROUP_STEP,
        )
        _add(
            obj,
            "float",
            "MinimumStepSize",
            "Smallest step size in seconds before the analysis aborts",
            GROUP_STEP,
        )
        _add(
            obj,
            "float",
            "MaximumStepSize",
            "Largest step size in seconds; zero follows the step time",
            GROUP_STEP,
        )
        _add(
            obj,
            "integer",
            "MaxSubsteps",
            "Maximum number of substeps in one analysis step",
            GROUP_STEP,
        )
        _add(
            obj,
            "bool",
            "SparseMatrix",
            "Use sparse matrix storage; disabled uses dense banded storage",
            GROUP_SOLVER,
        )
        _add(
            obj,
            "bool",
            "SymmetricMatrix",
            "Store only the symmetric part of the system matrix",
            GROUP_SOLVER,
        )
        _add(
            obj,
            "enum",
            "ConvergerType",
            "Scalar convergence test used between iterations",
            GROUP_CONVERGENCE,
            choices=CONVERGER_TYPES,
        )
        _add(
            obj,
            "float",
            "ConvergenceTolerance",
            "Convergence test tolerance; unused by FixedNumber",
            GROUP_CONVERGENCE,
        )
        _add(
            obj,
            "integer",
            "MaxIterations",
            "Maximum iterations per substep",
            GROUP_CONVERGENCE,
        )
        _add(
            obj,
            "bool",
            "ConvergerPrint",
            "Print convergence information for every iteration",
            GROUP_CONVERGENCE,
        )
        _add(
            obj,
            "file",
            "Executable",
            "Path to the suanPan executable; empty searches the environment and PATH",
            GROUP_OUTPUT,
        )
        # Older documents store the selection as an index into four presets.
        output = getattr(obj, "Output", DEFAULTS["Output"])
        if (
            hasattr(obj, "Output")
            and obj.getTypeIdOfProperty("Output") == "App::PropertyEnumeration"
        ):
            obj.removeProperty("Output")
        _add(
            obj,
            "string",
            "Output",
            "Comma-separated final-state VTK fields (displacement U is required)",
            GROUP_OUTPUT,
            value=output,
        )
        _add(
            obj,
            "bool",
            "KeepResults",
            "Retain result objects from earlier runs in the analysis",
            GROUP_OUTPUT,
        )
        _add(
            obj,
            "integer",
            "EigenModeCount",
            "Number of eigenpairs requested by a frequency analysis",
            GROUP_EIGEN,
        )
        _add(
            obj,
            "enum",
            "EigenModeType",
            "Eigenvalue target: S for smallest magnitude, L for largest magnitude",
            GROUP_EIGEN,
            choices=EIGEN_MODE_TYPES,
        )
        _add(
            obj,
            "enum",
            "Integrator",
            "Time integrator for a dynamic analysis",
            GROUP_DYNAMIC,
            choices=INTEGRATOR_TYPES,
        )
        _add(
            obj,
            "map",
            "IntegratorParameters",
            "Integrator parameter map; keys and defaults are declared by the integrator catalog",
            GROUP_DYNAMIC,
        )
        _update_visibility(obj)

    def onChanged(self, obj: object, prop: str) -> None:
        """Adjust the visible property tiers when the procedure or converger changes."""
        if prop in ("AnalysisType", "ConvergerType"):
            _update_visibility(obj)

    def onDocumentRestored(self, obj: object) -> None:
        """Restore properties introduced after the solver object was saved."""
        self._add_properties(obj)

    def createMachine(self, obj: object, directory: str, testmode: bool = False) -> run.Machine:
        """Return the solver-framework machine executing the run tasks."""
        return tasks.create_machine(obj, directory, testmode)


class ViewProxy(solverbase.ViewProxy):
    """View provider for the suanPan solver object."""

    def getIcon(self) -> str:
        """Return the solver icon path."""
        return ICON

    def doubleClicked(self, vobj: object) -> bool:
        """Open the analysis settings dialog when the GUI is available."""
        _ = vobj
        try:
            import FreeCADGui
        except ImportError:
            return False
        if not getattr(FreeCADGui, "GuiUp", False):
            return False
        if "SuanPan_AnalysisSettings" not in FreeCADGui.listCommands():
            return False
        FreeCADGui.runCommand("SuanPan_AnalysisSettings")
        return True
