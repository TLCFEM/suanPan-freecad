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

`framework` and `catalog` never import FreeCAD, Qt, or VTK.

## Installation

```bash
# install as a FreeCAD addon
ln -s "$PWD/suanpan_fem" "$HOME/.local/share/FreeCAD/Mod/suanpan_fem"
```

The suanPan executable is looked up in this order:

1. the `SUANPAN_EXECUTABLE` environment variable,
2. the solver object's `Executable` property,
3. `suanpan` / `suanpan.sh` on `PATH`.

## Development

```bash
python -m pip install -e ".[dev]"
ruff check .
ruff format --check .
pytest
```

The framework and catalog test suite runs without FreeCAD. Host-integration tests run with the
bundled `freecadcmd` interpreter and a VTK-enabled suanPan binary.

## Scope

Initial support covers linear static analysis, linear membrane/solid/shell formulations,
linear-elastic materials, fixed constraints, prescribed displacements, nodal forces, lowered
surface pressure, and final-state VTK snapshot export into native FreeCAD mechanical result
objects.
