# Changelog

All notable changes to Onesti Lock. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Action required

- **Empty slots no longer have a sensor, so change dashboards and automations that use one.** Up to 1.6.0 ten slots had a sensor whether you used them or not, and the empty ones read "Vacant". The upgrade removes those. A card that shows an empty slot says the entity is missing, and an automation that waits for "Vacant" never starts. The sensors of slots with a name or a PIN stay, with the entity ids, names and areas you gave them. Name an empty slot, or set a PIN on it, and its sensor comes back.
- **Check templates that use `has_pin` on a slot sensor.** It is now `null`, not `false`, when Home Assistant does not know whether the slot has a code, and it is `true` when a code set at the lock has been used. `false` only means that the code was cleared from Home Assistant. A template that compares with `false` should use the new `pin_status` attribute instead. The old `false` could also mean never set or not known, so every slot that had it starts as unknown after the upgrade.
- **Say which lock an action is for if you have more than one, also when only one of them is enabled.** A disabled lock now counts, so a call to `set_pin`, `clear_pin`, `set_name` or `clear_slot` without `device_id` or `ieee` is refused where it used to go to the enabled one.

### Features

- **A code set at the lock shows up when it is used.** The first time someone unlocks with a code Home Assistant did not set, its slot gets a sensor and is listed as used on the lock. That goes for the master code too. Nothing is sent to the lock. Tags and fingerprints still need a name to show up, and a code deleted at the lock is not noticed. (#10) <!--short-->
- **"No PIN" is only said when it is known.** A named slot whose code was set at the lock used to read "no PIN". It now says that the status is unknown, until the code is used. Slot sensors have a new attribute, `pin_status`, with `set`, `used`, `cleared` or `unknown`. (#10) <!--short-->
- **Clear PIN code reaches codes set at the lock.** The list now has the slots that are in use and the named ones where Home Assistant does not know, each with what it knows. (#10) <!--short-->
- **Set PIN code reaches every user slot.** You now type the slot number instead of picking one of ten, up to the number of slots the lock says it has. Until it has said so, the field takes numbers up to 999, and the form says that the lock may refuse a high one. The form lists the slots in that range that Home Assistant knows of. (#10) <!--short-->
- **Set PIN code asks before it replaces something.** You see what the slot holds before a new code goes to a slot with a code, a slot with a name where Home Assistant does not know, or a slot with another name. A code set at the lock or in an app that nobody has used yet cannot be seen, and is replaced without a question. <!--short-->
- **A dialog does not act on a slot that has changed.** If the slot may have got another user or another code from Home Assistant while Set PIN code, Clear PIN code or Forget a slot is open, or while the command waits for the lock, nothing is done and the form says so. That goes for a new user with the same name too. Two things do not stop it: Set PIN code goes on when the slot has been emptied, and Clear PIN code and Forget a slot go on when the code in the slot has only been used. A change made at the lock cannot be seen. A command that waits also follows a changed number of master slots and the limits the lock reports meanwhile. <!--short-->
- **Forget a slot.** A new choice under Configure removes a slot's name, PIN status and sensor from Home Assistant, master slots included. It sends nothing to the lock, so a code in the slot still opens the door. To take away someone's access, clear the code first. <!--short-->
- **Only the slots you use have a sensor.** A slot gets one when you give it a name or a PIN, whatever its number, and loses it when both are gone. View user slots lists the master slots and the slots with a name or a PIN, without the empty ones. (#10) <!--short-->
- **Choose who to be notified about.** The notification settings have a new field, Only for these users. Choose one or more slots, and you are only told when they are used. Left empty, you are told about everyone, as before. <!--short-->
- **Changing the number of reserved master slots takes effect at once.** It no longer reloads the integration, and it no longer adds or removes sensors.

### Bug fixes

- **A PIN no longer goes to the other door when one lock is unavailable.** With two locks set up and one of them not running, an action without `device_id` or `ieee` went to the one that was. It is now refused, and the error lists both. <!--short-->
- **The actions refuse a slot number that is not whole.** Slot 5.9 was read as slot 5, and `true` as slot 1.
- **A PIN command does not go to a lock you have removed or given a new Connect Module.** A command that waited for a sleeping lock was sent anyway, and the result was stored as if the new module had received it. Now it is not sent. If it had already gone to the old module, the result is not stored and the dialog says so. An open Configure dialog ends instead of going on with the new module. <!--short-->
- **A failed Clear PIN code is always told.** If the slot had left the list in the meantime, the dialog said that no slot had a PIN code, and not that the code may still open the door. <!--short-->
- **A Configure dialog says why when the lock stops running.** Going on in an open dialog gave "Unknown error".
- **A new Connect Module is asked how many codes it takes.** The highest slot and the PIN length of the old one were kept.
- **The forms under Configure only take whole numbers.** Through Home Assistant's API, 1.9 was read as 1, and so was `true`.

## [1.6.0] - 2026-12-29

### Action required

- **Import the unlock notification blueprint, "Onesti Lock: notify on unlock", again if you use it.** Updating the integration does not update imported blueprints. Import and overwrite it from [the Blueprints section](README.md#blueprints) of the README; your automations keep their settings.
- **Change automations that look for the old text of that blueprint.** After the new import the title is the name of the lock, not "Door lock: unlock", and the message is "Kari unlocked with code", not "Kari unlocked via keypad", in the language Home Assistant is set to.
- **Turn off your own unlock automation if you turn on the new notifications.** Otherwise you get every message twice. The same goes for automations made from the blueprints.
- **Scripts and dashboard buttons that call the lock's actions now need an administrator.** `set_pin`, `clear_pin`, `set_name` and `clear_slot` fail with "Unauthorized" when a user without administrator rights calls them, also through a script that user starts. Automations work as before. If someone else needs such a button, let it press an `input_button` helper and have an automation that triggers on the helper call the action. Every user who may control entities can then set that automation off, and gets the action with the slot and code written in it.

### Features

- **Get a message when someone unlocks the door.** "Kari unlocked with code" on your phone, with the name of the lock as the title and no automation to make. Choose who gets it, and whether locking counts too, under Configure, Notifications. It is off until you do. If a phone you chose disappears from Home Assistant, a repair issue says so. See [Notifications](README.md#notifications). <!--short-->
- **Every field in the forms has a help text.** It says what goes in the field and whether it is stored on the lock or in Home Assistant, in all four languages. <!--short-->
- **Slots outside the ten get a sensor when they have a name or a PIN.** Name slot 666, or a master slot, and its sensor appears at once; remove the name and the PIN and it goes away. View user slots lists them too. The lock is not asked which slots are in use: it sleeps and runs on batteries, and going through a thousand slots would be a thousand requests to it. A code set on the keypad or in an app therefore shows up once you name its slot; if you do not know the number, use the code once and read `user_slot` on the activity sensor. (#10) <!--short-->
- **Clearer texts.** Forms and error messages say Zigbee Home Automation (ZHA), not only ZHA, and the menu under Configure is now called "Onesti Lock: users and notifications".
- **A blueprint for phone notifications.** "Onesti Lock: notify a phone on unlock" sends "Kari unlocked with code" to a phone running the Home Assistant app. You pick the phone from a list, with no notify service to type. It is the one to start from if you want your own wording or conditions. Import it from [the Blueprints section](README.md#blueprints) of the README. Contributed by @csholmq. (#9) <!--short-->

### Security

- **You are warned when your door code is shown in plain text.** The lock has a standard Zigbee sensor for the last PIN code used, off by default. While it is on, everyone who is logged in to Home Assistant can read the code, and it is stored in the history. A repair issue now says so and lets an administrator turn the sensor off, and delete its history if you tick the box. Copies can remain in Home Assistant's files and in backups, so change the code on the lock if someone else may have seen it. See [the user guide](docs/user-guide.md#the-door-code-in-plain-text). <!--short-->
- **The four actions are for administrators only.** Up to 1.5.0, any signed-in user could set or clear PIN codes with them, read-only users included. ZHA has lock code actions of its own, which every user who may control the lock can still call. <!--short-->
- **SECURITY.md says what you trust when you install.** It covers what the integration can do to the lock, how PIN codes are handled, how to check both yourself, and where to report a vulnerability in private.

### Bug fixes

- **A slot with a PIN and no name is no longer called "Vacant".** Its code opens the door, so the sensor now reads "Slot 5", and Set PIN code and View user slots say it has a PIN. An automation that compares the sensor with "Vacant" no longer matches such a slot. <!--short-->
- **Lock events survive "Reconfigure device" in ZHA.** From Home Assistant 2026.7 that button replaces the lock inside ZHA, and the activity sensor and the `onesti_lock_activity` event went quiet afterwards, without a word, until a restart. The integration now follows the lock over. <!--short-->
- **An ignored repair issue stays ignored.** "Lock events are not being received" came back every time the integration was reloaded, even after you had chosen Ignore. <!--short-->
- **The unlock notification blueprint notifies every time.** The same person unlocking twice in a row gave one notification, and with "Unlock only" off you got "Unknown locked via unknown" when the sensor became unavailable. Import the blueprint again to get the fix. <!--short-->
- **Ready for Home Assistant 2026.12.** Reconfigure, which points the entry at a replaced Connect Module, reloaded the entry in a way Home Assistant warns about from 2026.10 and says stops working in 2026.12, so picking a new module could fail there. The reload now goes through the integration's own listener, and picking the module already in use on a working lock reloads nothing. <!--short-->
- **No more deprecation warnings about the device registry in the log on Home Assistant 2026.10 and later.** The integration read which config entries a device belongs to the old way, and removed a duplicate device left by a rollback through a call that now warns as well.

## [1.5.0] - 2026-09-20

### Action required

- **Do not roll back to 1.4.0 or older.** An older version registers the device and every sensor a second time, so you get duplicates and dashboards pointing at the dead half. Upgrading to 1.5.0 again cleans it up.
- **Change automations that read the lock's limits.** `num_pin_users`, `min_pin_length` and `max_pin_length` are no longer attributes on the activity sensor, and a template reading them gets nothing without saying so.

### Features

- **A second lock is discovered on its own.** Pair another Onesti lock with ZHA and it turns up under Discovered, with its model and address. The first lock still has to be added with Add Integration. <!--short-->
- **The device is named after the lock**, by model and the last four characters of its Zigbee address, so two locks of the same model are no longer both called Onesti Lock. Entity ids and names you have set are kept. <!--short-->
- **A replaced Connect Module keeps the setup.** Use Reconfigure on the entry and pick the new module: slot names, PIN status and sensors stay as they are. Before, a new module meant setting the lock up from scratch. <!--short-->
- **The activity sensor says when it is not being updated.** It goes unavailable while no lock event can reach Home Assistant, for instance when ZHA is down, instead of showing a stale event as if it were current. A sleeping lock changes nothing. <!--short-->
- **The four actions have icons** in the action picker, and so do the new sensors.
- **New integration icon**, a fingertip whose core is a keyhole. <!--short-->

### Bug fixes

- **"Could not reach the lock" now says how to wake it.** Turn the knob, or enter a valid code and #. Touching the keypad only lights it up, which is what the old message asked for. <!--short-->

### Breaking changes

- **The lock's PIN capacity and code length are sensors now.** `num_pin_users`, `min_pin_length` and `max_pin_length` are no longer attributes on the activity sensor. The three sensors are switched off at setup; turn them on under the device if you need them. <!--short-->

## [1.4.0] - 2026-09-19

### Action required

- **Import the blueprints again if you use them.** HACS does not update imported blueprints, and copies from 1.3.0 and earlier ignore some of their settings (see Bug fixes). Import and overwrite them from [the Blueprints section](README.md#blueprints) of the README. The new copies are in English, the notification texts included. Blueprints have no translation mechanism in Home Assistant, so the Norwegian texts are gone; edit your automation's message if you want them back.

### Features

- **Reserved slots are a setting.** How many slots from 0 up hold master codes differs per model: Touch Pro, PRO and Code reserve 000-002, Code Pro only 000. Set it per lock under Configure, Settings (1 to 3, default 3). Set PIN, Clear PIN and the services stay off the reserved slots, and the slot sensors start at the first user slot. (#6) <!--short-->
- **Every slot can be named**, master slots 0-2 included, so the activity sensor can say who used the master code. View user slots now lists the master rows too. (#6) <!--short-->
- **You are told when the lock refuses a code.** If the lock answers that it refused a PIN, Set PIN and `set_pin` fail with an error that says so, and says why when the lock gives a reason: another slot already uses the code, or the code memory is full. Before, a refusal was reported as the lock being unreachable, or not at all. Which answers Nimly locks send has not been checked on a real lock, so still try a new code on the keypad. <!--short-->
- **Pick the lock by device in services.** `set_pin`, `clear_pin`, `set_name` and `clear_slot` take a `device_id` with a device picker in the automation editor. `ieee` still works and now ignores case.
- **Repair issue when lock events cannot be received.** If a part of ZHA the integration depends on is missing, Settings, Repairs says so and names it. Before, activity just stopped arriving. A lock that is gone from ZHA, removed or moved to a new Connect Module, is not treated as an error: setup waits and retries until the lock is back. A ZHA that is still starting, for example with a slow Zigbee stick, is waited for the same way. <!--short-->
- **PIN length follows the lock.** Set PIN and `set_pin` check the code against the minimum and maximum length the lock reports, with 4-8 digits until it has reported.
- **Download diagnostics.** The integration page has a diagnostics download you can attach to a bug report. No PIN code is in it, and neither is the IEEE address: each slot is listed as named or unnamed, with whether it holds a code, next to the slot and length limits the lock reports.
- **The integration has an icon of its own.** Newer Home Assistant versions show it on the integration page and in the device list, in place of the default puzzle piece.

### Security

- **Setting a PIN from the UI no longer puts the code in the recorder database.** Every PIN command went through ZHA's `issue_zigbee_cluster_command` action, and Home Assistant records each action call with its data, so every code set since 1.0.0 was stored in clear text. Commands now go straight to the lock's Door Lock cluster. Calling the `onesti_lock.set_pin` action still records the code you passed it, because Home Assistant records that call too, and so does the trace of the automation or script that made it (see [Security](README.md#security)). Events already stored are removed when the recorder purges them, after 10 days unless you changed `purge_keep_days`. <!--short-->
- **Errors no longer put PIN codes in the log.** A failed PIN command could log the error from ZHA, which quotes the command, code included, and a failed service call passed that error on to the caller. Digit runs of four or more are now masked in everything the integration logs about a command, and services raise their own error instead. <!--short-->

### Bug fixes

- **Lock activity now works on Home Assistant 2025.6 through 2026.1.** On those releases the Zigbee library has no `on_event` hook, so the integration raised a repair issue at startup and no lock or unlock ever reached the activity sensor or the `onesti_lock_activity` event. It now listens through the older hook those releases do have, and the repair issue is left for a library with neither. Setting and clearing PIN codes was never affected. <!--short-->
- **Set PIN and Clear PIN in the UI no longer spin forever.** The dialog stayed on the progress spinner after the command finished, in every version since 1.0.1. It now moves on to a result, or back to the form with the error. <!--short-->
- **Closing the Set PIN dialog early no longer loses the change.** A code that had already reached the lock is now saved even if the dialog was closed while it waited.
- **Clear PIN code keeps the slot's name** and only lists slots that have a PIN. Use the `clear_slot` service to remove the name as well.
- **The master code shows up by name.** Unlocking with the master code showed "Unknown". It now shows the name you gave slot 0, or "Master". (#6) <!--short-->
- **Locks reporting an unexpected model string can be added.** A Connect Module can report a sibling model, such as a Code Pro that pairs as NimlyTwist, and setup said no devices were found. Any Onesti lock with a Door Lock cluster is now offered. (#5)
- **The last activity survives a restart.** The activity sensor was empty after every Home Assistant restart until the next lock event. Its `timestamp` attribute is now UTC with an offset instead of local time without one.
- **Setting a PIN no longer overwrites the last activity.** Waking a sleeping lock before a PIN write locks the door through ZHA, and the activity sensor showed that as "Locked via Zigbee". Locking from a dashboard still shows up.
- **Blueprints use their settings.** "Notify on unlock" ignored "only unlock" and the notify service you picked, and "connectivity alerts" ignored the number of minutes. Import them again to get the fix. <!--short-->
- **Lock events keep arriving after ZHA reloads.** A ZHA reload or re-pair left the integration listening to the old device, and activity stopped without a warning. It now reloads onto the new one.
- **Commands to a sleeping lock retry in more cases.** A failed delivery now wakes the lock and retries, like a timeout already did. Other Zigbee errors fail at once without moving the bolt.
- **The lock's slot and PIN limits are actually read.** They were only read at startup, when the lock is usually asleep. The read now repeats while the lock is awake until it answers, and the answer is kept.
- **A mistake in a service call is no longer logged as an error.** A slot out of range, a PIN of the wrong length or a lock that is not set up fails with a message where the call was made, without a traceback in the log. Errors from the lock itself still reach the log.

### Breaking changes

- **Home Assistant 2025.6 is the minimum.** HACS keeps older installations on 1.3.0. <!--short-->
- **`onesti_lock_activity` reports `user_slot: 0` for the master code.** Unlocking with the master code by keypad, fingerprint or RFID used to give `user_slot: none`, the same as auto-lock and remote locking. Those still give `none`. An automation that used `is none` to skip system events now also runs for the master code. To keep skipping it, change <!--short-->

  ```yaml
  condition: "{{ trigger.event.data.user_slot is not none }}"
  ```

  to

  ```yaml
  condition: "{{ trigger.event.data.user_slot not in [none, 0] }}"
  ```

- **Services need `device_id` or `ieee` when more than one lock is set up.** Without either, the call used to go to whichever lock came first. It is now refused, and the error lists the locks. <!--short-->
- **PIN codes shorter than 4 digits are refused**, whatever the lock reports.
- **Slot sensors follow the reserved-slots setting.** With the default of 3 nothing changes. With a lower setting the row moves down, for example to slots 1-10, and the sensors for slots that fall out of it are removed.
- **The `has_rfid` attribute on slot sensors is gone.** It was always false: no Zigbee report says whether a slot holds a card.

## [1.3.0] - 2026-08-23

### Action required

- **Reload the integration after upgrading.**

### Features

- **Four languages**: English, Norwegian, Swedish and Danish. Sensor states, entity names, options-flow labels and error messages follow the Home Assistant server language. Previously all of it was hard-coded Norwegian and the language setting had no effect. Adding a language is now one file: copy `translations/en.json`, translate, open a PR. (#5)

### Security

- **`last_pin_code` is removed.** Attribute 0x0101 is the PIN itself in plaintext, not an opaque credential id, and the activity sensor published it as a state attribute. Versions 1.1.0 through 1.2.0 wrote real door codes into the recorder, the logbook and any diagnostics dump. To clear codes already in your history, call `recorder.purge_entities` on the activity sensor. Identified by @supersej in zigpy/zha-device-handlers#4881.

### Bug fixes

- **Slot changes were not saved.** Only the first change after a restart reached disk; names and PIN status set after that were lost on the next restart. The integration handed Home Assistant the same dictionary it kept modifying, so HA saw no change and never wrote to storage.
- **A failed PIN removal showed the slot as empty.** Local state was cleared even when the command never reached the lock, so a code you thought you had deleted was still accepted by the door.
- **Nimly Code Pro reports source `0x05`** for Zigbee commands, auto-relock and the interior keypad alike, always with user 0. It decodes as `unattributed` instead of `unknown`, and auto-relock no longer overwrites who actually opened the door. Reported by @CrallH. (#5)
- **User slots above 255 were misattributed.** The slot is 16 bits wide; slot 300 used to decode as slot 44.
- **`set_pin` refuses slots the lock cannot hold.** Both lock models report 50 PIN users, and higher slots were most likely rejected by the lock while the interface reported success. Clearing and renaming stay permissive, so an existing slot can still be cleaned up.

### Breaking changes

- The `last_pin_code` state attribute is gone.
- Activity and slot sensor state texts changed, including on Norwegian installations. Automations matching on the text need updating. Prefer triggering on the `onesti_lock_activity` event, whose `action` and `source` fields stay in English.
- On Nimly Code Pro, locking remotely no longer updates the activity sensor. The lock sends an identical payload for remote locking and auto-relock, so the two cannot be told apart. The event still fires for both.
- `onesti_lock.set_pin` rejects slots above what the lock reports it can hold.

## [1.2.0] - 2026-06-27

### Features

- **Nimly Code Pro support**: adds the `NimlyCodePRO` Zigbee model id to the supported list. The Code Pro is the same Onesti hardware and firmware family as the Touch Pro, verified against a real device interview (manufacturer `Onesti Products AS`, DoorLock attributes `0x0100`/`0x0101`, 50 PIN user slots), just with physical buttons instead of a touch surface. Owners of the newer Connect module that reports as `NimlyCodePRO` can now add the lock. Previously the config flow returned "no devices found". (#4)

### Bug fixes

- Silenced ruff `SIM114` and `UP041` warnings so CI passes on the current ruff release.

### Documentation

- Added a troubleshooting section for re-pairing the lock after a Zigbee network change.
- Tidied release-notes formatting and fixed a few docstring references.

## [1.1.1] - 2026-04-24

### Bug fixes

- **PIN length min/max swapped**: v1.1.0 reported `min_pin_length=8, max_pin_length=4` because the ZCL attribute IDs `0x0017` and `0x0018` were mapped to the wrong names. Per zigpy: `0x0017` is MaxPINCodeLength, `0x0018` is MinPINCodeLength. Verified live against a NimlyPRO (50 users, min 4, max 8 digits).
- Renames `max_pin_users` to `num_pin_users` on the activity sensor to match what attribute 0x0012 actually represents (number of PIN user slots supported).

## [1.1.0] - 2026-04-24

### Features

- **`last_pin_code` on the activity sensor**: decodes attribute 0x0101 from the DoorLock cluster to show the actual PIN digits typed at the keypad. Supports both BCD (packed nibbles, seen on NimlyPRO) and ASCII (seen in Z2M PR #11332) encoding, auto-detected per message. Master codes are not leaked by the lock.
- **Lock capabilities**: reads standard ZCL attributes at setup and exposes `num_pin_users`, `min_pin_length`, `max_pin_length` as attributes on the activity sensor. The read runs in the background so a sleepy lock does not block setup.

### Known issue

- v1.1.0 swapped `min_pin_length` and `max_pin_length`. **Upgrade to v1.1.1** for the fix.

### Privacy note

- `last_pin_code` contains the actual digits used. HA's recorder persists sensor attributes, see the README for an example exclude block.

## [1.0.2] - 2026-04-07

### Bug fixes

- **Setup without ZHA explains itself.** With ZHA not configured, or the lock paired through Zigbee2MQTT, the config flow crashed. It now says that ZHA is required, and the README says so too.
- **The options flow** uses `self.config_entry` the way current Home Assistant expects.

## [1.0.1] - 2026-04-01

### Bug fixes

- **Config flow 500 error on HA 2025.1+**: `FlowResult` was removed from `homeassistant.data_entry_flow` in HA 2025.1, causing `ImportError` on config flow load. Replaced with `ConfigFlowResult` from `homeassistant.config_entries`.
- **KeyError when setting PIN on unused slots**: `set_pin`, `clear_pin`, and `set_slot_name` crashed if the slot didn't already exist in stored data. Now uses `setdefault` to create the slot on first use.

## [1.0.0] - 2026-03-30

A rewrite of the integration, now for every Onesti lock and not only the Nimly Touch Pro.

### Features

- **Activity sensor** that tells who locked or unlocked the door and how: keypad, fingerprint, RFID, Zigbee or auto-lock. Auto-lock does not overwrite the last person who used the door.
- **Slot sensors** with a name per user slot.
- **PIN management** from the options flow and from the `set_pin` and `clear_pin` services, with a progress spinner while the lock is reached.
- **Sleeping locks are woken.** A PIN command that times out wakes the lock and is retried once.
- **Norwegian translation.**

### Breaking changes

- **The domain is now `onesti_lock`** instead of `nimly_pro`.
- **User slots start at 3.** Slots 0-2 hold the master codes.

## [0.2.3] - 2026-01-22

### Changes

- Code cleanup, no functional changes.

## [0.2.2] - 2026-01-20

### Bug fixes

- Fix ZHA device access for Home Assistant 2024.x+
- Fix device detection for newer Home Assistant versions

## [0.2.0] - 2026-01-20

### Bug fixes

- Fix config flow import errors that caused "Invalid handler specified" error
- Fix ZHA gateway detection for newer Home Assistant versions
- Fix Zigbee cluster IDs (use integers instead of strings)

### Features

- Add strings.json for config flow UI translations
