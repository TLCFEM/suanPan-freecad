"""Validate and import live or previously completed solver results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..framework.compiler.manifest import MANIFEST_SCHEMA_VERSION, MANIFEST_UNITS
from ..framework.diagnostics import Diagnostic, DiagnosticBag, has_errors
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

__all__ = ["ImportOutcome", "import_completed_run", "import_results", "read_result_manifest"]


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
        return not has_errors(self.diagnostics)


def read_result_manifest(workspace: RunWorkspace) -> dict[str, object]:
    """Check result schema and units, allowing legacy runs without either declaration."""
    manifest = read_manifest(workspace.manifest_path)
    version = manifest.get("manifest_schema_version", MANIFEST_SCHEMA_VERSION)
    if type(version) is not int or version != MANIFEST_SCHEMA_VERSION:
        raise ValueError(f"unsupported manifest schema {version!r}")
    legacy = "manifest_schema_version" not in manifest and "units" not in manifest
    if not legacy and manifest.get("units") != MANIFEST_UNITS:
        raise ValueError("the run does not declare the expected SI unit convention")
    return manifest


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
    workspace = RunWorkspace.at(directory)
    bag = DiagnosticBag()
    try:
        manifest = read_result_manifest(workspace)
        inventory = _inventory(manifest, workspace)
    except (OSError, ValueError, RecursionError) as error:
        bag.error("import.manifest", f"invalid run manifest at {workspace.manifest_path}: {error}")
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
            outputs = manifest.get("outputs")
            if not isinstance(outputs, list | tuple) or not outputs:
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


def _inventory(manifest: Mapping[str, object], workspace: RunWorkspace) -> OutputInventory:
    declared = manifest.get("artifacts")
    if not isinstance(declared, Mapping):
        raise ValueError("manifest artifacts must be an object")
    directory = workspace.directory

    def paths(key: str) -> dict[Path, None]:
        entries = declared.get(key, [])
        if not isinstance(entries, list):
            raise ValueError(f"artifacts.{key} must be a list")
        result = {}
        for entry in entries:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(f"invalid artifact path in {key}: {entry!r}")
            path = (directory / entry).resolve()
            if Path(entry).is_absolute() or not path.is_relative_to(directory):
                raise ValueError(f"artifact outside run directory: {entry!r}")
            if path in result:
                raise ValueError(f"duplicate artifact in {key}: {entry!r}")
            result[path] = None
        return result

    expected = paths("expected")
    recorded = paths("inventory")
    artifacts, leaves, missing = [], [], []
    for path in expected | recorded:
        if not path.is_file():
            missing.append(path)
        elif path in expected:
            artifacts.append(path)
        else:
            leaves.append(path)
    completion = manifest.get("completion")
    exit_code = completion.get("exit_code") if isinstance(completion, Mapping) else None
    return OutputInventory(
        root=directory,
        artifacts=tuple(artifacts),
        leaf_files=tuple(leaves),
        missing=tuple(missing),
        log_path=workspace.log_path if workspace.log_path.is_file() else None,
        exit_code=exit_code if type(exit_code) is int else None,
    )
