"""Parsing, validation, and deterministic serialization of tabular amplitudes."""

from __future__ import annotations

from suanpan_fem.framework.amplitude import (
    amplitude_relative_path,
    format_amplitude_values,
    parse_amplitude_rows,
    parse_amplitude_text,
    render_amplitude_file,
    validate_amplitude_points,
)
from suanpan_fem.framework.model import AmplitudePoint


def test_parse_rows_accepts_comma_and_whitespace_columns() -> None:
    points, issues = parse_amplitude_rows(["0, 0", "0.5  0.75", "1\t1"])
    assert issues == ()
    assert points == (
        AmplitudePoint(0.0, 0.0),
        AmplitudePoint(0.5, 0.75),
        AmplitudePoint(1.0, 1.0),
    )


def test_parse_rows_reports_every_malformed_row() -> None:
    points, issues = parse_amplitude_rows(["0 0", "bad", "1 2 3"])
    assert points == ()
    assert len(issues) == 2
    assert any("row 2" in issue and "two numeric columns" in issue for issue in issues)
    assert any("row 3" in issue and "two numeric columns" in issue for issue in issues)


def test_parse_rows_requires_finite_numbers_and_two_rows() -> None:
    _, issues = parse_amplitude_rows(["nan 0", "1 1"])
    assert any("finite" in issue for issue in issues)
    _, issues = parse_amplitude_rows(["inf 0", "1 1"])
    assert any("finite" in issue for issue in issues)
    _, issues = parse_amplitude_rows(["0 0"])
    assert any("at least two" in issue for issue in issues)
    _, issues = parse_amplitude_rows([])
    assert any("at least two" in issue for issue in issues)


def test_parse_text_skips_comments_and_blank_lines() -> None:
    points, issues = parse_amplitude_text("# time magnitude\n\n0, 0\n1 0.5 # peak\n  2\t0\n")
    assert issues == ()
    assert points == (
        AmplitudePoint(0.0, 0.0),
        AmplitudePoint(1.0, 0.5),
        AmplitudePoint(2.0, 0.0),
    )


def test_parse_text_reports_source_line_numbers() -> None:
    points, issues = parse_amplitude_text("# header\n0 0\n\n1 nope\n")
    assert points == ()
    assert len(issues) == 1
    assert issues[0].startswith("line 4:")


def test_format_and_render_are_deterministic_round_trips() -> None:
    points = (AmplitudePoint(0.0, 0.0), AmplitudePoint(0.25, -0.5), AmplitudePoint(1.0, 1.0))
    rows = format_amplitude_values(points)
    assert rows == ("0, 0", "0.25, -0.5", "1, 1")
    reparsed, issues = parse_amplitude_rows(rows)
    assert issues == ()
    assert reparsed == points
    text = render_amplitude_file(points)
    assert text == "0 0\n0.25 -0.5\n1 1\n"
    assert parse_amplitude_text(text) == (points, ())


def test_validate_points_reports_non_monotonic_times() -> None:
    issues = validate_amplitude_points(
        (
            AmplitudePoint(0.0, 0.0),
            AmplitudePoint(1.0, 1.0),
            AmplitudePoint(1.0, 2.0),
        )
    )
    assert len(issues) == 1
    assert "row 3" in issues[0]
    assert "greater than" in issues[0]


def test_amplitude_relative_path_is_safe_and_deterministic() -> None:
    assert amplitude_relative_path("StepLoad") == "amplitudes/StepLoad.txt"
    unsafe = amplitude_relative_path("../../outside/load")
    assert unsafe.startswith("amplitudes/")
    assert unsafe.endswith(".txt")
    assert "/" not in unsafe.removeprefix("amplitudes/")
    assert ".." not in unsafe
    assert unsafe == amplitude_relative_path("../../outside/load")
    long = amplitude_relative_path("a" * 200)
    assert len(long) < len("amplitudes/") + 80 + len(".txt")
