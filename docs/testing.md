# Test environments

The suites, what each covers and the commands that run them are in the Testing section of [AGENTS.md](../AGENTS.md). Run `just test-unit` and `python3 scripts/ci_sim.py` for any change, and `just test-ha minimum` and `just test-ha current` when it touches something Home Assistant calls. This page says why the environments, the pins and the gates are the way they are.

## The unit suite runs without Home Assistant

`tests/` runs against stubbed `homeassistant`, `voluptuous` and `zigpy` modules from `tests/conftest.py`, which holds the one shared stub set and `load_component_module()`. `tests/test_coordinator_behavior.py` has the fake hass harness that runs real coordinator code on top of it. Home Assistant is not in the uv group `unit`, so no test there may import `homeassistant` or `voluptuous` without stubbing them. `ci_sim.py` runs ruff and then the suite in `.venv-unit` with those modules blocked, which is the only way to catch a stray import before CI does.

`pytest tests/ -q` works in any Python with pytest, pyyaml and cryptography, but a run with skips is not CI's answer: the bleak tests skip without bleak, and most tests that parse the workflow files and `quality_scale.yaml` skip without pyyaml, so nothing then checks that `release.yml` still attests before it publishes (`tests/test_workflow_security.py` fails instead).

## Two Home Assistant targets, one venv each

`tests_ha/` loads the integration into a real Home Assistant from a test plugin, with ZHA mocked at the gateway proxy (`tests_ha/conftest.py` explains how). It needs `just` and `uv`. Each target has its own venv (`.venv-ha-minimum`, `.venv-ha-current`) and its own dependency group in `pyproject.toml`, locked in `uv.lock`. `[tool.uv] conflicts` makes uv refuse to combine them with each other or with the unit group, since the stubs in `tests/conftest.py` would collide with the real package, and `default-groups = []` keeps a bare `uv run` from pulling Home Assistant into the unit environment.

The two targets have different plugins. `ha-current` uses `pytest-homeassistant`, which Home Assistant publishes itself and numbers like its own releases. `ha-minimum` stays on `pytest-homeassistant-custom-component`: that one has nothing for 2026.11 or later, and the new one nothing for 2025.6. Their fixtures overlap, so they cannot share an environment. Tests import the helpers from `tests_ha/plugin.py`, which takes them from whichever is installed. The `current` recipe also passes `-p no:respx`, as the new plugin's README says to: without it, whether Home Assistant imports at all depends on the order pytest finds its plugins in.

Each group also pins `zigpy` to exactly the version that target's Home Assistant gets through `zha` (0.80.1 on minimum, 2.5.2 on current), because which listener hook a Door Lock cluster offers changed with the version; `tests_ha/test_zigpy_listener.py` builds a real cluster from it. The Bluetooth stack (bleak, bleak-retry-connector, habluetooth and what they pull in) is pinned the same way, to the requirements of that Home Assistant's own `components/bluetooth/manifest.json`, because `bluetooth.py` runs on whatever HA ships and the API moved between the two releases. The comments above the groups in `pyproject.toml` say where each pin was read from.

To move a target:

1. Change the plugin pin in `pyproject.toml`. Each plugin release pins one exact HA version.
2. Move the zigpy and Bluetooth pins to what that Home Assistant's `zha` and `bluetooth` manifests require. The `ble` group pins the `cryptography` HA current requires, so `uv lock` refuses a new current until that pin moves too.
3. Run `uv lock`.
4. When the minimum moves, update `hacs.json`. `tests/test_version_sync.py` fails when it disagrees with `uv.lock` or with an HA version written out in `README.md`, `AGENTS.md`, `justfile` or `pyproject.toml`.

## The Python floor

Development and CI run on the newest stable Python (`.python-version`). The floor for the integration is the lowest Python its minimum Home Assistant runs on (3.13.2 for HA 2025.6), and `requires-python` and ruff's `target-version` follow that floor. `requires-python` also bounds the whole of `uv.lock`, so raising it to the dev Python would drop the ha-minimum branch. CI compiles the integration on the floor as well (`compileall` in the test job). mypy is the one exception, see below.

## Type checking

`just mypy` runs `mypy --strict` over all of `custom_components/onesti_lock`, `ble/` and `bluetooth.py` included, and requires 0 errors. CI runs the same recipe as a step in the `test-ha` job on `current`. The settings are `[tool.mypy]` in `pyproject.toml`; `files` is set there, so the recipe takes no path.

It runs in the `ha-current` environment because that is the only one where every import resolves at once: the real Home Assistant for `bluetooth.py`, `zigpy` for `zha.py`, `bleak` and `cryptography` for `ble/`. That also settles `python_version`, which is the dev Python and not the runtime floor: mypy parses the Home Assistant it checks against, and the current release has syntax the floor Python cannot read.

Two rules the check enforces that are easy to undo by accident: every config and options flow step annotates `user_input: dict[str, Any] | None = None`, and `OnestiConfigEntry` rather than a bare `ConfigEntry` is the type in `async_get_options_flow` and `OnestiCoordinator.__init__`, which is what hassfest's `runtime-data` validator looks for. From HA 2026.10 the flow and service signatures name probatio's schema classes, and HA installs probatio as `voluptuous` at startup, so `config_flow.py` and `services.py` import `probatio as vol` under `TYPE_CHECKING` and voluptuous at runtime; HA 2025.6 has no probatio. Objects from the `zha` library, which is not installed for the check, are typed `Any` with a comment; zigpy's own types (`zigpy.zcl.Cluster`) are used where they exist.

## Tool versions in CI

Ruff is pinned by `required-version` in `[tool.ruff]`, and `just lint`, `scripts/ci_sim.py` and CI all run that release through `uvx`. To move it, change that line and fix what the new release finds in the same commit.

hassfest and the HACS validation follow their latest version everywhere, the release gate included. `ci.yml` pins both actions to a commit, but each runs a container image that its own `action.yml` names without a fixed version, so a new requirement can stop a release. That is accepted: the nightly runs (`hassfest.yml`, `validate.yml`), which pull the same images, normally show the change before a release does.

## Workflow security

`just zizmor` checks the workflows and the Dependabot setup with a pinned [zizmor](https://docs.zizmor.sh/). Run it after any change under `.github/`. Medium and high findings fail, and exceptions stand with their reason in `.github/zizmor.yml`. CI runs it in the `test` job, which the release gate waits for. `uvx` has to fetch zizmor the first time; the check itself is offline.

Actions are pinned to a full commit SHA with the version in a comment, and Dependabot proposes new versions every week. No checkout leaves the job's token behind, and `release.yml` hands `ci.yml` one secret by name. `tests/test_workflow_security.py` holds all of that, along with the list of jobs that may write anything.

CodeQL (`codeql.yml`) analyses the Python code and the workflows on every push to `main`, on pull requests and weekly. Findings show up under Security on GitHub and do not stop a release.

Known vulnerabilities in `uv.lock` are listed in `osv-scanner.toml`, which OSV-Scanner and [OpenSSF Scorecard](https://scorecard.dev/viewer/?uri=github.com/fredrik-lindseth/onesti-lock) read. The exceptions cover only packages that a Home Assistant version in the tests requires in exactly that version, and they expire. `tests/test_vulnerability_exceptions.py` fails if one of them ends up in `manifest.json` or the ZIP. If a vulnerable package can be updated, update it rather than add an exception.

`tests/test_security_claims.py` keeps `SECURITY.md` true: the commands sent to the lock, the Home Assistant actions called, the events fired and the attributes read are fixed lists there, and it runs the searches the page gives the reader. A red test means the code or the text is wrong, and they change together.

## Fuzzing

`fuzz/targets.py` feeds arbitrary bytes to the code that reads what a lock sends: Bluetooth frames in `ble/`, and Zigbee attribute reports in `events.py`. A target fails if anything but the library's own protocol and operation errors comes out, if an error or repr quotes the payload, or if attribute 0x0101, the last PIN used, reaches the log or the event bus.

[Atheris](https://github.com/google/atheris) picks the bytes by which code they reach. `just fuzz ble_response 60` runs one target for a minute, in a container unless you are on Linux x86-64. `fuzz.yml` runs a minute per target on pull requests that touch this code and fifteen minutes every Saturday. It is not in the release gate.

When it finds a crash, copy the input from `fuzz/crashes/` to `fuzz/corpus/<target>/` under a name that says what it is. `tests/test_fuzz_targets.py` replays the whole corpus in `just test-unit`, so the input fails until the fix is in and is checked from then on.

## Quality scale and the coverage gate

`custom_components/onesti_lock/quality_scale.yaml` goes through Home Assistant's Integration Quality Scale: every rule is `done`, `todo` or `exempt` with a comment saying why. No tier is declared: `manifest.json` has no `quality_scale` key, and the test only checks a tier's rules once one is written there. hassfest does not validate the file for custom integrations (`validate_iqs_file` returns early when the integration is not core), so `tests/test_quality_scale.py` does it instead, with the same rule list and schema. Solving a rule means moving its status in the same change. When the rule list upstream grows, copy the new list into the test, bump the core commit written in its docstring and give the rule a status.

`just coverage` is what the `test-coverage` rule stands on. It runs `tests/`, and `tests_ha` on both targets, into separate data files. `coverage-gate` combines them and fails when one module is under 95 % branch coverage, or `config_flow.py` under 100 %. Only the combined number counts, since each run leaves code another covers: `ble/` is reached from `tests/` only, the HA lifecycle from `tests_ha` only, and some branches only from the older Home Assistant. CI runs the same recipes. Codecov gets both reports under the flags `unit` and `ha` for reading the numbers; it never decides whether CI is green.

## Deploying to the real lock

When to use it, and which entities are ours there, is under "Testing on the real lock" in [AGENTS.md](../AGENTS.md). `scripts/ha.sh` wraps `states`, `state`, `logs`, `grep`, `call` and `debug` over `ssh ha-local` (the SSH add-on, so `/config` is the HA config directory); the integration's log is `scripts/ha.sh grep onesti_lock`.

`scripts/deploy_ha.sh deploy` does this, in an order that `tests/test_deploy_script.py` holds in place through the `--dry-run` output:

1. Writes a backup to `/config/onesti_lock-backup-<timestamp>.tar.gz` and reads it back.
2. Copies the working tree into `onesti_lock.new` without `__pycache__`, and proves that it is complete (manifest, `__init__.py`, the same number of Python files as here).
3. Removes and replaces the installed copy in one command, so a dropped connection cannot leave `/config` without the component.
4. Runs `ha core check`, `ha core restart` and a states grep, and prints the restore line for the backup.

`scripts/deploy_ha.sh restore <tarball>` puts a backup back and restarts. Slot names and PIN status live in `.storage`, not in the integration directory, so they survive a swap either way.
