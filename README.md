# suanPan–FreeCAD

A modular solver integration between FreeCAD FEM and the [suanPan](https://github.com/TLCFEM/suanPan)
finite-element application.

The plugin translates a FreeCAD analysis into a deterministic suanPan input deck, runs the solver,
reads its standard VTK XML multiblock result export, maps the exported point data back to the
FreeCAD mesh, and publishes native FreeCAD FEM result objects.

## Requirements

- FreeCAD **26.3** (the only supported host)
- a suanPan build with **VTK support enabled** (verified with suanPan 4.4.1 / VTK 9.7)
- Python 3.13 or newer (matching the FreeCAD 26.3 interpreter)

## Installation

Install the plugin as a FreeCAD addon by linking the repository root (which contains `Init.py`,
`InitGui.py`, and the `suanpan_fem` package) into the user `Mod` directory:

```bash
ln -s "$PWD" "$HOME/.local/share/FreeCAD/v26-3/Mod/suanpan_fem"
```

For a bundled host, link it next to the other modules instead, for example:

```bash
ln -s "$PWD" /path/to/FreeCAD/usr/Mod/suanpan_fem
```

Linking the `suanpan_fem` package directory itself into `Mod` is also supported.

The suanPan executable is looked up in this order:

1. the solver object's `Executable` property,
2. the suanPan preference page (`BaseApp/Preferences/Mod/SuanPan/Executable`),
3. the `SUANPAN_EXECUTABLE` environment variable,
4. `suanPan`, `suanpan`, `sp`, `suanPan.exe`, `suanpan.exe`, or `sp.exe` on `PATH`.

When **suanPan → Run suanPan analysis** finds no usable executable, it prompts for one and stores
the selection on the solver object (or in the preference when the analysis has no solver object).

The executable is probed before every run. A build without VTK support is rejected, because the
result contract requires suanPan's VTK XML multiblock export. **suanPan → Check suanPan
installation** runs a one-element deck and verifies that the resulting VTM dataset is readable.

## Examples

- `examples/solid_c3d8_elastic.FCStd`: a 100 mm cube with one linear hexahedral element,
  fixed on one face and loaded in tension on the opposite face.
- `examples/revolved_frame_270_elastic.FCStd`: the DKTS3-inspired 2D D-frame profile revolved
  270° around the Y axis, meshed from the CAD solid with Gmsh, fixed at the 0° angular end and
  loaded circumferentially at the 270° end.
- `examples/plane_stress_plate_elastic.FCStd`: a 120 × 80 mm plate with a 20 mm central hole,
  meshed from the CAD face with Gmsh triangular membrane elements, fixed on the left edge and
  loaded in tension on the right edge. The 2D membrane material is compiled as a 3D `Elastic3D`
  model with the suanPan `PlaneStress` wrapper.

Both example documents contain an uncomputed suanPan analysis and no result objects.

## Usage

1. Create a FreeCAD FEM analysis with a supported linear mesh, a material, constraints, and loads.
2. Add the solver with **suanPan → Create suanPan solver**.
3. Choose the exported fields in the solver's `Output` property (`U`, `S`, or `U,S`).
4. Run **suanPan → Run suanPan analysis**. The status panel shows the resolved executable, the run
   directory, live solver output, elapsed time, and diagnostics. FreeCAD's standard
   **Solve → Run Solver** action is also supported and uses the same extraction, solver, and
   publication pipeline through the FEM solver framework.
5. The result is published as a native `Fem::FemResultObjectPython` with displacement, stress,
   von Mises, principal stresses, and statistics, exactly like other FreeCAD solvers. Clear the
   solver's `KeepResults` property to remove earlier suanPan result objects after a newer run is
   published successfully.

The GUI run is asynchronous: the solver executes in a separate process, and the document is only
touched on the host thread after the process has exited. **Cancel** terminates the process and
never publishes a partial result. **Open log** opens `solver.log` from the run directory.

**suanPan → Import suanPan results** attaches a finished run directory to the active analysis
without re-running the solver. This detached import rebuilds the result mesh from the run manifest
and deliberately skips the source-mesh fingerprint check, so persisted results can be reviewed in
another document or after the analysis mesh changed. Only runs whose manifest records a completed
status are accepted.

### Run directories

Every run gets a new directory below the per-user cache path
(`~/.cache/suanpan_fem/runs/run-<timestamp>/`) containing:

```text
run-<timestamp>/
  model.supan      deterministic input deck
  manifest.json    identity, unit, mapping, output, and completion records
  solver.log       complete terminal output
  results/         VTM snapshots and referenced VTU leaf datasets
```

A cancelled or failed run keeps its directory for diagnosis. Workspace retention is controlled by
`WorkspacePolicy`.

### Headless use

The same services are available from `freecadcmd`:

```python
from suanpan_fem.adapters.freecad.hostrun import import_run_directory, run_blocking

host_run, outcome = run_blocking(document, analysis, executable="/path/to/suanPan")
if not outcome.succeeded:
    for diagnostic in outcome.diagnostics:
        print(diagnostic.render())

imported = import_run_directory(document, analysis, "/path/to/run-directory")
```

## Architecture

The package is split into strict layers:

| Layer | Responsibility | May import |
| --- | --- | --- |
| `suanpan_fem.framework` | immutable models, compilation, validation, result algorithms | standard library |
| `suanpan_fem.catalog` | solver capability declarations | `framework` |
| `suanpan_fem.adapters.freecad` | document extraction, solver object, result publication | `framework`, `catalog`, FreeCAD |
| `suanpan_fem.adapters.suanpan` | executable discovery, input syntax, backend | `framework`, `catalog` |
| `suanpan_fem.adapters.vtk` | VTK readers and normalization | `framework`, VTK |
| `suanpan_fem.application` | use-case orchestration, workspaces, process lifecycle | all of the above |
| `suanpan_fem.gui` | workbench, commands, status panel | `application`, FreeCAD GUI |

`framework` and `catalog` never import FreeCAD, Qt, or VTK. Extraction captures every value needed
for a run in an immutable snapshot, so compilation, execution, mapping, and validation are
FreeCAD-free and directly testable.

### Units and conventions

Framework values are SI (`m`, `N`, `Pa`, `kg/m³`) and are converted at the FreeCAD boundary
(`mm`, `MPa`). Stress and strain use suanPan's `[xx, yy, zz, xy, yz, xz]` storage order, which is
reordered to FreeCAD's `[xx, yy, zz, xy, xz, yz]` during recovery. Compiled decks contain no
timestamps or absolute temporary paths. Membrane formulations always use a 3D elastic material
model: the deck declares `Elastic3D` and wraps it in suanPan's `PlaneStress` or `PlaneStrain`
material depending on the `plane_type` material parameter (`0` selects plane stress, the default;
`1` selects plane strain).

### Validation

A zero exit code is necessary but not sufficient. A run is only published when the process was not
cancelled, the log contains no fatal solver error, every requested VTM and referenced leaf dataset
exists and is readable, required arrays and VTK cell types validate, and every point and cell maps
uniquely to the source mesh. Incomplete output is retained in the run directory but never attached
to the document.

## Development

```bash
python -m pip install -e ".[dev]"
ruff check .
ruff format --check .
pytest
```

The framework, catalog, compiler, mapping, backend, and status tests run without FreeCAD. VTK XML
fixture tests are skipped when `vtk` is not importable; run them with a VTK-enabled interpreter,
for example FreeCAD's bundled Python:

```bash
PYTHONPATH="$PWD" /path/to/FreeCAD/usr/bin/python -m pytest tests/test_vtk_reader.py
```

The headless host integration test is opt-in:

```bash
SUANPAN_FREECADCMD=/path/to/freecadcmd \
SUANPAN_EXECUTABLE=/path/to/suanPan \
pytest tests/test_host_integration.py
```

Solver-backed regression tests for the advertised solid and membrane fields are also opt-in and
need an interpreter with VTK (such as FreeCAD's bundled Python):

```bash
SUANPAN_EXECUTABLE=/path/to/suanPan \
PYTHONPATH="$PWD" /path/to/FreeCAD/usr/bin/python -m pytest tests/test_solver_regression.py
```

It builds a linear tetrahedral analysis, extracts it, runs suanPan, publishes a result, saves the
document, and reloads it to verify that the native result survives the round trip. The script can
also be executed directly:

```bash
PYTHONPATH="$PWD" freecadcmd tests/host_integration.py /tmp/host-run
```

## Scope

Initial support covers linear static analysis, linear membrane and solid formulations,
linear-elastic materials, fixed constraints, prescribed displacements, nodal forces, lowered
surface pressure, and final-state VTK snapshot export into native FreeCAD mechanical result
objects.

Current limitations:

- linear `tria3`, `quad4`, `tetra4`, and `hexa8` cells; higher-order elements are reported and
  skipped with a diagnostic;
- face meshes use the membrane formulations (`CP3`/`CP4`); the catalog reserves the shell `S4`
  declaration, but it is not yet selectable from FreeCAD because suanPan's shell element is
  geometrically nonlinear and did not pass the linear regression set;
- membrane results export `U` and `S`; `E` is not advertised because the current suanPan membrane
  output is empty;
- stress and strain use a shared block for one material region and material-grouped blocks for
  several material regions; where grouped blocks disagree at a shared node, the mapping reports a
  warning and the node receives the mean of the block values rather than a duplicated interface
  node;
- surface pressure is lowered to consistent nodal forces on planar or faceted boundary faces;
- a model that constrains every active degree of freedom while carrying load or nonzero prescribed
  displacements is reported with a warning; the current solver may return a degenerate uniform
  displacement field instead of the prescribed deformation, so leave at least one free degree of
  freedom and verify the exported field;
- synthetic `CellData`/`FieldData` arrays are read and preserved for future capabilities but are
  not interpreted as mechanical results;
- time-history recording is not implemented; each run publishes one final-state frame.
