"""Import completed run directories as detached results without re-executing the solver."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..framework.compiler.manifest import MANIFEST_SCHEMA_VERSION, MANIFEST_UNITS
from ..framework.diagnostics import Diagnostic, DiagnosticBag, Severity
from ..framework.execution.protocol import (
    DatasetReader,
    ModalReader,
    OutputInventory,
    RunCallbacks,
    RunState,
    RunWorkspace,
    read_manifest,
)
from ..framework.results.mapping import map_datasets
from ..framework.results.model import MappedResult, ModalResult, RecoveredResult
from ..framework.results.recovery import recover
from .status import scan_log

__all__ = ["ImportOutcome", "import_completed_run", "import_results"]


@dataclass(frozen=True, slots=True)
class ImportOutcome:
    """Result of importing a completed run directory."""

    manifest: Mapping[str, object]
    inventory: OutputInventory
    mapped: MappedResult | None
    recovered: RecoveredResult | None
    diagnostics: tuple[Diagnostic, ...] = ()
    published: object | None = None
    modal: ModalResult | None = None

    @property
    def succeeded(self) -> bool:
        """Return whether every import stage completed without an error diagnostic."""
        return not any(item.severity is Severity.ERROR for item in self.diagnostics)


def import_completed_run(
    run_directory: Path | str,
    catalog: object,
    reader: DatasetReader,
    publisher: object | None = None,
    modal_reader: ModalReader | None = None,
) -> ImportOutcome:
    """Map, recover, and optionally publish the results stored in *run_directory*.

    Detached import reuses the persisted manifest and artifacts of a finished run. The manifest
    mesh fingerprint is not compared with an open document, so the result can be attached to a
    different or rebuilt analysis; the result mesh is rebuilt from the manifest geometry.
    """
    directory = Path(run_directory).resolve()
    manifest_path = directory / "manifest.json"
    workspace = RunWorkspace(
        directory=directory,
        input_path=directory / "model.supan",
        manifest_path=manifest_path,
        log_path=directory / "solver.log",
        results_directory=directory / "results",
    )
    bag = DiagnosticBag()
    try:
        manifest = read_manifest(manifest_path)
        version = manifest.get("manifest_schema_version", MANIFEST_SCHEMA_VERSION)
        if type(version) is not int or version != MANIFEST_SCHEMA_VERSION:
            raise ValueError(f"unsupported manifest schema {version!r}")
        if ("manifest_schema_version" in manifest or "units" in manifest) and manifest.get(
            "units"
        ) != MANIFEST_UNITS:
            raise ValueError("the run does not declare the expected SI unit convention")
        inventory = _inventory(manifest, directory)
    except (OSError, ValueError, RecursionError) as error:
        bag.error("import.manifest", f"invalid run manifest at {manifest_path}: {error}")
        return ImportOutcome(
            {}, OutputInventory(root=directory, artifacts=()), None, None, bag.items
        )
    if not _is_completed(manifest):
        bag.error(
            "import.incomplete",
            f"run {directory} did not complete successfully; incomplete results are not imported",
            hint="import only a run whose manifest records completion status 'completed'",
        )
    if inventory.missing:
        names = ", ".join(str(item) for item in inventory.missing)
        bag.error("import.artifact", f"run artifacts are missing: {names}")
    if not inventory.artifacts:
        bag.error("import.artifacts", f"run {directory} contains no result artifacts")
    if bag.has_errors():
        return ImportOutcome(manifest, inventory, None, None, bag.items)

    scan_log(inventory.log_path, bag)
    return import_results(
        manifest,
        inventory,
        workspace,
        catalog,
        reader,
        modal_reader,
        publisher,
        bag,
        callbacks=RunCallbacks(),
        prefix="import",
    )


def import_results(
    manifest: Mapping[str, object],
    inventory: OutputInventory,
    workspace: RunWorkspace,
    catalog: object,
    reader: DatasetReader,
    modal_reader: ModalReader | None,
    publisher: object | None,
    bag: DiagnosticBag,
    *,
    callbacks: RunCallbacks,
    prefix: str,
) -> ImportOutcome:
    """Read, validate and publish results using the same rules for live and saved runs."""
    mapped = recovered = modal = published = None
    if bag.has_errors():
        return ImportOutcome(manifest, inventory, None, None, bag.items)
    callbacks.state(RunState.COLLECTING)
    if _is_eigen(manifest):
        try:
            if modal_reader is None:
                raise ValueError("no modal result reader is configured")
            modal = modal_reader.read_modal(inventory, manifest)
            bag.extend(modal.diagnostics)
        except Exception as error:
            bag.error(f"{prefix}.modal.reader", f"could not read modal results: {error}")
    else:
        try:
            datasets = reader.read(inventory)
        except Exception as error:
            bag.error(f"{prefix}.reader", f"could not read result datasets: {error}")
            return ImportOutcome(manifest, inventory, None, None, bag.items)
        callbacks.state(RunState.MAPPING)
        try:
            if not _sequence(manifest.get("outputs")):
                raise ValueError("no outputs declared")
            mapped, _ = map_datasets(datasets, manifest, catalog)
            recovered = recover(mapped, manifest, catalog)
            bag.extend(recovered.diagnostics)
        except (LookupError, TypeError, ValueError, ArithmeticError) as error:
            bag.error(f"{prefix}.mapping", f"invalid result or manifest data: {error}")

    if publisher is not None and not bag.has_errors():
        callbacks.state(RunState.PUBLISHING)
        try:
            if modal is not None:
                published = publisher.publish_modal(modal, workspace)
            else:
                published = publisher.publish(recovered, workspace)
        except Exception as error:
            bag.error(f"{prefix}.publish", f"could not publish results: {error}")
    return ImportOutcome(manifest, inventory, mapped, recovered, bag.items, published, modal)


def _is_eigen(manifest: Mapping[str, object]) -> bool:
    analysis = manifest.get("analysis")
    if not isinstance(analysis, Mapping):
        return False
    if analysis.get("kind") == "eigen":
        return True
    return isinstance(analysis.get("modal"), Mapping)


def _is_completed(manifest: Mapping[str, object]) -> bool:
    completion = manifest.get("completion")
    if not isinstance(completion, Mapping):
        return False
    if completion.get("status") != "completed":
        return False
    code = completion.get("exit_code")
    return type(code) is int and code == 0


def _inventory(manifest: Mapping[str, object], directory: Path) -> OutputInventory:
    artifacts = manifest.get("artifacts")
    declared = artifacts if isinstance(artifacts, Mapping) else {}
    expected = [str(item) for item in _sequence(declared.get("expected"))]
    recorded = [str(item) for item in _sequence(declared.get("inventory"))]
    for relative in (*expected, *recorded):
        path = Path(relative)
        if path.is_absolute() or not (directory / path).resolve().is_relative_to(directory):
            raise ValueError(f"artifact outside run directory: {relative!r}")
    top_level = tuple(directory / relative for relative in expected)
    missing = [path for path in top_level if not path.is_file()]
    missing.extend(
        directory / relative
        for relative in recorded
        if relative not in expected and not (directory / relative).is_file()
    )
    present = tuple(path for path in top_level if path.is_file())
    leaves = tuple(
        directory / relative
        for relative in recorded
        if relative not in expected and (directory / relative).is_file()
    )
    log_path = directory / "solver.log"
    completion = manifest.get("completion")
    exit_code = completion.get("exit_code") if isinstance(completion, Mapping) else None
    return OutputInventory(
        root=directory,
        artifacts=present,
        leaf_files=leaves,
        missing=tuple(missing),
        log_path=log_path if log_path.is_file() else None,
        exit_code=exit_code if isinstance(exit_code, int) else None,
    )


def _sequence(value: object) -> tuple[object, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return ()
