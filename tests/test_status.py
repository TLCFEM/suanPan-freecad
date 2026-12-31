"""Status tracking and solver-log parsing tests."""

from __future__ import annotations

import pytest
from suanpan_fem.application.status import StatusTracker, parse_log, strip_terminal_sequences
from suanpan_fem.framework.diagnostics import Diagnostic, Severity
from suanpan_fem.framework.execution.protocol import BackendCapabilities, RunState

SAMPLE = (
    "\x1b[38;2;000;255;127m+-----+\x1b[0m\n"
    "|  suanPan  |\n"
    "[WARNING] BandMat.hpp ~> storage is larger than full\n"
    ">> Current Analysis Time: 1.00000.\n"
    "--> Relative Incremental Displacement: 1.00000E+00.\n"
    "[ERROR] Static.cpp ~> Cannot converge with the given step size 1.000E+00.\n"
)


def test_strip_terminal_sequences() -> None:
    assert strip_terminal_sequences("\x1b[31mbad\x1b[0m") == "bad"


def test_parse_log_reads_time_and_diagnostics() -> None:
    scan = parse_log(SAMPLE)
    assert scan.analysis_time == 1.0
    assert len(scan.fatal) == 1
    assert "Cannot converge" in scan.fatal[0].message
    warnings = [item for item in scan.diagnostics if item.severity is Severity.WARNING]
    assert len(warnings) == 1
    assert warnings[0].code == "solver.log.warning"


def test_parse_log_deduplicates_repeated_lines() -> None:
    scan = parse_log("[ERROR] same\n[ERROR] same\n")
    assert len(scan.fatal) == 1


def test_status_tracker_records_lifecycle() -> None:
    now = [100.0]
    tracker = StatusTracker(clock=lambda: now[0])
    tracker.set_state(RunState.PREPARING)
    now[0] = 101.5
    tracker.set_state(RunState.RUNNING)
    now[0] = 103.0
    tracker.set_state(RunState.COMPLETED)
    status = tracker.status()
    assert status.state is RunState.COMPLETED
    assert status.elapsed == 3.0


def test_status_tracker_collects_output_and_diagnostics() -> None:
    tracker = StatusTracker(log_lines=4)
    tracker.output("line one\n")
    tracker.output("line two\x1b[0m\n[ERROR] boom\n")
    status = tracker.status()
    assert "line one" in status.log_tail
    assert status.diagnostics
    assert tracker.fatal_errors[0].message == "boom"
    tracker.add_diagnostics([Diagnostic(Severity.WARNING, "run.extra", "extra")])
    assert len(tracker.status().diagnostics) == 2


def test_status_tracker_log_sequence_with_bounded_tail() -> None:
    tracker = StatusTracker(log_lines=3)
    for index in range(10):
        tracker.output(f"line {index}\n")
    status = tracker.status()
    assert status.log_tail == ("line 7", "line 8", "line 9")
    assert status.log_sequence == 10
    assert status.log_since(9) == ("line 9",)
    assert status.log_since(8) == ("line 8", "line 9")
    assert status.log_since(10) == ()
    # lines evicted from the bounded tail are no longer recoverable
    assert status.log_since(0) == ("line 7", "line 8", "line 9")


def test_status_tracker_records_capabilities() -> None:
    tracker = StatusTracker()
    capabilities = BackendCapabilities(
        name="suanPan", executable="/opt/suanpan", version="4.4.1", vtk=True
    )
    tracker.probe(capabilities)
    status = tracker.status()
    assert status.capabilities is capabilities
    assert status.executable == capabilities.executable
    assert status.version == capabilities.version
    tracker.reset()
    assert tracker.status().capabilities is None


def test_status_tracker_reset() -> None:
    tracker = StatusTracker()
    tracker.set_state(RunState.RUNNING)
    tracker.output("[ERROR] boom\n")
    tracker.reset()
    status = tracker.status()
    assert status.state is RunState.IDLE
    assert status.log_tail == ()
    assert status.log_sequence == 0
    assert status.diagnostics == ()
    assert status.elapsed == 0.0


def test_persisted_and_live_log_agree_without_reading_entire_file(tmp_path, monkeypatch):
    from pathlib import Path

    from suanpan_fem.application.status import scan_log
    from suanpan_fem.framework.diagnostics import DiagnosticBag

    path = tmp_path / "solver.log"
    text = SAMPLE + "\rCurrent Analysis Time: 2.5E-1\r\n\x1b[?25l[FATAL]\x1b[0m"
    path.write_text(text, encoding="utf-8")
    tracker = StatusTracker()
    for line in text.splitlines(keepends=True):
        tracker.output(line)

    def forbid_read_text(*args, **kwargs):
        pytest.fail("the solver log must be streamed")

    monkeypatch.setattr(Path, "read_text", forbid_read_text)
    bag = DiagnosticBag()
    assert scan_log(path, bag) == tracker.analysis_time == 0.25
    assert bag.items == tracker.diagnostics == parse_log(text).diagnostics
    assert bag.errors[-1].message == "[FATAL]"
