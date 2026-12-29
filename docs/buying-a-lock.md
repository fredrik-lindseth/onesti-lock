# If you're buying a new lock

If you own a Nimly/Onesti lock, keep it. This integration is the most complete way to run it, fully local, and a cheap Zigbee door contact covers the one thing the lock cannot tell you, whether the door is open.

If you are choosing one: with this integration, these are as of September 2026 the only locks we know of that tell Home Assistant who used a code, a tag or a fingerprint, fully locally, on a Scandinavian door[^scandi]. The rest of the design speaks against them, see the next section. You need the lock, the Connect Module and a mains-powered Zigbee device near the door. You do not need the vendor's hub.

## What speaks against them

None of this is ZHA's doing:

- The firmware reports the last used PIN in plaintext on a Zigbee attribute, so a diagnostics dump or debug log contains real door codes.[^pin]
- The only wake mechanism that works is physically throwing the bolt. Setting a PIN can lock your door.
- A battery change can silently stop all event reporting until you re-pair.[^battery]
- Pairing takes keypad choreography and sometimes many attempts.
- The Zigbee module is a separate purchase and sometimes reports the wrong model string.
- No firmware updates over Zigbee[^ota], and no documentation of the event protocol. The only vendor Zigbee spec anyone has found is from 2021 and does not mention the event attribute.[^spec]
- The lock does not know whether the door is open, only where the bolt is.
- The module has a Bluetooth radio too, which the vendor's app uses to enroll fingerprints and tags, but the guide says it is on "newer versions" only[^ble], and nothing local can use it yet.

Onesti could fix nearly all of that in firmware, without new hardware.[^firmware] The radio is another matter. It sits inside a metal lock body at the outermost point of the house, with no antenna sticking out, and lives off whatever mains-powered device is nearest. Budget for one of those near the door on the inside, and for an afternoon of moving things around. Without it the lock is unreliable or will not pair at all, and a battery-powered repeater does not count. [debugging.md](debugging.md#signal-issues) has the measurements and what to do, [community-reports.md](community-reports.md#range-and-coverage) what other owners went through.

## Skip the vendor's hub

The lock talks to one system at a time, either Home Assistant or Nimly's own hub and app. Home Assistant cannot talk to the hub: there is no local connection of any kind, and everything goes out to Nimly's servers and back.[^local]

There are two hubs. The older one, which the app calls the PRO Gateway and which time-limited access needs, is discontinued and only available second hand or as old stock.[^oldhub] The plug-in one that replaced it does less: the newest version is capped at two locks and three smart plugs and shows nothing from another brand.[^limits] Owners who use the hub complain about range like everyone else, and several moved their locks onto Home Assistant for that reason alone.[^range]

## The field, checked September 2026

What we measure against: a lock on a Scandinavian door that Home Assistant can run completely. Lock state, who unlocked and how, PIN management, no cloud, no vendor app, no extra hub, setup included. No lock passes the whole list. "Who in HA" means per-user attribution reaching Home Assistant events, fully locally.

| Lock                                    | Local without cloud/app/hub  | Who in HA                       | Code / tag / finger         | Fails the list on                                                            |
| --------------------------------------- | ---------------------------- | ------------------------------- | --------------------------- | ---------------------------------------------------------------------------- |
| Nimly (this integration)                | Yes                          | Yes, all three credential types | All three                   | Its own firmware (list above), no door-open state                            |
| Aqara U200 [^u200]                      | Thread, but setup needs app  | No, only how (Matter)           | Code, finger                | Who-attribution, setup app, "select Scandi cylinders"                        |
| Nuki Ultra Nordics                      | Matter or built-in MQTT      | User IDs over MQTT [^nuki]      | Keypad/finger = accessories | Users only manageable in app with account                                    |
| ID Lock 202 Multi                       | Yes (no app or cloud exists) | Code and tag, via Z-Wave [^idl] | Code, tag, no finger        | No fingerprint, 25 slots, needs a Z-Wave radio, module battery-drain history |
| Tedee GO2/PRO [^tedee]                  | No, bridge required          | No, activity log not local      | Code via keypad accessory   | Bridge, no attribution                                                       |
| Yale Doorman L3                         | No                           | No                              | Code, tag                   | Cloud app is the HA route, codes managed in app                              |
| Danalock V3 [^danalock]                 | Z-Wave/Zigbee local          | Nothing to attribute            | None built in               | No keypad or reader at all                                                   |
| SwitchBot Lock Ultra [^switchbot]       | Bluetooth or Matter hub      | Unproven                        | Code, finger                | Users managed in app, Nordic mount unverified                                |
| Ultraloq U-Bolt Pro Z-Wave [^us]        | Yes, Z-Wave                  | Codes yes, finger unproven      | Code, finger                | No RFID, US deadbolt doors only                                              |
| Yale Assure Lock 2 Touch (Z-Wave) [^us] | Yes, Z-Wave                  | Codes yes, finger unproven      | Code, finger                | No RFID, US deadbolt doors only                                              |

Matter over Thread comes closest on paper. Home Assistant manages users, PINs and RFID on Matter locks since 2026.4 and shows how the door was operated since 2025.9, but not by whom. Per-user attribution over Matter is an open feature discussion with one rejected PR as of early 2026.[^matter]

Owners on the Norwegian home-automation forum and in the long Home Assistant thread mostly have trouble with the radio modules, not the locks. Nimly's Connect Module has a battery-drain history that ended with Nimly shipping a revised module, and ID Lock's Z-Wave module has years of battery-drain threads of its own, some ended by a firmware update. Nimly on ZHA is reported working by several owners, and the angriest reviews are about the vendor's gateway and app, which this integration does not touch.[^owners]

## Where to buy, checked 2026-09-20

The module you need for Home Assistant is the Connect Module, and it fits every lock in the range. Prices are in Norwegian kroner, as the shop showed them on the day.[^shops]

| What | Elektroimportøren | Kjell & Company | EAN |
| --- | --- | --- | --- |
| Connect Module (Zigbee + BLE) | 579 (art. 5800460, EL 58 004 60) | 539 (art. 52187) | 5704571842582 |
| Connect Bridge (vendor hub) | 1499 (art. 5803074) | 1349 (art. 52109) | 5704571197033 |
| Connect Gateway (older hub) | not listed | 1849 (art. 52188) | not seen |
| Code | 2799 | 2990 | 5704571195053 |
| Code Pro | 4490 | 4490 | not seen |
| Touch | 3499 | 3290 | not seen |
| Touch Pro | 3999 | 3990 | not seen |
| Indoor | 2590 | not listed | not seen |
| Keybox | not listed | not listed | 5704571195077 |
| RFID tags, 3-pack | 249,90 | 199 | not seen |
| Rechargeable battery | 349,90 | 399 | not seen |
| Spacer 1 mm / 2 mm | 199,90 | not listed | not seen |

Every EAN we found starts `5704571`, a GS1 Denmark prefix, whatever the brand
on the box. Elektroimportøren also prints the vendor's own article number: 74
for the module, 86 for the bridge.

Nimly names eighteen shops and twenty locksmiths as retailers in Norway[^retailers],
and Kjell & Company sells the range too without being on that list. Sweden and
Denmark have vendor sites ([nimly.se](https://nimly.se/),
[nimly.dk](https://nimly.dk/)) but no retailer we could confirm, and we found
nothing in the UK.[^uk]

The Connect Gateway in the table is the discontinued hub. Vendor manuals printed
in 2025 still tell you to buy one, but it is gone from nimly.no,
Elektroimportøren and Megaflis, and only Kjell still lists it.

The **Keybox**, a wall-mounted key safe with the same keypad and the same
Connect Module socket as the locks, was in no shop we checked. The vendor
publishes a
[product guide](https://nimly.se/wp-content/uploads/2025/04/Keybox-produktoversikt-250425.pdf)
and an [installation guide](https://nimly.se/wp-content/uploads/2025/04/EN-Keybox-Installation-Guide-291124.pdf).
Whether this integration can drive one is untested; see
[hardware-generations.md](hardware-generations.md#the-keybox-takes-the-same-module).

EasyAccess, the same hardware under the other Norwegian brand, sells its
[Zigbee/BLE module](https://easyaccess.no/product/easyring-lock-module/) at 899
for the EasyFingerTouch and EasyCodeTouch locks. Its page carries a warning
Nimly's does not: with the module fitted and not joined to a smart home system,
it stays in search mode and drains the lock's battery.

[^scandi]: Scandinavian front doors take a modular mortise lock case (Norwegian: modullåskasse) cut to the Scandinavian standard, with the Scandinavian oval cylinder where a key cylinder is used, not the continental euro profile (DIN) cylinder. The Nimly locks replace the whole lock: their own mortise case goes into the existing recess, which the manuals require to follow SS 817375:2018 with a 225 x 22 mm faceplate ([Touch Pro manual](https://nimly.se/wp-content/uploads/2024/09/EN-Touch-Pro-Installation-Manual-150324.pdf)), plus an outside keypad unit and an inside unit bolted through the door. So check the lock case in your door, not the cylinder; a Nimly has no cylinder beyond the emergency keyhole on some models. Retrofit locks like Nuki, Tedee and Aqara grip a cylinder instead, which is why they need Nordics variants or adapters here. Off the Scandinavian profile the answer does not improve. US Z-Wave deadbolts attribute keypad codes per user locally, but the two with a fingerprint reader have no RFID. Tuya and Aqara Zigbee locks for Asian markets carry all three credential types but hang off a vendor hub and app. No lock passes the full list on any door profile.

[^pin]: Attribute 0x0101, in packed BCD. The frames are in [zigbee-captures.md](zigbee-protocol/zigbee-captures.md#attribute-0x0101-last-pin-code-onesti-custom), and [other owners have seen the same](community-reports.md#the-pin-in-the-clear-confirmed-by-strangers).

[^battery]: Symptoms and what to try are in [debugging.md](debugging.md#after-battery-change).

[^ota]: The module lists the OTA Upgrade cluster and asks for images, as a ZHA diagnostics dump from a NimlyCodePRO [shows](zigbee-protocol/zigbee-captures.md#nimlycodepro-firmware-4802-zha-august-2026), but no image exists in the community zigbee-OTA index (checked 2026-09-19). Every owner who got newer firmware got it as [a new module in the post](community-reports.md#updates-arrive-in-the-post-not-over-the-air).

[^spec]: The *E-life Zigbee Modul User Manual v2.0*, read in [elife-module-spec.md](zigbee-protocol/elife-module-spec.md).

[^ble]: Footnote in the Connect Module guide, 231024 edition: "Bluetooth is only available on the newer versions of the module". Which versions, and whether a given module advertises, is not documented; see [hardware-gateway.md](connect-bridge/hardware-gateway.md#which-silicon).

[^firmware]: Onesti could report a credential id instead of the PIN, answer reads without moving the bolt, keep reporting configured across battery changes, publish the attribute documentation and ship updates over Zigbee. The radio is [a Nordic part](connect-bridge/hardware-gateway.md#which-silicon) with Zigbee and Bluetooth on one die, and the module already asks for update images.[^ota]

[^local]: Ports 80 and 443 are closed, and the app has no local address for the hub, see [hardware-gateway.md](connect-bridge/hardware-gateway.md#talking-to-it-from-home-assistant). Two people asked in the Home Assistant thread whether the hub could be integrated, in [November 2023](https://community.home-assistant.io/t/nimly-lock-with-zigbee-module/523634/62) and [December 2024](https://community.home-assistant.io/t/nimly-lock-with-zigbee-module/523634/146), and nobody answered.

[^oldhub]: nimly.se marks the Connect Gateway "utgången produkt" (read 2026-09-20). The app's own text says "You must have a PRO gateway to be able to create time-limited access". Both are in [hardware-gateway.md](connect-bridge/hardware-gateway.md#the-pro-hub).

[^limits]: The limits are in the app's settings for each hub, quoted in [hardware-gateway.md](connect-bridge/hardware-gateway.md#what-else-can-join-it), and the [Connect Bridge page](https://nimly.se/product/connect-bridge/) states the two-lock limit. The box itself is a general smart home hub from Develco, with radios for far more.

[^range]: Quoted with post numbers in [community-reports.md](community-reports.md#the-vendors-hub).

[^u200]: [Aqara's product page](https://eu.aqara.com/products/aqara-smart-lock-u200) and the [attribution thread](https://community.home-assistant.io/t/aqara-u200-matter-integration/748813). User management over Matter from Home Assistant works with it.

[^nuki]: Verified for the Ultra's [MQTT API](https://developer.nuki.io/t/mqtt-api-specification-v1-4/19223); assumed identical on the Nordics variant, same electronics. On managing keypad users through Matter, see [Nuki's developer forum](https://developer.nuki.io/t/allow-keypad-pin-code-management-through-matter/39676).

[^idl]: The [Z-Wave manual](https://idlock.no/wp-content/uploads/2023/07/User-Manual-Z-Wave-202-EN.pdf) documents user indices in the unlock notifications for both keypad and RFID. We have not seen an event dump from a live 202 in Home Assistant.

[^tedee]: [Home Assistant's Tedee documentation](https://www.home-assistant.io/integrations/tedee/).

[^danalock]: [Danalock on Euro and Scandi cylinders](https://danalock.com/how-to-choose-model).

[^switchbot]: [SwitchBot on Home Assistant support](https://blog.switch-bot.com/switchbot-lock-ultra-is-now-compatible-with-home-assistant/).

[^us]: [Ultraloq U-Bolt Pro Z-Wave](https://u-tec.com/blogs/news/ultraloq-u-bolt-pro-z-wave-smart-lock-now-works-with-home-assistant) and [Yale Assure Lock 2 Touch](https://shopyalehome.com/products/yale-assure-lock-2-touch-with-z-wave). Owners [have not confirmed](https://community.home-assistant.io/t/ultralq-u-bolt-pro-z-wave-vs-yale-assure-lock-2-touch-with-z-wave-and-automation-based-on-code-fingerprint/870216) fingerprint attribution in Home Assistant.

[^matter]: [Home Assistant 2026.4](https://www.home-assistant.io/blog/2026/04/01/release-20264/) for users, PINs and RFID, [2025.9](https://www.home-assistant.io/changelogs/core-2025.9/) for `changed_by`, and the [discussion on per-user attribution](https://github.com/orgs/home-assistant/discussions/2611).

[^owners]: The [Home Assistant thread](https://community.home-assistant.io/t/nimly-lock-with-zigbee-module/523634), quoted post by post in [community-reports.md](community-reports.md), and the [ID Lock battery threads](https://www.hjemmeautomasjon.no/forums/topic/11218-id-lock-150-sluker-batteri-g%C3%A5r-ikke-i-dvale/). Modules that drop off the network until re-paired match what [debugging.md](debugging.md#after-battery-change) describes.

[^shops]: [Elektroimportøren's Nimly range](https://www.elektroimportoren.no/nimly/), [Kjell's Nimly range](https://www.kjell.com/no/varemerker/nimly), [Nimly's product documents](https://nimly.no/produktinformasjon/) and [Nimly Code at OBS Bygg](https://www.obsbygg.no/sikkerhet/elektroniske-laser-og-tilbehor/2632777), all read 2026-09-20, like the other pages under "Where to buy".

[^retailers]: [Nimly's retailer page](https://nimly.no/forhandlere/): OBS Bygg, OBS Byggmix, Megaflis, Power, Elektroimportøren, Gausdal Landhandleri, Maxbo, Mekk, Byggmakker, Elkjøp, Byggern, Eldirekte, Gla Pris, Modern Home, R. Bergersen, Jernia, Clas Ohlson and Komplett. One of the locksmiths is Tekam, which also has [its own app on the same cloud platform](nimly-connect-app/app-architecture.md#the-tenant-roster). Dustin, Ahlsell, Staypro and Copiax blocked or returned nothing for the search, so we do not know either way.

[^uk]: `keyfree.co.uk`, named after a brand on the same cloud platform, is a parked domain for sale (checked 2026-09-20).
