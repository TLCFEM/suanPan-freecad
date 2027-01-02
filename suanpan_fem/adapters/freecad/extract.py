"""Document-to-snapshot extraction for FreeCAD FEM analyses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import FreeCAD
from femmesh import meshsetsgetter
from femtools import femutils, membertools

from ...catalog.analysis import ANALYSIS_PROCEDURES, storage_controls
from ...catalog.convergers import CONVERGERS, DEFAULT_CONVERGER
from ...catalog.formulations import FORMULATIONS, FormulationDefinition
from ...catalog.integrators import DEFAULT_INTEGRATOR, INTEGRATORS
from ...framework.diagnostics import DiagnosticBag
from ...framework.fields import ValueType
from ...framework.identity import EntityRef, OriginRef
from ...framework.model import (
    AnalysisMemberRecord,
    AnalysisSettings,
    DocumentIdentity,
    DocumentSnapshot,
    FormulationAssignment,
    OutputRequest,
    OutputStrategy,
    SolverPreferences,
)
from ...framework.units import TIME, Quantity
from . import conditions, constraints, materials, mesh

__all__ = ["ExtractionError", "extract_snapshot", "select_mesh"]

_SOLID_DOFS = ("UX", "UY", "UZ")
_MEMBRANE_DOFS = ("UX", "UY")
_SHELL_DOFS = ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
_TRUSS_2D_DOFS = ("UX", "UY")
_TRUSS_3D_DOFS = ("UX", "UY", "UZ")
_BEAM_2D_DOFS = ("UX", "UY", "ROTZ")
_BEAM_3D_DOFS = ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
_MODEL_SPACES = ("3D", "plane stress", "plane strain")
_LINE_BEHAVIORS = ("beam", "truss")

_SUPPORTED_TYPES = (
    "Fem::FemMeshObject",
    "App::MaterialObject",
    "Fem::ConstraintFixed",
    "Fem::ConstraintDisplacement",
    "Fem::ConstraintForce",
    "Fem::ConstraintPressure",
    "Fem::ElementGeometry2D",
    "Fem::ElementGeometry1D",
    "Fem::ElementRotation1D",
    "Fem::FemSolverObject",
)

_IGNORED_TYPES = (
    "Fem::FemResultObject",
    "Fem::FemPostObject",
)


class ExtractionError(RuntimeError):
    """Raised when a document cannot be converted into a snapshot."""


def _origin(document: str, obj: object) -> OriginRef:
    return OriginRef(
        document=document,
        object_id=int(getattr(obj, "ID", 0) or 0),
        label=str(getattr(obj, "Label", "")),
        object_type=str(getattr(obj, "TypeId", "")),
    )


def _host_version() -> str:
    version = FreeCAD.Version()
    return ".".join(str(part) for part in version[:3])


def select_mesh(analysis: object) -> object | None:
    """Return the single mesh object referenced by an analysis."""
    try:
        return membertools.get_mesh_to_solve(analysis)
    except Exception:
        return None


_SUANPAN_SOLVER_MODULE = "suanpan_fem.adapters.freecad.solver"


def _select_solver(analysis: object) -> object | None:
    solvers = [
        obj
        for obj in getattr(analysis, "Group", ())
        if femutils.is_derived_from(obj, "Fem::FemSolverObject")
    ]
    for solver in solvers:
        proxy = getattr(solver, "Proxy", None)
        if type(proxy).__module__ == _SUANPAN_SOLVER_MODULE:
            return solver
    return solvers[0] if solvers else None


def extract_snapshot(document: object, analysis: object) -> tuple[DocumentSnapshot, tuple]:
    """Extract an immutable snapshot from a FreeCAD analysis on the host thread."""
    bag = DiagnosticBag()
    document_id = str(getattr(document, "Name", "document"))
    mesh_obj = select_mesh(analysis)
    if mesh_obj is None:
        raise ExtractionError("the analysis contains no FEM mesh object")
    solver = _select_solver(analysis)
    member = membertools.AnalysisMember(analysis)
    mesh_error = None
    try:
        sets = meshsetsgetter.MeshSetsGetter(analysis, solver, mesh_obj, member)
        sets.get_mesh_sets()
    except Exception as error:
        mesh_error = str(error)

    extraction, mesh_diagnostics = mesh.extract_mesh(mesh_obj, document_id)
    bag.extend(mesh_diagnostics)
    if extraction is None:
        raise ExtractionError(_first_error(mesh_diagnostics, "mesh extraction failed"))
    if mesh_error is not None:
        bag.warning(
            "freecad.mesh.sets",
            f"could not resolve mesh sets with FreeCAD helpers: {mesh_error}",
            _origin(document_id, mesh_obj),
            hint="material and condition references are still read from each analysis member",
        )

    snapshot_mesh = extraction.snapshot
    cell_ids = tuple(cell.key for cell in snapshot_mesh.cells)
    line_behavior = _line_behavior(solver)
    model_space, analysis_dimension = _analysis_space(
        solver, extraction, bag, document_id, mesh_obj
    )
    membrane_formulation = _membrane_formulation(
        solver, extraction, analysis_dimension, line_behavior, document_id, bag
    )
    active_dofs = (
        membrane_formulation.traits.nodal_dofs
        if membrane_formulation is not None
        else _active_dofs(extraction, analysis_dimension, line_behavior)
    )
    plane_type = None
    if analysis_dimension == 2:
        plane_type = 1 if model_space == "plane strain" else 0

    material_assignments, material_diagnostics = materials.extract_materials(
        member, cell_ids, document_id, plane_type=plane_type
    )
    bag.extend(material_diagnostics)
    section_assignments, section_diagnostics = materials.extract_sections(
        member,
        cell_ids,
        analysis_dimension,
        document_id,
        line_behavior=line_behavior,
    )
    bag.extend(section_diagnostics)
    orientation_assignments, orientation_diagnostics = materials.extract_orientations(
        member,
        snapshot_mesh,
        analysis_dimension,
        document_id,
        line_behavior=line_behavior,
    )
    bag.extend(orientation_diagnostics)
    supports, support_amplitudes, support_diagnostics = conditions.extract_supports(
        member,
        snapshot_mesh,
        active_dofs,
        document_id,
    )
    bag.extend(support_diagnostics)
    loads, load_amplitudes, load_diagnostics = conditions.extract_loads(
        member, snapshot_mesh, getattr(mesh_obj, "FemMesh", None), document_id
    )
    bag.extend(load_diagnostics)
    generic_constraints, constraint_amplitudes, constraint_diagnostics = (
        constraints.extract_constraints(analysis, snapshot_mesh, active_dofs, document_id)
    )
    bag.extend(constraint_diagnostics)

    outputs = _requested_outputs(solver)
    step_time = _step_time(solver)
    procedure = _analysis_procedure(solver)
    integrator, integrator_parameters = _integrator_settings(solver, procedure, bag)
    element_parameters = _element_parameters(solver, bag)
    analysis_settings = AnalysisSettings(
        procedure=procedure,
        outputs=tuple(OutputRequest(key, OutputStrategy.FINAL_SNAPSHOT) for key in outputs),
        dimension=analysis_dimension,
        controls=_analysis_controls(solver, step_time),
        nlgeom=_nlgeom(solver),
        step_time=step_time,
        step_parameters=_step_parameters(solver),
        integrator=integrator,
        integrator_parameters=integrator_parameters,
        element_parameters=element_parameters,
    )
    preferences = SolverPreferences(
        name="suanPan",
        executable=_solver_executable(solver) or None,
        keep_results=bool(getattr(solver, "KeepResults", False)),
    )
    members = _member_records(analysis, document_id, solver, bag)

    formulation_assignments: tuple[FormulationAssignment, ...] = ()
    if membrane_formulation is not None and solver is not None:
        origin = _origin(document_id, solver)
        formulation_assignments = (
            FormulationAssignment(
                EntityRef("formulation", str(getattr(solver, "Name", "solver")), origin),
                membrane_formulation.key,
                cell_ids,
                origin,
            ),
        )
    snapshot = DocumentSnapshot(
        DocumentIdentity(document_id, str(getattr(document, "Label", "")), _host_version()),
        snapshot_mesh,
        formulation_assignments,
        material_assignments,
        section_assignments,
        supports,
        loads,
        analysis_settings,
        preferences,
        members,
        orientation_assignments,
        (*support_amplitudes, *load_amplitudes, *constraint_amplitudes),
        generic_constraints,
    )
    return snapshot, bag.items


def _analysis_space(
    solver: object | None,
    extraction: mesh.MeshExtraction,
    bag: DiagnosticBag,
    document: str,
    mesh_obj: object,
) -> tuple[str, int]:
    raw = getattr(solver, "ModelSpace", None) if solver is not None else None
    if raw in _MODEL_SPACES:
        model_space = str(raw)
    elif extraction.dimension == 3:
        model_space = "3D"
    else:
        # Analyses saved before ModelSpace existed used face meshes as membranes.
        model_space = "plane stress"
    if extraction.dimension == 3 and model_space != "3D":
        bag.error(
            "freecad.model_space.mesh",
            f"ModelSpace {model_space!r} requires a planar mesh, but the selected mesh has "
            "non-planar elements",
            _origin(document, mesh_obj),
        )
        return "3D", 3
    if extraction.dimension == 2 and model_space != "3D":
        return model_space, 2
    return model_space, 3


def _line_behavior(solver: object | None) -> str:
    raw = getattr(solver, "LineBehavior", None) if solver is not None else None
    return str(raw) if raw in _LINE_BEHAVIORS else "beam"


def _membrane_formulation(
    solver: object | None,
    extraction: mesh.MeshExtraction,
    analysis_dimension: int,
    line_behavior: str,
    document: str,
    bag: DiagnosticBag,
) -> FormulationDefinition | None:
    raw = getattr(solver, "MembraneFormulation", None) if solver is not None else None
    if raw in (None, "", "default"):
        return None
    origin = _origin(document, solver)
    if _is_line(extraction) or extraction.dimension != 2 or analysis_dimension != 2:
        bag.error(
            "freecad.formulation.membrane",
            f"MembraneFormulation {raw!r} requires a planar face mesh in plane stress or "
            "plane strain",
            origin,
        )
        return None
    requested = str(raw)
    definition = FORMULATIONS.get(requested)
    if definition is None or not definition.key.startswith("membrane."):
        lowered = requested.lower()
        definition = next(
            (
                candidate
                for candidate in FORMULATIONS.values()
                if candidate.key.startswith("membrane.")
                and lowered
                in {
                    candidate.key.lower(),
                    candidate.key.split(".", 1)[1].lower(),
                    candidate.command.tokens[-1].lower(),
                }
            ),
            None,
        )
    if definition is None:
        bag.error(
            "freecad.formulation.unknown",
            f"MembraneFormulation {raw!r} is not a membrane formulation",
            origin,
        )
        return None
    mismatched = sorted(
        {
            cell.topology_key
            for cell in extraction.snapshot.cells
            if cell.topology_key != definition.traits.topology_key
        }
    )
    if mismatched:
        bag.error(
            "freecad.formulation.topology",
            f"MembraneFormulation {definition.key!r} requires {definition.traits.topology_key!r} "
            f"cells, but the mesh contains {', '.join(mismatched)}",
            origin,
        )
        return None
    return definition


def _is_line(extraction: mesh.MeshExtraction) -> bool:
    cells = extraction.snapshot.cells
    return bool(cells) and all(cell.topology_key == "line2" for cell in cells)


def _active_dofs(
    extraction: mesh.MeshExtraction,
    analysis_dimension: int,
    line_behavior: str,
) -> tuple[str, ...]:
    if _is_line(extraction):
        if line_behavior == "truss":
            return _TRUSS_2D_DOFS if analysis_dimension == 2 else _TRUSS_3D_DOFS
        return _BEAM_2D_DOFS if analysis_dimension == 2 else _BEAM_3D_DOFS
    if extraction.dimension == 3:
        return _SOLID_DOFS
    if analysis_dimension == 3:
        return _SHELL_DOFS
    return _MEMBRANE_DOFS


def _analysis_procedure(solver: object | None) -> str:
    raw = getattr(solver, "AnalysisType", None) if solver is not None else None
    if raw is None:
        return "linear_static"
    return ANALYSIS_PROCEDURES.get(str(raw), str(raw))


def _step_time(solver: object | None) -> Quantity:
    raw = getattr(solver, "StepTime", None) if solver is not None else None
    if raw is None:
        return Quantity(1.0, TIME)
    return Quantity(float(raw), TIME)


def _analysis_controls(solver: object | None, step_time: Quantity) -> Mapping[str, object]:
    if solver is None:
        return {}
    if _analysis_procedure(solver) == "eigen":
        return storage_controls(
            sparse=bool(getattr(solver, "SparseMatrix", False)),
            symmetric=bool(getattr(solver, "SymmetricMatrix", False)),
        )
    controls: dict[str, object] = {}
    fixed = getattr(solver, "FixedStepSize", None)
    if fixed is not None:
        controls["fixed_step_size"] = bool(fixed)
    # Zero step sizes follow the step period, matching suanPan's step defaults and keeping a
    # longer period a single increment instead of a saturated ramp.
    for key, attribute in (
        ("ini_step_size", "InitialStepSize"),
        ("max_step_size", "MaximumStepSize"),
    ):
        value = getattr(solver, attribute, None)
        if value is not None:
            seconds = float(value)
            controls[key] = Quantity(step_time.value if seconds == 0.0 else seconds, TIME)
    minimum = getattr(solver, "MinimumStepSize", None)
    if minimum is not None:
        controls["min_step_size"] = Quantity(float(minimum), TIME)
    substeps = getattr(solver, "MaxSubsteps", None)
    if substeps is not None:
        controls["max_substep"] = int(substeps)
    sparse = getattr(solver, "SparseMatrix", None)
    symmetric = getattr(solver, "SymmetricMatrix", None)
    if sparse is not None or symmetric is not None:
        controls.update(
            storage_controls(
                sparse=True if sparse is None else bool(sparse),
                symmetric=False if symmetric is None else bool(symmetric),
            )
        )
    raw_converger = getattr(solver, "ConvergerType", None)
    converger_type = (
        DEFAULT_CONVERGER if raw_converger is None else _resolve_converger_type(raw_converger)
    )
    converger: dict[str, object] = {"type": converger_type}
    definition = CONVERGERS.get(converger_type)
    if definition is None or definition.has_tolerance:
        tolerance = getattr(solver, "ConvergenceTolerance", None)
        if tolerance is not None:
            converger["tolerance"] = float(tolerance)
    iterations = getattr(solver, "MaxIterations", None)
    if iterations is not None:
        converger["iteration"] = int(iterations)
    print_flag = getattr(solver, "ConvergerPrint", None)
    if print_flag is not None:
        converger["print_flag"] = 1 if print_flag else 0
    controls["converger"] = converger
    return controls


def _resolve_converger_type(raw: object) -> str:
    token = str(raw)
    if token in CONVERGERS:
        return token
    lowered = token.lower()
    for key, definition in CONVERGERS.items():
        if lowered in (key.lower(), definition.solver_token.lower()):
            return key
    return token


def _step_parameters(solver: object | None) -> Mapping[str, object]:
    if solver is None or _analysis_procedure(solver) != "eigen":
        return {}
    count = getattr(solver, "EigenModeCount", None)
    mode_type = getattr(solver, "EigenModeType", None)
    parameters: dict[str, object] = {"num_mode": 4 if count is None else int(count)}
    if mode_type is not None:
        parameters["type"] = str(mode_type)
    return parameters


def _resolve_integrator_key(raw: object) -> str:
    token = str(raw)
    if token in INTEGRATORS:
        return token
    lowered = token.lower()
    for key, definition in INTEGRATORS.items():
        if lowered in (key.lower(), definition.solver_token.lower()):
            return key
    return token


def _integrator_settings(
    solver: object | None,
    procedure: str,
    bag: DiagnosticBag,
) -> tuple[str | None, Mapping[str, object]]:
    if solver is None or procedure != "dynamic":
        return None, {}
    raw_key = getattr(solver, "Integrator", None)
    key = DEFAULT_INTEGRATOR if raw_key is None else _resolve_integrator_key(raw_key)

    raw_parameters = getattr(solver, "IntegratorParameters", None)
    if not raw_parameters:
        return key, {}
    if not isinstance(raw_parameters, Mapping):
        bag.error(
            "freecad.integrator.parameter",
            "IntegratorParameters must be a parameter map",
        )
        return key, {}

    definition = INTEGRATORS.get(key)
    parameters: dict[str, object] = {}
    for raw_name, raw_value in raw_parameters.items():
        name = str(raw_name).strip().lower()
        if not name:
            bag.error(
                "freecad.integrator.parameter",
                "integrator parameter names must not be empty",
            )
            continue
        declaration = (
            definition.parameter(name)
            if definition is not None and name in definition.parameter_names
            else None
        )
        parsed = _parse_declared_parameter(raw_value, declaration)
        if parsed is None:
            bag.error(
                "freecad.integrator.parameter",
                f"integrator parameter {name!r} must have a numeric value",
            )
            continue
        parameters[name] = parsed
    return key, parameters


def _parse_declared_parameter(
    raw_value: object,
    declaration: object,
) -> object | None:
    kind = getattr(declaration, "value_type", None)
    try:
        if kind is ValueType.INTEGER:
            if isinstance(raw_value, bool):
                return None
            return int(raw_value) if isinstance(raw_value, int) else int(str(raw_value).strip())
        if kind is ValueType.REAL:
            if isinstance(raw_value, bool):
                return None
            return float(raw_value)
        if kind is ValueType.FLAG:
            if isinstance(raw_value, bool):
                return raw_value
            token = str(raw_value).strip().lower()
            if token in {"true", "1", "yes", "on"}:
                return True
            if token in {"false", "0", "no", "off"}:
                return False
            return None
        if kind in (ValueType.TEXT, ValueType.KEYWORD, ValueType.CHOICE):
            return str(raw_value)
        if isinstance(raw_value, bool):
            return None
        return float(raw_value)
    except (TypeError, ValueError):
        return None


def _element_parameters(
    solver: object | None,
    bag: DiagnosticBag,
) -> dict[str, dict[str, object]]:
    """Parse solver element option entries such as ``membrane.cp4.penalty``."""
    if solver is None:
        return {}
    raw_parameters = getattr(solver, "ElementParameters", None)
    if not raw_parameters:
        return {}
    if not isinstance(raw_parameters, Mapping):
        bag.error(
            "freecad.element.parameter",
            "ElementParameters must be a parameter map",
        )
        return {}

    parsed: dict[str, dict[str, object]] = {}
    seen: set[tuple[str, str]] = set()
    for raw_key, raw_value in raw_parameters.items():
        key = str(raw_key).strip()
        if "." not in key:
            bag.error(
                "freecad.element.parameter",
                f"element parameter key {key!r} must be '<formulation>.<option>'",
            )
            continue
        formulation_key, name = key.rsplit(".", 1)
        formulation_key = formulation_key.strip()
        name = name.strip()
        definition = FORMULATIONS.get(formulation_key)
        if definition is None:
            bag.error(
                "freecad.element.parameter",
                f"element parameter {key!r} references unknown formulation {formulation_key!r}",
            )
            continue
        declaration = next(
            (item for item in definition.option_fields if item.key == name),
            None,
        )
        if declaration is None:
            bag.error(
                "freecad.element.parameter",
                f"formulation {formulation_key!r} has no element option {name!r}",
            )
            continue
        identity = (formulation_key, name)
        if identity in seen:
            bag.error(
                "freecad.element.parameter",
                f"element parameter {key!r} is repeated",
            )
            continue
        value = _parse_declared_parameter(raw_value, declaration)
        if value is None:
            bag.error(
                "freecad.element.parameter",
                f"element parameter {key!r} has an invalid value {raw_value!r}",
            )
            continue
        problems = declaration.validate(value)
        if problems:
            bag.error(
                "freecad.element.parameter",
                f"element parameter {key!r}: {'; '.join(problems)}",
            )
            continue
        seen.add(identity)
        parsed.setdefault(formulation_key, {})[name] = value
    return parsed


def _nlgeom(solver: object | None) -> bool:
    if solver is None:
        return False
    value = getattr(solver, "nlgeom", getattr(solver, "GeometricalNonlinearity", False))
    return bool(value)


def _requested_outputs(solver: object | None) -> tuple[str, ...]:
    raw = getattr(solver, "Output", None) if solver is not None else None
    if raw is None or raw == "":
        return ("U", "S")
    if isinstance(raw, str):
        tokens = [token.strip().upper() for token in raw.replace(";", ",").split(",")]
    else:
        tokens = [str(token).strip().upper() for token in raw]
    # Native FreeCAD results always need displacements, even for scalar-only selections.
    return tuple(dict.fromkeys(["U", *(token for token in tokens if token)]))


def _solver_executable(solver: object | None) -> str:
    if solver is None:
        return ""
    value = getattr(solver, "Executable", "")
    return str(value or "")


def _member_records(
    analysis: object,
    document: str,
    solver: object | None,
    bag: DiagnosticBag,
) -> tuple[AnalysisMemberRecord, ...]:
    records: list[AnalysisMemberRecord] = []
    for index, obj in enumerate(getattr(analysis, "Group", ()) or (), start=1):
        origin = _origin(document, obj)
        label = str(getattr(obj, "Label", ""))
        object_type = str(getattr(obj, "TypeId", ""))
        if obj is solver or constraints.is_generic_constraint(obj):
            disposition, reason = "supported", None
        elif _matches(obj, _IGNORED_TYPES):
            disposition, reason = "ignored", "not part of the solver input"
        elif _matches(obj, _SUPPORTED_TYPES):
            disposition, reason = "supported", None
        else:
            disposition, reason = "unsupported", f"{object_type} is not supported"
            bag.error(
                "freecad.member.unsupported",
                f"analysis member {label!r} of type {object_type} is not supported",
                origin,
            )
        records.append(
            AnalysisMemberRecord(
                EntityRef("member", str(getattr(obj, "Name", index)), origin),
                label,
                object_type,
                disposition,
                reason,
            )
        )
    return tuple(records)


def _matches(obj: object, types: Sequence[str]) -> bool:
    return any(femutils.is_derived_from(obj, type_name) for type_name in types)


def _first_error(diagnostics: Sequence, fallback: str) -> str:
    from ...framework.diagnostics import Severity

    for diagnostic in diagnostics:
        if diagnostic.severity is Severity.ERROR:
            return diagnostic.message
    return fallback
