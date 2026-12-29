"""`scripts/interrogate_lock.sh` in dry-run: what it would send to the lock.

The script is run by hand against a real lock, so what is checked here is what
would be expensive or dangerous to get wrong: that it never sends a command
that writes (Set PIN Code, Clear PIN Code, lock, unlock, or anything at all to
the unknown 0xFEA2 cluster), that it never reads attribute 0x0101, which is
the last PIN in plaintext, and that the PIN walk turns the zigpy debug log off
again after it is done.

A stub `ssh` on PATH proves the dry-run really sends nothing: if the script
reached it, the stub would leave a file behind and fail the run.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "interrogate_lock.sh"

DOORLOCK = 257
# Door Lock commands that change something on the lock. Get PIN Code (0x06) is
# the only one this script is allowed to send.
WRITING_COMMANDS = {0x00, 0x01, 0x05, 0x07}
LOCK_IEEE = "00:0d:6f:00:11:22:33:44"


@pytest.fixture(scope="module")
def stub_path(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    bindir = tmp_path_factory.mktemp("stubbin")
    marker = bindir / "was-called"
    for name in ("ssh", "scp"):
        stub = bindir / name
        stub.write_text(f'#!/bin/sh\necho "$0 $*" >> "{marker}"\nexit 97\n')
        stub.chmod(0o755)
    return f"{bindir}{os.pathsep}{os.environ['PATH']}", marker


def run_script(stub_path: tuple[str, Path], *args: str) -> list[str]:
    path, marker = stub_path
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--dry-run", *args],
        capture_output=True,
        text=True,
        cwd=REPO,
        env={**os.environ, "PATH": path, "LOCK_IEEE": LOCK_IEEE},
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists(), f"dry-run reached the network: {marker.read_text()}"
    return proc.stdout.splitlines()


def calls(lines: list[str]) -> list[tuple[str, dict]]:
    """Every service call the dry-run printed, as (service, data)."""
    found = []
    for line in lines:
        match = re.match(r"^CALL (\S+) (\{.*\})$", line)
        if match:
            found.append((match.group(1), json.loads(match.group(2))))
    return found


def all_blocks(stub_path: tuple[str, Path]) -> list[tuple[str, dict]]:
    found: list[tuple[str, dict]] = []
    for block in ("check", "basic", "bindings", "discover", "doorlock", "pins"):
        found += calls(run_script(stub_path, block))
    return found


def test_script_is_executable_and_parses() -> None:
    assert SCRIPT.exists()
    assert os.access(SCRIPT, os.X_OK)
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


def test_usage_without_a_command(stub_path: tuple[str, Path]) -> None:
    path, _ = stub_path
    proc = subprocess.run(
        ["bash", str(SCRIPT)],
        capture_output=True,
        text=True,
        cwd=REPO,
        env={**os.environ, "PATH": path},
        check=False,
    )
    assert proc.returncode == 1
    assert "interrogate_lock.sh check" in proc.stdout


@pytest.mark.parametrize("block", ["basic", "bindings", "discover", "doorlock", "pins"])
def test_a_block_stops_without_the_locks_address(stub_path: tuple[str, Path], block: str) -> None:
    path, marker = stub_path
    env = {key: value for key, value in os.environ.items() if key != "LOCK_IEEE"}
    proc = subprocess.run(
        ["bash", str(SCRIPT), block],
        capture_output=True,
        text=True,
        cwd=REPO,
        env={**env, "PATH": path},
        check=False,
    )
    assert proc.returncode == 2
    assert "LOCK_IEEE" in proc.stderr
    assert not marker.exists(), "it reached the network anyway"


def test_every_call_goes_to_the_address_given(stub_path: tuple[str, Path]) -> None:
    addressed = [data["ieee"] for _, data in all_blocks(stub_path) if "ieee" in data]
    assert addressed and set(addressed) == {LOCK_IEEE}


def test_nothing_is_ever_written_to_the_lock(stub_path: tuple[str, Path]) -> None:
    for service, data in all_blocks(stub_path):
        assert service != "zha_toolkit.attr_write", f"attribute write: {data}"
        assert service != "zha.issue_zigbee_cluster_command", f"cluster command: {data}"
        if service == "zha_toolkit.zcl_cmd":
            assert data["cluster"] == DOORLOCK, f"command to another cluster: {data}"
            assert data["cmd"] not in WRITING_COMMANDS, f"writing command: {data}"


def test_the_unknown_cluster_is_only_ever_discovered(stub_path: tuple[str, Path]) -> None:
    """0xFEA2's commands are unknown, so sending one would be firing blind."""
    for service, data in all_blocks(stub_path):
        assert data.get("cluster") != 0xFEA2, f"{service} aimed at 0xFEA2: {data}"


def test_the_plaintext_pin_attribute_is_never_read(stub_path: tuple[str, Path]) -> None:
    """0x0101 on the Door Lock cluster is the last PIN used, in BCD."""
    for service, data in all_blocks(stub_path):
        if service == "zha_toolkit.attr_read":
            assert not (data["cluster"] == DOORLOCK and data["attribute"] == 0x0101), data


def test_the_pin_walk_only_sends_get_pin_code(stub_path: tuple[str, Path]) -> None:
    lines = run_script(stub_path, "pins", "3", "800")
    commands = [d for s, d in calls(lines) if s == "zha_toolkit.zcl_cmd"]
    assert [d["args"] for d in commands] == [[3], [800]]
    assert all(d["cmd"] == 0x06 for d in commands)


def test_the_pin_walk_turns_the_debug_log_off_again(stub_path: tuple[str, Path]) -> None:
    lines = run_script(stub_path, "pins", "3")
    levels = [d for s, d in calls(lines) if s == "logger.set_level"]
    assert len(levels) == 2, "debug is turned on and off, once each"
    assert levels[0]["zigpy.zcl"] == "debug"
    assert levels[-1]["zigpy.zcl"] != "debug"


def test_the_default_walk_covers_the_boundaries(stub_path: tuple[str, Path]) -> None:
    lines = run_script(stub_path, "pins")
    slots = [d["args"][0] for s, d in calls(lines) if s == "zha_toolkit.zcl_cmd"]
    # The master/user split, the NumberOfPINUsersSupported ceiling, the 8-bit
    # boundary behind the 16-bit slot width, the BLE range and one illegal slot.
    for slot in (0, 2, 3, 49, 50, 51, 255, 256, 300, 800, 999, 1000):
        assert slot in slots, f"slot {slot} is a boundary and belongs in the walk"
    assert len(slots) < 40, "the walk is sampled, not a sweep of every slot"


def test_discovery_runs_a_manufacturer_pass(stub_path: tuple[str, Path]) -> None:
    """0x0100 and 0x0101 are manufacturer-specific and hide from a plain scan."""
    scans = [d for s, d in calls(run_script(stub_path, "discover")) if s.endswith("scan_device")]
    assert len(scans) == 2
    assert "manf" not in scans[0]
    assert scans[1]["manf"] == 0x1234


def test_collect_masks_the_values_it_reads_back(stub_path: tuple[str, Path]) -> None:
    lines = "\n".join(run_script(stub_path, "collect"))
    assert "attribute_value" in lines and "<masked>" in lines, "scan values reach the terminal raw"
    assert "[0-9]{4,}" in lines, "log lines reach the terminal with digit runs intact"


def ssh_commands(lines: list[str]) -> list[str]:
    """Every shell command the dry-run would have run on the box."""
    return [line[len("SSH ") :] for line in lines if line.startswith("SSH ")]


class TestPurge:
    """A `pins` run leaves plaintext codes in the core log, and that log is
    what a Home Assistant backup takes. Purge has to empty it itself: the
    two-step recipe it used to print was skipped in practice."""

    def test_purge_empties_the_live_log(self, stub_path: tuple[str, Path]) -> None:
        commands = ssh_commands(run_script(stub_path, "purge"))
        truncating = [c for c in commands if ": >/config/home-assistant.log" in c]
        assert truncating, f"the live log is never emptied: {commands}"
        # Truncated, not replaced: HA holds the file open, and a new inode
        # would leave it writing to the deleted one.
        assert not any(re.search(r"rm -f [^;]*home-assistant\.log(?![.\w])", c) for c in commands)

    def test_purge_removes_the_rotated_and_crash_logs(self, stub_path: tuple[str, Path]) -> None:
        commands = " ".join(ssh_commands(run_script(stub_path, "purge")))
        assert "/config/home-assistant.log.1" in commands
        assert "/config/home-assistant.log.fault" in commands

    def test_purge_removes_the_scans_and_the_csv(self, stub_path: tuple[str, Path]) -> None:
        commands = " ".join(ssh_commands(run_script(stub_path, "purge")))
        assert "/config/scans/*" in commands
        assert "onesti-interrogation.csv" in commands

    def test_purge_checks_afterwards_and_fails_when_something_is_left(
        self, stub_path: tuple[str, Path]
    ) -> None:
        lines = run_script(stub_path, "purge")
        check = [c for c in ssh_commands(lines) if "grep -ci" in c]
        assert len(check) == 1, "purge must read back what it emptied"
        assert "exit 1" in check[0], "a leftover line has to be an error, not a remark"
        assert "get_pin_code" in check[0], "the check looks for the answers block C brings back"

    def test_purge_no_longer_hands_over_a_manual_recipe(self, stub_path: tuple[str, Path]) -> None:
        told = "\n".join(line for line in run_script(stub_path, "purge") if not line.startswith("SSH "))
        assert "ha core restart" not in told
        assert "ssh ha-local" not in told, "purge does the work; it does not dictate it"

    def test_collect_and_purge_look_for_the_same_lines(self, stub_path: tuple[str, Path]) -> None:
        """Otherwise purge can report clean on lines collect would print."""
        pattern = r"grep -ciE '([^']+)'"
        purged = re.search(pattern, " ".join(ssh_commands(run_script(stub_path, "purge"))))
        collected = re.search(r"grep -iE '([^']+)'", " ".join(ssh_commands(run_script(stub_path, "collect"))))
        assert purged is not None and collected is not None
        assert purged.group(1) == collected.group(1)
