"""The per-module coverage floor, and that all three measurements reach it."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import coverage_gate  # noqa: E402


def _report(**percent: float) -> dict:
    return {
        "files": {
            f"custom_components/onesti_lock/{name}.py": {"summary": {"percent_covered": value}}
            for name, value in percent.items()
        }
    }


def test_modules_at_their_floor_pass():
    assert coverage_gate.shortfalls(_report(config_flow=100.0, sensor=95.0)) == []


def test_one_low_module_fails_whatever_the_rest_have():
    assert coverage_gate.shortfalls(_report(config_flow=100.0, sensor=94.9, zha=100.0)) == [
        "sensor.py: 94.90 %, needs 95 %"
    ]


def test_the_config_flow_needs_every_line():
    assert coverage_gate.shortfalls(_report(config_flow=99.99)) == ["config_flow.py: 99.99 %, needs 100 %"]


def test_a_report_without_the_component_fails():
    assert coverage_gate.shortfalls({"files": {}})


def test_both_home_assistant_targets_are_measured_and_combined():
    """config_flow.py and zha.py have code only an old Home Assistant runs."""
    justfile = (REPO / "justfile").read_text(encoding="utf-8")
    gate = justfile[justfile.index("\ncoverage-gate:") :].split("\n\n")[0]
    for data in (".coverage.unit", ".coverage.ha-minimum", ".coverage.ha-current"):
        assert data in gate, f"coverage-gate does not combine {data}"
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"target: \[minimum, current\]", ci)
    assert "just coverage-ha ${{ matrix.target }}" in ci
