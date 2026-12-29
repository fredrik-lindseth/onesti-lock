# Slot numbering: known facts and unknowns

Onesti locks keep PIN codes, RFID tags and fingerprints in numbered slots, and the numbering differs between access methods.

## Known (verified)

### Zigbee ZCL (DoorLock cluster 0x0101)

Where master slots end and user slots begin depends on the model. According to the manuals:

| Slot range | Every other model with a manual     | Code Pro                            | Source                                                                  |
| ---------- | ----------------------------------- | ----------------------------------- | ----------------------------------------------------------------------- |
| 0          | Master PIN (factory: 123)           | Master PIN (factory: 123)           | All manuals. Verified: `attrid 0x0100` reports `user_slot=0` on unlock  |
| 1-2        | Additional master codes             | User codes                          | Manuals, see quotes below. Code Pro: a fingerprint and a keypad code on slot 1 captured in a Code Pro's own log, see below |
| 3-999      | User codes, RFID tags, fingerprints | User codes, RFID tags, fingerprints | Manuals. Slots 3-4 verified via `attrid 0x0100` events                  |

At the keypad: change the factory code straight away. According to the manuals, master codes cannot be deleted, only overwritten, and the master code also opens the door (the Code Pro can be set to use it for programming only). Fingerprints and key tags have their own ranges in each manual (the Touch Pro takes user fingerprints on 003-199, see [below](#fingerprints-have-their-own-numbering)), so check yours before naming those slots. The integration's default of three reserved slots is safe on every model.

The vendor's 2021 Zigbee spec ([zigbee-protocol/elife-module-spec.md](zigbee-protocol/elife-module-spec.md)) documents Set PIN Code and Clear PIN Code with `user id 1-50`. Read literally, slot 0 is not writable over Zigbee and slots 1 and 2 are, on the firmware of that time. Nobody has tried either on a lock.

The Code Pro column has one capture behind it. A zigpy debug log from a NimlyCodePRO on firmware 4.8.02 ([zha-device-handlers#5235](https://github.com/zigpy/zha-device-handlers/issues/5235), kept in `docs/manuals/`) reports `0x03010001`, a fingerprint on slot 1 locking the door, and `0x02020001`, a keypad code on slot 1 unlocking it, eight seconds apart. So slot 1 holds a user's credentials on that model, as the guide says. Whether the finger and the code are one person on one slot or two credentials sharing the number 1 (see below) the log cannot tell, and it says nothing about `set_pin_code` accepting slot 1, which is still untested ([verification plan](#verification-plan), step 3).

"Every other model" means Touch Pro, Touch, Code, Indoor, EasyCodeTouch and EasyFingerTouch. Key tags are an exception on several of them, see the quotes. The manuals, with dates and source URLs, are listed in [manuals/README.md](manuals/README.md). What they say:

- [Touch Pro manual](https://nimly.se/wp-content/uploads/2024/09/EN-Touch-Pro-Installation-Manual-150324.pdf) (dated 15.03.2024): "User slot 000 is reserved for your first master code", "User slot 001 and 002 are reservered for more master codes", "User slot 003 to 999 are reservered user codes". The master finger is 000 with 001-002 for more master fingers, user fingers are 003-199, key tags 003-999. "Master codes cannot be deleted, only overwritten to new master codes."
- [Code installation guide](https://nimly.se/wp-content/uploads/2023/11/EN-Code-Installation-Guide-130922.pdf) (dated 13.09.2022): "User slot 000, 001 and 002 are reserved for the master code(s)", user codes from 003, "Key tags can be added to user slots 000 to 999."
- [Code installation manual for new firmware](https://nimly.se/wp-content/uploads/2025/09/NO-Code-Installation-Manual-new-firmware-150925.pdf) (Norwegian, dated 15.09.2025): "Brukerplassering 000 er reservert første masterkode. Fabrikkode er 123", "Brukerplassering 001 og 002 er reservert for flere masterkoder", "Brukerplassering 003 til 999 er reservert brukerkoder", "Brukerplassering 000 til 999 er reservert adgangsbrikker". Codes hold up to 8 digits, at least 6 recommended for a master code and 4 for a user code, and connecting the Connect App requires a six-digit master code. The PDF has no text layer; the quotes are OCR read against the rendered pages.
- [Code Pro product guide](https://nimly.se/wp-content/uploads/2026/04/EN-Code-Pro-Product-Guide-120126.pdf) (dated 12.01.2026): "000 Master codes, 001-999 user codes", "User codes can be added to user slot 001 to 999", "Master codes can not be removed, only overwritten." The master code unlocks by default, but the Code Pro can be set to use it for programming only.
- Touch installation manual (dated 15.09.2025): "User slot 000 is reserved for your first master code", "User slot 001 and 002 are reservered for more master codes", "User slot 003 to 999 are reservered user codes". Key tags are 003-999 as well.
- Indoor installation guide (dated 05.10.2022): "Create master code – used for access and programming", "User slot 000, 001 and 002 are reserved for the master code(s)", "User codes can be added to user slots from 003 to 999", "Key tags can be added to user slots 000 to 999."
- EasyCodeTouch manual (Norwegian, undated): "Masterkodene legges inn på tallene 000 - 001 og 002", "Brukerkodene legges på brukernummer mellom 003-999", key tags on "individuelle tall mellom 000-999", and "Masterkodene kan IKKE slettes, men kun endres til nye masterkoder."
- EasyFingerTouch manual (Norwegian, undated): codes and key tags as on the EasyCodeTouch, plus fingerprints in a series of their own, "alle fingeravtrykk legges inn på tallene 000 til 199", with master fingers on "000 – 001 – 002" and user fingers on 003-199.

The 2025 Code manual is the first vendor document to state the split as a rule
instead of leaving it to be read off a programming example, and it confirms
`reserved_slots = 3` for a Code on that firmware. Nothing in the code follows
from it: `pin_rules.py` already defaults to three reserved slots, and the wider
tag range, 000 to 999 against 003 to 999 for codes, is outside anything the
integration writes, since no ZCL command here touches tags. A tag on slot 1 or 2
of a Code still reports its own slot in `attrid 0x0100`, and that slot sits below
the default sensor row.

#### Fingerprints have their own numbering

On the EasyFingerTouch, fingerprints run 000-199 next to the 000-999 range for codes and key tags, and the Touch Pro manual gives fingers the same 000-002 and 003-199 split. Fingerprint 5 and code 5 can therefore be two different credentials sharing the number 5, and the slot number alone does not say which was used.

Events still tell them apart: `attrid 0x0100` carries a source byte next to the slot, and the `onesti_lock_activity` event includes both. Names do not. The integration stores one name per slot number and looks it up by slot alone, so a code and a fingerprint on the same number share that name.

The model string cannot pick the right column, since a Code Pro has reported itself as NimlyTwist ([#5](https://github.com/fredrik-lindseth/onesti-lock/issues/5)). The integration leaves the choice to the user, see [Current implementation](#current-implementation).

ZCL commands that use slot numbers:

- `set_pin_code` (0x0005): `user_id` = slot number
- `get_pin_code` (0x0006): `user_id` = slot number
- `clear_pin_code` (0x0007): `user_id` = slot number
- `attrid 0x0100` (operation event): bytes 0-1 = slot number used

### BLE ekey protocol

Decompiled from `easyaccess.ekey.app` v1.5.2 (see `docs/nimly-ble-app/ble-protocol.md`):

| Slot range | Purpose    | Source                                                      |
| ---------- | ---------- | ----------------------------------------------------------- |
| 0          | Master PIN | Decompiled code                                             |
| 800-899    | User PINs  | Decompiled code (`PinCodeSet` 0x52, `slotNumber` uint16 LE) |

Example: setting PIN "8832" on BLE slot 803 sends `23 03 04 38 38 33 32` (slot 803 little-endian + length + ASCII).

### Cloud API (iotiliti)

The cloud API (`POST /devices/{id}/access`) uses abstract user IDs instead of slot numbers, and the gateway translates between cloud users and ZCL slots internally.

### Confirmed facts

- PIN codes survive re-pairing. PIN 2510, set via ZHA on slot 4, still worked after the lock was removed from ZHA and paired with the Connect Bridge hub. The codes are stored on the lock. (Tested 2026-03-30.)
- RFID uses the same slot numbering as ZCL. A tag on slot 1 reported `user_slot=1` in `attrid 0x0100`. (Tested 2026-03-30.)
- Fingerprint uses the same slot numbering as ZCL. A fingerprint's slot was reported correctly in `attrid 0x0100`. (Tested 2026-03-30.)

## Unknown (not yet verified)

Is BLE slot 800 the same as Zigbee slot 3? One hypothesis is that BLE slots 800-899 and ZCL slots 3+ point to the same storage with different offsets. They may just as well be separate storage areas in the firmware.

Cloud API slot assignment. When the cloud API receives a new PIN, the gateway picks a slot by itself. We do not know which one, or whether it takes BLE numbering into account.

Fingerprint and RFID slot ranges via BLE. The BLE app sends `FingerprintScan`/`FingerprintClear` (0x57/0x58) with slots 150-199 and `ScanRfidCode`/`RfidCodeClear` (0x56/0x55) with slots 900-999 (`docs/nimly-ble-app/ble-protocol.md`), while the Touch Pro manual gives fingerprints 003-199 on the keypad. Nobody has mapped one numbering onto the other, and nothing on the BLE side has been tried against a lock: the BLE library has never exchanged a byte with one, and no advertisement has been captured from Fredrik's lock. Every BLE slot number on this page is what the app sends, not what a lock was seen to do with it. A delete on the wrong slot is one-way (a fingerprint only comes back with the person and the finger at the lock), which is why the BLE CLI refuses clears without an explicit flag.

## Current implementation

```python
# const.py
MAX_SLOTS = 1000          # ZCL slots 0-999 (per manual)
SLOT_FIRST_USER = 3       # Default for the reserved_slots option
CONF_RESERVED_SLOTS = "reserved_slots"
RESERVED_SLOTS_MIN = 1    # Slot 0 stays protected whatever is stored
RESERVED_SLOTS_MAX = 3
NUM_USER_SLOTS = 10       # Slots that always have a sensor, and the Set PIN list
```

- Reserved slots setting: per lock, under Configure > Settings, 1-3 with default 3. `pin_rules.first_user_slot()` reads it and clamps it to 1-3, so slot 0 is never written even if the stored value is wrong. Touch Pro, PRO and Code users keep 3, Code Pro users can set 1.
- Write and clear floor: `set_pin`, `clear_pin` and `clear_slot` refuse slots below the setting, from both the services and the options flow, and the coordinator refuses them too as the last guard for any other caller. The Set PIN list in the options flow holds the first ten user slots; the `set_pin` service takes any slot up to the capacity ceiling. The Clear PIN list holds only user slots with a PIN, and clearing there keeps the slot's name. `clear_slot` clears the PIN and removes the name.
- Naming: every slot 0-999 can be named, through `set_name` and the options flow. Names are stored in Home Assistant only. An empty name in the options flow removes it, which is the only way to unname a reserved slot.
- View slots: the reserved slots, marked as master, then the first ten user slots, then any slot above them with a stored name or PIN.
- set_pin capacity check: when the lock has reported `NumberOfPINUsersSupported` (50 on both NimlyPRO, read from Fredrik's lock, and NimlyCodePRO, from a device interview posted in a Zigbee2MQTT issue), `set_pin` rejects slots at or above it (`pin_rules.py`). Until the lock has answered, and on a variant without the attribute, 999 is the ceiling. When the read happens is in [technical.md](technical.md#lock-capabilities). Whether slots >= 50 work on real hardware is unverified, see the capacity test below.
- Sensors: 10 slot sensors, showing name and PIN status. The row starts at the first user slot, so 3-12 with the default and 1-10 with the setting at 1. Changing the setting reloads the lock's entry, and sensors for slots that fell out of the row are removed. A slot outside the row, reserved ones included, has a sensor while a name or a PIN is stored for it. The lock is never asked which slots are in use.
- Event decoding: bytes 0-1 of `attrid 0x0100` give the slot number, always in ZCL numbering however the credential was enrolled. Slot 0 counts as the master user when the source is keypad, fingerprint or rfid, and gets the name set on slot 0, or "Master". With source zigbee, auto, unattributed or unknown, slot 0 means no user.

## Verification plan

1. BLE/Zigbee cross-test: set a PIN via BLE on slot 800, unlock, and check whether `attrid 0x0100` reports slot 3 or slot 800.
2. Cloud/Zigbee cross-test: set a PIN via the Nimly Connect app, unlock, and check which slot `attrid 0x0100` reports.
3. Slot 1-2 test, and outside locking with slot 0: try `set_pin_code` on slots 1 and 2 via ZCL on each model. The 2021 spec's `user id 1-50` says yes on paper, and the Code Pro log above shows slot 1 in use, but neither is a write from Zigbee. Also lock from the outside (palm on the keypad, or `#`) and capture `attrid 0x0100`. Whether that reports `0x02010000` (slot 0, lock, keypad) is unverified. If it does, the integration shows it as the master user locking, and the slot 0 attribution must be narrowed to unlock. Nobody has run this check on a real lock.
4. Capacity test: set PINs on slot 3 and slot 800 via ZCL. Are both valid?
