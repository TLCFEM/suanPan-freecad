# suanPan FEM for FreeCAD

[![CI](https://github.com/TLCFEM/suanPan-freecad/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TLCFEM/suanPan-freecad/actions/workflows/ci.yml)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

A FreeCAD FEM solver backend that writes suanPan input decks, runs the
`suanPan` executable and imports its VTK visualisation output as a standard
FreeCAD mechanical result object.

The implementation is intentionally small and object-oriented.  It is a
prototype that covers the minimum linear-elastic solid workflow needed to
demonstrate the integration, while leaving clear extension points for more
element, material and constraint types.

## Features

- Solver object `Fem::Solver_suanPan`, created through the FreeCAD FEM solver
  framework and executed with `QProcess` so the GUI stays responsive while
  suanPan runs.
- Live backend status reporting: a GUI-independent status model and a dockable
  **suanPan Status** panel with the executable/version/VTK capabilities,
  current state, working directory, input deck, command, PID, elapsed time,
  analysis time, live output, a **Cancel run** button and a status bar summary.
- Bulk elements `C3D4`, `C3D8` and `C3D20` with the FreeCAD-to-Abaqus node
  ordering conversion required by suanPan.
- Isotropic `Elastic3D` materials from `Fem::MaterialSolid` (`YoungsModulus`,
  `PoissonRatio`, `Density`), including multiple materials per analysis.
- Fixed constraints (`Fem::ConstraintFixed`), nodal forces
  (`Fem::ConstraintForce`) and pressures (`Fem::ConstraintPressure`).
- Static analysis with a single load step.
- Result import from suanPan `Visualisation` recorders: nodal displacements,
  stress tensor components, von Mises stress, principal stresses, maximum shear,
  displacement magnitudes and result statistics.

Pressure loads are converted to equivalent nodal forces.  This is exact for a
flat face loaded uniformly and is a reasonable approximation for other faces.

## Requirements

- FreeCAD 1.1 or newer, with the FEM workbench and VTK support.
- A suanPan binary built with `SUANPAN_VTK` support.

The plugin has been tested with FreeCAD 1.1.3 and FreeCAD 26.3.0, and with
suanPan 4.4.1.

## Installation

Symlink (or copy) this repository into the user's FreeCAD `Mod` directory.  The
location of that directory depends on the FreeCAD version; print it with:

```bash
freecadcmd -c "import FreeCAD, pathlib; print(pathlib.Path(FreeCAD.getUserAppDataDir()) / 'Mod')"
```

Then create the link, for example on Linux with FreeCAD 1.1 (FreeCAD 26.3 uses
`v26-3` in place of `v1-1`):

```bash
git clone git@github.com:TLCFEM/suanPan-freecad.git
ln -s "$PWD/suanPan-freecad" ~/.local/share/FreeCAD/v1-1/Mod/suanPan
```

Restart FreeCAD.  A `suanPan` workbench should appear, and the solver object can
also be created from Python:

```python
from suanpan_fem import solver

solver_object = solver.makeSolver(FreeCAD.ActiveDocument)
analysis.addObject(solver_object)
```

The repository ships a `package.xml`, so it can also be installed from a custom
repository with the FreeCAD Addon Manager.

## Executable discovery

The plugin searches for the suanPan executable in this order:

1. the `SUANPAN_BINARY` environment variable,
2. the solver object's `BinaryPath` property,
3. the FreeCAD preference `Mod/Fem/suanPan/BinaryPath`,
4. `suanPan`, `suanpan` or `sp` on `PATH`,
5. common build directories in the plugin directory, its parent and a sibling
   `suanPan` checkout.

For development inside a suanPan checkout, or in a workspace with sibling
`suanPan` and `suanPan-freecad` directories, the last rule finds
`build/Release/suanPan` automatically.  In an installed FreeCAD the easiest
options are:

```bash
export SUANPAN_BINARY=/path/to/suanPan
```

or setting `BinaryPath` on the solver object.

## Headless example

The example builds a 40-element C3D8 cantilever, fixes one end, applies 1000 N
at the free end and runs the complete pipeline:

```bash
freecadcmd examples/cantilever_c3d8.py
```

The script prints the working directory, the maximum displacement and the
maximum von Mises stress, and saves the resulting document next to the solver
output.  A precomputed document with the imported results is committed as
[`examples/cantilever_c3d8.FCStd`](examples/cantilever_c3d8.FCStd).  The same
model without a result object is committed as
[`examples/cantilever_c3d8_uncomputed.FCStd`](examples/cantilever_c3d8_uncomputed.FCStd);
regenerate it with:

```bash
freecadcmd examples/cantilever_c3d8.py --pass --model-only
```

The 40-element C3D8 mesh gives a tip displacement of approximately `1.33 mm`
(the Euler-Bernoulli beam solution is `1.90 mm`; the difference is the shear
locking of fully integrated C3D8 elements on a coarse mesh).

## Running the analysis in the FreeCAD GUI

The uncomputed document contains the geometry, mesh, material, constraints and
the `Solver_suanPan` solver object, but no results.  To run the analysis:

1. Install the plugin as described in [Installation](#installation), and make
   sure the `suanPan` executable is discoverable.  For example, start FreeCAD
   with `SUANPAN_BINARY=/path/to/suanPan`, put `suanPan` on `PATH`, or set the
   `BinaryPath` property of `Solver_suanPan` in the Data tab.
2. Open `examples/cantilever_c3d8_uncomputed.FCStd`.
3. Switch to the **FEM** workbench.
4. **Double-click `Analysis`** in the model tree to make it the active analysis.
   `Run Solver` is disabled while no analysis is active.  Selecting
   `Solver_suanPan` also activates its parent analysis automatically.
5. Expand `Analysis` and select `Solver_suanPan`.
6. Click the **Run Solver** toolbar button, or use **Solve → Run solver**
   (keyboard shortcut `S`, then `R`).
7. FreeCAD validates the model, writes the input deck and starts suanPan.  The
   GUI stays responsive; when suanPan finishes, the VTK results are imported
   and a result object named `suanPan_static_Results` appears in the tree.
8. Double-click the result object, or right-click it and choose **Show result**,
   to inspect displacements and stresses with the FEM result toolbar.
9. Save the document to keep the imported results.  When a result already
   exists, enable the FEM preference **Keep results on re-run** if you want to
   preserve it.

Alternatively, switch to the **suanPan** workbench instead of the FEM
workbench, select `Solver_suanPan` and click **Run suanPan**.  This command
activates the parent analysis automatically and does not require a separate
double-click.

When a run starts, the **suanPan Status** panel opens automatically on the right
side of the main window.  It shows the configured executable, version and VTK
support, the solver object, working directory, input deck, command and PID,
the elapsed and current analysis time, the last output line and the captured
`suanPan` log.  The **Cancel run** button stops the active suanPan process
(imported results are discarded), and **Open log** opens the `suanpan.log` file
from the working directory.  The panel can be shown or hidden with the
**suanPan status** toolbar button in the **suanPan** workbench.  Run progress
is also reported in the FreeCAD status bar.

The result import needs a suanPan build with VTK visualisation support.  If the
solver reports that no results were written, check that the selected binary is
VTK-enabled and rerun the analysis.

## Using the solver from Python

```python
import FreeCAD as App
from suanpan_fem import runner, solver

document = App.newDocument("analysis")
# ... create a Fem::FemMesh, Fem::MaterialSolid, constraints and an analysis ...
solver_object = solver.makeSolver(document)
analysis.addObject(solver_object)
document.recompute()

runner.run_solver(solver_object, working_dir="/tmp/suanpan-run")
```

`run_solver` blocks until suanPan has finished when `FreeCAD.GuiUp` is false
(headless `freecadcmd` sessions) and returns immediately in the GUI, where the
results are imported from the process `finished` signal.  Calling
`femsolver.run.run_fem_solver` also works once the plugin has been loaded.

The run status is available without a GUI through `suanpan_fem.status`:

```python
from suanpan_fem import runner, status

print(status.describe_backend(solver_object))
runner.run_solver(solver_object, working_dir="/tmp/suanpan-run")

run_status = status.current() or status.for_solver(solver_object)
print(run_status.describe())
print(run_status.state, run_status.elapsed, run_status.analysis_time)
print(run_status.output)
```

`BackendStatus` exposes the lifecycle state, backend details, command, PID,
exit code, output, error and timing fields, and notifies observers registered
with `status.subscribe(callback)`.  In the GUI, `runner.cancel_solver(solver)`
stops a running analysis and `runner.is_running(solver)` reports whether one is
active.  Headless callers can use `run_solver(..., blocking=True)` if they need
the synchronous behaviour explicitly.

The result importer creates a `Fem::FemResultObjectPython` and a
`Fem::MeshResult` object, fills the standard displacement and stress
properties, and adds the result to the analysis.

## Tests

The pure-Python node-ordering tests do not need FreeCAD:

```bash
python3 -m unittest discover -s tests -v
```

The end-to-end test is the headless example shown above.  It exercises import,
preparation, the suanPan run, VTK result import and the creation of a FreeCAD
result object.

## Repository layout

| Path | Responsibility |
| --- | --- |
| `Init.py`, `InitGui.py` | FreeCAD module initialisation. |
| `package.xml` | FreeCAD Addon Manager metadata. |
| `Resources/icons/suanPan.svg` | Workbench icon. |
| `suanpan_fem/binary.py` | Locate the `suanPan` executable. |
| `suanpan_fem/mesh.py` | Element registry and FreeCAD/Abaqus node-order conversion. |
| `suanpan_fem/materials.py` | Convert `Fem::MaterialSolid` into `Elastic3D` materials. |
| `suanpan_fem/loads.py` | Convert fixed, force and pressure constraints into nodal data. |
| `suanpan_fem/writer.py` | Write the suanPan input deck. |
| `suanpan_fem/constants.py` | Shared input/log names and recorder identifiers. |
| `suanpan_fem/results.py` | Read VTK output and create FreeCAD result objects. |
| `suanpan_fem/tasks.py` | Validate the analysis, write the input deck and import results. |
| `suanpan_fem/runner.py` | Execute suanPan with `QProcess` without blocking the GUI. |
| `suanpan_fem/status.py` | GUI-independent backend status model, probing and output parsing. |
| `suanpan_fem/statusgui.py` | Dockable status panel and status bar integration. |
| `suanpan_fem/solver.py` | Solver proxy, view proxy and factory. |
| `suanpan_fem/gui.py` | Minimal workbench and commands. |
| `examples/` | Runnable headless examples. |
| `tests/` | Unit tests. |

## Development

```bash
python3 -m pip install "ruff==0.17.8"
ruff format .
ruff check .
python3 -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Extending the plugin

- Add a new bulk element by adding an `ElementMapping` to `mesh.py` and listing
  it in `SUPPORTED_ELEMENTS`.  suanPan element names are used directly.
- Add a new material by extending `materials.py` and the writer.
- Add a new constraint or load by extending `loads.py`; the writer already
  accepts a generic `LoadCase`.
- The result importer matches VTK points to FreeCAD nodes by coordinate, so it
  does not depend on suanPan's internal node numbering.

## Limitations

- Only static analyses are supported.
- No beam, shell, plane or axisymmetric elements.
- No nonlinear materials, contact, ties, rigid bodies, prescribed
  displacements, temperatures or body loads.
- Pressure is converted to equivalent nodal forces rather than written as a
  suanPan surface load.
- `C3D10` is not supported because suanPan does not provide that element.
- suanPan does not expose stresses for `C3D20`; such analyses produce a
  displacement-only FreeCAD result object.

## License

This project is licensed under the GNU General Public License, version 3 or
later.  See [LICENSE](LICENSE).
