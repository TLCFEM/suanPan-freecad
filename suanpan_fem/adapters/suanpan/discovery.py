"""Executable discovery and capability probing for the suanPan backend."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from ...framework.execution.protocol import BackendCapabilities

__all__ = [
    "DEFAULT_CANDIDATES",
    "TESTED_RELEASES",
    "ProbeError",
    "find_executable",
    "probe_executable",
    "release_note",
    "strip_terminal_sequences",
]

#: Executable names searched on ``PATH`` across Linux, macOS, and Windows.
DEFAULT_CANDIDATES = (
    "suanPan",
    "suanpan",
    "sp",
    "suanPan.exe",
    "suanpan.exe",
    "sp.exe",
)

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_VERSION = re.compile(r"The binary \((?P<version>[^)]+)\) is compiled")
_VTK = re.compile(r"visualisation support is implemented via VTK \((?P<version>[^)]+)\)")

#: suanPan releases whose command and VTK export contract are covered by the test suite.
TESTED_RELEASES = ("4.4.1",)


class ProbeError(RuntimeError):
    """Raised when an executable cannot be probed."""


def strip_terminal_sequences(text: str) -> str:
    """Remove ANSI/VT100 control sequences from solver output."""
    return _ANSI.sub("", text)


def find_executable(
    explicit: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    candidates: Sequence[str] = DEFAULT_CANDIDATES,
) -> str | None:
    """Resolve a suanPan executable by explicit path, environment, or ``PATH``."""
    environment = os.environ if environ is None else environ
    for value in (explicit, environment.get("SUANPAN_EXECUTABLE")):
        if not value:
            continue
        path = Path(value).expanduser()
        if path.is_file():
            return str(path.absolute())
    search_path = None if environ is None else environment.get("PATH", "")
    for name in candidates:
        found = shutil.which(name, path=search_path)
        if found:
            return str(Path(found).absolute())
    return None


def release_note(version: str) -> str | None:
    """Return a warning note when *version* is outside the tested release set."""
    if version in TESTED_RELEASES:
        return None
    tested = ", ".join(TESTED_RELEASES)
    return (
        f"suanPan {version} is not in the tested release set ({tested}); "
        "validate its command and VTK output contract before relying on results"
    )


def probe_executable(executable: str, *, timeout: float = 20.0) -> BackendCapabilities:
    """Run the executable's version command and report its capabilities."""
    try:
        completed = subprocess.run(
            [executable, "-v"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ProbeError(f"could not run {executable!r}: {error}") from error
    if completed.returncode != 0:
        raise ProbeError(f"{executable!r} version probe exited with code {completed.returncode}")
    output = strip_terminal_sequences(completed.stdout + "\n" + completed.stderr)
    version_match = _VERSION.search(output)
    if version_match is None:
        raise ProbeError(
            f"{executable!r} did not report a suanPan version; output was:\n{output.strip()}"
        )
    vtk_match = _VTK.search(output)
    version = version_match.group("version").strip()
    notes: list[str] = []
    if vtk_match is None:
        notes.append("VTK support was not reported by the version probe")
    note = release_note(version)
    if note:
        notes.append(note)
    return BackendCapabilities(
        name="suanPan",
        executable=executable,
        version=version,
        vtk=vtk_match is not None,
        notes=tuple(notes),
    )
