"""Run the release ZIP inside a real Home Assistant container.

The host side is standard library only. Everything that talks to Home
Assistant runs inside the container, where aiohttp is already installed
(driver.py).

The flow is the one a HACS user goes through: build the ZIP from a committed
SHA the way scripts/release_publish.py does, unpack it flat into
custom_components/onesti_lock, start Home Assistant on it, and look at what
came up. See README.md for what that does and does not prove.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
ARTIFACTS = HERE / "artifacts"
PROJECT_PREFIX = "onesti-e2e-"
MARKER = "onesti-lock-e2e-v1"
# ha-current pins the first, ha-minimum the second.
PLUGINS = ("pytest-homeassistant", "pytest-homeassistant-custom-component")
IMAGE_REPOSITORY = "ghcr.io/home-assistant/home-assistant"
# The seeded locks. No ZHA device has any of them, which is the point: an
# entry has to load without one, the way a user's entry does while the stick
# is missing. Five of them, one per stored shape a user can start from.
E2E_IEEE = "00:0d:6f:00:0e:2e:00:01"
E2E_MODEL = "NimlyPRO"
MIGRATED_IEEE = "00:0d:6f:00:0e:2e:00:02"
LEGACY_IEEE = "00:0d:6f:00:0e:2e:00:03"
FUTURE_IEEE = "00:0d:6f:00:0e:2e:00:04"
PREVIOUS_IEEE = "00:0d:6f:00:0e:2e:00:05"
FUTURE_TITLE = "Onesti Lock (newer release)"
# What the 2.2 user renamed by hand, and lives in the device registry rather
# than in anything the integration writes.
MIGRATED_DEVICE_NAME = "Front door"
# The registry rows that 2.2 user has, keyed on the IEEE address the way 2.2
# keyed them: (entity id, unique id suffix, user-set name, disabled_by). The
# entity ids are not the ones Home Assistant would generate today, so keeping
# them is a claim the migration has to earn.
MIGRATED_ENTITIES = (
    ("sensor.front_door_slot_3", "slot-3", None, None),
    ("sensor.front_door_slot_7", "slot-7", None, "user"),
    ("sensor.front_door_doorbell_log", "activity", "Doorbell log", None),
    ("sensor.front_door_pin_users", "pin-users", None, "integration"),
)
# Slot data that user set through the options flow, and what 2.4 makes of it.
MIGRATED_SLOTS = {
    "3": {"name": "Kari", "has_pin": True},
    "7": {"name": "Ola", "has_pin": False},
}
MIGRATED_SLOTS_AFTER = {
    "3": {"name": "Kari", "pin": "set", "has_pin": True},
    "7": {"name": "Ola", "pin": "unknown", "has_pin": False},
}
# The 2.3 shape, with a PIN on an unnamed slot, a slot outside the ten and the
# blank record clear_slot left behind up to 1.6.0.
PREVIOUS_SLOTS = {
    "4": {"name": "Berit", "has_pin": True},
    "5": {"name": "", "has_pin": True},
    "6": {"name": "Nils", "has_pin": False},
    "8": {"name": "", "has_pin": False},
    "666": {"name": "Guest", "has_pin": True},
}
PREVIOUS_SLOTS_AFTER = {
    "4": {"name": "Berit", "pin": "set", "has_pin": True},
    "5": {"name": "", "pin": "set", "has_pin": True},
    "6": {"name": "Nils", "pin": "unknown", "has_pin": False},
    "666": {"name": "Guest", "pin": "set", "has_pin": True},
}
# The slot sensors 1.6.0 registered for that lock: slots 3-12 whatever they
# held, and slot 666 because it is in use. Keyed on the entry id already. The
# user has renamed one of them.
PREVIOUS_ENTITIES = tuple(
    (f"sensor.back_door_slot_{slot}", f"slot-{slot}", "Nils' tag" if slot == 6 else None, None)
    for slot in (*range(3, 13), 666)
)
# The 2.1 shape: slots still carry has_rfid, which 2.2 strips.
LEGACY_SLOT = "5"
LEGACY_SLOTS = {LEGACY_SLOT: {"name": "Per", "has_pin": True, "has_rfid": False}}


class Failure(RuntimeError):
    """Something the run cannot continue past."""


def command(args: list[str], *, timeout: int = 300, env: dict | None = None) -> str:
    result = subprocess.run(
        args, cwd=REPO, env=env, capture_output=True, text=True, timeout=timeout
    )
    if result.returncode:
        raise Failure(f"{args[0]} failed ({result.returncode}): {result.stderr[-4000:]}")
    return result.stdout


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Strip the lab's own credentials out of evidence before it is kept.

    The user is a throwaway one in a throwaway container, but a CI artifact is
    public, and a token that looks like a real one invites someone to try it.
    """
    for value in secrets:
        if value:
            text = text.replace(value, "<redacted>")
    text = re.sub(r"(?i)(bearer\s+)[\w.~-]+", r"\1<redacted>", text)
    text = re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "<redacted>", text)
    return re.sub(
        r"""(?i)((?:access_token|refresh_token|password|auth_code)["']?\s*[:=]\s*["']?)[^\s,}"']+""",
        r"\1<redacted>",
        text,
    )


def ha_version(target: str) -> str:
    """The Home Assistant release a test target runs, read from uv.lock.

    Same chain as tests/test_version_sync.py: the group pins the plugin, and
    each plugin release pins one exact Home Assistant. Reading it here means
    the container runs the same release as `just test-ha <target>`, and that
    moving the pin moves both.
    """
    lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
    (project,) = [p for p in lock["package"] if p["name"] == "onesti-lock"]
    group = f"ha-{target}"
    deps = project["dev-dependencies"].get(group)
    if deps is None:
        raise Failure(f"uv.lock has no dependency group {group}")
    (pin,) = [d for d in deps if d["name"] in PLUGINS]
    # uv leaves the version out when the lock has only one of that package.
    (plugin,) = [
        p
        for p in lock["package"]
        if p["name"] == pin["name"] and p["version"] == pin.get("version", p["version"])
    ]
    (version,) = [d["version"] for d in plugin["dependencies"] if d["name"] == "homeassistant"]
    return str(version)


def image_for(target: str) -> str:
    """The image tag for a target.

    The tag, not a digest: the digest of a multi-architecture manifest list
    would pin one architecture, and this has to run on both an amd64 runner
    and an arm64 laptop. The tag names the exact Home Assistant release, which
    is what the test is about.
    """
    return f"{IMAGE_REPOSITORY}:{ha_version(target)}"


def _flow_version(name: str) -> int:
    source = (REPO / "custom_components/onesti_lock/config_flow.py").read_text(encoding="utf-8")
    match = re.search(rf"^\s*{name}\s*=\s*(\d+)", source, re.MULTILINE)
    if not match:
        raise Failure(f"config_flow.py has no {name}")
    return int(match.group(1))


def major_version() -> int:
    """The config entry VERSION the built integration writes.

    One above it is the entry this run seeds to prove a stored shape from a
    newer release is refused rather than guessed at.
    """
    return _flow_version("VERSION")


def minor_version() -> int:
    """The config entry MINOR_VERSION the built integration writes.

    Read out of the source that is being installed, so a bump in the
    integration never turns the entry that is meant to be current into a
    migration case by accident. The entries that are meant to be migrated
    carry the versions those releases actually wrote.
    """
    return _flow_version("MINOR_VERSION")


def build_integration(sha: str, run_dir: Path) -> tuple[str, str]:
    """Build the release ZIP and unpack it the way HACS unpacks it.

    Returns (resolved sha, sha256 of the ZIP). The ZIP is flat, so it goes
    straight into custom_components/onesti_lock without stripping a prefix;
    that assumption is checked here rather than trusted, since getting it
    wrong is exactly the kind of thing this test exists to catch.
    """
    resolved = command(["git", "rev-parse", sha]).strip()
    archive = run_dir / "onesti_lock.zip"
    output = command(
        [
            sys.executable,
            str(REPO / "scripts/release_publish.py"),
            "build",
            "--sha",
            resolved,
            "--output",
            str(archive),
        ]
    )
    digest = re.search(r"\b([0-9a-f]{64})\b", output)
    if not digest:
        raise Failure(f"release_publish.py build printed no sha256:\n{output}")

    target = run_dir / "integration"
    target.mkdir()
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        if any(name.startswith("custom_components/") for name in names):
            raise Failure("the ZIP keeps a custom_components/ prefix; HACS unpacks it flat")
        zipped.extractall(target)
    if not (target / "manifest.json").is_file():
        raise Failure("the unpacked ZIP has no manifest.json at its root")
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    if manifest["domain"] != "onesti_lock":
        raise Failure(f"the ZIP installs domain {manifest['domain']}, not onesti_lock")
    return resolved, digest.group(1)


def _seeded_entities(rows: tuple[tuple[str, str, str | None, str | None], ...]) -> list[dict]:
    return [
        {"entity_id": entity_id, "key": key, "name": name, "disabled_by": disabled_by}
        for entity_id, key, name, disabled_by in rows
    ]


def seed_plan() -> dict:
    """The five locks this run seeds, as the driver needs to know them.

    One entry per stored shape a user can start Home Assistant with: one
    already at the current version with no slot in use, one at 2.3 whose slots
    only say has_pin and whose empty slots have sensors, one at 2.2 with registry rows keyed on
    the IEEE address and customised by hand, one at 2.1 whose slots still
    carry has_rfid, and one written by a newer major version that this
    release has to refuse rather than guess at.
    """
    return {
        "current": {"entry_id": uuid.uuid4().hex, "ieee": E2E_IEEE},
        "previous": {
            "entry_id": uuid.uuid4().hex,
            "device_id": uuid.uuid4().hex,
            "ieee": PREVIOUS_IEEE,
            "slots_after": PREVIOUS_SLOTS_AFTER,
            "entities": _seeded_entities(PREVIOUS_ENTITIES),
        },
        "migrated": {
            "entry_id": uuid.uuid4().hex,
            "device_id": uuid.uuid4().hex,
            "ieee": MIGRATED_IEEE,
            "device_name": MIGRATED_DEVICE_NAME,
            "slots_after": MIGRATED_SLOTS_AFTER,
            "entities": _seeded_entities(MIGRATED_ENTITIES),
        },
        "legacy": {"entry_id": uuid.uuid4().hex, "ieee": LEGACY_IEEE, "slot": LEGACY_SLOT},
        "future": {"entry_id": uuid.uuid4().hex, "ieee": FUTURE_IEEE, "title": FUTURE_TITLE},
    }


def _entry(
    entry_id: str,
    ieee: str,
    *,
    title: str,
    version: int,
    minor: int,
    data: dict | None = None,
    options: dict | None = None,
) -> dict:
    return {
        "entry_id": entry_id,
        "version": version,
        "minor_version": minor,
        "domain": "onesti_lock",
        "title": title,
        "data": {"ieee": ieee, **(data or {})},
        "options": options or {"slots": {}},
        "source": "user",
        "unique_id": ieee,
    }


def seed_config_entry(plan: dict | None = None) -> dict:
    """The stored config entries for locks no radio can see.

    Written in the oldest store format (1.1) with only the keys that format
    had. Home Assistant's own store migration fills in everything added since,
    so the same file works on the minimum release and on current, and this
    harness does not have to track a storage schema that is not ours. The
    entry versions inside are ours, and are the point of four of the five.
    """
    plan = plan or seed_plan()
    entries = [
        _entry(
            plan["current"]["entry_id"],
            E2E_IEEE,
            title="Onesti Lock (e2e)",
            version=2,
            minor=minor_version(),
            data={"model": E2E_MODEL},
        ),
        # 2.3: slots that only say whether there is a PIN.
        _entry(
            plan["previous"]["entry_id"],
            PREVIOUS_IEEE,
            title="Onesti Lock (2.3)",
            version=2,
            minor=3,
            data={"model": E2E_MODEL},
            options={"slots": PREVIOUS_SLOTS, "reserved_slots": 3},
        ),
        # 2.2: no model in data, registry keys on the IEEE address.
        _entry(
            plan["migrated"]["entry_id"],
            MIGRATED_IEEE,
            title="Onesti Lock (2.2)",
            version=2,
            minor=2,
            options={"slots": MIGRATED_SLOTS, "reserved_slots": 3},
        ),
        # 2.1: a has_rfid nothing ever set, and a skipped step to 2.2.
        _entry(
            plan["legacy"]["entry_id"],
            LEGACY_IEEE,
            title="Onesti Lock (2.1)",
            version=2,
            minor=1,
            options={"slots": LEGACY_SLOTS},
        ),
        # A major version this release cannot know the shape of.
        _entry(
            plan["future"]["entry_id"],
            FUTURE_IEEE,
            title=FUTURE_TITLE,
            version=major_version() + 1,
            minor=1,
            data={"model": E2E_MODEL},
        ),
    ]
    return {
        "version": 1,
        "minor_version": 1,
        "key": "core.config_entries",
        "data": {"entries": entries},
    }


def _registry_rows(seeded: dict, key: str, name_by_user: str | None) -> tuple[dict, list[dict]]:
    """One lock's device and entities, keyed on the IEEE address or the entry id."""
    device = {
        "id": seeded["device_id"],
        "config_entries": [seeded["entry_id"]],
        "connections": [],
        "identifiers": [["onesti_lock", key]],
        "manufacturer": "Onesti Products AS",
        "model": E2E_MODEL,
        "name": f"Onesti Lock ({seeded['ieee'].replace(':', '')[-4:]})",
        "name_by_user": name_by_user,
        "sw_version": None,
    }
    entities = [
        {
            "entity_id": row["entity_id"],
            "platform": "onesti_lock",
            "unique_id": f"{key}-{row['key']}",
            "config_entry_id": seeded["entry_id"],
            "device_id": seeded["device_id"],
            "name": row["name"],
            "disabled_by": row["disabled_by"],
        }
        for row in seeded["entities"]
    ]
    return device, entities


def seed_registries(plan: dict) -> tuple[dict, dict]:
    """The device and entity registry the 2.2 and 2.3 users have, in the oldest format.

    Both stores are written at 1.1, the way the config entry store is, so
    Home Assistant's own registry migrations fill in every key added since
    and this harness does not track a schema that is not ours. What is ours
    is the shape each release wrote: in 2.2 the device identifier and every
    entity unique id hold the lock's IEEE address, in 2.3 the entry id.

    The devices are seeded without connections on purpose. The integration
    registers one, so a migration that failed to rewrite the identifier
    would be caught as a second device rather than quietly merged into the
    seeded one.
    """
    migrated, previous = plan["migrated"], plan["previous"]
    devices, entities = [], []
    for seeded, key, name in (
        (migrated, migrated["ieee"], migrated["device_name"]),
        (previous, previous["entry_id"], None),
    ):
        device, rows = _registry_rows(seeded, key, name)
        devices.append(device)
        entities.extend(rows)
    return (
        {
            "version": 1,
            "minor_version": 1,
            "key": "core.device_registry",
            "data": {"devices": devices, "deleted_devices": []},
        },
        {
            "version": 1,
            "minor_version": 1,
            "key": "core.entity_registry",
            "data": {"entities": entities},
        },
    )


def prepare(run_dir: Path) -> dict:
    """Lay out /config: HA configuration, the seeded state, the blueprints."""
    config = run_dir / "config"
    (config / ".storage").mkdir(parents=True)
    shutil.copy(HERE / "configuration.yaml", config / "configuration.yaml")
    (config / "automations.yaml").write_text("[]\n", encoding="utf-8")

    plan = seed_plan()
    devices, entities = seed_registries(plan)
    for name, store in (
        ("core.config_entries", seed_config_entry(plan)),
        ("core.device_registry", devices),
        ("core.entity_registry", entities),
    ):
        (config / ".storage" / name).write_text(json.dumps(store, indent=2))
    # The driver reads this rather than taking it all on the command line.
    (config / "seed.json").write_text(json.dumps(plan, indent=2))

    # The blueprints are repo files a user imports by hand, not part of the
    # ZIP, so they are copied from the working tree.
    blueprints = config / "blueprints/automation/onesti_lock"
    blueprints.mkdir(parents=True)
    for source in sorted((REPO / "blueprints/automation").glob("*.yaml")):
        shutil.copy(source, blueprints / source.name)
    return plan


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Lab:
    """One disposable Compose project."""

    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.state = json.loads((self.directory / "lab.json").read_text())
        project = self.state.get("project", "")
        if self.state.get("marker") != MARKER or not re.fullmatch(
            PROJECT_PREFIX + r"[a-f0-9]{12}", project
        ):
            raise Failure("not a lab this harness made")
        if self.state.get("directory") != str(self.directory):
            raise Failure("the lab directory moved; refusing to drive another Compose project")
        self.project = project
        self.env = {
            **os.environ,
            "E2E_RUN_DIR": str(self.directory),
            "E2E_HARNESS": str(HERE),
            "E2E_PORT": str(self.state["port"]),
            "E2E_IMAGE": self.state["image"],
        }

    @classmethod
    def create(cls, directory: Path, *, target: str, sha: str, keep: bool) -> Lab:
        directory.mkdir(parents=True, exist_ok=True)
        resolved, digest = build_integration(sha, directory)
        plan = prepare(directory)
        state = {
            "marker": MARKER,
            "project": PROJECT_PREFIX + uuid.uuid4().hex[:12],
            "directory": str(directory.resolve()),
            "port": free_port(),
            "target": target,
            "image": image_for(target),
            "sha": resolved,
            "zip_sha256": digest,
            "entry_id": plan["current"]["entry_id"],
            "keep": keep,
        }
        (directory / "lab.json").write_text(json.dumps(state, indent=2))
        return cls(directory)

    def compose(self, *args: str, timeout: int = 300) -> str:
        return command(
            [
                "docker",
                "compose",
                "--project-name",
                self.project,
                "--file",
                str(HERE / "compose.yaml"),
                *args,
            ],
            timeout=timeout,
            env=self.env,
        )

    def up(self) -> None:
        self.compose("up", "--detach", "--wait", "--wait-timeout", "300", timeout=420)

    def down(self) -> None:
        self.compose("down", "--volumes", "--timeout", "20", timeout=120)

    def drive(self, *args: str, timeout: int = 600) -> None:
        print(
            self.compose("exec", "-T", "ha", "python", "/harness/driver.py", *args, timeout=timeout),
            end="",
            flush=True,
        )

    def logs(self) -> str:
        try:
            return self.compose("logs", "--no-color", "--tail", "4000", timeout=60)
        except (Failure, subprocess.TimeoutExpired) as exc:
            return f"<could not read the container log: {exc}>"

    def evidence(self) -> Path:
        """Keep the redacted log, the report and what was built, then report."""
        destination = ARTIFACTS / self.project
        destination.mkdir(parents=True, exist_ok=True)
        auth = self.directory / "config/e2e-auth.json"
        secrets = tuple(json.loads(auth.read_text()).values()) if auth.exists() else ()
        report = self.directory / "config/report.json"
        if report.exists():
            (destination / "report.json").write_text(redact(report.read_text(), secrets))
        keys = ("project", "target", "image", "sha", "zip_sha256", "entry_id")
        (destination / "version.json").write_text(
            json.dumps({key: self.state[key] for key in keys}, indent=2)
        )
        (destination / "ha.log").write_text(redact(self.logs(), secrets))
        return destination


# Lines Home Assistant logs that mean the installed integration is broken, as
# opposed to the warnings every custom integration gets.
LOG_FAILURES = (
    "Error setting up entry",
    "Error during setup of component onesti_lock",
    "Setup failed for",
    "Unable to install package",
    "Error importing platform",
    "Unexpected exception",
)

def log_allowed() -> tuple[str, ...]:
    """The one ERROR this run asks for.

    The seeded entry from a newer major version, which Home Assistant refuses
    before it ever reaches our async_migrate_entry. Spelled out with that
    entry's own title, so an error about any other entry still fails the run.
    """
    return (
        f"Config entry {FUTURE_TITLE} for onesti_lock has version {major_version() + 1}",
    )


def check_log(text: str) -> list[str]:
    """Fail on errors that name this integration, plus a few fatal ones.

    An ERROR from an unrelated component in a radio-less container is not this
    integration's fault, so the filter is on our own name, and on the handful
    of messages that mean nothing of ours could have worked.
    """
    allowed_lines = log_allowed()
    problems = []
    for line in text.splitlines():
        if any(allowed in line for allowed in allowed_lines):
            continue
        fatal = any(marker in line for marker in LOG_FAILURES)
        if fatal or ("ERROR" in line and "onesti_lock" in line):
            problems.append(line.strip())
    return problems


def run(target: str, sha: str, *, keep: bool) -> int:
    directory = Path(tempfile.mkdtemp(prefix="onesti-e2e-"))
    lab = Lab.create(directory, target=target, sha=sha, keep=keep)
    print(
        f"target={target} image={lab.state['image']}\n"
        f"sha={lab.state['sha'][:12]} zip_sha256={lab.state['zip_sha256'][:16]}…\n"
        f"lab={directory} url=http://127.0.0.1:{lab.state['port']}",
        flush=True,
    )
    failure: str | None = None
    try:
        lab.up()
        lab.drive("check", "--entry-id", lab.state["entry_id"])
    except (Failure, subprocess.TimeoutExpired) as exc:
        failure = str(exc)
    finally:
        problems = check_log(lab.logs())
        destination = lab.evidence()
        if not keep:
            lab.down()
            shutil.rmtree(directory, ignore_errors=True)
        print(f"evidence: {destination}", flush=True)
    if failure:
        print(f"::error::e2e failed: {failure}", file=sys.stderr)
        return 1
    if problems:
        print("::error::Home Assistant logged errors about the integration:", file=sys.stderr)
        for line in problems[:20]:
            print(f"  {line}", file=sys.stderr)
        return 1
    print(f"e2e passed on {target}", flush=True)
    return 0


def cleanup() -> int:
    """Stop any lab left behind by a killed run. Touches nothing else."""
    listed = json.loads(command(["docker", "compose", "ls", "--all", "--format", "json"]))
    stray = [row["Name"] for row in listed if row["Name"].startswith(PROJECT_PREFIX)]
    for project in stray:
        print(f"stopping {project}", flush=True)
        command(
            ["docker", "compose", "--project-name", project, "down", "--volumes", "--timeout", "20"],
            env={
                **os.environ,
                "E2E_RUN_DIR": tempfile.gettempdir(),
                "E2E_HARNESS": str(HERE),
                "E2E_PORT": "0",
                "E2E_IMAGE": IMAGE_REPOSITORY,
            },
            timeout=120,
        )
    print(f"{len(stray)} lab(s) stopped", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    runner = sub.add_parser("run", help="build, start, check, stop")
    runner.add_argument("--target", default="current", choices=("minimum", "current"))
    runner.add_argument("--sha", default="HEAD", help="the commit the ZIP is built from")
    runner.add_argument("--keep", action="store_true", help="leave the container running")
    sub.add_parser("cleanup", help="stop labs left behind by an interrupted run")
    args = parser.parse_args()
    if args.command == "cleanup":
        return cleanup()
    return run(args.target, args.sha, keep=args.keep)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
