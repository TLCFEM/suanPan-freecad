# suanPan–FreeCAD

This FreeCAD FEM addon compiles an analysis into a deterministic
[suanPan](https://github.com/TLCFEM/suanPan) input deck, runs the solver and publishes native
FreeCAD results. Static and dynamic analyses use VTK multiblock snapshots. Frequency analyses
use the HDF5 modal recorder.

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

The plugin checks for a VTK-enabled executable before every run, including frequency analyses.
**suanPan → Check suanPan installation** runs a one-element deck and reads its VTM dataset.

## Supported elements and formulations

All catalog elements support linear static small-strain analysis by default. Empty meshes,
unsupported element node counts, and inconsistent model spaces produce explicit diagnostics and
are never silently skipped.

| Topology | Membrane (2D) | Shell (3D face mesh) | Solid (3D volume mesh) |
| --- | --- | --- | --- |
| `tria3` | `CP3` (default), `Allman` | `DKTS3` | — |
| `tria6` | `CP6` | — | — |
| `quad4` | `CP4` (default), `GCMQ` (`SGCMQ` with simplified on), `GQ12`, `PS`, `QE2` | `S4` (default), `SGCMS` | — |
| `quad8` | `CP8` | — | — |
| `tetra4` | — | — | `C3D4` |
| `hexa8` | — | — | `C3D8` |
| `hexa20` | — | — | `C3D20` |

Line elements use a two-node edge mesh (`line2`). The solver object's `LineBehavior` property picks
trusses or beams, while `ModelSpace` picks the planar or spatial form.

| Behavior | Planar (`plane stress`/`plane strain`) | Spatial (`3D`) |
| --- | --- | --- |
| `truss` | `T2D2` | `T3D2` |
| `beam` | `B21` | `B31` |

- **Model space.** The solver object's `ModelSpace` property defaults to `3D`. Volume meshes are
  always solids. Face meshes in `3D` are shells with translational and rotational degrees of
  freedom (`UX`, `UY`, `UZ`, `ROTX`, `ROTY`, `ROTZ`). `plane stress` and `plane strain` use face
  meshes as 2D membranes with `UX`, `UY` degrees of freedom; the drilling membrane formulations
  (`Allman`, `GCMQ`, `GQ12`) add `ROTZ`. Edge meshes follow `LineBehavior`: planar edge
  meshes in `plane stress`/`plane strain` use the 2D truss or beam element, while `3D` uses the
  spatial form. Analyses saved before `ModelSpace` existed fall back to `plane stress` for face
  meshes and `3D` for volume meshes.
- **Geometry linearity.** Every element is linear small strain by default. Set the solver's
  `nlgeom` property (default off) to enable geometrically nonlinear kinematics; `nlgeom` is a
  catalogue-wide solver option, never a default, and is recorded in the run manifest. For spatial
  beams the catalog emits the matching `B3DL`/`B3DC` orientation command. The alternative
  membrane formulations (`Allman`, `GCMQ`, `GQ12`, `PS`, `QE2`) are linear-only, so
  enabling `nlgeom` with them is rejected with a diagnostic rather than silently ignored.
- **Output fields.** In **Execution and output**, check the fields to record at the final
  step. The solver stores the selected tokens in `Output` (default `U,S`). FreeCAD requires
  displacement `U`. The meaning of `S` and `E` depends on the element family. See
  [record fields](#record-fields) for the full selection. Frequency analyses
  use modal output and disable the table.
- **Alternative membranes.** `Allman`, `GCMQ`, `GQ12`, `PS`, and `QE2` are available as
  non-default formulations for planar face meshes; the default remains `CP3`/`CP4`. Select one with
  the solver's `MembraneFormulation` property, which defaults to `default`; the drilling
  formulations (`Allman`, `GCMQ`, `GQ12`) add the `ROTZ` degree of freedom. `CP4`
  supports optional reduced integration (`membrane.cp4.reduced_scheme`) and an hourglass penalty
  multiplier (`membrane.cp4.penalty`, default `1`); `CP8` also supports optional reduced
  integration (`membrane.cp8.reduced_scheme`). `GCMQ` accepts an optional integration scheme
  (`I` for Irons, `G` for Gauss, or `L` for Lobatto) through
  `membrane.gcmq.int_scheme` (default `G`) and defaults to the full `GCMQ` formulation. Set
  `membrane.gcmq.simplified` (default off) to select the simplified `SGCMQ` formulation, which
  emits its `SGCMQI`, `SGCMQG`, or `SGCMQL` token with integration scheme default `I` and accepts
  an optional objective length as `membrane.gcmq.objective_length` (default `-1`, automatic). In
  the editor, **Automatic** follows the formulation default. An explicit scheme stays selected
  when switching formulations. In full mode, `GCMQ` takes the scheme as an optional trailing
  argument. An explicit objective length selects `GCMQI`, `GCMQG` or `GCMQL`. These elements do not support pressure loads.
- **Solids.** `C3D8` accepts an integration scheme as `solid.c3d8.reduced_scheme` (`G` full
  8-point Gauss by default, `I` Irons or `R` reduced). Both `I` and `R` use the hourglass
  penalty multiplier `solid.c3d8.penalty` (default `1`). `C3D20` uses full integration by
  default and accepts reduced integration through `solid.c3d20.reduced_scheme`.
- **Shells.** `DKTS3`, `S4`, and `SGCMS` take their thickness from the assigned shell-thickness
  section and support linear and geometrically nonlinear kinematics. `DKTS3` also accepts the
  through-thickness integration-point count as `shell.dkts3.num_ip` (2–20, default `3`).
- **2D materials.** Membrane and shell formulations use suanPan's 2D material interface. The
  catalog compiles a 3D material model and wraps it with suanPan's `PlaneStress` or `PlaneStrain`
  material according to the model space (`plane stress` is `plane_type = 0`, `plane strain` is
  `plane_type = 1`). `Elastic2D` is never emitted.
- **1D materials and line sections.** Trusses and beams use a 1D `Elastic1D` material. Trusses read
  their area from `ElementGeometry1D.TrussArea`; beams read `Rectangular` or `Circular` sections
  from `ElementGeometry1D`, which the catalog emits as the matching `*2D`/`*3D` section command.
  Spatial beams derive their orientation from `ElementRotation1D`; `Pipe`, `Elliptical`, and `Box`
  sections are reported as unsupported rather than approximated. In geometrically nonlinear
  analyses, trusses accept `update_area` (constant-volume area tracking) and `log_strain`
  options, and `T2D2` accepts a positive flexural `rigidity` for its Euler buckling check
  (`truss.t2d2.rigidity`, default `-1` disables it). Beams accept the number of along-length
  integration points as `beam.b21.int_pt`/`beam.b31.int_pt` (3–20, default `6`). Cross-section
  integration uses a separate count (default `6`). Valid ranges are 1–20 for `Rectangle2D`,
  3–20 for `Rectangle3D` and 2–20 for circular sections.

## Materials

The material object's flat `Material` map selects the constitutive law. Without an explicit
selection the plugin uses `linear_elastic`, so existing analyses keep their behavior. Set
`MaterialLaw` to one of `linear_elastic`, `bilinear_j2`, `blatz_ko`, `cdp`, `mooney_rivlin`, or
`yeoh`; the hyperelastic cards also accept `HyperelasticModel` with `BlatzKo`, `MooneyRivlin`, or
`Yeoh`. The **Material selection** tab in the analysis settings dialog can also choose the law
from the catalog and edit its declared parameter fields dynamically. The tab lists each material
object in the analysis and writes accepted values back to its `Material` map.
Parameters are unit-aware FreeCAD quantities (`210000 MPa`, `1e-8 1/Pa`, `1000 kg/m^3`, ...).

| Law key | suanPan model | Required parameters | Dimensions |
| --- | --- | --- | --- |
| `linear_elastic` | `Elastic3D` / `Elastic1D` | `YoungsModulus`, `PoissonRatio` | 1D, 2D, 3D |
| `bilinear_j2` | `BilinearJ2` | `YoungsModulus`, `PoissonRatio`, yield data | 2D, 3D |
| `blatz_ko` | `BlatzKo` | `YoungsModulus`, `PoissonRatio` | 2D, 3D |
| `cdp` | `CDP` | `YoungsModulus`, `PoissonRatio`, `CrackStress`, `CrushStress`, `CrackEnergy`, `CrushEnergy`, `TensionHardening`, `CompressionHardening`, `TensionStiffnessRatio`, `CompressionStiffnessRatio`, `Dilatancy`, `BiaxialRatio`, `StiffnessRecovery` | 2D, 3D |
| `mooney_rivlin` | `MooneyRivlin` | `C10`, `C01`, `D1` | 2D, 3D |
| `yeoh` | `Yeoh` | `C10`..., `D1`... | 2D, 3D |

- **Bilinear J2.** Link a `Fem::MaterialMechanicalNonlinear` object to the base material to supply
  `YieldPoints` (`"stress, plastic strain"`) and `MaterialModelNonlinearity` (`isotropic hardening`
  maps to `beta = 1`, `kinematic hardening` to `beta = 0`). The first two yield points define the
  bilinear curve; one point means no hardening. The hardening ratio is derived as
  `H / (E + H)` from the segment slope `H`. Alternatively, flat `YieldStress`, `HardeningRatio`,
  and `HardeningBeta` entries select the same law directly. Only zero or one hardening segment is
  supported; softening, more than two points, or a first point at nonzero plastic strain is
  rejected with a diagnostic rather than approximated.
- **Hyperelastic laws.** `blatz_ko` is selected by `MaterialLaw: BlatzKo` and reads
  `YoungsModulus`/`PoissonRatio` (`|nu| < 0.5`). `mooney_rivlin` reads `C10`, `C01` (pressure) and
  `D1` (inverse pressure); the solver's volumetric stiffness is `K = 2 / D1`. `yeoh` reads
  `C10`, `C20`, `C30`... and `D1`, `D2`, `D3`...; each `D` becomes a volumetric stiffness
  `1 / D`, and the `C` and `D` lists must have equal length. All three laws require the solver's
  `nlgeom` property, and they are available for 2D membranes/shells and 3D solids but not for 1D
  trusses or beams. `Density` is optional for every law.
- **Concrete damaged plasticity.** `cdp` emits `material CDP` with positive Young's modulus,
  crack/crush stresses and normalized energies (pressure units), Poisson's ratio below `0.5`,
  tension hardening `0 < a_t < 1`, compression hardening `a_c > 1`, stiffness recovery ratios in
  `(0, 1)`, non-negative dilatancy, biaxial strength ratio above `1`, and stiffness recovery in
  `[0, 1]`; density is optional. The solver's small-strain formulation is used without requiring
  `nlgeom`. Besides the canonical names above, common short aliases such as `Ft`, `Fc`, `Gt`, `Gc`,
  `At`, `Ac`, `Dt`, `Dc`, `AlphaP`, and `Recovery` are accepted.
- **2D wrappers.** All non-1D laws reuse the 3D material model and are wrapped by `PlaneStress` or
  `PlaneStrain`. The wrapper is selected by the model space, never by the material name.

## Analysis configuration

The solver object exposes the step and solver controls that are lowered into the suanPan step
command and the `set`/`converger` commands that follow it. Edit them in the modal **suanPan →
Analysis settings** dialog (or by double-clicking the solver object). The dialog lays out the
settings as tabs for the `Analysis` procedure, `Element selection`, `Material selection`,
`Step control`, `Storage`, `Convergence`, `Dynamic`, `Eigen`, and `Execution and output`. The
`Element selection` tab groups model space, line behavior, membrane formulation, the `nlgeom`
switch, and catalog-driven element options. Element choices show their solver token, catalog
name, and a short description; the formulation option selector edits only the optional fields
declared for that element (for example `CP4` reduced integration and hourglass penalty). Values
differing from catalog defaults are stored on the solver as `ElementParameters` map entries named
`<formulation>.<option>` and are recorded in the run manifest. The
`Material selection` tab selects an analysis material object and material law, shows the law's
description and solver token, and replaces the parameter fields with those declared for the
chosen law (with a reminder when the law requires `nlgeom`). Only the tabs that apply to the
selected `AnalysisType` are shown: dynamic integrator settings appear for `dynamic`, eigen
settings appear for `frequency`, and the unused step and convergence tabs are hidden for an eigen
analysis. Solver values are persisted as solver properties grouped by workflow tier
(`Analysis`, `Element selection`, `Step control`, `Linear solver`, `Convergence`, `Dynamic`,
`Eigen`, and `Execution and output`) so saved documents keep their settings.

| Solver property | suanPan command | Default |
| --- | --- | --- |
| `AnalysisType` | analysis procedure (`step static`, `step frequency` for `frequency`, or `step dynamic` for `dynamic`) | `static` |
| `EigenModeCount` | number of eigenpairs requested by `step frequency` | `4` |
| `EigenModeType` | eigenvalue target: `S` smallest, `L` largest magnitude | `S` |
| `Integrator` | time integrator for `dynamic`: `newmark`, `gssss_u0`, `gssss_v0`, or `gssss_optimal` | `newmark` |
| `IntegratorParameters` | string-to-number parameter map for the selected dynamic integrator | `{}` |
| `StepTime` | step period argument | `1 s` |
| `FixedStepSize` | `set fixed_step_size` | off |
| `InitialStepSize` | `set ini_step_size` | `0 s` (uses `StepTime`) |
| `MinimumStepSize` | `set min_step_size` | `1e-8 s` |
| `MaximumStepSize` | `set max_step_size` | `0 s` (uses `StepTime`) |
| `MaxSubsteps` | `set max_iteration` | `1000` |
| `SparseMatrix` | `set sparse_mat` / `set band_mat` | off (dense banded) |
| `SymmetricMatrix` | `set symm_mat` | off (asymmetric) |
| `ConvergerType` | `converger <type>` scalar convergence test | `RelIncreDisp` |
| `ConvergenceTolerance` | `converger <type>` tolerance (not used by `FixedNumber`) | `1e-10` |
| `MaxIterations` | `converger <type>` iteration limit | `20` |
| `ConvergerPrint` | `converger <type>` print flag | on |

The `ConvergerType` property selects one scalar suanPan convergence test: `AbsResidual`,
`RelResidual`, `AbsIncreDisp`, `RelIncreDisp`, `AbsIncreAcc`, `RelIncreAcc`, `AbsDisp`,
`RelDisp`, `AbsError`, `RelError`, `AbsIncreEnergy`, `RelIncreEnergy`, or `FixedNumber`.
`FixedNumber` takes only the iteration limit and print flag, so its emitted command has no
tolerance argument. Logic convergers that combine several converger tags are not supported.

Step time and step sizes are time quantities in seconds. An initial or maximum step size of zero
follows `StepTime`, so changing the step period keeps the step a single increment until smaller
substeps are requested. Loads use suanPan's default ramp, which reaches full magnitude after one
second of pseudo-time: a shorter step period applies a proportional load, while a longer period
applies the full load in the first increment. Matrix storage has two independent switches:
`SparseMatrix` selects sparse storage when enabled and dense storage otherwise, and dense storage
always assumes a banded matrix (`set band_mat true`); `SymmetricMatrix` selects symmetric storage
over asymmetric storage in either category. Mutually exclusive sparse/banded flags, unknown
controls, and inconsistent step sizes are reported as diagnostics instead of being silently
resolved. The compiled manifest records the step kind, period, and the resolved control values.

### Frequency analysis

Set `AnalysisType` to `frequency` and give every material a positive `Density`.
`EigenModeCount` and `EigenModeType` set the count and target in
`step frequency <tag> <num_mode> [S|L]`. The manifest records both settings. Only matrix
storage controls apply to this step.

The plugin reads `R1-Modal.h5` without `h5py` or a system HDF5 library. Each mode gets a
`Fem::FemResultObjectPython` with its one-based `Eigenmode`, `EigenmodeFrequency` in Hz and
displacement field. All modes share one result mesh. The displacements describe a
mass-normalized mode shape, so their magnitude does not predict physical deflection.
Frequency analyses produce no stress or strain fields. Detached import recreates the same
per-mode results.

### Dynamic analysis

Set `AnalysisType` to `dynamic` to run implicit time integration. The step period is `StepTime`,
the step and storage controls in the table above are reused, and the deck emits
`step dynamic <tag> <time>` followed by the selected `integrator` command and `analyze`. A dynamic
analysis needs a mass matrix, so every material must define a positive `Density`; a missing or
non-positive density is reported as a diagnostic.

`Integrator` selects a time integrator from the catalog, and `IntegratorParameters` supplies any
non-default parameters as a FreeCAD property map with numeric string values:

| Integrator | suanPan type | Parameters |
| --- | --- | --- |
| `newmark` | `Newmark` | optional `alpha` (default `0.25`) and `beta` (default `0.5`) |
| `gssss_u0` | `GSSSSU0` | required `r1`, `r2`, and `r3` in `[0, 1]` |
| `gssss_v0` | `GSSSSV0` | required `r1`, `r2`, and `r3` in `[0, 1]` |
| `gssss_optimal` | `GSSSSOptimal` | optional `radius` (default `0.5`) in `[0, 1]` |

For example, set `IntegratorParameters = {"alpha": "0.3", "beta": "0.6"}` for a custom Newmark
scheme or `{"r1": "0.5", "r2": "0.6", "r3": "0.9"}` for `gssss_u0`. Omitted optional parameters
use their catalog defaults; missing required parameters, unknown names, and out-of-range values
are reported as diagnostics. The compiled manifest records the resolved integrator key, suanPan
type, tag, and full parameter set. Static and frequency analyses ignore the host integrator
properties, and the framework rejects an integrator selection supplied to a procedure that does
not declare one.

Integrators are declared in `suanpan_fem/catalog/integrators.py` as `IntegratorDefinition`
entries whose `CommandDefinition` fields declare each parameter. Adding a declaration makes the
integrator available to lowering, validation, the manifest, and the solver's `Integrator`
enumeration; its parameters are carried through the generic `IntegratorParameters` map without
adapter changes.

New procedures are declared in `suanpan_fem/catalog/analysis.py`. An `AnalysisDefinition`
declares the suanPan step command, an optional step-time field, the control commands emitted after
the step, and optional cross-field validators. Controls are independent, self-describing command
declarations, so dynamic, eigen, or buckling procedures can reuse the same lowering, validation,
manifest, and host-property pipeline. Adding a definition makes its procedure available in the
solver's `AnalysisType` list automatically.

### Generic constraints

suanPan constraints are exposed through a catalog-driven generic host object,
`Fem::ConstraintPython` with the `Fem::ConstraintSuanPan` proxy. Select an analysis and open
**suanPan → Define generic constraint** to create one, or select an existing generic constraint
and use the same command to edit it. The dialog selects a catalog constraint type and builds its
parameter editors from the catalog declaration: scalar fields become line edits, flags become
check boxes, choice fields become combos, and term fields become a table of `node, dof, weight`
rows.

The host object stores the selected `ConstraintType` enumeration value, scalar parameters in the
`Parameters` string map (with `ConstraintParameters` accepted as an alias), and term rows in
`Entries` (with `Terms` accepted as an alias). For convenience the MPC magnitude can also be
edited through the `Magnitude` property. Constraint objects created before a new property was
added have it restored when the document is opened.

Constraint declarations live in `suanpan_fem/catalog/constraints.py`. A `ConstraintDefinition`
wraps the solver `CommandDefinition`; command fields after the tag and optional amplitude are
generic parameters, with optional `term_fields` declaring node/DOF/weight term tables. Lowering
resolves node identifiers to allocated node tags, normalizes DOF names to solver tokens, validates
active DOFs and nonzero finite weights, rejects duplicate node/DOF pairs and unknown parameters,
and records every compiled constraint in the manifest and `CompiledModel.constraints`. Adding a
declaration makes the type available to lowering, validation, the manifest, the host enumeration,
and the dialog without adapter changes.

#### Multipoint constraints

A multipoint constraint (`mpc`) relates nodal degrees of freedom through the solver command

```text
mpc <tag> <amplitude> <magnitude> <node> <dof> <weight> [<node> <dof> <weight> ...]
```

It enforces
`sum(weight_i * u[node_i, dof_i]) = magnitude * amplitude_value` between two or more nodal
degrees of freedom on existing nodes with active DOFs. The right-hand-side `magnitude` defaults
to zero, and `amplitude` defaults to suanPan's ramp (`amplitude 0`) unless a tabular amplitude is
enabled. The host `Entries` rows accept comma-separated or whitespace-separated triples, and DOF
fields accept canonical names (`UX`, `UY`, `UZ`, `ROTX`, `ROTY`, `ROTZ`), solver tokens (`1`-`6`),
and common aliases such as `U1`-`U6` or `UR1`-`UR3`. Nodes must exist in the mesh, the DOF must be
active on that node for its formulation, weights must be finite and nonzero, and a node/DOF pair
may appear only once in a constraint. The editor keeps malformed rows visible for correction.
Generic constraints are emitted after supports and before
loads. Native FreeCAD `Fem::ConstraintPython` objects such as `Fem::ConstraintTie` are not treated
as generic suanPan constraints.

### Zero displacement restraints

Every trivial Dirichlet boundary condition — a fixed constraint or a displacement constraint whose
active components are all zero and have no amplitude — is emitted with `penaltybc`. A nonzero value
or a tabular amplitude makes the condition non-trivial and it is emitted as a `displacement` load.
Penalty enforcement permits small numerical residuals.

### Tabular amplitudes

Force, prescribed-displacement, and generic constraints support FreeCAD's native `EnableAmplitude`
and `AmplitudeValues` properties. Select a constraint and open **suanPan → Edit constraint
amplitude** to edit the enable flag and its two-column table: each row contains a time in seconds
and a dimensionless magnitude multiplier. The dialog can add or remove rows and has **Load from
file...** to populate the table from a UTF-8 text file. The file may use whitespace or comma
separators; blank lines and `#` comments are ignored.

Amplitude tables must contain at least two rows with finite numeric values in exactly two columns
and strictly increasing times. Malformed rows are reported as diagnostics instead of silently
falling back to the default ramp.

When enabled, the constraint's amplitude is compiled to suanPan's
`amplitude Tabular <tag> amplitudes/<safe-name>.txt` command and its rows are written to a
deterministic auxiliary file beside the input deck (in the run workspace, export directory, or
next to an exported input file). Force, prescribed-displacement, and generic constraint commands
reference that tag. Constraints without an enabled amplitude keep suanPan's default ramp
(`amplitude 0`). Loads on the same node and degree of freedom that carry different amplitudes are
emitted separately, while loads with the same amplitude are summed.

Amplitude time is the solver pseudo-time measured from the start of the step. suanPan interpolates
the table linearly and clamps values outside its endpoints, so a table `0, 0` / `1, 0.5` on a
one-second static step reaches half the nominal load or prescribed displacement. Pressure
amplitudes are not supported yet; enabling one emits a warning and uses the default ramp.

## Examples

- `examples/solid_c3d8_elastic.FCStd`: a 100 mm cube with one linear hexahedral element,
  fixed on one face and loaded in tension on the opposite face.
- `examples/revolved_frame_270_elastic.FCStd`: the DKTS3-inspired 2D D-frame profile revolved
  270° around the Y axis, meshed from the CAD solid with Gmsh, fixed at the 0° angular end and
  loaded circumferentially at the 270° end.
- `examples/plane_stress_plate_elastic.FCStd`: a 120 × 80 mm plate with a 20 mm central hole,
  meshed from the CAD face with Gmsh triangular membrane elements, fixed on the left edge and
  loaded in tension on the right edge. The solver stores `ModelSpace = "plane stress"` and the
  membrane material is compiled as `Elastic3D` wrapped by `PlaneStress`.
- [Open-hole steel coupon](examples/bilinear_j2_open_hole_coupon.FCStd) compares suanPan
  `BilinearJ2` and CalculiX isotropic plasticity in a displacement-controlled tensile test.
  The 120 × 40 × 6 mm specimen has curved shoulders, a 24 mm wide gauge section and a central
  10 mm diameter hole. Each analysis has its own structured mesh with 3,424 nodes and 2,304
  C3D8 bricks, including 48 elements around the bore and three through the thickness.
  **Keep both saved meshes.** The CalculiX copy uses the local node order required by FreeCAD's
  writer so both exported decks have identical brick connectivity.
  - Steel has E = 210 GPa and ν = 0.3. The two yield points are 250 MPa at zero plastic strain
    and 350 MPa at 0.05 plastic strain, giving a 2 GPa isotropic hardening modulus.
    The left grip is fixed. The right grip moves 0.14 mm along X with Y and Z restrained.
    Both analyses use small-strain kinematics and 20 fixed increments over 1 s.
  - Activate and solve each analysis separately. Compare the suanPan pipeline's `PEEQ` with
    CalculiX equivalent plastic strain. The largest values occur above and below the hole.
    At (0, 5, 1) mm, node 1750, the reference runs gave 0.01717 and 0.01707 respectively.
    At (5, 0, 3) mm, node 2582, the X displacements were 0.11332 mm and 0.11330 mm.
    Expect small differences from the integration rules and nodal recovery methods.
- `examples/mooney_rivlin_perforated_plate.FCStd`: a 120 × 80 × 20 mm rubber plate with a 30 mm
  central through-hole and two 12 mm flanking through-holes, meshed from the CAD solid with Gmsh
  tetrahedra. The solver stores `ModelSpace = "3D"`, `nlgeom = True`, and a 1 s step split into
  100 fixed 0.01 s increments. The material is Mooney-Rivlin (`C10 = 1 MPa`, `C01 = 0.5 MPa`,
  `D1 = 1e-8 1/Pa`); the left face is fixed and a 0.5 MPa tensile pressure acts on the right face.
- `examples/cdp_double_edge_notched_specimen.FCStd` reproduces the static loading in the
  [suanPan manual specimen](https://raw.githubusercontent.com/TLCFEM/suanPan-manual/refs/heads/dev/docs/Example/Structural/Statics/double-edge-notched-specimen.zip)
  without element deletion. The 200 × 200 × 50 mm plate has two 25 mm notches and uses the
  original 1,097 nodes and 1,024 GCMQ plane-stress elements using the simplified `SGCMQ`
  formulation. Keep the saved mesh to reproduce the reference. The concrete damage model uses
  E = 32.8 GPa, ν = 0.2, tensile and compressive strengths of 3 and 38.4 MPa, and crack and
  crush energies of 0.008 and 0.8 MPa.
  Zero-valued displacement constraints restrain drilling rotation on the four boundary segments,
  vertical motion on the bottom and horizontal motion on the lower right. The upper left moves
  −0.0165 mm horizontally in the first second and holds while the top moves 0.1 mm vertically
  in the second. The step uses 1,000 fixed increments of 0.002 s with `RelIncreDisp` tolerance
  1e-9 and 20 iterations per increment. At 2 s the vertical displacements at the left and right
  notch tips should be about 0.001126 mm and 0.098874 mm, respectively. The saved selection
  `U,S,DT` also records tensile damage. Both notch tips should have `DT` near 0.4881.
  Select `DT` on the [result pipeline](#record-fields) to view the damage pattern.
- `examples/space_frame_beam_elastic.FCStd`: an L-shaped 500 + 600 + 400 mm spatial frame, meshed
  from the CAD wire with Gmsh line elements. The solver stores `ModelSpace = "3D"` and
  `LineBehavior = "beam"`, uses a 20 × 30 mm rectangular section and the default
  `ElementRotation1D` orientation, and applies a 1 kN tip load to the fixed-base cantilever.
- `examples/planar_truss_elastic.FCStd`: a 600 × 400 mm triangular truss, meshed from the closed CAD
  wire with one Gmsh line element per member. The solver stores `ModelSpace = "plane stress"` and
  `LineBehavior = "truss"`; the 400 mm² truss area is read from `ElementGeometry1D.TrussArea` and a
  1 kN apex load acts on the pin-and-roller supported triangle.
- `examples/solid_cantilever_eigen.FCStd`: a 200 × 20 × 10 mm steel cantilever fixed at one end and
  meshed from the CAD solid with Gmsh tetrahedra. It contains two uncomputed analyses over identical
  meshes, materials, and constraints for cross-validation: a suanPan frequency analysis
  (`AnalysisType = "frequency"`, `EigenModeCount = 4`, `EigenModeType = "S"`) and a matching
  CalculiX frequency analysis (`AnalysisType = "frequency"`, `EigenmodesCount = 4`). The material is
  steel (`E = 210 GPa`, `ν = 0.3`, `ρ = 7850 kg/m³`).
- `examples/portal_frame_seismic_dynamic.FCStd`: a 4 m × 3 m steel portal frame modelled with twenty
  B21 line elements (6 + 8 + 6) and a 30 × 40 mm rectangular section. Both column bases are pinned
  vertically and driven horizontally by a smooth synthetic 8 s ground-displacement record supplied
  through the displacement constraint's tabular amplitude. The 20 mm reference amplitude is scaled
  by a dimensionless table sampled every 0.02 s. The dynamic step uses Newmark integration with
  fixed 0.01 s increments, and the material includes a density so the mass matrix is assembled.
- `examples/mpc_two_column_frame_static.FCStd`: two 3 m high steel cantilever columns 2 m apart,
  each fixed at its base and meshed with four B21 line elements. Three generic `mpc` constraints
  tie the two top nodes in UX, UY, and ROTZ to form a rigid link, and a 10 kN horizontal load acts
  at the left column top. The visual line between the tops is a guide only; the actual coupling is
  produced by the multipoint constraints.

All example documents are uncomputed and contain no result objects. Each includes an uncomputed
suanPan analysis. The five linear-elastic static examples that have a CalculiX counterpart
(`solid_c3d8_elastic`, `revolved_frame_270_elastic`, `plane_stress_plate_elastic`,
`space_frame_beam_elastic`, and `planar_truss_elastic`) also include a separate
`Analysis_CalculiX` for cross-validation, with its own copied mesh, cloned material, geometry,
constraints, and loads, and a full-integration `SolverCalculiX`; the plane models use
`ModelSpace = "plane stress"` and the truss sets `ExcludeBendingStiffness = True`. The
`solid_cantilever_eigen` example includes a matching CalculiX frequency analysis. The
`mooney_rivlin_perforated_plate` and `cdp_double_edge_notched_specimen` examples have no CalculiX
analysis because FreeCAD's CalculiX writer supports linked `*PLASTIC` hardening curves but lacks
these hyperelastic and concrete damage models. The `portal_frame_seismic_dynamic` and
`mpc_two_column_frame_static` examples also have no CalculiX analysis: the former targets the
suanPan dynamic workflow, and the latter uses a generic suanPan multipoint constraint that the
CalculiX writer cannot express.

## Usage

1. Create a FreeCAD FEM analysis with a supported mesh, a material, section geometry for 2D or 1D
   formulations, constraints, and loads. Choose the constitutive law and its parameters as
   described under [Materials](#materials). Line analyses also accept an `ElementRotation1D` for
   spatial beam orientation.
2. Add the solver with **suanPan → Create suanPan solver**.
3. Open **suanPan → Analysis settings** and choose `AnalysisType`. In the `Element selection`
   tab choose `ModelSpace` (`3D`, `plane stress`, or `plane strain`), `LineBehavior` (`beam` or
   `truss`), `MembraneFormulation` (default or an alternative catalog membrane), and `nlgeom`
   (off by default); element choices display their token, name, and a short description. Then set
   the step, storage, convergence, dynamic/eigen controls, and the exported fields in the
   `Execution and output` tab.
4. Run **suanPan → Run suanPan analysis**. The status panel shows the resolved executable, the run
   directory, live solver output, elapsed time, and diagnostics. To inspect or share the generated
   model without solving, use **suanPan → Export suanPan model input**. FreeCAD's standard
   **Solve → Run Solver** action is also supported and uses the same extraction, solver, and
   publication pipeline through the FEM solver framework.
5. The result is published as a native `Fem::FemResultObjectPython` with displacement and
   the requested fields. FreeCAD computes von Mises and principal stresses from stress tensors
   on membranes and solids. Shells and edges retain local results. Frequency analyses publish
   one result object per eigenmode with its mode number and frequency. Clear the solver's
   `KeepResults` property to remove earlier suanPan result objects after a newer run is published
   successfully.

The GUI runs the solver in a separate process. Each solver machine owns its prepared model and
process handle. Before publishing, the plugin reads the current analysis on the FreeCAD host
thread and checks its mesh geometry, connectivity and resolved region assignments against the
prepared model. If they changed during the solve, publication stops and existing results remain
in the document. **Cancel** stops the process. **Open log** opens `solver.log` in the run directory.

**suanPan → Export suanPan model input** runs the active analysis through the same extraction,
resolution, lowering, validation, and compilation pipeline as a solver run, then writes the
deterministic input deck to the file chosen in the save dialog. Exporting does not probe or start
a suanPan executable and does not modify the document or publish results. A destination directory
instead of a file receives `model.supan` and a `manifest.json` recording the compiled input.

**suanPan → Import suanPan results** attaches a finished run directory to the active analysis
without re-running the solver. This detached import rebuilds the result mesh from the run manifest
and deliberately skips the source-mesh fingerprint check, so persisted results can be reviewed in
another document or after the analysis mesh changed. Import requires a manifest with status
`completed` and integer exit code zero. A fatal error in a retained solver log also blocks
publication.

Live runs and detached imports use the same result checks. Each VTK output must resolve to one
dataset. Its array name, component order and recovery rule must match the installed catalog.
The importer checks recorded units, coordinate frame and storage width when present. A mismatch
stops publication so an older or edited manifest cannot silently change the meaning of a field.

### Record fields

The table groups final-state outputs by quantity. Hover over a description to see any
material restrictions. Velocity and acceleration appear only for dynamic analyses.

| Group | Tokens | Quantities |
| --- | --- | --- |
| Motion | `U`, `V`, `A` | Displacement (mm), velocity (mm/s), acceleration (mm/s²) |
| Stress | `S`, `SP`, `MISES`, `HYDRO` | Stress tensor, principal stresses, von Mises stress, mean normal stress (MPa) |
| Total strain | `E`, `EP`, `EEQ` | Total strain tensor, principal strains, equivalent strain |
| Elastic strain | `EE`, `EEP`, `EEEQ` | Elastic strain tensor, principal elastic strains, equivalent elastic strain |
| Plasticity | `PE`, `PEP`, `PEEQ`, `YF` | Plastic strain tensor, principal plastic strains, equivalent plastic strain, yield flag |
| Damage | `DT`, `DC` | Tensile and compressive damage |

All formulations support motion, `S` and `E`. The table above describes membranes and solids.
Elastic strain outputs require linear elastic, bilinear J2 or CDP materials. Plasticity outputs
require bilinear J2 or CDP. Damage requires CDP. Every contributing material and formulation
must support the selection.

For shells and edges, **ElementData** stores local results in SI units. Each position in the
value lists corresponds to the same position in `ElementIds` and `ElementNodes` (FreeCAD element
and node numbers). Shared nodes have a separate entry for each incident element.

| Element | `S` | `E` |
| --- | --- | --- |
| Truss | `AxialStress` (Pa) | `AxialStrain` (dimensionless) |
| Planar beam | `AxialForce` (N), `MomentZ` (N·m) | `AxialStrain`, `CurvatureZ` (1/m) |
| Spatial beam | Adds `MomentY` (N·m) | Adds `CurvatureY` (1/m) |
| Shell | Local stress components, e.g. `SXX` (Pa) | Local strain components, e.g. `EXX` (dimensionless) |

The shell X axis follows the first edge. The first three nodes define the normal. `DKTS3`
samples the middle layer. `S4` and `SGCMS` average through the thickness before extrapolation.
Choose motion alone if elements require incompatible layouts for `S` or `E`. Rerun older shell
or line analyses whose manifests describe these fields as global tensors.

When you request fields beyond `U`, `S` and `E`, the analysis also gets a FreeCAD post-processing
pipeline named `suanPan_results_Fields` on the first run. Select the pipeline and choose
**View → Field**. Velocity and acceleration are vectors. Elastic and plastic strain components
are separate fields such as `EEXX` and `PEXZ`. Principal values use suffixes 1, 2 and 3 in
ascending order at the material point, so `SP3` represents the largest principal stress.
The native mechanical result also stores these values under **NodeData**, using FreeCAD's
`Peeq` for `PEEQ`.

suanPan computes material quantities before extrapolating them to nodes. Consequently,
`MISES` can differ from FreeCAD's von Mises stress computed from nodal stress. The solver
sets `YF` to one when any material history value is nonzero and zero otherwise. Extrapolation
and nodal averaging can produce fractional flags and damage values slightly outside the
material-point bounds. The importer preserves these values without clipping.

### Run directories

Every run gets a new directory below the per-user cache path
(`~/.cache/suanpan_fem/runs/run-<timestamp>/`) containing:

```text
run-<timestamp>/
  model.supan      deterministic input deck
  manifest.json    identity, unit, mapping, output, and completion records
  solver.log       complete terminal output
  results/         VTM snapshots and VTU grids for static and dynamic runs
  R1-Modal.h5      mode shapes and frequencies for frequency runs
```

A successful process exit with all expected files moves the manifest to `collecting`.
`AnalysisService` calls the backend’s `finish(handle, state)` after checking the log, reading and
mapping results, and attempting any requested publication. Only a successful outcome sets
`completed`. Direct use of `SuanPanBackend.run_blocking` stops at raw artifact collection.
A cancelled or failed run keeps its directory for diagnosis. `WorkspacePolicy` controls retention.

### Headless use

The same services are available from `freecadcmd`:

```python
from suanpan_fem.application.freecad import (
    export_model_input,
    import_run_directory,
    run_blocking,
)

# Compile without requiring or executing suanPan.
exported = export_model_input(document, analysis, "/path/to/model.supan")
# Passing a directory writes model.supan and manifest.json inside it.
folder = export_model_input(document, analysis, "/path/to/export-folder")

host_run, outcome = run_blocking(document, analysis, executable="/path/to/suanPan")
if not outcome.succeeded:
    for diagnostic in outcome.diagnostics:
        print(diagnostic.render())

imported = import_run_directory(document, analysis, "/path/to/run-directory")
```

## Architecture

The compiler and result algorithms operate on immutable snapshots. Host adapters handle
FreeCAD objects and unit conversion. The application coordinates execution and publication.

| Layer | Responsibility | Main dependencies |
| --- | --- | --- |
| `suanpan_fem.framework` | immutable models, compilation, validation, result algorithms | standard library |
| `suanpan_fem.catalog` | solver capability declarations | `framework` |
| `suanpan_fem.adapters.freecad` | document extraction, solver object, result publication | `framework`, `catalog`, FreeCAD |
| `suanpan_fem.adapters.suanpan` | executable discovery, input syntax, backend | `framework`, `catalog` |
| `suanpan_fem.adapters.vtk` | VTK readers and normalization | `framework`, VTK |
| `suanpan_fem.adapters.hdf5` | modal recorder decoding | `framework`, catalog types |
| `suanpan_fem.application` | use-case orchestration, workspaces, process lifecycle | all of the above |
| `suanpan_fem.gui` | workbench, commands, status panel | `application`, FreeCAD adapters, catalog, framework, FreeCAD GUI |

The framework uses catalog types only for annotations. Both layers run without FreeCAD, Qt or
VTK. The GUI and FreeCAD solver tasks call `application.freecad.compile_live_run` to configure
the backend, readers and live publisher. Existing scripts can import the run functions from
`adapters.freecad.hostrun`.

### Units and conventions

Framework values are SI (`m`, `N`, `Pa`, `kg/m³`) and are converted at the FreeCAD boundary
(`mm`, `MPa`). Extraction converts the FreeCAD host mesh into the canonical node order used by the
solver; volume elements are stored with positive orientation, so tension produces tensile stress
and strain. Each VTK cell must match the declared type and ordered local connectivity, even if
the file lists points or cells in a different order. For meshes far from the origin, the mapper
also checks the exact single-precision representation of each source point. Ambiguous matches
stop import. Stress and strain use suanPan's `[xx, yy, zz, xy, yz, xz]` storage order, which is
reordered to FreeCAD's `[xx, yy, zz, xy, xz, yz]` during recovery. Compiled decks contain no
timestamps or absolute temporary paths.

### Validation

Before solving, the plugin reports unresolved forces and pressures, degenerate pressure facets,
duplicate output requests and forces acting on inactive degrees of freedom. For example, a
membrane with only in-plane translations cannot carry a transverse pressure.

For snapshot results, the plugin checks each requested VTM and its referenced grids, required
arrays, cell types and mesh correspondence. When a VTM references several grids, the reader
also opens each grid independently to detect errors that VTK can omit from the composite
reader’s status. Incomplete results stay in the run directory for diagnosis.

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

The opt-in headless integration tests include the full 1,000-increment CDP analysis.
They verify the final time, published mesh, displacements and stresses against the static
reference with the `MaxHistory` command omitted. They also check the tensile damage values
and VTK color mapping at the notch and undamaged corner.

```bash
SUANPAN_FREECADCMD=/path/to/freecadcmd \
SUANPAN_EXECUTABLE=/path/to/suanPan \
pytest tests/test_host_integration.py
```

The FreeCAD adapter tests cover solver properties, dialogs, extraction, input export and
result publication. Use Qt’s offscreen platform on machines without a display.

```bash
QT_QPA_PLATFORM=offscreen SUANPAN_FREECADCMD=/path/to/freecadcmd \
python -m pytest tests/test_host_adapters.py
```

Solver-backed regression tests exercise the advertised elements, fields, and `nlgeom` variants for
membranes (including plane strain), solids, shells, trusses, and beams. They need a VTK-enabled
suanPan executable and an interpreter with VTK (such as FreeCAD's bundled Python):

```bash
SUANPAN_EXECUTABLE=/path/to/suanPan \
PYTHONPATH="$PWD" /path/to/FreeCAD/usr/bin/python -m pytest tests/test_solver_regression.py
```

The host integration script runs the end-to-end path (extract, compile, solve, publish, save,
reload). The scripts can be executed directly:

```bash
PYTHONPATH="$PWD" freecadcmd tests/host_integration.py /tmp/host-run
```

## Scope

Initial support covers linear static, frequency, and implicit dynamic analysis, linear-elastic
and selected nonlinear materials, Dirichlet boundary conditions, prescribed displacements, generic
catalog-driven constraints (starting with multipoint constraints), nodal forces with optional
tabular amplitudes, lowered surface pressure, and final-state VTK snapshot export into native
FreeCAD mechanical result objects. Geometrically nonlinear kinematics are available as an explicit
opt-in through `nlgeom`; the hyperelastic laws require it.

Current limitations:

- declared materials are linear elasticity, bilinear J2 plasticity, concrete damaged plasticity
  (`cdp`), and the Blatz-Ko, Mooney-Rivlin, and Yeoh hyperelastic laws; 1D trusses and beams remain
  linear elastic only;
- supports are Dirichlet boundary conditions and prescribed displacements; the generic constraint catalog
  currently declares multipoint constraints (`mpc`) only, while native FreeCAD constraints such as
  tie, contact, or rigid-body constraints are not supported; nodal force and pressure loads are
  supported, while distributed body loads and thermal loads are not;
- tabular amplitudes are supported on force, prescribed-displacement, and generic constraints;
  pressure amplitudes are ignored with a warning;
- surface pressure is lowered to consistent nodal forces using facet shape functions and
  quadrature; quadratic facets therefore preserve the pressure resultant and moment;
- membrane and solid tensors use a shared block for one material region and separate blocks for
  several material regions; when blocks disagree, `RecoveredField.block_values[node_id]` retains
  the values by block ID and `values` omits that node. FreeCAD skips the whole discontinuous
  stress or strain field and reports a warning. Conflicting values in motion or
  additional material fields prevent publication;
- a model that constrains every active degree of freedom while carrying load or nonzero prescribed
  displacements is reported with a warning; leave at least one free degree of freedom and verify
  the exported field;
- synthetic `CellData`/`FieldData` arrays are read and preserved for future capabilities but are
  not interpreted as mechanical results;
- time-history recording is not implemented; each run including dynamic analyses publishes one
  final-state frame;
- dynamic analysis supports implicit integrators only; Newmark and the GSSSS U0, V0, and optimal
  schemes are declared initially.
