# Security and verification

## In short

- The integration can set and clear PIN codes on your lock. It never sends an unlock command, and it does not store the codes.
- It makes no network calls of its own, installs no Python packages and starts no other programs.
- It can have Home Assistant send [notifications](#notifications) about who used the door. That is off until you turn it on.
- Home Assistant has no sandbox. Every custom integration gets full access, so you have to trust whoever made it.
- You can [check the code](#check-it-yourself) and [the ZIP](#verify-a-release) yourself.
- Found a vulnerability? [Report it privately](https://github.com/fredrik-lindseth/onesti-lock/security/advisories/new).

## What you trust when you install

Nothing in the Marketplace is [tested, audited or supported](https://www.home-assistant.io/integrations/marketplace/) by the Home Assistant project. You have to trust the maintainer, who is one person, and the GitHub account behind the repository. The attestation shows which commit a ZIP was built from, not that the code is safe. The maintainer's commits on `main` are signed from 29 December 2026. Older ones, v1.5.0 included, are not, and other contributors' commits can be unsigned.

### What it can do to the lock

The integration sends two commands to the lock through ZHA: set a PIN code and clear one, never on the reserved master slots, slot 0 always included. It reads three attributes: how many codes the lock holds, and the shortest and longest it takes. Setting a PIN code gives someone access to your home.

Only administrators can use the four `onesti_lock` actions, directly or through a script they start, and automations can use them because they run without a user. An automation that calls one does so for every user who may set it off, which is everyone outside the read-only group. This does not cover ZHA's own lock code actions, such as `zha.set_lock_user_code`, which ZHA offers to every user who may control the lock.

A lock that does not answer is woken with Home Assistant's own `lock.lock` action, the only one the integration calls on the lock. That moves the bolt: an unlocked door gets locked. It calls two other kinds of action: Home Assistant's `notify` ones, only for the channels you have chosen, and `recorder.purge_entities`, only when an administrator has ticked the box that deletes the history of the [last PIN code sensor](#how-pin-codes-are-handled).

### How PIN codes are handled

A code goes to the lock and is not stored. The integration keeps the slot's name and whether it has a code. Its sensors, events, diagnostics file and log lines leave the code out, with runs of four or more digits in error text masked. It ignores the attribute where the lock reports the last used PIN.

Home Assistant and ZHA can still write a code to disk. The `onesti_lock.set_pin` action puts it in the recorder database, and in the trace when an automation or script calls it. **Configure** does not. ZHA's diagnostics file and debug logging of `zigpy` or `homeassistant.core` can also hold codes, see [the debugging guide](docs/debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics).

ZHA also has a sensor for the last PIN code used, off by default. While it is on, everyone who is logged in can read the code, and the recorder stores each one. The integration then raises a repair issue, where an administrator can turn the sensor off and, by ticking a box, delete its history. It goes by whether the sensor is on and never reads the code. Deleting the history leaves copies behind: the last code can stay in `.storage/core.restore_state` for up to seven days, and zigpy's `zigbee.db` and backups are not touched.[^copies] Change the code on the lock if someone else may have seen it.

Slot names and who used the door, when and how, are in the sensors, the recorder and the log. The diagnostics file leaves out the names and the lock's address.

### Notifications

Off until you choose a channel under **Configure → Notifications**. After that, each message holds the name of the lock and the activity sensor's sentence, such as "Kari unlocked with code", with the time if it had to wait for Home Assistant to start, and goes to the channels you chose and nowhere else. A PIN code is never in it, unless you have used one as the name of a slot or the lock.

Home Assistant does the sending, and where the text ends up depends on the channel. With the Home Assistant app it goes through the app's push service and Google, who can read it, unless the phone is connected for local push.[^push] It can also show on the lock screen. A group, a chat service or e-mail passes it on to whoever is behind it.

The diagnostics file says how many channels are chosen, not which. A missing or failing channel is named in the repair issue or the log, and that name can be the name of a phone.

### Check it yourself

Swap in the versions you want to look at.

```bash
git clone https://github.com/fredrik-lindseth/onesti-lock
cd onesti-lock
git checkout v1.5.0
```

This search for network access, other programs and text run as code should find nothing. It skips what the ZIP [leaves out](#what-the-zip-leaves-out).

```bash
grep -rnwE "aiohttp|httpx|requests|urllib|urllib3|socket|subprocess|async_get_clientsession|eval|exec|__import__|importlib|pickle" --include="*.py" --exclude-dir=ble --exclude=bluetooth.py custom_components/onesti_lock
```

This one shows every place that sends something to the lock or calls an action. It should find nine: `0x0005` (set PIN) once and `0x0007` (clear PIN) twice in `coordinator.py`, the two ways to send a notification in `notifier.py`, the `recorder.purge_entities` action in `repairs.py`, and in `zha.py` the `lock.lock` action, the line that passes the command on and the attribute read.

```bash
grep -rnE -A1 "\.command\(|\.async_call\(|\._send\(|\.read_attributes\(" --include="*.py" --exclude-dir=ble --exclude=bluetooth.py custom_components/onesti_lock
```

In [`manifest.json`](custom_components/onesti_lock/manifest.json), `requirements` should be empty. A search misses code hidden on purpose, so also look at what changed between releases:

```bash
git diff v1.4.0 v1.5.0 -- custom_components/onesti_lock
```

## Verify a release

Download `onesti_lock.zip` from [the release](https://github.com/fredrik-lindseth/onesti-lock/releases/latest), the file the Marketplace (HACS before Home Assistant 2026.11) installs. From 1.4.0 on it carries a [build attestation](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-builds). Check it with the GitHub CLI and look for `Verification succeeded!`:

```bash
gh attestation verify onesti_lock.zip --repo fredrik-lindseth/onesti-lock
```

That command needs a GitHub login. If the release has `onesti_lock.zip.intoto.jsonl`, download it too and check without one. It is the same attestation as a file.

```bash
gh attestation verify onesti_lock.zip --bundle onesti_lock.zip.intoto.jsonl --repo fredrik-lindseth/onesti-lock
```

To build the file yourself, use Python 3.12 or newer in the clone. The ZIP is packed from git with fixed timestamps and permissions, so the same content gives the same file:

```bash
python3 scripts/release_publish.py build --sha v1.5.0 --output /tmp/onesti_lock.zip
shasum -a 256 ~/Downloads/onesti_lock.zip /tmp/onesti_lock.zip   # sha256sum on Linux
```

The two sums should be equal, and from 1.5.0 on equal to the one in the release note. From 1.6.0 on, `just release-verify vX.Y.Z` checks the tag, the ZIP and the attestation in one go.

Releases after 1.5.0 are [locked by GitHub](https://docs.github.com/en/code-security/supply-chain-security/understanding-your-software-supply-chain/immutable-releases) when they are published: the tag and the ZIP can no longer be replaced, only the title and the notes.

The tags for 1.4.0 and 1.5.0 were moved after publishing, so their attestations name an earlier commit and `just release-verify` stops on them. `gh attestation verify` and the rebuild above still hold. Releases up to 1.3.0 have no attestation: their ZIP was packed by hand, and HACS installed the tag's source tree instead.

### What the ZIP leaves out

`ble/` and `bluetooth.py`, a Bluetooth library written from the vendor's app, are in the repository but not in the ZIP. Nothing the integration loads imports them, and `ble/client` holds the credential a factory-reset lock accepts as its owner.

## Reporting a security problem

Report a vulnerability [privately on GitHub](https://github.com/fredrik-lindseth/onesti-lock/security/advisories/new), not in a public issue: access someone should not have, a PIN code that ends up where this page says it does not, or a release with something in it that is not in the repository. Leave real PIN codes out of the report.

Ordinary bugs go to the [issue tracker](https://github.com/fredrik-lindseth/onesti-lock/issues).

[^copies]: Read in the source of Home Assistant 2025.6.0 and 2026.12.4, not tried: `STATE_EXPIRATION` in [`helpers/restore_state.py`](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/helpers/restore_state.py), and [`recorder/services.py`](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/components/recorder/services.py), where the action clears the recorder database alone.

[^push]: The app's documentation says notifications go through [Google's Firebase](https://companion.home-assistant.io/docs/notifications/notification-details/), that their contents are not encrypted there and that no content is stored on the app's own servers. [Local push](https://companion.home-assistant.io/docs/notifications/notification-local/) goes straight to the phone. Home Assistant falls back to the other way when the phone is not connected or does not confirm ([`mobile_app`](https://github.com/home-assistant/core/tree/2026.12.4/homeassistant/components/mobile_app)). All read 2026-12-29.
