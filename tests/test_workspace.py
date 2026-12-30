"""Run workspace policy tests."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from suanpan_fem.application.workspace import WorkspacePolicy, default_root


def test_default_root_is_per_user_cache() -> None:
    root = default_root()
    assert root.name == "runs"
    assert root.parent.name == "suanpan_fem"


def test_create_makes_unique_workspaces(tmp_path: Path) -> None:
    policy = WorkspacePolicy(tmp_path)
    first = policy.create("run")
    second = policy.create("run")
    assert first.directory != second.directory
    assert first.directory.name == "run-run"
    assert second.directory.name == "run-run_001"
    assert first.results_directory.is_dir()
    assert first.input_path.parent == first.directory


def test_runs_and_prune_keep_newest(tmp_path: Path) -> None:
    policy = WorkspacePolicy(tmp_path, keep=2)
    created = [policy.create(f"r{index}") for index in range(4)]
    for index, workspace in enumerate(created):
        stamp = time.time() + index
        os.utime(workspace.directory, (stamp, stamp))
    removed = policy.prune()
    assert len(removed) == 2
    remaining = policy.runs()
    assert len(remaining) == 2
    assert remaining[-1] == created[-1].directory


def test_prune_ignores_unrelated_directories(tmp_path: Path) -> None:
    policy = WorkspacePolicy(tmp_path, keep=0)
    keep = tmp_path / "notes"
    keep.mkdir()
    workspace = policy.create("x")
    policy.prune()
    assert keep.is_dir()
    assert not workspace.directory.exists()


def test_prune_unbounded_keeps_everything(tmp_path: Path) -> None:
    policy = WorkspacePolicy(tmp_path, keep=None)
    workspace = policy.create("x")
    assert policy.prune() == ()
    assert workspace.directory.is_dir()


@pytest.mark.parametrize("identifier", ["", "a/b", r"a\b", "a/../../outside", "a\0b"])
def test_invalid_identifier_creates_nothing(tmp_path, identifier):
    with pytest.raises(ValueError, match="run_id"):
        WorkspacePolicy(tmp_path / "runs").create(identifier)
    assert not list(tmp_path.iterdir())


def test_concurrent_reservations(tmp_path):
    policy = WorkspacePolicy(tmp_path / "nested")
    with ThreadPoolExecutor(max_workers=8) as pool:
        runs = list(pool.map(policy.create, ["same"] * 32))
    assert len({run.directory for run in runs}) == 32
    assert all(run.results_directory.is_dir() for run in runs)


@pytest.mark.parametrize("dangling", [True, False])
def test_workspace_skips_links(tmp_path, dangling):
    target = tmp_path / "external"
    if not dangling:
        target.mkdir()
    link = tmp_path / "run-x"
    link.symlink_to(target, target_is_directory=True)
    policy = WorkspacePolicy(tmp_path, keep=0)
    run = policy.create("x")
    assert run.directory.name == "run-x_001"
    assert policy.prune() == (run.directory,)
    assert link.is_symlink()
    assert not (target / "results").exists()
