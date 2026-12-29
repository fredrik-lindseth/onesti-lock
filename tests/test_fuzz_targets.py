"""The fuzz targets on known and random input, without the fuzzer.

atheris runs in .github/workflows/fuzz.yml and `just fuzz`. This keeps the
targets working between runs, and replays every input in fuzz/corpus/, the
crashes that have been fixed among them.
"""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from fuzz.targets import TARGETS

CORPUS = Path(__file__).resolve().parent.parent / "fuzz" / "corpus"
INPUTS = sorted(path.relative_to(CORPUS) for path in CORPUS.glob("*/*"))


def test_every_target_has_a_corpus() -> None:
    assert {path.parts[0] for path in INPUTS} == set(TARGETS)


@pytest.mark.parametrize("path", INPUTS, ids=str)
def test_corpus(path: Path) -> None:
    TARGETS[path.parts[0]]((CORPUS / path).read_bytes())


@pytest.mark.parametrize("name", TARGETS)
def test_random_input(name: str) -> None:
    source = random.Random(name)
    for _ in range(2000):
        TARGETS[name](source.randbytes(source.randrange(64)))


def test_the_workflow_runs_every_target() -> None:
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load((CORPUS.parent.parent / ".github" / "workflows" / "fuzz.yml").read_text(encoding="utf-8"))
    assert workflow["jobs"]["fuzz"]["strategy"]["matrix"]["target"] == list(TARGETS)
