"""Solver choices and defaults shared by FreeCAD properties and the settings dialog."""

from ...catalog.convergers import DEFAULT_CONVERGER
from ...catalog.formulations import FORMULATIONS
from ...catalog.integrators import DEFAULT_INTEGRATOR

MODEL_SPACES = ("3D", "plane stress", "plane strain")
LINE_BEHAVIORS = ("beam", "truss")
MEMBRANE_FORMULATIONS = (
    "default",
    *sorted(key for key in FORMULATIONS if key.startswith("membrane.")),
)
EIGEN_MODE_TYPES = ("S", "L")

DEFAULTS: dict[str, object] = {
    "AnalysisType": "static",
    "ModelSpace": MODEL_SPACES[0],
    "LineBehavior": LINE_BEHAVIORS[0],
    "MembraneFormulation": MEMBRANE_FORMULATIONS[0],
    "nlgeom": False,
    "ElementParameters": {},
    "StepTime": 1.0,
    "FixedStepSize": False,
    "InitialStepSize": 0.0,
    "MinimumStepSize": 1.0e-8,
    "MaximumStepSize": 0.0,
    "MaxSubsteps": 1000,
    "SparseMatrix": False,
    "SymmetricMatrix": False,
    "ConvergerType": DEFAULT_CONVERGER,
    "ConvergenceTolerance": 1.0e-10,
    "MaxIterations": 20,
    "ConvergerPrint": True,
    "Executable": "",
    "Output": "U,S",
    "KeepResults": True,
    "EigenModeCount": 4,
    "EigenModeType": "S",
    "Integrator": DEFAULT_INTEGRATOR,
    "IntegratorParameters": {},
}
