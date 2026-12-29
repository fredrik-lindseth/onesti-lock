# Security and verification

## What you trust when you install

Home Assistant runs custom integrations without a sandbox. This code has the same access as Home Assistant itself, to your home, your data and the lock on your door. The [Marketplace documentation](https://www.home-assistant.io/integrations/marketplace/) says that nothing published there is tested, audited or supported by the Home Assistant project, and that you use it at your own risk.

### What it can do to the lock

The integration sends two commands to the lock over Zigbee: set a PIN code and clear a PIN code. It refuses both on the reserved master slots, and slot 0 is always one of them. It never sends an unlock command, but a PIN code opens the door, so setting one gives someone access to your home.

Only administrators can use the four `onesti_lock` actions, directly or through a script they start, and automations can use them because they run without a user. An automation that calls one does so for every user who may set it off, which is everyone outside the read-only group. This does not cover ZHA's own lock code actions, such as `zha.set_lock_user_code`, which ZHA offers to every user who may control the lock.

A lock that does not answer is woken with Home Assistant's own `lock.lock` action before the command is sent again. That moves the bolt: an unlocked door gets locked. No other Home Assistant action is called.

### How PIN codes are handled

A code goes from the form or the action to the lock, and the integration does not store it. What it keeps about a slot is the name and whether there is a code on it. The code is left out of its sensors, its events, its diagnostics file and its log lines, where runs of four or more digits in error text are masked. The attribute where the lock reports the last used PIN is ignored.

Home Assistant and ZHA can still write a code to disk. Calling the `onesti_lock.set_pin` action puts it in the recorder database, and in the trace when an automation or script does it. Setting it under **Configure** does not. ZHA's diagnostics file, its own last PIN code sensor (off by default) and debug logging of `zigpy` or `homeassistant.core` can also hold codes. [The debugging guide](docs/debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics) says what to do about each.

Slot names and who used the door, when and how, do show up in the sensors, the recorder and the log. The diagnostics file leaves out the names and the lock's address.

### What it does not do

It makes no network calls of its own, installs no Python packages, starts no programs and runs no text as code. It talks to the lock through ZHA in your own Home Assistant.

### Who you trust

You still have to trust the maintainer and the GitHub account behind the repository. There is one maintainer, and a push to `main` with a new version number becomes a release once the automatic tests pass. The attestation shows which commit and which workflow a ZIP was built from, not that the code in that commit is safe. Commits on `main` are signed from 29 December 2026. Everything older, v1.5.0 included, is unsigned.

### Check it yourself

Clone the repository and check out the version you want to look at. Replace the version numbers in the examples.

```bash
git clone https://github.com/fredrik-lindseth/onesti-lock
cd onesti-lock
git checkout v1.5.0
```

This search looks for network access, other programs and text run as code. It should find nothing. It skips the two paths the ZIP [leaves out](#what-the-zip-leaves-out).

```bash
grep -rnwE "aiohttp|httpx|requests|urllib|urllib3|socket|subprocess|async_get_clientsession|eval|exec|__import__|importlib|pickle" --include="*.py" --exclude-dir=ble --exclude=bluetooth.py custom_components/onesti_lock
```

This one shows every place that sends something. It should find five: `0x0005` (set PIN) once and `0x0007` (clear PIN) twice in `coordinator.py`, and in `zha.py` the `lock.lock` action and the line that passes the command on.

```bash
grep -rnE -A1 "\.command\(|\.async_call\(|\._send\(" --include="*.py" --exclude-dir=ble --exclude=bluetooth.py custom_components/onesti_lock
```

In [`manifest.json`](custom_components/onesti_lock/manifest.json), `requirements` should be empty. A search does not find code that is hidden on purpose, so also look at what changed between two releases:

```bash
git diff v1.4.0 v1.5.0 -- custom_components/onesti_lock
```

## Verify a release

Download `onesti_lock.zip` from [the release](https://github.com/fredrik-lindseth/onesti-lock/releases/latest). It is the file the Marketplace, called HACS before Home Assistant 2026.11, installs in `custom_components/onesti_lock/`. From 1.4.0 on it carries a [build attestation](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-builds). Check it with the GitHub CLI and look for `Verification succeeded!`:

```bash
gh attestation verify onesti_lock.zip --repo fredrik-lindseth/onesti-lock
```

You can also build the file yourself, without trusting us or GitHub's build. The ZIP is packed from the git objects at the tag with fixed timestamps and permissions, so the same commit gives the same file. From the clone, with Python 3.12 or newer:

```bash
python3 scripts/release_publish.py build --sha v1.5.0 --output /tmp/onesti_lock.zip
shasum -a 256 ~/Downloads/onesti_lock.zip /tmp/onesti_lock.zip   # sha256sum on Linux
```

The two sums should be equal, and equal to the one in the release note, which also names the commit. `just release-verify v1.5.0` checks the tag, the ZIP and the attestation in one go.

### What the ZIP leaves out

`ble/` and `bluetooth.py`, a Bluetooth library written from the vendor's app, are in the repository but not in the ZIP (`ZIP_EXCLUDE` in `scripts/release_publish.py`). Nothing the integration loads imports them, and `ble/client` holds the credential a factory-reset lock accepts as its owner. Installing it would put an admin client for such a lock on every user's system for a feature that does not exist. The build refuses to pack a module that imports something it leaves out. If you copy the directory from the source by hand, you get them too, unused.

### Releases up to 1.3.0

They have an `onesti_lock.zip`, but it was packed by hand and is not what HACS installed: HACS took those versions from the tag's source tree. Nothing binds the files to a build, so `just release-verify` fails on them, and that is the correct answer.

## Reporting a security problem

Report a vulnerability [privately on GitHub](https://github.com/fredrik-lindseth/onesti-lock/security/advisories/new), not in a public issue. That is anything that gives someone access they should not have, a PIN code that ends up somewhere this page says it does not, or a release with something in it that is not in the repository. Leave real PIN codes out of the report.

Ordinary bugs go to the [issue tracker](https://github.com/fredrik-lindseth/onesti-lock/issues).
