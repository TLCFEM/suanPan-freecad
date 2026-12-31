"""Create native FreeCAD FEM result objects from recovered framework fields."""

from __future__ import annotations

import contextlib
import math
from collections.abc import Mapping, Sequence
from pathlib import Path

import Fem
import FreeCAD
import ObjectsFem
from feminout import importToolsFem
from femresult import resulttools

from ...catalog.registry import CATALOG
from ...framework.compiler.resolve import resolve
from ...framework.diagnostics import DiagnosticBag
from ...framework.execution.protocol import read_manifest
from ...framework.model import source_mesh_fingerprint
from ...framework.results.model import ModalMode, ModalResult, RecoveredResult
from ...framework.units import PRESSURE
from .extract import extract_snapshot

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
        fem_mesh, node_index = self._publication_mesh(workspace, recovered.fingerprint)
        result_set = _result_set(recovered, node_index)
        scalars = _scalar_fields(recovered, node_index)
        base = self._unique_name()
        created: list[object] = []
        try:
            result_mesh = ObjectsFem.makeMeshResult(self.document, f"{base}_Mesh")
            created.append(result_mesh)
            result_mesh.FemMesh = fem_mesh
            result_obj = ObjectsFem.makeResultMechanical(self.document, base)
            created.append(result_obj)
            result_obj.Mesh = result_mesh

            importToolsFem.fill_femresult_mechanical(result_obj, result_set)
            self.analysis.addObject(result_obj)

            result_obj = resulttools.add_disp_apps(result_obj)
            if result_obj.NodeStressXX:
                result_obj = resulttools.add_von_mises(result_obj)
                result_obj = resulttools.add_principal_stress_std(result_obj)
            for key, values in scalars.items():
                prop = "Peeq" if key == "PEEQ" else key
                if prop not in result_obj.PropertiesList:
                    result_obj.addProperty(
                        "App::PropertyFloatList",
                        prop,
                        "NodeData",
                        CATALOG.output(key).description,
                        True,
                    )
                setattr(result_obj, prop, [values[node] for node in result_obj.NodeNumbers])
            resulttools.fill_femresult_stats(result_obj)
            result_obj.recompute()
            if scalars:
                pipeline = self.document.addObject("Fem::FemPostPipeline", f"{base}_Fields")
                created.append(pipeline)
                _populate_pipeline(pipeline, result_obj, scalars)
                self.analysis.addObject(pipeline)
        except Exception:
            self._discard(created)
            raise
        if not self.keep_results:
            self._purge_previous(created)
        return result_obj

    def publish_modal(self, modal: ModalResult, workspace: object) -> tuple[object, ...]:
        """Create one native FreeCAD result object for every eigenmode."""
        if not modal.modes:
            raise PublicationError("the modal result contains no eigenmodes")
        fem_mesh, node_index = self._publication_mesh(workspace, modal.fingerprint)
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

    def _publication_mesh(
        self, workspace: object, fingerprint: str
    ) -> tuple[object, list[tuple[str, int]]]:
        if self.expected_fingerprint:
            if fingerprint != self.expected_fingerprint:
                raise PublicationError("result mesh fingerprint does not match the prepared run")
            # A long solve can outlive edits to the document. Resolve the current
            # assignments on the host thread, using the same inputs as compilation.
            snapshot, diagnostics = extract_snapshot(self.document, self.analysis)
            bag = DiagnosticBag()
            bag.extend(diagnostics)
            bag.raise_if_errors()
            model, diagnostics = resolve(snapshot, CATALOG)
            bag.extend(diagnostics)
            bag.raise_if_errors()
            if source_mesh_fingerprint(model) != fingerprint:
                raise PublicationError("the mesh or its assignments changed during the solve")
        path = getattr(workspace, "manifest_path", None)
        if path is None or not Path(path).is_file():
            raise PublicationError("missing run manifest")
        manifest = read_manifest(Path(path))
        source = manifest.get("source_mesh")
        if isinstance(source, Mapping) and source.get("fingerprint", "") != fingerprint:
            raise PublicationError("result mesh fingerprint does not match the manifest")
        return _build_result_mesh(manifest)

    def _purge_previous(self, current: Sequence[object]) -> None:
        """Remove earlier suanPan result objects now that the new results are valid."""
        prefix = self.base_name
        current_ids = {id(item) for item in current}
        previous = [
            obj
            for obj in list(getattr(self.analysis, "Group", ()))
            if id(obj) not in current_ids
            and (
                getattr(obj, "TypeId", "") == "Fem::FemResultObjectPython"
                or (
                    getattr(obj, "TypeId", "") == "Fem::FemPostPipeline"
                    and obj.Name.endswith("_Fields")
                )
            )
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


def _build_result_mesh(manifest: Mapping[str, object]) -> tuple[object, list[tuple[str, int]]]:
    fem_mesh = Fem.FemMesh()
    node_index: dict[str, int] = {}
    tag_to_host: dict[int, int] = {}
    hosts: set[int] = set()
    for item in manifest["nodes"]:
        key, tag, host = str(item["framework_id"]), int(item["tag"]), int(item["host_index"])
        if key in node_index or tag in tag_to_host or host in hosts:
            raise PublicationError(f"ambiguous manifest node {key!r}")
        node_index[key] = host
        tag_to_host[tag] = host
        hosts.add(host)
        x, y, z = (float(value) * _MM_PER_M for value in item["coordinates"])
        fem_mesh.addNode(x, y, z, host)

    elements: set[int] = set()
    for item in manifest["cells"]:
        element_id = int(item.get("host_index", item["framework_id"]))
        if element_id in elements:
            raise PublicationError(f"duplicate result element {element_id}")
        elements.add(element_id)
        topology = CATALOG.topology(str(item["topology"]))
        canonical = tuple(tag_to_host[int(tag)] for tag in item["connectivity"])
        connectivity = list(topology.connectivity_to_host(canonical))
        if topology.domain_dimension == 3:
            fem_mesh.addVolume(connectivity, element_id)
        elif topology.domain_dimension == 2:
            fem_mesh.addFace(connectivity, element_id)
        elif topology.domain_dimension == 1:
            fem_mesh.addEdge(connectivity, element_id)
        else:
            raise PublicationError(f"unsupported topology {topology.key!r}")
    return fem_mesh, list(node_index.items())


def _displacements(
    values: Mapping[str, tuple[float, ...]], node_index: Sequence[tuple[str, int]]
) -> dict[int, object]:
    result = {}
    for key, host in node_index:
        vector = values.get(key)
        if vector is None or len(vector) != 3 or not all(map(math.isfinite, vector)):
            raise PublicationError(f"missing or invalid displacement at node {key!r}")
        result[host] = FreeCAD.Vector(*(component * _MM_PER_M for component in vector))
    return result


def _result_set(
    recovered: RecoveredResult,
    node_index: Sequence[tuple[str, int]],
) -> dict[str, object]:
    displacement = recovered.fields.get("U")
    if displacement is None or displacement.discontinuous:
        raise PublicationError("a displacement field is required to publish a result")
    result: dict[str, object] = {"disp": _displacements(displacement.values, node_index)}
    for key, name, scale in (("S", "stress", _MPA_PER_PA), ("E", "strain", 1.0)):
        field = recovered.fields.get(key)
        if field is None or field.discontinuous:
            continue
        tensors = {}
        for node, host in node_index:
            tensor = field.values.get(node)
            if tensor is None or len(tensor) != 6 or not all(map(math.isfinite, tensor)):
                raise PublicationError(f"missing or invalid {name} at node {node!r}")
            tensors[host] = tuple(component * scale for component in tensor)
        result[name] = tensors
    return result


def _scalar_fields(
    recovered: RecoveredResult, node_index: Sequence[tuple[str, int]]
) -> dict[str, dict[int, float]]:
    """Convert scalar snapshots to FreeCAD units and index them by mesh node number."""
    scalars = {}
    for key, field in recovered.fields.items():
        declaration = CATALOG.output(key)
        if declaration.component_count != 1:
            continue
        scale = _MPA_PER_PA if declaration.dimension == PRESSURE else 1.0
        values = {}
        for node, host in node_index:
            value = field.values.get(node)
            if value is None or len(value) != 1 or not math.isfinite(value[0]):
                raise PublicationError(f"missing or invalid {key} at node {node!r}")
            values[host] = value[0] * scale
        scalars[key] = values
    return scalars


def _populate_pipeline(
    pipeline: object, result: object, scalars: Mapping[str, Mapping[int, float]]
) -> None:
    """Expose extra point arrays that FreeCAD's mechanical result loader omits."""
    pipeline.load(result)
    grid = pipeline.Data
    points = grid.GetPointData()
    # FreeCAD's FEM loader addresses points by node number minus one, including gaps.
    for key, values in scalars.items():
        array = points.GetArray("Displacement").NewInstance()
        array.SetName(key)
        array.SetNumberOfTuples(grid.GetNumberOfPoints())
        array.Fill(math.nan)
        for node, value in values.items():
            if not 1 <= node <= grid.GetNumberOfPoints():
                raise PublicationError(f"invalid pipeline node number {node}")
            array.SetValue(node - 1, value)
        points.AddArray(array)
    pipeline.Data = grid
    if FreeCAD.GuiUp:
        view = pipeline.ViewObject
        view.DisplayMode = "Surface"
        default = next(iter(scalars))
        if default in view.getEnumerationsOfProperty("Field"):
            view.Field = default


def _modal_result_set(
    mode: ModalMode,
    node_index: Sequence[tuple[str, int]],
) -> dict[str, object]:
    return {"number": mode.number, "disp": _displacements(mode.displacement, node_index)}


def _mode_label(base: str, mode: ModalMode) -> str:
    if mode.frequency is None:
        return f"{base} Mode {mode.number}"
    return f"{base} Mode {mode.number} ({mode.frequency:.3f} Hz)"
