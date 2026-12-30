# <img src="images/icon.svg" alt="" width="32" align="top"> Onesti Lock

[Norsk](README.nb.md)

[![CI](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/ci.yml)
[![CodeQL](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/codeql.yml/badge.svg)](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/fredrik-lindseth/onesti-lock/badge)](https://scorecard.dev/viewer/?uri=github.com/fredrik-lindseth/onesti-lock)
[![Coverage](https://codecov.io/gh/fredrik-lindseth/onesti-lock/branch/main/graph/badge.svg)](https://codecov.io/gh/fredrik-lindseth/onesti-lock)
[![Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=fredrik-lindseth&repository=onesti-lock&category=integration)
[![GitHub release](https://img.shields.io/github/release/fredrik-lindseth/onesti-lock.svg)](https://github.com/fredrik-lindseth/onesti-lock/releases)
[![Build attestation](https://img.shields.io/badge/build%20attestation-GitHub-41BDF5.svg)](https://github.com/fredrik-lindseth/onesti-lock/attestations)

Home Assistant integration for Onesti/Nimly smart locks paired through ZHA. It tells you who locked or unlocked the door, by the name you gave the slot, and how (keypad, RFID or fingerprint). It can [send that to your phone](#notifications) every time the door is unlocked, and it sets and clears PIN codes on the lock. Onesti Products AS makes the locks and sells them as [Nimly](https://nimly.io) and under other brands.

<img src="images/unlock-notification.svg" alt="A notification titled Front door that says Kari unlocked with code" width="420">

Everything goes over the Zigbee network you already run. The vendor's Nimly Connect app needs a Connect Bridge gateway and sends every event through the iotiliti cloud ([docs/nimly-connect-app/app-architecture.md](docs/nimly-connect-app/app-architecture.md)). Here, events stay on your own hardware, unless you turn on notifications and send them somewhere else.

Requires ZHA, Home Assistant 2025.6 or newer and the lock's Connect Module. Zigbee2MQTT is not supported, see [Limitations](#limitations).

## What you get

ZHA alone gives you the lock entity, the battery level and whatever sensors its quirk adds. It has no way to manage codes, and shows who used the door as raw numbers at most, in entities that [an open upstream report](docs/upstream-status.md#zigpyzha-device-handlers-the-zha-quirk) says do not update live. This integration adds:

- [Notifications](#notifications) when the door is unlocked, on the phones you pick. Off until you turn them on.
- An activity sensor that reads like "Kari unlocked with code". It survives a restart, and is not overwritten when the door relocks itself.
- A sensor for every slot you have given a name or a PIN, showing the name and what is known about its PIN. A code set at the lock gets one the first time it opens the door.
- A menu under Configure for setting, clearing and naming slots.
- The `onesti_lock_activity` event for every lock and unlock, with slot, name, action and source, and four [blueprints](#blueprints).
- A warning if the lock's own Zigbee sensor for the last PIN code is turned on, since it shows your door code [in plain text](docs/user-guide.md#the-door-code-in-plain-text).
- A repair issue when ZHA stops delivering events, and a diagnostics download with no PIN, no address and no slot names.

Four actions, `onesti_lock.set_pin`, `clear_pin`, `set_name` and `clear_slot`, do from automations and scripts what the Configure menu does by hand: `set_name` takes any slot from 0 to 999, `clear_pin` and `clear_slot` any user slot, and `set_pin` stops at the PIN capacity the lock reports ([From services](docs/user-guide.md#from-services)). Only administrators and automations can use them.

Attributes, the event and automation examples are in the [user guide](docs/user-guide.md). Strings come in English, Norwegian (bokmål), Swedish and Danish, following the Home Assistant server language.

## Supported devices

All Onesti Products AS locks with the Connect Module (ZMNC010, the Zigbee and Bluetooth radio, sold separately; only the Zigbee side is used):

| Zigbee model     | Product                    | Status                                        |
| ---------------- | -------------------------- | --------------------------------------------- |
| NimlyPRO         | Nimly Touch Pro            | Tested by maintainer (PIN, RFID, fingerprint) |
| NimlyCodePRO     | Nimly Code Pro             | Reported working by users (#4, #5)            |
| NimlyPRO24       | Nimly Touch Pro (2024)     | Assumed                                       |
| NimlyCode        | Nimly Code                 | Assumed                                       |
| NimlyTouch       | Nimly Touch                | Assumed                                       |
| NimlyIn          | Nimly InDoor               | Assumed                                       |
| NimlyShared      | Nimly Shared               | Assumed                                       |
| easyCodeTouch_v1 | EasyAccess EasyCodeTouch   | Assumed                                       |
| EasyCodeTouch    | EasyAccess EasyCodeTouch   | Assumed                                       |
| EasyFingerTouch  | EasyAccess EasyFingerTouch | Assumed                                       |
| EasyCode903G2    | Unknown                    | Vendor-documented, not yet reported by a user |

"Assumed" means nobody has reported on that model. The hardware and the module are the same under Nimly, EasyAccess, Keyfree, Salus, Homely, Forebygg and other brands, so they should work. Say so in an [issue](https://github.com/fredrik-lindseth/onesti-lock/issues) either way. `EasyCode903G2` comes from Onesti's 2021 Zigbee spec, and is not the `EasyCode903G2.1` seen once on different Zigbee silicon, which nothing supports; see [docs/hardware-generations.md](docs/hardware-generations.md).

The table does not limit setup. Some older modules report the wrong model string ([#4](https://github.com/fredrik-lindseth/onesti-lock/issues/4)), and a Code Pro has shown up as NimlyTwist, so setup offers any Onesti Products AS device in ZHA with a Door Lock cluster and logs a warning for a model it does not know. Report that string too.

<!-- ha-marketplace:exclude-start -->
## Installation

### From the Marketplace (recommended)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=fredrik-lindseth&repository=onesti-lock&category=integration)

The button opens Onesti Lock in your Home Assistant. Without it:

- **Home Assistant 2026.11 or newer**: go to **Settings → Marketplace**, search for "Onesti Lock" and select **Install**. The first install needs no restart, unless Home Assistant asks for one.
- **Home Assistant 2025.6 to 2026.10**: the Marketplace is called HACS there and has to be [installed first](https://hacs.xyz/docs/use/). Open HACS, search for "Onesti Lock", download it and restart Home Assistant.

Onesti Lock is in the catalog of both, so there is no custom repository to add. Restart Home Assistant after every update.

### Manual

1. Copy `custom_components/onesti_lock` to your `config/custom_components/`
2. Restart Home Assistant
<!-- ha-marketplace:exclude-end -->

## Setup

Pair the Connect Module with ZHA first. The lock sleeps, so pairing only works if you reset the module and keep the radio awake with a PIN and `#` on the keypad while ZHA searches. The steps are in [Pairing with ZHA after reset](docs/debugging.md#pairing-with-zha-after-reset), the usual problems in [Module not discovered during pairing](docs/debugging.md#module-not-discovered-during-pairing). To move a lock from Zigbee2MQTT, remove it in Z2M, reset the module and pair with ZHA. PIN codes live in the lock and survive re-pairing.

Then add the integration:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=onesti_lock)

Or go to **Settings → Devices & Services → Add Integration → Onesti Lock**. The form asks for one thing, **Lock**: pick yours from the list, which shows the model and IEEE address of every lock paired with ZHA. The sensors appear on their own.

After the first lock, newly paired ones turn up under **Discovered** on the integrations page. The user guide covers [several locks and a replaced Connect Module](docs/user-guide.md#multiple-locks) and [removing the integration](docs/user-guide.md#removing-the-integration). Clear the codes that should stop working before you remove it: they live on the lock and keep opening the door.

## Managing access

Change the factory master code on the keypad before anything else. Everything below is under **Settings → Devices & Services → Onesti Lock → Configure**:

- **Set PIN code**: enter a slot, a name and a code. Any user slot the lock has room for will do. You are asked first if Home Assistant knows of something in the slot. A code set at the lock or in an app that has not been used yet is replaced without a question.
- **Clear PIN code**: removes the code from a slot. The name stays. The list has the slots with a code Home Assistant knows of, and the named ones where it does not know.
- **Name a user slot**: any slot from 0 to 999, master slots included, for tags, fingerprints, the master code and so on. An empty name removes it.
- **Forget a slot**: removes a slot's name, PIN status and sensor from Home Assistant, master slots included. Nothing is sent to the lock, so a code in the slot still opens the door.
- **View user slots**: the master slots, and every user slot with a name or a known PIN, with what is known about the PIN.
- **Settings**: how many slots from 0 up hold master codes on this lock (1-3, default 3). User slots start after them, and nothing in Home Assistant writes a PIN to them. A Code Pro has only one master slot, so set it to 1 there. Slot 0 is never written, whatever the setting.

Close the door before you set or clear a code: a sleeping lock is woken with a lock command, which moves the bolt.

Names live in Home Assistant, codes on the lock. Tags and fingerprints are enrolled at the lock and named here, so events show "Fredrik" instead of "Slot 3". Which slots the manuals give to them is in [docs/slot-numbering.md](docs/slot-numbering.md).

## Notifications

"Kari unlocked with code", on your phone, with the name of the lock as the title. It is off until you go to **Settings → Devices & Services → Onesti Lock → Configure → Notifications** and choose:

- **Send to**: phones with the Home Assistant app, groups, and anything else Home Assistant can send notifications through. Pick as many as you like. An empty list turns notifications off.
- **Notify about**: **Unlocking with a code, tag or finger**, **All unlocking** (the default) or **All unlocking and locking**. You are never told that the lock locked itself.
- **Only for these users**: the people you want to be told about. Left empty, it is everyone.

The text is in the language Home Assistant is set to, and a change applies from the next time the door is used. If you already have an automation that does this, turn it off, or you get every message twice.

The [user guide](docs/user-guide.md#notifications) covers what each choice sends and what happens when a phone is gone. [SECURITY.md](SECURITY.md#notifications) says where the text goes.

## Blueprints

For notifications with your own wording or conditions, start from one of the first two. For the plain message, [Notifications](#notifications) needs no automation.

The Marketplace (HACS before Home Assistant 2026.11) installs the integration but not the blueprints. Use the import buttons, or copy the link on a name and paste it under **Settings → Automations & Scenes → Blueprints → Import Blueprint**.

- [**Unlock notification**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/unlock_activity_notify.yaml) sends "Kari unlocked with code" through any notify service you type in, a group of phones included. It reads the activity sensor, so it needs this integration.<br>
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Funlock_activity_notify.yaml)
- [**Phone notification**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/unlock_phone_notify.yaml) sends the same message to one phone with the Home Assistant app, which you pick from a list. It needs this integration too. Contributed by [@csholmq](https://github.com/csholmq) ([#9](https://github.com/fredrik-lindseth/onesti-lock/pull/9)).<br>
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Funlock_phone_notify.yaml)
- [**Connectivity alert**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/lock_connectivity_alert.yaml) notifies you when the lock goes offline or comes back. It uses ZHA's lock entity and works without this integration.<br>
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Flock_connectivity_alert.yaml)
- [**Goodnight lock**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/goodnight_lock.yaml) locks the door at a set time. Also ZHA's lock entity only.<br>
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Fgoodnight_lock.yaml)

Imported blueprints are copies that nothing updates. The unlock notification and connectivity alert from v1.3.0 and earlier did not pass their inputs on to their templates, and the unlock notification from v1.5.0 and earlier misses the second of two identical unlocks in a row. If you imported them then, import again and overwrite.

## Security

A PIN code opens your door, and several parts of Home Assistant can write one to disk. This integration keeps codes out of its own states and log lines. The lock also has a standard Zigbee sensor for the last PIN code, from ZHA and off by default. If it is on, a repair issue says so and [can turn it off](docs/user-guide.md#the-door-code-in-plain-text). The integration cannot cover ZHA's diagnostics download, zigpy debug logging, or the recorder and the automation trace when `set_pin` is called as an action rather than from the Configure menu. What to do about each is in [docs/debugging.md](docs/debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics). Scrub codes from anything you paste into an issue.

[SECURITY.md](SECURITY.md) says what you trust when you install this, how to check it yourself, how to verify a release (each one from 1.4.0 carries a build attestation) and where to report a vulnerability.

## Limitations

The full list, with workarounds, is in the [user guide](docs/user-guide.md#limitations). In short:

- **Zigbee2MQTT is not supported.** A lock on Z2M has to move to ZHA.
- **The lock sleeps.** A command that times out is retried after a wake, and the wake is a lock command: an unlocked door gets locked, and an open door gets its bolt driven out into the air. Keep a mains-powered Zigbee router near the door.
- **What is added at the lock is not seen here at once.** A code shows up the first time it opens the door, or when you name its slot. A tag or a fingerprint only shows up when you name its slot. The lock is not asked what it holds: that is up to a thousand slots, one request each, and it sleeps and runs on batteries.
- **A code deleted at the lock still shows as in use here** until you clear or forget its slot.
- **RFID tags and fingerprints are enrolled at the keypad**, not over Zigbee.
- **Events can stop after a battery change** until the lock is reconfigured in ZHA.
- **ZHA has no public API for what this reads**, so a Home Assistant update can break event delivery. A repair issue then says so.
- **No firmware updates over Zigbee**, and going back to an older version of the integration is untested.

## If you're buying a new lock

These are the only locks we found that report code, tag and fingerprint per user to Home Assistant locally, on a Scandinavian door. The firmware has flaws worth knowing before you buy. The case for and against, and every lock we checked, is in [docs/buying-a-lock.md](docs/buying-a-lock.md).

## Troubleshooting

The [debugging guide](docs/debugging.md) has the usual problems with symptom, cause and fix, and how to turn on debug logging before you open an [issue](https://github.com/fredrik-lindseth/onesti-lock/issues). The log can contain PIN codes, so read [Security](#security) before you paste it.

## Documentation

| Document                                 | Content                                                                                                |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| [User guide](docs/user-guide.md)         | Entities, notifications, actions, the event, multiple locks, automation examples, limitations, removal |
| [Debugging guide](docs/debugging.md)     | Pairing, LED indicators, troubleshooting, debug logging                                                |
| [Slot numbering](docs/slot-numbering.md) | Master and user slots per model, Zigbee vs BLE vs cloud                                                |
| [Buying a lock](docs/buying-a-lock.md)   | The case for and against, and every alternative checked                                                |
| [Technical details](docs/technical.md)   | How the integration works inside                                                                       |

On the locks: [hardware generations](docs/hardware-generations.md), [community reports](docs/community-reports.md) and [vendor manuals](docs/manuals/README.md). On the protocols: [Zigbee captures](docs/zigbee-protocol/zigbee-captures.md), the [vendor's 2021 Zigbee spec](docs/zigbee-protocol/elife-module-spec.md), the [cloud API](docs/cloud-api-status.md) and an unused, untested [Bluetooth library](docs/nimly-ble-app/ble-library.md). On the projects around this one: [upstream status](docs/upstream-status.md) for ZHA and Z2M, and [feature parity](docs/feature-parity.md) with the vendor's app and hub.

## Contributing

Pull requests are welcome. [AGENTS.md](AGENTS.md) describes the architecture, the rules and the pitfalls, for people as much as for agents. Before you open one, run `python3 scripts/ci_sim.py`, which runs ruff and `tests/` the way CI does. To add a language, copy `custom_components/onesti_lock/translations/en.json` and translate it, `common` section included. Taking part here means following the [Code of Conduct](CODE_OF_CONDUCT.md).

[`quality_scale.yaml`](custom_components/onesti_lock/quality_scale.yaml) goes through Home Assistant's [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/) rule by rule. No level is claimed: the core team assigns those when an integration is included in Home Assistant.

## License

MIT License
