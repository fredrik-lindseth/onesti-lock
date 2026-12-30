# User guide

[Norsk](user-guide.nb.md)

Installing, setting up and the menu under Configure are in the [README](../README.md). This page is about what you have afterwards.

Automations trigger on the [`onesti_lock_activity` event](#the-onesti_lock_activity-event). Close the door before you set or clear a PIN: a sleeping lock is woken with a lock command, which throws the bolt. The rest of what can surprise you is under [Limitations](#limitations).

## Entities

ZHA owns the lock itself: the lock entity, the battery, and whatever sensors ZHA's quirk adds, named `sensor.onesti_products_as_*`. This integration adds a device of its own, named after the model and the last four characters of the address. On Home Assistant 2026.8 and newer it is shown under ZHA's device for the same lock.

Each lock gets one activity sensor, three diagnostic sensors that are off by default, and a sensor for every slot with a name or a known PIN.

### Slot sensors

A slot has a sensor as long as Home Assistant has a name for it or knows of a PIN on it, whatever its number, master slots included. A new lock has none. The sensor comes when you name the slot, set a PIN, or someone unlocks with the slot's code, and goes when there is neither a name nor a known PIN. It shows the name, or "Slot 5" for a slot with a PIN and no name. The attributes are `slot_id`, `pin_status` and `has_pin`:

| `pin_status` | `has_pin` | Meaning                                                      |
| ------------ | --------- | ------------------------------------------------------------ |
| `set`        | `true`    | The code was set from Home Assistant                         |
| `used`       | `true`    | The code has opened the door                                 |
| `cleared`    | `false`   | The code was cleared from Home Assistant                     |
| `unknown`    | `null`    | Home Assistant does not know. The slot may well have a code  |

`used` is usually a code set on the lock or in an app. A code set from Home Assistant gets it too if you forget or clear its slot and the code opens the door afterwards.

`has_pin` is only `false` after a clear from here, so a template that asks whether a slot has a code should test for `true` or use `pin_status`.

If you empty a slot and fill it again later, older Home Assistant releases have forgotten the name, area and entity ID you gave the sensor.[^registry]

A code added on the lock or in an app gets a sensor the first time it opens the door, and the same goes for a master code. A tag or a finger does not, since it says nothing about a PIN: name its slot under **Configure → Name a user slot**. If you do not know the number, use it once and read `user_slot` on the activity sensor. The integration does not go looking for these slots: the lock sleeps and runs on batteries, and finding them would mean asking it about up to a thousand slots over Zigbee, one request each. A lock that does not answer is woken with a lock command, which locks an unlocked door.

To get rid of a slot sensor without touching the lock, use **Configure → Forget a slot**. It removes the name and the PIN status here, and a code in the slot still opens the door. The sensor comes back if that code is used again. A master slot with a known code can only be removed this way, since master codes are never cleared from here. One with only a name also loses its sensor when you empty the name.

### Activity sensor

It reads like "Kari unlocked with code", and the last activity survives a restart. The attributes are `user_slot`, `user_name`, `action` and `source`, with the same values as in [the event](#the-onesti_lock_activity-event), and `timestamp`, when the event arrived (UTC, ISO 8601). The text follows the server language, while `action` and `source` do not, so use those in automations. The entity ID is made from the server language when the entity is created: a lock set up on a Norwegian server gets `sensor.*_siste_aktivitet` and keeps it.

A lock the integration reads as system-initiated does not change the sensor, so "Kari unlocked with code" stays after the door relocks. Locking from a dashboard does change it, to "Locked via Zigbee", except [right after a wake](#limitations).

NimlyCodePRO reports Zigbee commands, auto-relock and the interior keypad with one source code. There `source` is `unattributed`, the sensor reads plain "Locked" or "Unlocked", and an unattributed lock with no user is treated as auto-relock. On other models the reading of `auto` is not settled either: it is taken to mean the lock relocking itself, but may mean no more than that there was no user.[^auto]

The sensor goes unavailable while ZHA is not running, since no lock event can reach Home Assistant then. A sleeping lock keeps it as it is. The slot sensors show what Home Assistant has stored, and stay available either way.

### Diagnostic sensors

PIN slots, shortest PIN code and longest PIN code are what the lock says about itself. They are the same for every lock of a model and only matter when a code is refused, so they are off until you turn them on under the device. They show a value once the lock has been awake and answered. Up to 1.4.0 the same numbers were attributes on the activity sensor.

## Data updates

The integration never polls. The lock sends a report for every lock and unlock, and the sensor and the event change as soon as it arrives. Being used wakes the lock, so sleep does not delay events. It does get in the way of commands, since Home Assistant only reaches the lock while its radio is awake.

The PIN capacity and allowed code length are read once, the first time the lock is awake after setup, and kept across restarts.

## Managing access

The menu is described in the [README](../README.md#managing-access). Which slots are master on which model, and where the manuals put fingerprints and key tags, is in [slot-numbering.md](slot-numbering.md).

The allowed PIN length comes from the lock. Until it has reported one, 4-8 digits is the rule, and no code shorter than 4 digits is accepted whatever the lock says. If the lock refuses a code, as a duplicate of another slot's or because its memory is full, Home Assistant says so. Which answers the lock actually sends has not been checked on a real lock, so try a new code on the keypad even when the slot shows as set.

When someone unlocks with the master code, fingerprint or tag on slot 0, the sensor and the event use the name you gave slot 0, or "Master" without one.

### From services

```yaml
action: onesti_lock.set_pin
data:
  slot: 3
  name: "Kari"
  code: "5478"
```

| Service                  | What it removes or sets              | Slots accepted         |
| ------------------------ | ------------------------------------ | ---------------------- |
| `onesti_lock.set_pin`    | Sets a PIN code and a name           | first user slot to N-1 |
| `onesti_lock.clear_pin`  | Removes the PIN code, keeps the name | first user slot to 999 |
| `onesti_lock.set_name`   | Sets the name, touches no code       | 0-999                  |
| `onesti_lock.clear_slot` | Removes the PIN code and the name    | first user slot to 999 |

Only administrators can use the actions. A script runs as the user who starts it, so it fails with "Unauthorized" when someone else does. An automation runs without a user and can always use them: to give others a button, let it press an `input_button` helper and have an automation trigger on that. Every user who may control entities can then set the automation off, by the button or with `automation.trigger`, and gets the action with the slot and code written in it. Users in the read-only group cannot.

N is the number of PIN users the lock reports. NimlyPRO and NimlyCodePRO report 50[^fifty], so the highest slot `set_pin` takes there is 49; until the lock has reported, the ceiling is 999. `clear_pin` and `clear_slot` go to 999 so a slot filled before the limit was known can still be emptied.

A mistake in the call itself (slot out of range, PIN of the wrong length, a lock that is not set up) gives an error where the call was made and nothing in the log. A lock that is unreachable or refuses the write gives an error with the reason, in the log as well.

Calling `set_pin` as an action puts the code in the recorder database and in the trace of the automation or script that made the call. The Configure menu does not; see [PIN codes in logs, diagnostics and the recorder](debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics).

### Where names are stored

Names and PIN status live in Home Assistant, in the config entry under `.storage`, never on the lock. They survive updates and restarts and are in Home Assistant backups. [Removing the integration](#removing-the-integration) deletes them, while the codes stay on the lock.

### RFID and fingerprint

Tags and fingerprints are enrolled on the lock itself, with the master code and the keypad sequences in your lock's manual. Then name the slot here, so events show "Fredrik" instead of "Slot 3".

### The door code in plain text

The lock has a standard Zigbee sensor that shows the last PIN code used. It comes from ZHA and is off until an administrator turns it on. While it is on, everyone who is logged in to Home Assistant can read the code, and it is stored in the history. The repair issue "Your door code is shown in plain text" then appears under Settings → System → Repairs, and goes away when the sensor is turned off, without a restart. The integration only looks at whether the sensor is on, never at the code.

An administrator can open the issue and choose:

- **Turn off the sensor**. You do not need it to see who unlocked the door, since the activity sensor shows that. You can also tick **Delete the sensor's history**. It is not ticked for you, covers only this sensor and cannot be undone.
- **Ignore**, if you want the sensor. The warning stays away after a restart, but comes back if the sensor is turned off and on again.

Deleting the history does not remove every copy. The last code can stay in Home Assistant's own files for up to seven days, and in ZHA's database and your backups for longer.[^copies] If someone else may have seen a code, change it on the lock.

## Notifications

Turned on under **Configure → Notifications**, see the [README](../README.md#notifications). The title is the name of the lock and the message is the activity sensor's sentence, "Kari unlocked with code". It is sent even if you have turned the sensor off.[^untried]

**Send to** lists what Home Assistant has when you open the form. From Home Assistant 2026.5 a phone is listed by its name, before that as `notify.mobile_app_<name>`.[^phone] `notify.persistent_notification` is the notification list inside Home Assistant. Some channels take no title, and get "Front door: Kari unlocked with code" as the message.

| Notify about                         | What is sent                                                                          |
| ------------------------------------ | ------------------------------------------------------------------------------------- |
| Unlocking with a code, tag or finger | Unlocking the lock ties to a slot, master slots included                              |
| All unlocking                        | The same, and unlocking without a slot, such as from Home Assistant                   |
| All unlocking and locking            | The same, and locking, except when the lock locks itself or this integration wakes it |

An unlock the lock reports as automatic is sent on the last two, although the activity sensor does not show it. Locking a NimlyCodePRO from Home Assistant is never sent, since the lock reports it the same way as locking itself. We do not know what the lock reports when someone turns the thumb-turn on the inside. If you get a message every time someone leaves the house, choose the first one.

Only a report from the lock sends anything. Restarting Home Assistant, reloading the integration or ZHA and "Reconfigure device" in ZHA do not.[^reconfigure] On Home Assistant before 2026.2, a message about something that already happened is possible in theory.[^read] The same person unlocking twice gives two messages, and two messages close together can arrive in either order.

Under **Only for these users** you can choose who to be told about, for example only your child. Left empty, it is everyone. With someone chosen, nothing is sent about an unlock without a slot, since we do not know who that was. The choice is of the slot: give it to someone else, and you are told about them.

If a channel you chose is gone, the repair issue "A notification channel is missing" names it, and the other channels still get theirs. The issue goes away when the channel is back. A channel that is gone when you open the form is not selected there, so saving removes it. A message that cannot be sent, because the channel is gone or fails, is lost. The log gets one warning per channel, and no new one until it has worked.

While Home Assistant starts, not every channel is ready. A message to one that is not waits until Home Assistant has started, and then says when it happened: "Kari unlocked with code at 14:32". The channels that are ready get it at once. This only works from the moment the integration listens to the lock. What happens at the door before that is not sent.

Some notify actions hide their own errors, and then nothing here can tell.[^silent]

## Multiple locks

There is one entry per lock. With the first set up, the next is offered under **Discovered** as soon as it is paired with ZHA, and **Add Integration** still works by hand. Both show the model and the IEEE address, which ZHA has on the lock's device page under Zigbee info as `00:0d:6f:00:11:22:33:44`. A lock you press Ignore on is not offered again. Rename the devices to whatever the doors are called.

A replaced Connect Module is not a new lock. Pair it with ZHA, then use **Reconfigure** on the existing entry and pick it: names, PIN status and sensors stay as they are. An open Configure dialog ends when you do, and a PIN command that is still waiting is not sent. If a command had already gone to the old module, try the code on the keypad, since the result is not stored. Do not confirm the Discovered card the pairing put on screen, which would be a second entry for the same door. Remove the old module from ZHA afterwards, or it keeps turning up as a discovered lock.

The services take a `device_id`, and the UI shows a lock picker for it. On Home Assistant 2026.8 and newer, pick this integration's device, not ZHA's device for the same lock. Scripts can pass `ieee` instead, upper or lower case. With more than one lock and neither given, the call fails with a `multiple_locks` error listing the addresses. A lock that is disabled or not running counts too.

Events carry `ieee`, which is how an automation tells the locks apart. Event data is matched exactly, so copy the address as ZHA shows it, in lower case:

```yaml
triggers:
  - trigger: event
    event_type: onesti_lock_activity
    event_data:
      ieee: "00:0d:6f:00:11:22:33:44"
      action: unlock
```

## The `onesti_lock_activity` event

Every operation the lock reports fires `onesti_lock_activity`, also auto-lock and the integration's own wake, which the activity sensor leaves out. The payload:

| Key         | Value                                                                                  |
| ----------- | -------------------------------------------------------------------------------------- |
| `ieee`      | The lock's IEEE address as stored in the config entry                                  |
| `user_slot` | Slot number, `0` for the master code, tag or finger, `null` when no user was involved  |
| `user_name` | The slot's name, `null` exactly when `user_slot` is `null`                             |
| `action`    | `lock`, `unlock` or `unknown`                                                          |
| `source`    | `zigbee`, `keypad`, `fingerprint`, `rfid`, `unattributed`, `auto` or `unknown`         |

An unnamed slot gives "Master" for slot 0 and "Slot N" for any other, in the server language, so a template cannot tell an unnamed slot from a named one by testing `user_name`. Test `user_slot` against `null` to know whether a user was involved. How the slot and the source are read is in [technical.md](technical.md#how-user-identification-works).

## Automation examples

Notify on every unlock by a person, whichever lock it was. With more than one lock, add `ieee` to `event_data`, see [Multiple locks](#multiple-locks).

```yaml
automation:
  - alias: "Notify when someone unlocks the front door"
    triggers:
      - trigger: event
        event_type: onesti_lock_activity
        event_data:
          action: unlock
    conditions:
      - condition: template
        value_template: "{{ trigger.event.data.user_slot is not none }}"
    actions:
      - action: notify.notify
        data:
          title: "Door unlocked"
          message: >
            {{ trigger.event.data.user_name }}
            unlocked via {{ trigger.event.data.source }}
```

For "Kari unlocked with code" on your phone you need no automation, see [Notifications](#notifications). Two [blueprints](../README.md#blueprints) send the same message and are a start if you want to change it: Phone notification to one phone you pick from a list, Unlock notification to any notify service, such as a group of phones.

Give each child a slot with their own code or tag and trigger on the name, for a message when one of them comes home on a weekday afternoon:

```yaml
triggers:
  - trigger: event
    event_type: onesti_lock_activity
    event_data:
      user_name: "Emma"
      action: unlock
conditions:
  - condition: time
    after: "13:00"
    before: "18:00"
    weekday: [mon, tue, wed, thu, fri]
actions:
  - action: notify.mobile_app_your_phone
    data:
      message: "Emma is home"
```

A code for the plumber: an automation calls `onesti_lock.set_pin` on a spare slot the morning the job starts and `onesti_lock.clear_pin` when it ends, and the events show when the plumber came and went. Setting a code can physically lock an unlocked door, and the code ends up in the recorder and the automation trace.

The activity sensor's history and the logbook list what the sensor has shown, with name and method, so you can look back at who came in last Tuesday.

## Languages

English, Norwegian (bokmål), Swedish and Danish. Sensor states, entity names, the menu under Configure and service errors follow the Home Assistant server language (Settings > System > General), not each user's frontend language. Reload the integration after upgrading or after changing the server language.

## Limitations

1. **Zigbee2MQTT is not supported.** Z2M has a converter of its own for these locks, without named users, readable activity or a menu for PIN codes. A comparison is in [technical.md](technical.md#comparison-with-zigbee2mqtt). If you want to stay on Z2M, stay with the converter.

2. **Sleepy device.** Commands may time out on the first attempt. The integration then wakes the lock with a **lock command** and retries. If the door is unlocked when you set or clear a PIN, it locks. If the door is standing open, the bolt is driven out into the air. Close the door before managing PIN codes, or wake the lock yourself first by turning the thumb-turn. Put a mains-powered Zigbee router right next to the door as well, since the metal casing works like a Faraday cage; [Signal issues](debugging.md#signal-issues) has the numbers.

3. **Events may stop after a battery change.** Try "Reconfigure" in ZHA after waking the lock with a code; if that fails, remove and re-pair the lock. Details in [debugging.md](debugging.md#after-battery-change).

4. **RFID and fingerprint enrollment** only works from the keypad or the BLE app, not over Zigbee.

5. **Slot state drift.** "View user slots" and the slot sensors show what Home Assistant knows, not what is on the lock. A code set on the keypad or in another app shows up when it has opened the door. A code that is deleted there is not noticed: the slot stays `set` or `used` until you clear or forget it here. A code that is changed there is not noticed either. **Set PIN code** asks before it replaces something Home Assistant knows of, so a code nobody has used yet is replaced without a question. A slot can also turn `used` right after you cleared it. Then the code was used after the clear and still works, or the report of an earlier unlock came late. Try the code on the keypad to find out, and clear it again if it works.[^replay]

6. **No OTA firmware updates over Zigbee.** The module can ask for them, but no firmware image for it exists in the community zigbee-OTA index, so ZHA has nothing to offer.[^ota]

7. **ZHA internals.** ZHA has no public API for what this integration reads, so a Home Assistant update can break it. A repair issue titled "Lock events are not being received" then appears under Settings → System → Repairs. PIN codes may still work, but the activity sensor and the event go quiet. Open an issue with your Home Assistant version. A plain restart of ZHA is no problem: the integration reconnects by itself.

8. **Dashboard locks right after a wake.** A lock from a dashboard within 30 seconds of the integration waking the lock looks the same as the wake itself, so the activity sensor does not show it. The event still fires. The 30 seconds is a chosen window, not one measured on a lock.

9. **Going back to 1.4.0 or older duplicates the entities.** 1.5.0 changed what the device and the entities are registered under, and an older version registers them all again: two devices, two of every sensor, and your entity ids on the half that is no longer updated.[^keys] Upgrading again removes the duplicates and puts the entity ids back. Do not delete the entry, which would cost you the slot names and the PIN status.

10. **Going back to an older version is untested in general.** The 1.0.0 to 1.3.0 releases should install the same way as later ones, but nobody has tried.[^zip] If a downgrade leaves Home Assistant without the integration, delete `config/custom_components/onesti_lock`, install the version you want again and restart. Releases before 1.0.0 are the old `nimly_pro` integration and are no rollback target.

## Removing the integration

Remove each lock's entry, then the integration itself:

1. Clear any PIN codes that should stop working, with **Clear PIN code** under Configure or the `onesti_lock.clear_slot` action. The codes live on the lock, and removing the integration leaves them there, still opening the door.
2. Go to **Settings → Devices & Services → Onesti Lock**, open the ⋮ menu on each lock's entry and pick **Delete**. This removes the Onesti Lock device and its sensors, and deletes the slot names and PIN status stored in Home Assistant.
3. On Home Assistant 2026.11 or newer, go to **Settings → Marketplace**, open Onesti Lock, pick **Uninstall** from the ⋮ menu, and restart Home Assistant when it asks. On older releases, open Onesti Lock in HACS, pick **Remove** from the ⋮ menu and restart. With a manual install, delete `config/custom_components/onesti_lock` and restart.

ZHA's device and its lock entity are not touched, so you can still lock and unlock from Home Assistant. Imported blueprints and automations that use them stay until you delete them yourself.

[^registry]: Home Assistant 2025.6.0 loses them, 2026.12.4 brings them back.

[^auto]: In one NimlyPRO session after a re-pairing on 2026-09-19, every Zigbee command came back with that source, an unlock included. That is six reports from one lock, and captures from March point the other way. Both are in [upstream-status.md](upstream-status.md#findings-from-our-own-hardware-that-do-not-go-upstream-yet).

[^copies]: Read in the source of Home Assistant 2025.6.0 and 2026.12.4, not tried. `.storage/core.restore_state` keeps the last state of an entity that is gone for seven days. `recorder.purge_entities`, which deletes the history, touches neither that file, zigpy's `zigbee.db` nor backups.

[^untried]: The built-in notification is tested against a simulated lock only. What has been tried on a real one, a NimlyPRO on 2026-12-29, is the Phone notification blueprint, which reached an iPhone.

[^phone]: `mobile_app/notify.py` in Home Assistant has no notify entity in 2026.4.4 and has one in 2026.5.0. Read 2026-12-29.

[^reconfigure]: "Reconfigure device" was tried on a NimlyPRO on 2026-12-29: no false event, and the events after it arrived. The rest is tested against a simulated lock.

[^read]: With the zigpy those releases have (tested on 0.80.1), an answer to a read of the attribute the lock reports events in looks like a new event. On 2.5.2 it does not. This integration never reads the attribute. Whether ZHA does on those releases is not known.

[^replay]: On Home Assistant 2025.6 to 2026.1 there is a third possibility: something else in Home Assistant read the lock's last event, and the answer looks like a new unlock.[^read]

[^silent]: The old `notify.mobile_app_*` actions log most errors themselves instead of passing them on. Read in Home Assistant 2025.6.0 and 2026.12.4.

[^fifty]: The NimlyPRO is the maintainer's own, the NimlyCodePRO is an interview posted in [Z2M#31385](https://github.com/Koenkk/zigbee2mqtt/issues/31385).

[^ota]: Checked 2026-09-19. What the module asks for is in [debugging.md](debugging.md#tips-for-stable-operation).

[^keys]: 1.5.0 moved the device and the entities off the lock's Zigbee address and onto the config entry, so that they survive a new Connect Module. An older version looks for the old key, does not find it, and registers everything again. How the keys are moved is in [technical.md](technical.md#devices).

[^zip]: From 1.4.0 on, the Marketplace (HACS before Home Assistant 2026.11) installs the ZIP attached to the release instead of the tag's source tree. The ZIPs on the 1.0.0 to 1.3.0 releases hold the same flat layout, so picking one there should land the right files.
