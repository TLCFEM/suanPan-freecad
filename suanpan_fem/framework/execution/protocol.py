"""Backend and execution interfaces shared by GUI and headless workflows."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ..diagnostics import Diagnostic
from ..model import CompilationResult
from ..results.model import MappedResult, ModalResult, NormalizedDataset

__all__ = [
    "BackendCapabilities",
    "BackendStatus",
    "BlockReference",
    "DatasetReader",
    "ModalReader",
    "OutputInventory",
    "PreparedRun",
    "RunCallbacks",
    "RunHandle",
    "RunManifest",
    "RunState",
    "RunWorkspace",
    "SolverBackend",
    "read_manifest",
]


class RunState(StrEnum):
    """Lifecycle state of one solver run."""

    IDLE = "idle"
    PREPARING = "preparing"
    RUNNING = "running"
    COLLECTING = "collecting"
    MAPPING = "mapping"
    PUBLISHING = "publishing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


RunManifest = Mapping[str, object]


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate key in run manifest")
    return record


def _finite_number(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number in run manifest: {token}")
    return value


def read_manifest(path: Path) -> dict[str, object]:
    """Load a run-local manifest and check the top-level record."""
    if path.is_symlink():
        raise ValueError("the run manifest must not be a symbolic link")
    manifest = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=_unique_keys,
        parse_float=_finite_number,
        parse_constant=_finite_number,
    )
    if not isinstance(manifest, dict):
        raise ValueError("expected a JSON object")
    return manifest


@dataclass(frozen=True, slots=True)
class BackendCapabilities:
    """Capabilities reported by a backend after probing its executable."""

    name: str
    executable: str
    version: str
    vtk: bool
    supported_cell_types: tuple[int, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RunWorkspace:
    """Unique directory layout owned by one run."""

    directory: Path
    input_path: Path
    manifest_path: Path
    log_path: Path
    results_directory: Path

    @classmethod
    def create(cls, parent: Path, run_id: str) -> RunWorkspace:
        """Create a new run workspace below *parent* without reusing existing files."""
        if not run_id or any(char in run_id for char in "/\\\0"):
            raise ValueError("run_id must be a nonempty filename component")
        parent.mkdir(parents=True, exist_ok=True)
        suffix = 0
        while True:
            name = f"run-{run_id}" + (f"_{suffix:03d}" if suffix else "")
            directory = parent / name
            try:
                directory.mkdir()
            except FileExistsError:
                suffix += 1
            else:
                break
        workspace = cls.at(directory)
        workspace.results_directory.mkdir()
        return workspace

    @classmethod
    def at(cls, directory: Path) -> RunWorkspace:
        """Describe the standard run layout without creating or changing files."""
        return cls(
            directory=directory,
            input_path=directory / "model.supan",
            manifest_path=directory / "manifest.json",
            log_path=directory / "solver.log",
            results_directory=directory / "results",
        )


@dataclass(frozen=True, slots=True)
class PreparedRun:
    """A compiled model written into a run workspace and ready to execute."""

    workspace: RunWorkspace
    compilation: CompilationResult
    command_line: tuple[str, ...]


@dataclass(slots=True)
class RunCallbacks:
    """Progress hooks invoked while a run executes."""

    on_output: Callable[[str], None] | None = None
    on_state: Callable[[RunState], None] | None = None

    def output(self, text: str) -> None:
        """Forward one decoded output chunk."""
        if self.on_output is not None:
            self.on_output(text)

    def state(self, state: RunState) -> None:
        """Forward a lifecycle transition."""
        if self.on_state is not None:
            self.on_state(state)


@dataclass(slots=True)
class RunHandle:
    """Attached to a running backend process."""

    workspace: RunWorkspace
    command_line: tuple[str, ...]
    prepared: PreparedRun | None = None
    process: object | None = None
    reader: object | None = None
    exit_code: int | None = None
    cancelled: bool = False
    cancel_requested: float | None = None
    output_error: str | None = None


@dataclass(frozen=True, slots=True)
class BlockReference:
    """One named multiblock entry and the leaf dataset it references."""

    artifact: Path
    name: str
    dataset: Path | None = None


@dataclass(frozen=True, slots=True)
class OutputInventory:
    """Artifacts discovered after a run, including referenced leaf datasets."""

    root: Path
    artifacts: tuple[Path, ...]
    leaf_files: tuple[Path, ...] = ()
    blocks: tuple[BlockReference, ...] = ()
    unclaimed: tuple[Path, ...] = ()
    missing: tuple[Path, ...] = ()
    log_path: Path | None = None
    exit_code: int | None = None


@dataclass(frozen=True, slots=True)
class BackendStatus:
    """Host-independent status snapshot for display and logging."""

    state: RunState
    executable: str | None = None
    version: str | None = None
    capabilities: BackendCapabilities | None = None
    run_directory: str | None = None
    input_path: str | None = None
    command_line: tuple[str, ...] = ()
    process_id: int | None = None
    elapsed: float = 0.0
    analysis_time: float | None = None
    log_tail: tuple[str, ...] = ()
    log_sequence: int = 0
    diagnostics: tuple[Diagnostic, ...] = ()

    def log_since(self, sequence: int) -> tuple[str, ...]:
        """Return buffered log lines recorded after *sequence*.

        ``sequence`` is a previously observed :attr:`log_sequence`. The result may be shorter
        than the number of new lines because :attr:`log_tail` is bounded and may already have
        dropped older output.
        """
        first = self.log_sequence - len(self.log_tail)
        return self.log_tail[max(0, sequence - first) :]


class SolverBackend(Protocol):
    """Backend contract for preparation, execution, and artifact collection."""

    def inspect(self) -> BackendCapabilities:
        """Probe and return the backend's capabilities."""

    def prepare(self, compilation: CompilationResult, workspace: RunWorkspace) -> PreparedRun:
        """Write the input deck and manifest into *workspace*."""

    def start(self, prepared: PreparedRun, callbacks: RunCallbacks) -> RunHandle:
        """Start the solver process and return a handle."""

    def wait(self, handle: RunHandle) -> int:
        """Wait for the process to finish and return the exit code."""

    def cancel(self, handle: RunHandle) -> None:
        """Request cancellation of a running process."""

    def collect_outputs(self, handle: RunHandle) -> OutputInventory:
        """Collect the artifacts produced by the completed run."""

    def finish(self, handle: RunHandle, state: RunState) -> None:
        """Persist the terminal state after application validation."""


class DatasetReader(Protocol):
    """Reads an output inventory into normalized datasets."""

    def read(self, inventory: OutputInventory) -> tuple[NormalizedDataset, ...]:
        """Read every referenced dataset."""


class ModalReader(Protocol):
    """Reads an eigen-analysis modal recorder artifact into a normalized result."""

    def read_modal(self, inventory: OutputInventory, manifest: RunManifest) -> ModalResult:
        """Read every mode shape and modal property."""


class ResultMapper(Protocol):
    """Maps normalized datasets onto the source mesh."""

    def map(self, datasets: tuple[NormalizedDataset, ...], manifest: RunManifest) -> MappedResult:
        """Return mapped fields and diagnostics."""


@dataclass(frozen=True, slots=True)
class RunResult:
    """Completed outcome of one analysis run."""

    compilation: CompilationResult
    inventory: OutputInventory
    mapped: MappedResult | None
    diagnostics: tuple[Diagnostic, ...] = ()
    published: object | None = None
    extra: Mapping[str, object] = field(default_factory=dict)
