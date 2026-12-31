# AGENTS.md

FreeCAD FEM addon that compiles analyses into deterministic suanPan input decks, runs a
VTK-enabled suanPan executable, and publishes native FreeCAD result objects. Python 3.13+, no
runtime dependencies (`vtk` optional). `README.md` is the detailed source of supported
elements, materials, analyses, and limitations.

## Commands

```bash
python -m pip install -e ".[dev]"
ruff check .
ruff format --check .
pytest
pytest tests/test_catalog.py::test_catalog_validates_without_diagnostics
```

CI runs `ruff format --check .`, `ruff check .`, and `python -m pytest`. VTK fixture tests
(`tests/test_vtk_reader.py`, etc.) skip when `vtk` is unavailable; CI installs `.[dev,vtk]`.

Host and solver tests are opt-in via environment variables and otherwise skip:

```bash
# FreeCAD adapter/integration/addon-restore/solver-framework tests
SUANPAN_FREECADCMD=/path/to/freecadcmd pytest tests/test_host_adapters.py
SUANPAN_FREECADCMD=/path/to/freecadcmd \
SUANPAN_EXECUTABLE=/path/to/suanPan \
pytest tests/test_host_integration.py

# Solver-backed regression tests (VTK-enabled suanPan + VTK-capable interpreter)
SUANPAN_EXECUTABLE=/path/to/suanPan \
PYTHONPATH="$PWD" /path/to/FreeCAD/usr/bin/python -m pytest tests/test_solver_regression.py
```

Local FreeCAD/suanPan toolchains may be under the git-ignored `.dirty/` directory; never commit it.

## Architecture and invariants

Strict layers are enforced by `tests/test_layering.py`; add code in the right layer or the suite
fails:

| Layer | May import |
| --- | --- |
| `suanpan_fem.framework` | standard library only |
| `suanpan_fem.catalog` | `framework` |
| `suanpan_fem.adapters.freecad` | `framework`, `catalog`, FreeCAD |
| `suanpan_fem.adapters.suanpan` | `framework`, `catalog` |
| `suanpan_fem.adapters.vtk` | `framework`, VTK |
| `suanpan_fem.application` | all of the above |
| `suanpan_fem.gui` | `application`, FreeCAD GUI |

- `framework` and `catalog` must never import FreeCAD, Qt, or VTK. Host extraction captures an
  immutable snapshot so compilation, validation, mapping, and recovery stay FreeCAD-free.
- Capability syntax and traits belong in catalog declarations (`suanpan_fem/catalog/*.py`),
  registered explicitly in `registry.py` and validated at startup; extend the catalog rather than
  adding solver-specific branches to the framework. Adding declarations should automatically flow
  through lowering, validation, manifest, and host enumerations/dialogs where applicable.
- Pipeline: extract -> resolve -> lower -> validate -> allocate tags -> render deck -> manifest.
  Errors are aggregated as diagnostics and must block rendering/solving/publication; unsupported,
  missing, or ambiguous data must never be silently skipped or converted to zero.
- Run lifecycle: `AnalysisService` marks a run `completed` only after log, result, mapping, and
  publication checks; `SuanPanBackend.run_blocking` stops at artifact collection. Keep live
  publication's source-mesh fingerprint check and detached-import behavior consistent.
- Internal framework values are SI; convert at FreeCAD boundaries (for example mm/MPa). Stress
  storage is reordered from suanPan `[xx, yy, zz, xy, yz, xz]` to FreeCAD `[xx, yy, zz, xy, xz, yz]`.
  Compiled decks and manifests must stay deterministic (no timestamps or absolute temp paths).
- Surface pressures are lowered to consistent nodal forces in the host/catalog path; there is no
  generic suanPan pressure command. Result import requires suanPan's VTK XML multiblock export.
- `suanpan_fem/adapters/freecad` host objects use the `suanpan_fem` proxy module; keep
  `Init.py`/`InitGui.py` startup behavior so linked addons can restore persisted proxies.

## Style

Ruff targets Python 3.13, line length 100, double quotes, and Google docstrings. The package
enforces type annotations and docstrings (`ANN`, `D` rules); tests are exempt. Preserve the
existing `N802` naming exceptions for FreeCAD solver/constraint APIs and GUI event handlers.
