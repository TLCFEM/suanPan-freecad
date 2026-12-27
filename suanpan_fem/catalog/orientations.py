"""Orientation declarations for spatial line formulations."""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import CommandDefinition
from .commands import ORIENTATION_B3DC, ORIENTATION_B3DL

__all__ = ["BEAM_3D", "ORIENTATIONS", "OrientationDefinition"]


@dataclass(frozen=True, slots=True)
class OrientationDefinition:
    """A family of orientation commands selected by the geometric-nonlinearity switch."""

    key: str
    linear_command: CommandDefinition
    nonlinear_command: CommandDefinition
    vector_field: str = "xyz"
    description: str = ""

    def command(self, nlgeom: bool) -> CommandDefinition:
        """Return the orientation command matching the analysis kinematics."""
        return self.nonlinear_command if nlgeom else self.linear_command


BEAM_3D = OrientationDefinition(
    key="beam_3d",
    linear_command=ORIENTATION_B3DL,
    nonlinear_command=ORIENTATION_B3DC,
    description="Spatial beam section orientation reference vector",
)

ORIENTATIONS: dict[str, OrientationDefinition] = {BEAM_3D.key: BEAM_3D}
