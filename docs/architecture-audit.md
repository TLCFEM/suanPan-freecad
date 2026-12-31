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

## Remaining opportunities

1. Profile large grouped outputs before changing VTK reads. The solver's
   `Element/Visualisation/vtkParser.cpp` writes multiblock datasets. Inventory discovery
   parses the VTM twice for block names and leaf paths. A single traversal could collect both.
   Keep the reader's independent validation for detached imports and the per-grid checks
   that catch a failed leaf when VTK reuses an earlier grid.
2. The GUI still imports adapter helpers directly, and FreeCAD's task entry point calls
   application services. The layer table describes the target boundaries. Move the remaining
   executable selection and smoke-test coordination into application functions before enforcing
   stricter import checks. Keep FreeCAD proxy module names stable for saved documents.
3. Separate pressure integration from command emission if additional facet types are added.
   Preserve the public `facet_nodal_forces` entry point and the existing load conservation tests.
   Moving code solely to reduce file length would leave the same coupling in place.
