# /// script
# requires-python = "==3.14.*"
# dependencies = [
#     "atheris==3.1.0; sys_platform == 'linux' and platform_machine == 'x86_64'",
#     "cryptography==50.0.2",
# ]
# ///
"""Run one fuzz target. Use `just fuzz <target>`, which sets the paths.

atheris has wheels for Linux on x86-64 only, so `just fuzz` uses a container
everywhere else. The dependencies are locked in run.py.lock, not in uv.lock:
there they would rewrite the markers of every package Home Assistant pins.
Update with `uv lock --script fuzz/run.py`.
"""
from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports(include=["onesti_lock_under_test"]):
    from fuzz.targets import TARGETS


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in TARGETS:
        sys.exit(f"Usage: just fuzz <{'|'.join(TARGETS)}> [libFuzzer options]")
    target = TARGETS[sys.argv.pop(1)]
    atheris.Setup(sys.argv, target)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
