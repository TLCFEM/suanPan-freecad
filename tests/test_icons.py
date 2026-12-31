"""Validation of bundled workbench icon assets."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

ICONS = Path(__file__).resolve().parents[1] / "suanpan_fem" / "resources" / "icons"

COMMAND_ICONS = {
    "create-solver.svg",
    "analysis-settings.svg",
    "run.svg",
    "define-constraint.svg",
    "edit-amplitude.svg",
    "export-input.svg",
    "import-results.svg",
    "cancel.svg",
    "status.svg",
    "check-installation.svg",
}
EXPECTED = COMMAND_ICONS | {"suanpan.svg"}


def test_icon_assets_are_valid_svgs() -> None:
    assert {path.name for path in ICONS.glob("*.svg")} >= EXPECTED
    for name in sorted(EXPECTED):
        root = ET.parse(ICONS / name).getroot()
        assert root.tag.endswith("svg"), name
        assert root.get("viewBox") is not None, name
    for name in sorted(COMMAND_ICONS):
        root = ET.parse(ICONS / name).getroot()
        assert root.get("viewBox") == "0 0 64 64", name
        assert root.get("width") == "64", name
        assert root.get("height") == "64", name


def test_command_icons_are_distinct() -> None:
    contents = {(ICONS / name).read_text(encoding="utf-8") for name in COMMAND_ICONS}
    assert len(contents) == len(COMMAND_ICONS)
