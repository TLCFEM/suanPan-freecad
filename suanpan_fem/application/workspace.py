"""Run-directory policies and artifact lifecycle helpers."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from ..framework.execution.protocol import RunWorkspace

__all__ = ["WorkspacePolicy", "default_root"]


def default_root() -> Path:
    """Return the default parent directory for run workspaces."""
    return Path.home() / ".cache" / "suanpan_fem" / "runs"


@dataclass(frozen=True, slots=True)
class WorkspacePolicy:
    """Select and retain run directories below a parent directory."""

    parent: Path
    keep: int | None = 20

    @classmethod
    def default(cls, keep: int | None = 20) -> WorkspacePolicy:
        """Return a policy rooted in the per-user cache directory."""
        return cls(default_root(), keep)

    def create(self, run_id: str) -> RunWorkspace:
        """Create a new, uniquely named run workspace below the parent directory."""
        parent = Path(self.parent)
        parent.mkdir(parents=True, exist_ok=True)
        return RunWorkspace.create(parent, run_id)

    def runs(self) -> tuple[Path, ...]:
        """Return existing run directories ordered from oldest to newest."""
        parent = Path(self.parent)
        if not parent.is_dir():
            return ()
        directories = [
            path for path in parent.iterdir() if path.is_dir() and path.name.startswith("run-")
        ]
        return tuple(sorted(directories, key=lambda path: (path.stat().st_mtime, path.name)))

    def prune(self) -> tuple[Path, ...]:
        """Remove the oldest run directories beyond the retained count.

        Only directories whose name starts with ``run-`` below this policy's parent are
        considered, and nothing is removed when :attr:`keep` is unbounded.
        """
        if self.keep is None or self.keep < 0:
            return ()
        directories = self.runs()
        removed: list[Path] = []
        for path in directories[: max(0, len(directories) - self.keep)]:
            shutil.rmtree(path, ignore_errors=True)
            removed.append(path)
        return tuple(removed)
