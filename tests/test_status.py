# Copyright (C) 2017-2027 Theodore Chang
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Tests for the GUI-independent suanPan backend status model."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from suanpan_fem import status  # noqa: E402


class _Document:
    Name = "AnalysisDocument"


class _Solver:
    Document = _Document()
    Name = "Solver_suanPan"
    Label = "Solver suanPan"


class BackendStatusTest(unittest.TestCase):
    def setUp(self):
        status.reset()

    def tearDown(self):
        status.reset()

    def test_lifecycle_and_output(self):
        record = status.BackendStatus(("Document", "Solver_suanPan"))
        changes = []
        record.subscribe(changes.append)

        record.begin(working_directory="/tmp/suanpan-run")
        self.assertIs(record.state, status.State.PREPARING)
        self.assertTrue(record.active)
        self.assertIsNotNone(record.started_at)
        self.assertGreaterEqual(record.elapsed, 0.0)

        record.set_backend(
            status.BackendInfo(
                path="/opt/suanPan",
                version="4.4.1",
                vtk=True,
                available=True,
            )
        )
        record.started(pid=1234, command="suanPan -nc -f model.supan")
        record.append_output("\x1b[32m>> Current Analysis Time: 1.50000.\x1b[0m\npart")
        record.append_output("ial line\n")

        self.assertIs(record.state, status.State.RUNNING)
        self.assertEqual(record.pid, 1234)
        self.assertEqual(record.analysis_time, 1.5)
        self.assertIn(">> Current Analysis Time: 1.50000.", record.output)
        self.assertIn("partial line", record.output)
        self.assertEqual(record.last_output, "partial line")
        self.assertEqual(record.log_path, Path("/tmp/suanpan-run/suanpan.log"))
        self.assertGreater(len(changes), 3)

        record.finish(exit_code=0)
        self.assertIs(record.state, status.State.COMPLETED)
        self.assertTrue(record.succeeded)
        self.assertFalse(record.active)
        self.assertEqual(record.exit_code, 0)
        self.assertIsNotNone(record.finished_at)
        self.assertIn("Analysis completed", record.message)

    def test_failure_is_reported(self):
        record = status.BackendStatus()
        record.begin()
        record.fail("suanPan exited with code 2.", exit_code=2)

        self.assertIs(record.state, status.State.FAILED)
        self.assertFalse(record.succeeded)
        self.assertEqual(record.exit_code, 2)
        self.assertIn("exited with code 2", record.describe())

    def test_cancel(self):
        record = status.BackendStatus()
        record.begin()
        record.cancel()
        self.assertIs(record.state, status.State.CANCELLED)
        self.assertEqual(record.message, "The suanPan analysis was cancelled.")

    def test_cancel_after_completion_is_ignored(self):
        record = status.BackendStatus()
        record.begin()
        record.completed(exit_code=0)
        record.cancel()

        self.assertIs(record.state, status.State.COMPLETED)
        self.assertEqual(record.exit_code, 0)
        self.assertTrue(record.succeeded)

    def test_idle_cancel_is_ignored(self):
        record = status.BackendStatus()
        record.cancel()
        self.assertIs(record.state, status.State.IDLE)

    def test_analysis_time_supports_exponent_notation(self):
        record = status.BackendStatus()
        record.begin()
        record.append_output(">> Current Analysis Time: 1.5e-3.\n")
        self.assertAlmostEqual(record.analysis_time, 0.0015)

    def test_finish_after_cancel_is_ignored(self):
        record = status.BackendStatus()
        record.begin()
        record.cancel()
        record.finish(exit_code=0)
        record.fail("late failure", exit_code=2)

        self.assertIs(record.state, status.State.CANCELLED)
        self.assertIsNone(record.exit_code)
        self.assertEqual(record.error, "")

    def test_subscribers_see_registry_updates(self):
        observed = []
        callback = observed.append
        status.subscribe(callback)
        try:
            record = status.for_solver(_Solver)
            record.begin()
            record.append_output("line\n")
            record.completed(exit_code=0)
        finally:
            status.unsubscribe(callback)

        self.assertTrue(observed)
        self.assertIs(observed[-1], record)
        self.assertIs(observed[-1].state, status.State.COMPLETED)

    def test_reset_clears_registry_and_listeners(self):
        observed = []
        status.subscribe(observed.append)
        record = status.for_solver(_Solver)
        record.begin()
        observed.clear()

        status.reset()
        record.append_output("line\n")

        self.assertIsNone(status.current())
        self.assertEqual(status.all_statuses(), [])
        self.assertEqual(observed, [])

    def test_output_is_bounded(self):
        record = status.BackendStatus()
        record.begin()
        record.append_output("line\n" * (status._MAX_OUTPUT_LINES + 50))
        self.assertEqual(len(record._output), status._MAX_OUTPUT_LINES)

    def test_registry_reuses_status_per_solver(self):
        first = status.for_solver(_Solver)
        second = status.for_solver(_Solver)
        self.assertIs(first, second)
        self.assertIs(status.current(), first)
        self.assertIn(first, status.all_statuses())

    def test_duration_formatting(self):
        self.assertEqual(status.format_duration(0.25), "0.2 s")
        self.assertEqual(status.format_duration(65), "1:05")
        self.assertEqual(status.format_duration(3725), "1:02:05")


@unittest.skipIf(os.name == "nt", "the fake executable is a shell script")
class ProbeBinaryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def _make_binary(self, body: str) -> Path:
        path = Path(self.directory.name) / "suanPan"
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def test_probe_reads_version_and_vtk(self):
        path = self._make_binary(
            'printf "\\033[32mThe binary (9.9.9) is compiled on today.\\033[0m\\n"\n'
            'echo "The visualisation support is implemented via VTK (9.9.9) library."'
        )
        info = status.probe_binary(path)
        self.assertTrue(info.available)
        self.assertEqual(info.version, "9.9.9")
        self.assertTrue(info.vtk)
        self.assertEqual(info.path, str(path))

    def test_missing_binary(self):
        info = status.probe_binary(Path(self.directory.name) / "missing")
        self.assertFalse(info.available)
        self.assertIn("Cannot access", info.detail)

    def test_none_binary(self):
        info = status.probe_binary(None)
        self.assertFalse(info.available)
        self.assertIn("could not be found", info.detail)


if __name__ == "__main__":
    unittest.main()
