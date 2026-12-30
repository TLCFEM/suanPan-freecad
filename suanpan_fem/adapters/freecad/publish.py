"""Create native FreeCAD FEM result objects from recovered framework fields."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping, Sequence
from pathlib import Path

import Fem
import FreeCAD
import ObjectsFem
from feminout import importToolsFem
from femresult import resulttools

from ...framework.execution.protocol import read_manifest
from ...framework.results.model import ModalMode, ModalResult, RecoveredResult

__all__ = ["FreeCADPublisher", "PublicationError"]

_MM_PER_M = 1000.0
_MPA_PER_PA = 1.0e-6


class PublicationError(RuntimeError):
    """Raised when a recovered result cannot be attached to the document."""


class FreeCADPublisher:
    """Publish one recovered result as a native FreeCAD mechanical result object."""

    def __init__(
        self,
        document: object,
        analysis: object,
        expected_fingerprint: str,
        base_name: str = "suanPan_results",
        keep_results: bool = True,
    ) -> None:
        self.document = document
        self.analysis = analysis
        self.expected_fingerprint = expected_fingerprint
        self.base_name = base_name
        self.keep_results = keep_results

    def publish(self, recovered: RecoveredResult, workspace: object) -> object:
        """Validate the mesh fingerprint and create the result objects."""
        if self.expected_fingerprint and recovered.fingerprint != self.expected_fingerprint:
            raise PublicationError(
                "the result source-mesh fingerprint does not match the open document; "
                "refusing to publish a stale result"
            )
        manifest = _load_manifest(workspace)
        node_index = _node_index(manifest)
        cell_entries = _cell_entries(manifest, node_index)

        fem_mesh = _build_result_mesh(manifest, cell_entries)
        base = self._unique_name()
        created: list[object] = []
        try:
            result_mesh = ObjectsFem.makeMeshResult(self.document, f"{base}_Mesh")
            created.append(result_mesh)
            result_mesh.FemMesh = fem_mesh
            result_obj = ObjectsFem.makeResultMechanical(self.document, base)
            created.append(result_obj)
            result_obj.Mesh = result_mesh

            result_set = _result_set(recovered, node_index)
            importToolsFem.fill_femresult_mechanical(result_obj, result_set)
            self.analysis.addObject(result_obj)

            result_obj = resulttools.add_disp_apps(result_obj)
            if result_obj.NodeStressXX:
                result_obj = resulttools.add_von_mises(result_obj)
                result_obj = resulttools.add_principal_stress_std(result_obj)
            resulttools.fill_femresult_stats(result_obj)
            result_obj.recompute()
        except Exception:
            self._discard(created)
            raise
        if not self.keep_results:
            self._purge_previous((result_obj,))
        return result_obj

    def publish_modal(self, modal: ModalResult, workspace: object) -> tuple[object, ...]:
        """Create one native FreeCAD result object for every eigenmode."""
        if self.expected_fingerprint and modal.fingerprint != self.expected_fingerprint:
            raise PublicationError(
                "the result source-mesh fingerprint does not match the open document; "
                "refusing to publish a stale result"
            )
        if not modal.modes:
            raise PublicationError("the modal result contains no eigenmodes")

        manifest = _load_manifest(workspace)
        node_index = _node_index(manifest)
        cell_entries = _cell_entries(manifest, node_index)

        fem_mesh = _build_result_mesh(manifest, cell_entries)
        base = self._unique_name()
        created: list[object] = []
        results: list[object] = []
        try:
            result_mesh = ObjectsFem.makeMeshResult(self.document, f"{base}_Mesh")
            created.append(result_mesh)
            result_mesh.FemMesh = fem_mesh
            for mode in modal.modes:
                result_obj = ObjectsFem.makeResultMechanical(
                    self.document, f"{base}_Mode_{mode.number:03d}"
                )
                created.append(result_obj)
                results.append(result_obj)
                result_obj.Mesh = result_mesh
                importToolsFem.fill_femresult_mechanical(
                    result_obj, _modal_result_set(mode, node_index)
                )
                if mode.frequency is not None:
                    result_obj.EigenmodeFrequency = float(mode.frequency)
                result_obj.Label = _mode_label(base, mode)
                self.analysis.addObject(result_obj)
                result_obj = resulttools.add_disp_apps(result_obj)
                resulttools.fill_femresult_stats(result_obj)
                result_obj.recompute()
        except Exception:
            self._discard(created)
            raise
        if not self.keep_results:
            self._purge_previous(tuple(created))
        return tuple(results)

    def _purge_previous(self, current: Sequence[object]) -> None:
        """Remove earlier suanPan result objects now that the new results are valid."""
        prefix = self.base_name
        current_ids = {id(item) for item in current}
        previous = [
            obj
            for obj in list(getattr(self.analysis, "Group", ()))
            if id(obj) not in current_ids
            and getattr(obj, "TypeId", "") == "Fem::FemResultObjectPython"
            and (
                getattr(obj, "Name", "") == prefix
                or str(getattr(obj, "Name", "")).startswith(f"{prefix}_")
            )
        ]
        meshes: dict[str, object] = {}
        for obj in previous:
            mesh = getattr(obj, "Mesh", None)
            with contextlib.suppress(Exception):
                self.analysis.removeObject(obj)
            with contextlib.suppress(Exception):
                self.document.removeObject(obj.Name)
            mesh_name = getattr(mesh, "Name", None)
            if mesh_name:
                meshes[mesh_name] = mesh
        existing = {item.Name for item in self.document.Objects}
        for mesh_name, mesh in meshes.items():
            with contextlib.suppress(Exception):
                self.analysis.removeObject(mesh)
            if mesh_name in existing:
                with contextlib.suppress(Exception):
                    self.document.removeObject(mesh_name)

    def _discard(self, objects: Sequence[object]) -> None:
        """Remove partially created result objects after a failed publication."""
        for obj in reversed(objects):
            name = getattr(obj, "Name", None)
            if not name:
                continue
            with contextlib.suppress(Exception):
                self.analysis.removeObject(obj)
            with contextlib.suppress(Exception):
                if name in {item.Name for item in self.document.Objects}:
                    self.document.removeObject(name)

    def _unique_name(self) -> str:
        existing = {obj.Name for obj in self.document.Objects}
        if self.base_name not in existing:
            return self.base_name
        index = 1
        while f"{self.base_name}_{index:03d}" in existing:
            index += 1
        return f"{self.base_name}_{index:03d}"


def _load_manifest(workspace: object) -> Mapping[str, object]:
    path = getattr(workspace, "manifest_path", None)
    if path is None or not Path(path).is_file():
        raise PublicationError("the run manifest is missing; cannot publish results")
    return read_manifest(Path(path))


def _node_index(manifest: Mapping[str, object]) -> list[tuple[str, int]]:
    entries: list[tuple[str, int]] = []
    for item in manifest.get("nodes", ()):  # type: ignore[union-attr]
        if isinstance(item, Mapping):
            entries.append((str(item["framework_id"]), int(item["host_index"])))
    return entries


def _cell_entries(
    manifest: Mapping[str, object],
    node_index: Sequence[tuple[str, int]],
) -> list[tuple[str, str, list[int]]]:
    tag_to_host = {
        int(item["tag"]): int(item["host_index"])
        for item in manifest.get("nodes", ())  # type: ignore[union-attr]
        if isinstance(item, Mapping)
    }
    entries: list[tuple[str, str, list[int]]] = []
    for item in manifest.get("cells", ()):  # type: ignore[union-attr]
        if not isinstance(item, Mapping):
            continue
        connectivity = [tag_to_host[int(tag)] for tag in item["connectivity"]]
        entries.append((str(item["framework_id"]), str(item["topology"]), connectivity))
    return entries


def _build_result_mesh(
    manifest: Mapping[str, object],
    cell_entries: Sequence[tuple[str, str, list[int]]],
) -> object:
    fem_mesh = Fem.FemMesh()
    for item in manifest.get("nodes", ()):  # type: ignore[union-attr]
        if not isinstance(item, Mapping):
            continue
        coordinates = item["coordinates"]
        fem_mesh.addNode(
            float(coordinates[0]) * _MM_PER_M,
            float(coordinates[1]) * _MM_PER_M,
            float(coordinates[2]) * _MM_PER_M,
            int(item["host_index"]),
        )
    from ...catalog.registry import CATALOG

    for element_id, topology_key, connectivity in cell_entries:
        try:
            topology = CATALOG.topology(topology_key)
        except KeyError as error:
            raise PublicationError(
                f"manifest cell topology {topology_key!r} is not declared in the catalog"
            ) from error
        if topology.domain_dimension == 3:
            fem_mesh.addVolume(connectivity, int(element_id))
        elif topology.domain_dimension == 2:
            fem_mesh.addFace(connectivity, int(element_id))
        elif topology.domain_dimension == 1:
            fem_mesh.addEdge(connectivity, int(element_id))
        else:
            raise PublicationError(
                f"manifest cell topology {topology_key!r} has unsupported dimension "
                f"{topology.domain_dimension}"
            )
    return fem_mesh


def _result_set(
    recovered: RecoveredResult,
    node_index: Sequence[tuple[str, int]],
) -> dict[str, object]:
    displacement = recovered.fields.get("U")
    if displacement is None or displacement.discontinuous:
        raise PublicationError("a displacement field is required to publish a result")
    order = [framework_id for framework_id, _ in node_index]
    host_of = dict(node_index)

    disp: dict[int, object] = {}
    for framework_id in order:
        host = host_of[framework_id]
        value = displacement.values.get(framework_id)
        if value is None:
            disp[host] = FreeCAD.Vector(0.0, 0.0, 0.0)
        else:
            disp[host] = FreeCAD.Vector(
                value[0] * _MM_PER_M,
                value[1] * _MM_PER_M,
                value[2] * _MM_PER_M,
            )
    result: dict[str, object] = {"disp": disp}

    stress = recovered.fields.get("S")
    if stress is not None and not stress.discontinuous:
        result["stress"] = {
            host: tuple(component * _MPA_PER_PA for component in _components(stress, framework_id))
            for framework_id, host in node_index
            if framework_id in stress.values
        }
    strain = recovered.fields.get("E")
    if strain is not None and not strain.discontinuous:
        result["strain"] = {
            host: _components(strain, framework_id)
            for framework_id, host in node_index
            if framework_id in strain.values
        }
    return result


def _modal_result_set(
    mode: ModalMode,
    node_index: Sequence[tuple[str, int]],
) -> dict[str, object]:
    disp: dict[int, object] = {}
    for framework_id, host in node_index:
        value = mode.displacement.get(framework_id)
        if value is None:
            disp[host] = FreeCAD.Vector(0.0, 0.0, 0.0)
        else:
            disp[host] = FreeCAD.Vector(
                value[0] * _MM_PER_M,
                value[1] * _MM_PER_M,
                value[2] * _MM_PER_M,
            )
    return {"number": mode.number, "disp": disp}


def _mode_label(base: str, mode: ModalMode) -> str:
    if mode.frequency is None:
        return f"{base} Mode {mode.number}"
    return f"{base} Mode {mode.number} ({mode.frequency:.3f} Hz)"


def _components(field: object, framework_id: str) -> tuple[float, ...]:
    values = getattr(field, "values", {})
    value = values.get(framework_id)
    return tuple(value) if value is not None else (0.0,) * 6
