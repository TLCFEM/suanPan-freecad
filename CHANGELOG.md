# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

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
