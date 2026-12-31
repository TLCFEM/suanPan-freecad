"""Start asynchronous suanPan runs from a FreeCAD analysis on the host thread."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..adapters.freecad.extract import extract_snapshot
from ..adapters.freecad.preferences import executable_preference
from ..adapters.freecad.publish import FreeCADPublisher
from ..adapters.hdf5.modal import Hdf5ModalReader
from ..adapters.suanpan.backend import SuanPanBackend
from ..adapters.suanpan.writer import ExportedInput, write_exported_input
from ..adapters.vtk.reader import VtkXmlReader
from ..catalog.registry import CATALOG
from ..framework.compiler import compile_snapshot
from ..framework.diagnostics import Diagnostic, DiagnosticBag, Severity
from ..framework.model import CompilationResult, DocumentSnapshot
from .importing import ImportOutcome, import_completed_run
from .runner import AnalysisRunner, RunSession
from .service import AnalysisService, RunOutcome
from .workspace import WorkspacePolicy, default_root

__all__ = [
    "ExportOutcome",
    "HostRun",
    "analysis_of",
    "compile_live_run",
    "export_model_input",
    "import_run_directory",
    "run_blocking",
    "solver_object",
    "start_run",
]


@dataclass(slots=True)
class HostRun:
    """A started run together with the snapshot and compilation it came from."""

    snapshot: DocumentSnapshot
    compilation: CompilationResult
    session: RunSession
    diagnostics: tuple[Diagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class ExportOutcome:
    """A compiled input deck written to a user-designated location."""

    compilation: CompilationResult
    exported: ExportedInput
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def succeeded(self) -> bool:
        """Return whether export completed without an error diagnostic."""
        return not any(item.severity is Severity.ERROR for item in self.diagnostics)

    @property
    def input_path(self) -> Path:
        """Return the path of the exported input deck."""
        return self.exported.input_path

    @property
    def manifest_path(self) -> Path | None:
        """Return the exported manifest path when a directory destination was used."""
        return self.exported.manifest_path


_SOLVER_MODULE = "suanpan_fem.adapters.freecad.solver"


def solver_object(analysis: object) -> object | None:
    """Return the suanPan solver object attached to *analysis*, if any."""
    for obj in getattr(analysis, "Group", ()):
        proxy = getattr(obj, "Proxy", None)
        if type(proxy).__module__ == _SOLVER_MODULE:
            return obj
    return None


def analysis_of(document: object, selected: object = None) -> object | None:
    """Return the analysis to run, preferring one that contains *selected*."""
    analyses = [obj for obj in getattr(document, "Objects", ()) if obj.TypeId == "Fem::FemAnalysis"]
    if not analyses:
        return None
    if selected is not None:
        if selected in analyses:
            return selected
        for analysis in analyses:
            if _contains(analysis, selected):
                return analysis
    return analyses[0]


def _contains(analysis: object, obj: object) -> bool:
    group = getattr(analysis, "Group", ())
    if obj in group:
        return True
    stack = list(getattr(obj, "InList", ()))
    seen: set[int] = set()
    while stack:
        candidate = stack.pop()
        if id(candidate) in seen:
            continue
        seen.add(id(candidate))
        if candidate is analysis:
            return True
        stack.extend(getattr(candidate, "InList", ()))
    return False


def _executable(analysis: object, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    solver = solver_object(analysis)
    if solver is not None:
        value = str(getattr(solver, "Executable", "") or "").strip()
        if value:
            return value
    return executable_preference()


def _extract_checked(
    document: object, analysis: object
) -> tuple[DocumentSnapshot, tuple[Diagnostic, ...]]:
    snapshot, diagnostics = extract_snapshot(document, analysis)
    extraction = DiagnosticBag()
    extraction.extend(diagnostics)
    extraction.raise_if_errors()
    return snapshot, diagnostics


def compile_live_run(
    document: object,
    analysis: object,
    snapshot: DocumentSnapshot,
    executable: str | None,
) -> tuple[CompilationResult, AnalysisService]:
    """Bind both FreeCAD solve paths to the mesh fingerprint of their compiled snapshot."""
    compilation = compile_snapshot(snapshot, CATALOG)
    publisher = FreeCADPublisher(
        document,
        analysis,
        compilation.fingerprint,
        keep_results=snapshot.solver.keep_results,
    )
    service = AnalysisService(
        CATALOG,
        SuanPanBackend(executable),
        VtkXmlReader(),
        publisher=publisher,
        modal_reader=Hdf5ModalReader(CATALOG),
    )
    return compilation, service


def start_run(
    document: object,
    analysis: object,
    *,
    executable: str | None = None,
    parent_directory: str | Path | None = None,
    run_id: str | None = None,
) -> HostRun:
    """Extract, compile, and start a run without blocking the caller.

    The returned session must be polled on the host thread, typically from a Qt timer.
    Publication therefore always happens on the thread that owns the document.
    """
    snapshot, diagnostics = _extract_checked(document, analysis)
    compilation, service = compile_live_run(
        document, analysis, snapshot, _executable(analysis, executable)
    )
    parent = Path(parent_directory) if parent_directory is not None else default_root()
    runner = AnalysisRunner(service, WorkspacePolicy(parent))
    collected = tuple(diagnostics) + tuple(compilation.diagnostics)
    session = runner.create_session(
        snapshot,
        run_id,
        compilation=compilation,
    )
    return HostRun(
        snapshot=snapshot,
        compilation=compilation,
        session=session,
        diagnostics=collected,
    )


def export_model_input(
    document: object,
    analysis: object,
    destination: str | Path,
    *,
    as_directory: bool | None = None,
) -> ExportOutcome:
    """Compile *analysis* and export its suanPan input deck to *destination*.

    Extraction and compilation follow the same pipeline as a solver run, but no executable is
    probed and no solver process is started. Extraction and compilation errors raise
    :class:`DiagnosticError` before anything is written. A directory destination receives
    ``model.supan`` and ``manifest.json``; a file destination receives only the deck.
    """
    snapshot, diagnostics = _extract_checked(document, analysis)
    compilation = compile_snapshot(snapshot, CATALOG)
    exported = write_exported_input(compilation, destination, as_directory=as_directory)
    return ExportOutcome(
        compilation=compilation,
        exported=exported,
        diagnostics=tuple(diagnostics) + tuple(compilation.diagnostics),
    )


def import_run_directory(
    document: object,
    analysis: object,
    run_directory: str | Path,
    *,
    base_name: str = "suanPan_results",
) -> ImportOutcome:
    """Import a completed run directory as a detached result without re-running the solver.

    The run's source-mesh fingerprint is intentionally not compared with *document*, so a
    persisted result can be attached to another document or to a rebuilt analysis. The result
    mesh is reconstructed from the manifest.
    """
    publisher = FreeCADPublisher(document, analysis, "", base_name=base_name)
    return import_completed_run(
        run_directory,
        CATALOG,
        VtkXmlReader(),
        publisher,
        modal_reader=Hdf5ModalReader(CATALOG),
    )


def run_blocking(
    document: object,
    analysis: object,
    *,
    executable: str | None = None,
    parent_directory: str | Path | None = None,
    run_id: str | None = None,
) -> tuple[HostRun, RunOutcome]:
    """Start a run and block until it is mapped, published, and finalised."""
    host_run = start_run(
        document,
        analysis,
        executable=executable,
        parent_directory=parent_directory,
        run_id=run_id,
    )
    return host_run, host_run.session.wait()
