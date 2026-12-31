# FreeCAD FEM architecture audit

The snapshot boundary lets the compiler run independently of FreeCAD. Keep it and the separate
resolve, lower, validate, allocate, render and manifest stages. The largest measured costs in
this review came from repeated mesh traversals within individual stages.

## Compiler measurements

Run `python -m tests.benchmark_compiler` from the repository root. Each row reports the best of
three timed calls after a warm-up with FreeCAD's Python 3.13 on this machine. The baseline is
`97068d5`. Run the same benchmark module against both package versions.

| Isolated operation | Size | Baseline | Updated |
| --- | ---: | ---: | ---: |
| Resolve one section assignment | 1,000 cells | 57 ms | 5 ms |
| Resolve one section assignment | 4,000 cells | 1,066 ms | 25 ms |
| Lower one support per node | 1,000 nodes | 60 ms | 7 ms |
| Lower one support per node | 4,000 nodes | 1,090 ms | 32 ms |

These synthetic workloads reuse geometry to isolate lookup costs. They skip physical mesh
validation, solver execution and publication. Times vary with machine load. The benchmarks
have no CI timing threshold.

Resolution formerly built a set of all cell keys for every section member. A single cell index
now serves all four assignment types. Unknown material and formulation cell references now
produce diagnostics, including when the same assignment also names valid cells.

Lowering formerly rebuilt node membership for each support and computed active degrees of
freedom separately for constraints and loads. The shared index lives for one lowering call.
Only surface loads require a lookup from cell ID to resolved cell. Keeping these indexes local
avoids invalidation rules when a user edits a FreeCAD document.

## Integration and correctness

- The GUI and FreeCAD solver tasks now share service construction in `application.freecad`.
  Each live publisher receives the compiled mesh fingerprint. Detached import still builds a
  result mesh from the manifest. Deck export calls the compiler directly.
- In suanPan's `Recorder/ModalRecorder.cpp`, the tag determines the filename
  `R<tag>-Modal.h5`. The catalog derives the path and checks that recording and saving use
  the same tag. A fresh interpreter test verifies that importing the framework leaves the
  catalog unloaded. Type annotations still reference catalog declarations under `TYPE_CHECKING`.
- All ten bundled examples were opened with FreeCADCmd and exported with both package versions.
  The decks, auxiliary amplitude files and compiled manifests serialized with sorted keys
  matched byte for byte. Export metadata containing destination paths was excluded.

## Solver output and installation review

The second review used `d1cca91` as its baseline.

- Inventory discovery obtains block names and file links in one pass per top-level VTM.
  It preserves document order, tracks repeated paths and rejects links outside the artifact
  directory. The VTK reader still checks the files independently on live and detached import.
  A failed leaf can otherwise be masked when VTK reuses the preceding grid.
- The suanPan adapter owns terminal escape handling and log parsing. Completed runs stream
  their logs through the same parser used for live output. An empty `[ERROR]` or `[FATAL]`
  marker now blocks publication. A lock keeps the GUI's log tail, sequence number,
  diagnostics and analysis time consistent while the output thread appends lines.
- `DiagnosticBag` uses frozen diagnostic records as dictionary keys. Identical messages from
  different source objects remain distinct and iteration preserves the first occurrence.
- `application.installation` coordinates discovery, prompts and verification. The GUI supplies
  the file dialog. A temporary directory owns the smoke deck and results for the duration of
  verification. Normal solve workspaces retain their existing lifecycle.
- Layer tests resolve relative imports and check dependencies in the compiler, catalog and
  host-independent adapters. They also guard against direct solver, VTK and HDF5 adapter
  imports in the GUI.

For a local memory check, the input contained 100,000 identical analysis-time lines.
Starting `tracemalloc` after writing the file, peak Python allocations during `scan_log` fell
from 11.8 MB to 23 KB. Memory still scales with the longest line and the number of distinct
diagnostics. A separate loop adding 4,000 distinct errors to a fresh bag took 868 ms before
and 4 ms after the change. These figures isolate diagnostics and log handling.

## Remaining opportunities

1. The GUI still uses FreeCAD adapter helpers for document operations and preferences.
   FreeCAD's task entry point calls application services. Keep proxy module names stable for
   saved documents when refining these boundaries.
2. Profile grouped VTK datasets before changing per-grid checks. The solver's
   `Element/Visualisation/vtkParser.cpp` writes multiblock datasets, and the reader may need
   to open each grid separately to detect partial failures.
3. Separate pressure integration from command emission if additional facet types are added.
   Preserve the public `facet_nodal_forces` entry point and the existing load conservation tests.
