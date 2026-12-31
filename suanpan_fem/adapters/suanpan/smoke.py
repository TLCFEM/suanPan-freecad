"""Installation smoke test that verifies VTK export and reading end to end."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from ...framework.diagnostics import Diagnostic, DiagnosticBag
from ...framework.execution.protocol import DatasetReader

__all__ = ["SmokeError", "run_smoke", "verify_executable"]

_SMOKE_DECK = """\
node 1 0 0 0
node 2 1 0 0
node 3 1 1 0
node 4 0 1 0
node 5 0 0 1
node 6 1 0 1
node 7 1 1 1
node 8 0 1 1
material Elastic3D 1 210000000000 0.3
element C3D8 1 1 2 3 4 5 6 7 8 1
penaltybc 1 E 1 4 5 8
cload 1 0 -1000 3 2
cload 2 0 -1000 3 3
step static 1
set fixed_step_size 1
set ini_step_size 1
converger RelIncreDisp 1 1e-10 20 1
analyze
plot save results/smoke.vtm type U scale 0
exit
"""


class SmokeError(RuntimeError):
    """Raised when the installation smoke run does not produce a readable dataset."""


@dataclass(frozen=True, slots=True)
class _SmokeInventory:
    artifacts: tuple[Path, ...]


def run_smoke(executable: str, directory: Path | str, timeout: float = 120.0) -> Path:
    """Run a tiny single-element deck and return its VTM artifact path."""
    root = Path(directory)
    results = root / "results"
    results.mkdir(parents=True, exist_ok=True)
    deck = root / "smoke.supan"
    deck.write_text(_SMOKE_DECK, encoding="utf-8", newline="\n")
    try:
        completed = subprocess.run(
            [executable, "-f", deck.name, "-nu"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SmokeError(f"could not run {executable!r}: {error}") from error
    if completed.returncode != 0:
        tail = (completed.stdout + completed.stderr).strip().splitlines()[-8:]
        raise SmokeError(
            f"{executable!r} exited with code {completed.returncode}: " + " / ".join(tail)
        )
    artifact = results / "smoke.vtm"
    if not artifact.is_file():
        raise SmokeError(f"the smoke run did not write {artifact}")
    return artifact


def verify_executable(
    executable: str,
    reader: DatasetReader,
    directory: Path | str,
    timeout: float = 120.0,
) -> tuple[Diagnostic, ...]:
    """Verify that an executable writes a multiblock dataset the reader can load."""
    bag = DiagnosticBag()
    try:
        artifact = run_smoke(executable, directory, timeout)
        datasets = reader.read(_SmokeInventory((artifact,)))
    except Exception as error:
        bag.error("suanpan.smoke", f"installation smoke test failed: {error}")
        return bag.items

    if not datasets:
        bag.error("suanpan.smoke.reader", "the smoke dataset could not be read")
        return bag.items
    dataset = datasets[0]
    if not dataset.blocks:
        bag.error("suanpan.smoke.blocks", "the smoke dataset contains no unstructured blocks")
        return bag.items
    block = dataset.blocks[0]
    if not block.points or not block.cells:
        bag.error("suanpan.smoke.cells", "the smoke dataset contains no points or cells")
    displacement = block.point_fields.get("U")
    if displacement is None or displacement.component_count != 6:
        bag.error(
            "suanpan.smoke.array",
            "the smoke dataset does not contain the expected six-component U PointData array",
        )
    return bag.items
