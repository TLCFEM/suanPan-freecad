"""Installation selection and temporary workspace ownership."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from suanpan_fem.application import installation


def test_document_program_takes_precedence_and_skips_prompt(monkeypatch, tmp_path):
    program = tmp_path / "solver"
    program.touch()
    solver = SimpleNamespace(Executable=f" {program} ")
    monkeypatch.setattr(installation, "is_usable_executable", lambda path: path == str(program))
    assert installation.select_executable(solver, pytest.fail) == str(program)


def test_cancelling_selection_preserves_document_program(monkeypatch):
    solver = SimpleNamespace(Executable="old")
    monkeypatch.setattr(installation, "find_executable", lambda configured: None)
    prompts = []
    assert installation.select_executable(solver, prompts.append) is None
    assert prompts == ["old"]
    assert solver.Executable == "old"


def test_selection_updates_document_or_user_preference(monkeypatch):
    saved = []
    monkeypatch.setattr(installation, "executable_preference", lambda: "preference")
    monkeypatch.setattr(installation, "set_executable_preference", saved.append)
    monkeypatch.setattr(installation, "find_executable", lambda configured: None)
    solver = SimpleNamespace(Executable="")
    assert installation.select_executable(solver, lambda initial: initial + "-new")
    assert solver.Executable == "preference-new"
    assert not saved
    assert installation.select_executable(None, lambda initial: "global") == "global"
    assert saved == ["global"]


@pytest.mark.parametrize("fails", [False, True])
def test_smoke_workspace_is_removed_on_success_and_failure(monkeypatch, fails):
    directories = []

    def verify(program, reader, directory):
        root = Path(directory)
        directories.append(root)
        (root / "artifact").touch()
        if fails:
            raise RuntimeError("reader failure")
        return ()

    monkeypatch.setattr(installation, "verify_executable", verify)
    if fails:
        with pytest.raises(RuntimeError, match="reader failure"):
            installation.check_installation("solver")
    else:
        assert installation.check_installation("solver") == ()
    assert not directories[0].exists()
