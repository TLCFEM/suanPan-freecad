# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.2] - 2026-12-25

### Fixed

- Running the solver from the GUI froze FreeCAD before `model.supan` was even
  written.  The plugin used the legacy `femsolver.run.Machine` lifecycle, which
  blocks the GUI thread in `join()` while the worker thread calls
  `Document.recompute()` and creates result objects with view providers; the
  worker then waits forever for the blocked GUI thread.  suanPan now runs
  through `QProcess`, so validation, input writing and result import stay on
  the main thread and only the process wait is handled by the event loop.
- The generic FEM **Run Solver** command now uses the same non-blocking path
  for `Fem::Solver_suanPan` instead of the legacy machine thread.

### Changed

- The `Check`, `Prepare`, `Solve` and `Results` machine tasks were replaced by
  plain helpers in `suanpan_fem/tasks.py`; the solver proxy no longer creates a
  machine and its view proxy no longer opens the legacy solver panel.
- Working directories still honour the FEM *General* preferences (temporary,
  beside the document or custom) and the solver `WorkingDirectory` property.

## [0.1.1] - 2026-12-25

### Fixed

- Compatibility with FreeCAD 26.3, where `membertools.get_mesh_to_solve`
  raises `FreeCAD.Base.FreeCADError` instead of returning an `(object,
  message)` tuple.  Missing or duplicate meshes are now reported as solver
  errors.
- The Abaqus/FreeCAD node permutations were inconsistent with FreeCAD's own
  CalculiX exporter (`FemMesh.cpp`): `C3D8` connectivity came out as a rotated
  variant and the mid-side nodes of `C3D20` were wrong.  The generated
  connectivity now matches the exporter for both element types.
- The `YZ` and `XZ` stress components were swapped.  suanPan stores the stress
  in Voigt order `(XX, YY, ZZ, XY, YZ, ZX)`.
- The headless example no longer runs the solver when the module is imported.

### Added

- Validation against FreeCAD 26.3.0 and the bundled CalculiX 2.23, including a
  pressure sign comparison and a `C3D20` displacement-only run.
- `C3D20` node-ordering unit test and explicit regression values for `C3D8`.

### Changed

- VTK is imported lazily so a FreeCAD build without VTK can still create and
  prepare the analysis and reports a clear error only when importing results.
- Result import validates that every VTK array has one value per point and
  uses a tolerance based on the coordinate magnitude (the VTK points are
  written as `Float32`).
- `Solve` reports a clean error if the executable cannot be started, and the
  subprocess output is decoded as UTF-8.
- A static analysis without any fixed node is rejected during preparation.
- Executable discovery also checks a sibling `suanPan` checkout.
- The README now documents validation against FreeCAD 26.3.

## [0.1.0] - 2026-12-25

### Added

- FreeCAD FEM solver object `Fem::Solver_suanPan` implemented on top of the
  `femsolver.run.Machine` task lifecycle.
- Input generation for static linear-elastic solid analyses with `C3D4`,
  `C3D8` and `C3D20` elements.
- FreeCAD-to-Abaqus node-ordering conversion for the supported solid elements.
- Isotropic `Elastic3D` materials, including multiple materials per analysis.
- Fixed constraints, nodal forces and pressure loads.
- VTK result import with displacement, stress tensor, von Mises, principal
  stress, maximum shear and result statistics.
- Minimal suanPan workbench with commands to create and run the solver.
- Headless cantilever example and pure-Python node-ordering unit tests.
- Precomputed `examples/cantilever_c3d8.FCStd` document with the imported
  cantilever results, plus an uncomputed
  `examples/cantilever_c3d8_uncomputed.FCStd` for running the analysis from the
  FreeCAD GUI.
- `--model-only` option for the headless cantilever example to regenerate the
  uncomputed document.
- Automatic discovery of the `suanpan` and `sp` executable aliases on `PATH`.
- Selecting a suanPan solver now activates its parent FEM analysis, so the
  standard **Run Solver** command becomes available.  The **Run suanPan**
  command is only enabled when a suanPan solver is selected.
- Compatibility with FreeCAD releases where
  `membertools.get_mesh_to_solve` returns the mesh object directly instead of
  an `(object, message)` tuple.
- FreeCAD Addon Manager metadata, workbench icon and GitHub Actions CI.
