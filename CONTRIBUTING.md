# Contributing

Contributions are welcome.  Please open an issue before starting a large change
so the approach can be discussed first.

## Development setup

1. Clone the repository.
2. Install `ruff` and run the formatting and lint checks:

   ```bash
   python3 -m pip install "ruff==0.17.8"
   ruff format .
   ruff check .
   ```

3. Run the unit tests:

   ```bash
   python3 -m unittest discover -s tests -v
   ```

4. Run the headless integration example with a suanPan binary that has VTK
   support:

   ```bash
   freecadcmd examples/cantilever_c3d8.py
   ```

## Guidelines

- Keep the plugin compatible with the FreeCAD FEM solver framework and its
  result object conventions.
- Add new element types through `suanpan_fem/mesh.py` instead of special-casing
  them in the writer.
- Keep user-visible modules documented in `README.md`.
- New source files must keep the GPL-3.0-or-later license header used by the
  rest of the project.
- Format and lint the touched files before committing.
- Update `CHANGELOG.md` for user-visible changes.
