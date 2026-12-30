# Slot numbering: known facts and unknowns

Onesti locks keep PIN codes, RFID tags and fingerprints in numbered slots. Slot 0 is the master code on every model. On all but the Code Pro, slots 1 and 2 are master codes too[^code2025], so user codes start at slot 3, which is the integration's default and safe on every model. On a Code Pro they start at slot 1, and you can set **Reserved master slots** to 1 under Configure > Settings.

Change the factory code on the keypad straight away. According to the manuals, master codes cannot be deleted, only overwritten, and the master code also opens the door (the Code Pro can be set to use it for programming only). Fingerprints and key tags have their own ranges in each manual, so check yours before naming those slots.

## Known (verified)

### Zigbee ZCL (DoorLock cluster 0x0101)

| Slot range | Every other model with a manual     | Code Pro                            | Source                                                                                                                     |
| ---------- | ----------------------------------- | ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| 0          | Master PIN (factory: 123)           | Master PIN (factory: 123)           | All manuals. Verified: `attrid 0x0100` reports `user_slot=0` on unlock                                                     |
| 1-2        | Additional master codes             | User codes                          | Manuals, see quotes below. Code Pro: a fingerprint and a keypad code on slot 1 captured in a Code Pro's own log [^codepro] |
| 3-999      | User codes, RFID tags, fingerprints | User codes, RFID tags, fingerprints | Manuals. Slots 3-4 verified via `attrid 0x0100` events                                                                     |

"Every other model" means Touch Pro, Touch, Code, Indoor, EasyCodeTouch and EasyFingerTouch. On several of them key tags may use 000-999, see the quotes; a tag on slot 1 or 2 reports that slot, and gets a sensor here once you name it. The model string cannot pick the right column, since a Code Pro has reported itself as NimlyTwist ([#5](https://github.com/fredrik-lindseth/onesti-lock/issues/5)), so the integration leaves the choice to the user.

The vendor's 2021 Zigbee spec documents Set PIN Code and Clear PIN Code with `user id 1-50`. Read literally, slot 0 is not writable over Zigbee and slots 1 and 2 are, on the firmware of that time.[^spec] Nobody has tried either on a lock.

What the manuals say, with dates and source URLs in [manuals/README.md](manuals/README.md):

- [Touch Pro manual](https://nimly.se/wp-content/uploads/2024/09/EN-Touch-Pro-Installation-Manual-150324.pdf) (dated 15.03.2024): "User slot 000 is reserved for your first master code", "User slot 001 and 002 are reservered for more master codes", "User slot 003 to 999 are reservered user codes". The master finger is 000 with 001-002 for more master fingers, user fingers are 003-199, key tags 003-999. "Master codes cannot be deleted, only overwritten to new master codes."
- [Code installation guide](https://nimly.se/wp-content/uploads/2023/11/EN-Code-Installation-Guide-130922.pdf) (dated 13.09.2022): "User slot 000, 001 and 002 are reserved for the master code(s)", user codes from 003, "Key tags can be added to user slots 000 to 999."
- [Code installation manual for new firmware](https://nimly.se/wp-content/uploads/2025/09/NO-Code-Installation-Manual-new-firmware-150925.pdf) (Norwegian, dated 15.09.2025): "Brukerplassering 000 er reservert første masterkode. Fabrikkode er 123", "Brukerplassering 001 og 002 er reservert for flere masterkoder", "Brukerplassering 003 til 999 er reservert brukerkoder", "Brukerplassering 000 til 999 er reservert adgangsbrikker". Codes hold up to 8 digits, at least 6 recommended for a master code and 4 for a user code, and connecting the Connect App requires a six-digit master code. The PDF has no text layer; the quotes are OCR read against the rendered pages.
- [Code Pro product guide](https://nimly.se/wp-content/uploads/2026/04/EN-Code-Pro-Product-Guide-120126.pdf) (dated 12.01.2026): "000 Master codes, 001-999 user codes", "User codes can be added to user slot 001 to 999", "Master codes can not be removed, only overwritten." The master code unlocks by default, but the Code Pro can be set to use it for programming only.
- Touch installation manual (dated 15.09.2025): "User slot 000 is reserved for your first master code", "User slot 001 and 002 are reservered for more master codes", "User slot 003 to 999 are reservered user codes". Key tags are 003-999 as well.
- Indoor installation guide (dated 05.10.2022): "Create master code – used for access and programming", "User slot 000, 001 and 002 are reserved for the master code(s)", "User codes can be added to user slots from 003 to 999", "Key tags can be added to user slots 000 to 999."
- EasyCodeTouch manual (Norwegian, undated): "Masterkodene legges inn på tallene 000 - 001 og 002", "Brukerkodene legges på brukernummer mellom 003-999", key tags on "individuelle tall mellom 000-999", and "Masterkodene kan IKKE slettes, men kun endres til nye masterkoder."
- EasyFingerTouch manual (Norwegian, undated): codes and key tags as on the EasyCodeTouch, plus fingerprints in a series of their own, "alle fingeravtrykk legges inn på tallene 000 til 199", with master fingers on "000 – 001 – 002" and user fingers on 003-199.

#### Fingerprints have their own numbering

The EasyFingerTouch and Touch Pro manuals put fingerprints on 000-199, next to the 000-999 range for codes. Fingerprint 5 and code 5 can therefore be two different credentials sharing the number 5.

Events still tell them apart: `attrid 0x0100` carries a source byte next to the slot, and the `onesti_lock_activity` event includes both. Names do not. The integration stores one name per slot number, so a code and a fingerprint on the same number share that name.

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

- PIN codes survive re-pairing. A code set via ZHA on slot 4 still worked after the lock was removed from ZHA and paired with the vendor's Connect Gateway hub. The codes are stored on the lock. (Tested 2026-03-30.)
- RFID uses the same slot numbering as ZCL. A tag on slot 1 reported `user_slot=1` in `attrid 0x0100`. (Tested 2026-03-30.)
- Fingerprint uses the same slot numbering as ZCL. A fingerprint's slot was reported correctly in `attrid 0x0100`. (Tested 2026-03-30.)

## Unknown (not yet verified)

Is BLE slot 800 the same as Zigbee slot 3? One hypothesis is that BLE slots 800-899 and ZCL slots 3+ point to the same storage with different offsets. They may just as well be separate storage areas in the firmware.

Which slot does the gateway pick when the cloud API receives a new PIN? We do not know, or whether it takes BLE numbering into account.

How do the BLE ranges for fingerprints and tags map to the keypad's? The BLE app sends `FingerprintScan`/`FingerprintClear` (0x57/0x58) with slots 150-199 and `ScanRfidCode`/`RfidCodeClear` (0x56/0x55) with slots 900-999 (`docs/nimly-ble-app/ble-protocol.md`), while the Touch Pro manual gives fingerprints 003-199. Every BLE slot number on this page is what the app sends, not what a lock was seen to do with it: the BLE library has never exchanged a byte with a lock, and nobody has mapped one numbering onto the other.[^adv] A delete on the wrong slot is one-way (a fingerprint only comes back with the person and the finger at the lock), which is why the BLE CLI refuses clears without an explicit flag.

## Current implementation

```python
# const.py
MAX_SLOTS = 1000          # ZCL slots 0-999 (per manual)
SLOT_FIRST_USER = 3       # Default for the reserved_slots option
CONF_RESERVED_SLOTS = "reserved_slots"
RESERVED_SLOTS_MIN = 1    # Slot 0 stays protected whatever is stored
RESERVED_SLOTS_MAX = 3
```

- Reserved slots setting: per lock, 1-3 with default 3. `pin_rules.first_user_slot()` clamps it, so slot 0 is never written even if the stored value is wrong.
- Write and clear floor: the coordinator refuses `set_pin`, `clear_pin` and `clear_slot` below the setting, whoever calls it. The services and the options flow check it first.
- Naming: every slot 0-999 can be named. Names are stored in Home Assistant only. An empty name, through `set_name` or the options flow, removes it. `clear_slot` removes the name with the PIN, but not on a reserved slot. **Forget a slot** in the options flow removes the name and the PIN status of any slot from Home Assistant, and leaves the lock alone.
- `set_pin` ceiling: when the lock has reported `NumberOfPINUsersSupported` (50 on both NimlyPRO and NimlyCodePRO[^fifty]), slots at or above it are rejected. Until then, and on a variant without the attribute, 999 is the ceiling. **Set PIN code** in the options flow takes the same range as the action, and says so when the lock has reported no limit. When the read happens is in [technical.md](technical.md#lock-capabilities). Whether slots >= 50 work on real hardware is unverified.
- Sensors: every slot with a name or a known PIN has one, whatever the setting. A keypad unlock is enough to know, on slot 0 too, see [technical.md](technical.md#what-an-unlock-says-about-a-slot). For the sensors, see the [user guide](user-guide.md#slot-sensors).
- Event decoding: bytes 0-1 of `attrid 0x0100` give the slot number, always in ZCL numbering however the credential was enrolled. What slot 0 means there is in [technical.md](technical.md#how-user-identification-works).

## Verification plan

1. BLE/Zigbee cross-test: set a PIN via BLE on slot 800, unlock, and check whether `attrid 0x0100` reports slot 3 or slot 800.
2. Cloud/Zigbee cross-test: set a PIN via the Nimly Connect app, unlock, and check which slot `attrid 0x0100` reports.
3. Slot 1-2 test: try `set_pin_code` on slots 1 and 2 via ZCL on each model.
4. Outside locking with slot 0: lock from the outside (palm on the keypad, or `#`) and capture `attrid 0x0100`. If it reports `0x02010000` (slot 0, lock, keypad), the integration shows it as the master user locking, and the slot 0 attribution must be narrowed to unlock. Nobody has run this check on a real lock, so locking from the keypad does not count as a sign that the slot has a code.
5. Capacity test: set PINs on slot 3 and slot 800 via ZCL. Are both valid?

[^code2025]: The 2025 Code manual, quoted below, is the first vendor document to state the split as a rule instead of leaving it to be read off a programming example, and it confirms three reserved slots for a Code on that firmware. What a new-firmware Code Pro does with slots 1 and 2 has no document behind it, see [hardware-generations.md](hardware-generations.md#what-the-2025-code-manual-says-about-slots).

[^codepro]: A zigpy debug log from a NimlyCodePRO on firmware 4.8.02 ([zha-device-handlers#5235](https://github.com/zigpy/zha-device-handlers/issues/5235)) reports `0x03010001`, a fingerprint on slot 1 locking the door, and `0x02020001`, a keypad code on slot 1 unlocking it, eight seconds apart. The frames are in [zigbee-captures.md](zigbee-protocol/zigbee-captures.md#nimlycodepro-firmware-4802-zha-august-2026). The log cannot tell whether that is one person on one slot or two credentials sharing the number 1, and it says nothing about `set_pin_code` accepting slot 1.

[^spec]: Read in [elife-module-spec.md](zigbee-protocol/elife-module-spec.md#door-lock-0x0101).

[^fifty]: Read from Fredrik's NimlyPRO, and from a NimlyCodePRO interview posted in [Z2M#31385](https://github.com/Koenkk/zigbee2mqtt/issues/31385).

[^adv]: No advertisement has been captured from Fredrik's lock either. What has been measured is in [technical.md](technical.md#reaching-the-lock-over-bluetooth).
