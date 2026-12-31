"""Parse suanPan terminal output for both live status and persisted runs."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ...framework.diagnostics import Diagnostic, DiagnosticBag, Severity

__all__ = ["LogScan", "parse_log", "parse_log_lines", "scan_log", "strip_terminal_sequences"]

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANALYSIS_TIME = re.compile(r"Current Analysis Time:\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_ERROR_LINE = re.compile(r"\[(?:ERROR|FATAL)\]\s*(.*)")
_WARNING_LINE = re.compile(r"\[WARNING\]\s*(.+)")


def strip_terminal_sequences(text: str) -> str:
    """Return *text* without ANSI terminal control sequences."""
    return _ANSI.sub("", text)


@dataclass(frozen=True, slots=True)
class LogScan:
    """Diagnostics and solver-reported values parsed from a run log."""

    diagnostics: tuple[Diagnostic, ...] = ()
    analysis_time: float | None = None

    @property
    def fatal(self) -> tuple[Diagnostic, ...]:
        """Return the error diagnostics that invalidate a run."""
        return tuple(item for item in self.diagnostics if item.severity is Severity.ERROR)


def parse_log(text: str) -> LogScan:
    """Parse solver terminal output into diagnostics and reported values.

    Recognised fatal and warning lines become error and warning diagnostics. A solver-reported
    analysis time is captured when present. Lines that are not recognised are ignored.
    """
    return parse_log_lines(strip_terminal_sequences(text).splitlines())


def parse_log_lines(lines: Iterable[str]) -> LogScan:
    """Scan decoded lines with terminal controls already removed."""
    bag = DiagnosticBag()
    analysis_time: float | None = None
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        time_match = _ANALYSIS_TIME.search(line)
        if time_match is not None:
            with contextlib.suppress(ValueError):
                analysis_time = float(time_match.group(1))
        error_match = _ERROR_LINE.search(line)
        if error_match is not None:
            message = error_match.group(1).strip() or line
            bag.error("solver.log.error", message)
            continue
        warning_match = _WARNING_LINE.search(line)
        if warning_match is not None:
            bag.warning("solver.log.warning", warning_match.group(1).strip())
    return LogScan(diagnostics=bag.items, analysis_time=analysis_time)


def scan_log(path: Path | None, bag: DiagnosticBag) -> float | None:
    """Collect persisted solver diagnostics and return the reported analysis time."""
    if path is None:
        return None
    try:
        if path.is_symlink():
            raise ValueError("the solver log must not be a symbolic link")
        with path.open(encoding="utf-8", errors="replace") as stream:
            scan = parse_log_lines(
                line for raw in stream for line in strip_terminal_sequences(raw).splitlines()
            )
    except (OSError, ValueError) as error:
        bag.error("solver.log.read", f"could not read solver log: {error}")
        return None
    bag.extend(scan.diagnostics)
    return scan.analysis_time
