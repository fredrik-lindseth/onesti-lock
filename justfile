# Test targets. Requires `just` (https://github.com/casey/just) and uv.

set shell := ["bash", "-uc"]

# The coverage flags both suites share, locally and in CI.
cov_args := "--cov=custom_components/onesti_lock --cov-branch --cov-report=term-missing"

default:
    @just --list

# Real Home Assistant. target=minimum is the version hacs.json promises,
# target=current the newest release pinned in pyproject.toml. Both must be
# green. Each target has its own venv, and neither touches tests/, which
# runs without Home Assistant installed.
test-ha target="current" *args:
    #!/usr/bin/env bash
    set -euo pipefail
    # `just test-ha target=minimum` passes the whole string positionally,
    # so strip the prefix rather than reject the documented spelling.
    target="{{target}}"; target="${target#target=}"
    case "$target" in
        minimum) python=3.13; plugins=() ;;
        # From 2026.12 Home Assistant puts httpx2 in place of httpx on import,
        # and stops if httpx is already loaded. respx's own pytest plugin
        # loads it, before or after depending on the order pytest finds the
        # plugins in, so it is switched off. The fixtures use respx directly.
        current) python=3.14; plugins=(-p no:respx) ;;
        *) echo "Unknown target '$target'. Use minimum or current." >&2; exit 2 ;;
    esac
    UV_PROJECT_ENVIRONMENT=".venv-ha-$target" uv run --frozen --python "$python" \
        --group "ha-$target" pytest tests_ha ${plugins[@]+"${plugins[@]}"} -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function {{args}}

# tests/ against the homeassistant stubs, in an environment without Home
# Assistant (group unit). This is the suite CI's test job runs.
test-unit *args:
    UV_PROJECT_ENVIRONMENT=.venv-unit uv run --frozen --python 3.14 --group unit pytest tests/ {{args}}

# ruff in the release pyproject.toml pins, the same step CI runs.
lint:
    python3 scripts/ci_sim.py --lint

# Security check of the workflows and the Dependabot setup. Medium and high
# findings fail; exceptions stand with their reason in .github/zizmor.yml.
# Offline, so an advisory published elsewhere does not stop a release here.
zizmor:
    uvx zizmor==1.33.1 --offline --strict-collection --min-severity medium .github/

# mypy --strict over the whole integration, ble/ included. It runs in the
# ha-current environment because that is the only one with everything the
# imports need at once: the real Home Assistant for bluetooth.py, zigpy for
# zha.py, bleak and cryptography for ble/. The settings, including which
# Python version is assumed, live in [tool.mypy] in pyproject.toml.
mypy *args:
    UV_PROJECT_ENVIRONMENT=.venv-ha-current uv run --frozen --python 3.14 \
        --group ha-current mypy {{args}}

# The BLE validation tool, scripts/ble_cli.py, against a real lock, in the
# unit environment, which has bleak and cryptography. `just ble --help` lists
# the steps; docs/nimly-ble-app/ble-library.md has the order to run them in.
# Positional arguments, so a quoted argument with a space stays one argument.
[positional-arguments]
ble *args:
    UV_PROJECT_ENVIRONMENT=.venv-unit uv run --frozen --python 3.14 --group unit python scripts/ble_cli.py "$@"

# Combined branch coverage of tests/ and tests_ha on both targets, held to the
# quality scale: 95 % for every module and all of config_flow.py. CI runs the
# same recipes: one per suite in their own jobs, then the gate in a job after.
coverage: (coverage-unit "-q") (coverage-ha "minimum" "-q") (coverage-ha "current" "-q") coverage-gate

# tests/ with coverage, into .coverage.unit and coverage-unit.xml.
coverage-unit *args:
    COVERAGE_FILE=.coverage.unit just test-unit {{cov_args}} --cov-report=xml:coverage-unit.xml {{args}}

# tests_ha on one target with coverage, into .coverage.ha-<target> and
# coverage-ha-<target>.xml. Both targets count, because some code only runs on
# the older Home Assistant.
coverage-ha target *args:
    COVERAGE_FILE=.coverage.ha-{{target}} just test-ha {{target}} {{cov_args}} --cov-report=xml:coverage-ha-{{target}}.xml {{args}}

# Merges the three data files, prints the missing lines and fails when a
# module is under its floor (scripts/coverage_gate.py). Only the combined
# number counts: each suite alone leaves code the others cover, and none is
# meant to stand on its own.
coverage-gate:
    UV_PROJECT_ENVIRONMENT=.venv-unit uv run --frozen --python 3.14 --group unit \
        coverage combine --data-file=.coverage .coverage.unit .coverage.ha-minimum .coverage.ha-current
    UV_PROJECT_ENVIRONMENT=.venv-unit uv run --frozen --python 3.14 --group unit \
        coverage report --data-file=.coverage --show-missing
    UV_PROJECT_ENVIRONMENT=.venv-unit uv run --frozen --python 3.14 --group unit \
        coverage json --data-file=.coverage -o coverage.json
    python3 scripts/coverage_gate.py coverage.json

# The release ZIP in a real Home Assistant container, installed the way HACS
# installs it. Needs Docker. target=minimum is the release hacs.json promises,
# target=current the newest one; both tags are read from uv.lock, so they
# follow the same pins as `just test-ha`. Builds from committed HEAD: an
# uncommitted change is not in the ZIP. tests_e2e/README.md says what the run
# proves and what it cannot.
e2e target="current" *args:
    #!/usr/bin/env bash
    set -euo pipefail
    target="{{target}}"; target="${target#target=}"
    python3 tests_e2e/run.py run --target "$target" {{args}}

# The host-side harness itself, without Docker.
e2e-harness:
    python3 -m unittest discover -s tests_e2e -p 'test_*.py'

# Fuzz the code that reads what a lock sends, one target for a number of
# seconds. fuzz/targets.py has the targets. A crash is written to
# fuzz/crashes/; copy it to fuzz/corpus/<target>/ with the fix, and
# `just test-unit` runs it from then on.
fuzz target="ble_response" seconds="60":
    #!/usr/bin/env bash
    set -euo pipefail
    mkdir -p fuzz/crashes "fuzz/crashes/corpus-{{target}}"
    # New inputs go to the first directory, the committed corpus is only read.
    run=(uv run --locked --script fuzz/run.py "{{target}}" "fuzz/crashes/corpus-{{target}}" "fuzz/corpus/{{target}}"
         -max_total_time={{seconds}} -max_len=600 -timeout=10 -artifact_prefix=fuzz/crashes/)
    if [ "$(uname -sm)" = "Linux x86_64" ]; then
        PYTHONPATH=. "${run[@]}"
    else
        docker run --rm --platform linux/amd64 -v "$PWD":/src -w /src \
            -e PYTHONPATH=. -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp --user "$(id -u):$(id -g)" \
            ghcr.io/astral-sh/uv:python3.14-bookworm-slim "${run[@]}"
    fi

# The same core .github/workflows/release.yml runs, that is
# scripts/release_publish.py. None of the recipes below write anything on
# GitHub; publishing happens in the workflow, where the attestation is made.

# Build the ZIP HACS installs, from the git objects at a commit, and print its
# sha256. Two runs on the same commit give a byte-identical file.
release-zip sha="HEAD":
    python3 scripts/release_publish.py build --sha {{sha}} --output dist/onesti_lock.zip

# What would the release flow do with this commit? Reads GitHub, writes nothing.
release-plan sha="HEAD":
    python3 scripts/release_publish.py plan --sha {{sha}}

# Check a release that is already out: do the tag, the ZIP and the attestation
# point at the same artifact?
release-verify tag:
    python3 scripts/release_publish.py verify --sha {{tag}}
