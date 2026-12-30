"""Read a suanPan modal-recorder HDF5 file into a normalized modal result."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ...framework.diagnostics import DiagnosticBag
from ...framework.results.model import ModalMode, ModalResult
from .reader import Hdf5Dataset, Hdf5Error, read_numeric_datasets

__all__ = ["Hdf5Error", "Hdf5ModalReader", "ModalReadError"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog

_TRANSLATIONS = {"UX": 0, "UY": 1, "UZ": 2}
_DIRECTIONS = ("U1", "U2", "U3")
_MODAL_NAME = re.compile(r"^R\d+-Modal\.h5$")
_DOF_ORDER = ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")


class ModalReadError(RuntimeError):
    """Raised when a modal artifact is missing or inconsistent."""


class Hdf5ModalReader:
    """Read the ``R<tag>-Modal.h5`` file written by suanPan's ``Modal`` recorder."""

    def __init__(self, catalog: CapabilityCatalog) -> None:
        self.catalog = catalog

    def read_modal(self, inventory: object, manifest: Mapping[str, object]) -> ModalResult:
        """Read every mode shape and modal property from the run inventory."""
        path = _modal_path(inventory, manifest)
        datasets = read_numeric_datasets(path)
        bag = DiagnosticBag()

        nodes = _manifest_nodes(manifest)
        dofs_by_tag = _nodal_dofs(manifest, self.catalog, bag)
        frequency = datasets.get("/Frequency")
        if frequency is None:
            raise ModalReadError(f"{path} has no /Frequency dataset")
        modes_found = frequency.count
        declared = _declared_modes(manifest)
        if declared > 0 and modes_found < declared:
            bag.warning(
                "modal.mode.count",
                f"{path} stores {modes_found} modes but {declared} were requested",
                hint=(
                    "a frequency step requests at least one mode per unconstrained "
                    "degree of freedom"
                ),
            )
        if modes_found == 0:
            raise ModalReadError(f"{path} contains no modes")
        if len(frequency.shape) != 2 or frequency.shape[1] != 1:
            raise ModalReadError(f"{path} /Frequency has shape {frequency.shape}; expected (N, 1)")
        if not all(math.isfinite(value) for value in frequency.values):
            bag.error("modal.frequency.finite", "a modal frequency is not finite")

        participation, effective = _modal_properties(datasets, modes_found, bag)
        modes: list[ModalMode] = []
        for mode in range(1, modes_found + 1):
            displacement = _mode_shape(datasets, mode, nodes, dofs_by_tag, path, bag)
            eigen_frequency = float(frequency.values[mode - 1])
            modes.append(
                ModalMode(
                    number=mode,
                    eigenvalue=_eigenvalue(eigen_frequency),
                    frequency=eigen_frequency,
                    displacement=displacement,
                    participation={
                        direction: values[mode - 1] for direction, values in participation.items()
                    },
                    effective_mass={
                        direction: values[mode - 1] for direction, values in effective.items()
                    },
                )
            )

        return ModalResult(
            modes=tuple(modes),
            node_count=len(nodes),
            cell_count=_cell_count(manifest),
            fingerprint=_fingerprint(manifest),
            num_modes=declared,
            eigen_type=_declared_type(manifest),
            diagnostics=bag.items,
        )


def _modal_path(inventory: object, manifest: Mapping[str, object]) -> Path:
    analysis = manifest.get("analysis")
    declared = analysis.get("modal") if isinstance(analysis, Mapping) else None
    relative = declared.get("relative_path") if isinstance(declared, Mapping) else None
    root = Path(inventory.root).resolve()
    artifacts = {Path(path).resolve() for path in inventory.artifacts}
    if relative is not None:
        if not isinstance(relative, str) or Path(relative).is_absolute():
            raise ModalReadError("expected a relative modal recorder artifact path")
        candidates = artifacts & {(root / relative).resolve()}
    else:
        candidates = {path for path in artifacts if _MODAL_NAME.fullmatch(path.name)}
    if len(candidates) != 1:
        raise ModalReadError("expected exactly one matching modal recorder artifact")
    path = candidates.pop()
    if not path.is_relative_to(root) or not path.is_file():
        raise ModalReadError(f"missing or external modal recorder artifact {path}")
    return path


def _manifest_nodes(manifest: Mapping[str, object]) -> list[tuple[int, str]]:
    nodes: list[tuple[int, str]] = []
    for item in manifest.get("nodes", ()):  # type: ignore[union-attr]
        if isinstance(item, Mapping):
            nodes.append((int(item["tag"]), str(item["framework_id"])))
    if (
        not nodes
        or len({tag for tag, _ in nodes}) != len(nodes)
        or len({key for _, key in nodes}) != len(nodes)
    ):
        raise ModalReadError("expected a nonempty set of unique node tags and identifiers")
    return nodes


def _nodal_dofs(
    manifest: Mapping[str, object],
    catalog: CapabilityCatalog,
    bag: DiagnosticBag,
) -> dict[int, tuple[str, ...]]:
    dofs: dict[int, tuple[str, ...]] = {}
    for item in manifest.get("cells", ()):  # type: ignore[union-attr]
        if not isinstance(item, Mapping):
            continue
        formulation_key = str(item.get("formulation"))
        try:
            formulation = catalog.formulation(formulation_key)
        except KeyError:
            bag.error(
                "modal.formulation",
                f"manifest cell formulation {formulation_key!r} is not in the catalog",
            )
            continue
        keys = formulation.traits.nodal_dofs
        for tag in item.get("connectivity", ()):  # type: ignore[union-attr]
            node_tag = int(tag)
            existing = dofs.get(node_tag)
            if existing is None:
                dofs[node_tag] = tuple(keys)
                continue
            merged = set(existing) | set(keys)
            dofs[node_tag] = tuple(dof for dof in _DOF_ORDER if dof in merged)
    return dofs


def _mode_shape(
    datasets: Mapping[str, Hdf5Dataset],
    mode: int,
    nodes: Sequence[tuple[int, str]],
    dofs_by_tag: Mapping[int, tuple[str, ...]],
    path: Path,
    bag: DiagnosticBag,
) -> dict[str, tuple[float, float, float]]:
    displacement: dict[str, tuple[float, float, float]] = {}
    for tag, framework_id in nodes:
        dataset = datasets.get(f"/Mode {mode}/N{tag}")
        if dataset is None:
            bag.error(
                "modal.mode.node",
                f"{path} has no mode shape for mode {mode} node {tag}",
            )
            continue
        values = dataset.values
        if not all(map(math.isfinite, values)):
            bag.error("modal.mode.finite", f"non-finite displacement at mode {mode} node {tag}")
            continue
        dofs = dofs_by_tag.get(tag)
        if dofs is None:
            bag.error(
                "modal.mode.dofs",
                f"node {tag} in mode {mode} has no formulation to define its degrees of freedom",
            )
            continue
        if len(values) < len(dofs):
            bag.error(
                "modal.mode.components",
                f"mode {mode} node {tag} stores {len(values)} values but its formulation "
                f"declares {len(dofs)} degrees of freedom",
            )
            continue
        components = [0.0, 0.0, 0.0]
        for index, dof in enumerate(dofs):
            position = _TRANSLATIONS.get(dof)
            if position is not None:
                components[position] = float(values[index])
        displacement[framework_id] = (components[0], components[1], components[2])
    return displacement


def _modal_properties(
    datasets: Mapping[str, Hdf5Dataset],
    modes: int,
    bag: DiagnosticBag,
) -> tuple[dict[str, tuple[float, ...]], dict[str, tuple[float, ...]]]:
    participation: dict[str, tuple[float, ...]] = {}
    effective: dict[str, tuple[float, ...]] = {}
    for direction in _DIRECTIONS:
        for name, target in (("ParticipationFactor", participation), ("EffectiveMass", effective)):
            path = f"/{direction}/{name}"
            dataset = datasets.get(path)
            if dataset is None:
                continue
            if dataset.count != modes:
                bag.error(
                    "modal.property.count", f"{path} has {dataset.count} entries for {modes} modes"
                )
                continue
            if not all(map(math.isfinite, dataset.values)):
                bag.error("modal.property.finite", f"{path} contains non-finite values")
                continue
            target[direction] = dataset.values
    return participation, effective


def _eigenvalue(frequency: float) -> float | None:
    if not math.isfinite(frequency):
        return None
    return (2.0 * math.pi * frequency) ** 2


def _cell_count(manifest: Mapping[str, object]) -> int:
    cells = manifest.get("cells")
    return len(cells) if isinstance(cells, list | tuple) else 0


def _fingerprint(manifest: Mapping[str, object]) -> str:
    mesh = manifest.get("source_mesh")
    return str(mesh.get("fingerprint", "")) if isinstance(mesh, Mapping) else ""


def _declared_modes(manifest: Mapping[str, object]) -> int:
    analysis = manifest.get("analysis")
    modal = analysis.get("modal") if isinstance(analysis, Mapping) else None
    if isinstance(modal, Mapping):
        return int(modal.get("num_modes", 0))
    return 0


def _declared_type(manifest: Mapping[str, object]) -> str:
    analysis = manifest.get("analysis")
    modal = analysis.get("modal") if isinstance(analysis, Mapping) else None
    if isinstance(modal, Mapping):
        return str(modal.get("eigen_type", "S"))
    return "S"
