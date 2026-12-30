# <img src="images/icon.svg" alt="" width="32" align="top"> Onesti Lock

[English](README.md)

[![CI](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/ci.yml)
[![CodeQL](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/codeql.yml/badge.svg)](https://github.com/fredrik-lindseth/onesti-lock/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/fredrik-lindseth/onesti-lock/badge)](https://scorecard.dev/viewer/?uri=github.com/fredrik-lindseth/onesti-lock)
[![Coverage](https://codecov.io/gh/fredrik-lindseth/onesti-lock/branch/main/graph/badge.svg)](https://codecov.io/gh/fredrik-lindseth/onesti-lock)
[![Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=fredrik-lindseth&repository=onesti-lock&category=integration)
[![GitHub release](https://img.shields.io/github/release/fredrik-lindseth/onesti-lock.svg)](https://github.com/fredrik-lindseth/onesti-lock/releases)
[![Build attestation](https://img.shields.io/badge/build%20attestation-GitHub-41BDF5.svg)](https://github.com/fredrik-lindseth/onesti-lock/attestations)

Home Assistant-integrasjon for smartlåser fra Onesti/Nimly som er paret med ZHA. Den forteller hvem som låste eller låste opp døren, med navnet du har gitt sloten, og hvordan (tastatur, RFID eller fingeravtrykk). Den kan [sende det til telefonen din](#varsler) hver gang døren låses opp, og den setter og fjerner PIN-koder på låsen. Onesti Products AS lager låsene og selger dem som [Nimly](https://nimly.io) og under andre merker.

<img src="images/unlock-notification.nb.svg" alt="Et varsel med tittelen Ytterdøren og teksten Kari låste opp med kode" width="420">

Alt går over Zigbee-nettverket du alt har. Leverandørens app, Nimly Connect, krever en egen gateway (Connect Bridge) og sender alle hendelser gjennom iotiliti-skyen ([docs/nimly-connect-app/app-architecture.md](docs/nimly-connect-app/app-architecture.md)). Her blir hendelsene på ditt eget utstyr, med mindre du slår på varsler og sender dem et annet sted.

Du trenger ZHA, Home Assistant 2025.6 eller nyere og låsens Connect-modul. Zigbee2MQTT støttes ikke, se [Begrensninger](#begrensninger).

## Dette får du

ZHA alene gir deg låsen, batterinivået og de sensorene ZHAs quirk legger til. Du kan ikke administrere koder der, og hvem som brukte døren, vises i beste fall som rå tall, i entiteter som ifølge [en åpen feilmelding](docs/upstream-status.md#zigpyzha-device-handlers-the-zha-quirk) ikke oppdateres fortløpende. Integrasjonen legger til:

- [Varsler](#varsler) når døren låses opp, på telefonene du velger. Av til du slår dem på.
- En aktivitetssensor som sier for eksempel «Kari låste opp med kode». Den overlever omstart og blir ikke overskrevet når døren låser seg selv.
- En sensor for hver slot du har gitt navn eller PIN-kode, med navnet og det som er kjent om PIN-koden. En kode som er satt på låsen, får en første gang den åpner døren.
- En meny under Konfigurer der du setter og fjerner koder og gir slots navn.
- Hendelsen `onesti_lock_activity` hver gang døren låses eller låses opp, med slot, navn, handling og kilde, og fire [blueprints](#blueprints).
- En advarsel hvis låsens egen Zigbee-sensor for siste PIN-kode er slått på, for den viser dørkoden din [i klartekst](docs/user-guide.nb.md#dørkoden-i-klartekst).
- En sak under Reparasjoner når ZHA slutter å levere hendelser, og en diagnostikkfil uten PIN-koder, adresse og slotnavn.

Fire handlinger, `onesti_lock.set_pin`, `clear_pin`, `set_name` og `clear_slot`, gjør det samme fra automasjoner og skript som menyen gjør for hånd: `set_name` tar alle slots fra 0 til 999, `clear_pin` og `clear_slot` alle brukerslots, og `set_pin` stopper ved antallet PIN-plasser låsen oppgir ([Fra handlinger](docs/user-guide.nb.md#fra-handlinger)). Bare administratorer og automasjoner kan bruke dem.

Attributter, hendelsen og eksempler på automasjoner står i [brukerveiledningen](docs/user-guide.nb.md). Tekstene finnes på engelsk, norsk (bokmål), svensk og dansk, og følger språket Home Assistant-serveren er satt til.

## Støttede låser

Alle låser fra Onesti Products AS med Connect-modul (ZMNC010, radioen for Zigbee og Bluetooth, som selges separat; bare Zigbee brukes her):

| Zigbee-modell    | Produkt                    | Status                                                 |
| ---------------- | -------------------------- | ------------------------------------------------------ |
| NimlyPRO         | Nimly Touch Pro            | Testet av utvikleren (PIN-kode, RFID og fingeravtrykk) |
| NimlyCodePRO     | Nimly Code Pro             | Virker ifølge brukere (#4, #5)                         |
| NimlyPRO24       | Nimly Touch Pro (2024)     | Antatt                                                 |
| NimlyCode        | Nimly Code                 | Antatt                                                 |
| NimlyTouch       | Nimly Touch                | Antatt                                                 |
| NimlyIn          | Nimly InDoor               | Antatt                                                 |
| NimlyShared      | Nimly Shared               | Antatt                                                 |
| easyCodeTouch_v1 | EasyAccess EasyCodeTouch   | Antatt                                                 |
| EasyCodeTouch    | EasyAccess EasyCodeTouch   | Antatt                                                 |
| EasyFingerTouch  | EasyAccess EasyFingerTouch | Antatt                                                 |
| EasyCode903G2    | Ukjent                     | Dokumentert av leverandøren, ikke meldt av noen bruker |

«Antatt» betyr at ingen har meldt fra om den modellen. Lås og modul er de samme under Nimly, EasyAccess, Keyfree, Salus, Homely, Forebygg og andre merker, så de skal virke. Meld gjerne fra i en [sak](https://github.com/fredrik-lindseth/onesti-lock/issues), enten det går eller ikke. `EasyCode903G2` er hentet fra Onestis Zigbee-spesifikasjon fra 2021. Det er ikke den samme som `EasyCode903G2.1`, som er sett én gang med en annen Zigbee-brikke og ikke støttes av noe, se [docs/hardware-generations.md](docs/hardware-generations.md).

Tabellen begrenser ikke hva du kan sette opp. Noen eldre moduler oppgir feil modell ([#4](https://github.com/fredrik-lindseth/onesti-lock/issues/4)), og en Code Pro har dukket opp som NimlyTwist. Derfor kan du velge alle enheter fra Onesti Products AS i ZHA som har en Door Lock-klynge, og er modellen ukjent, havner det en advarsel i loggen. Meld gjerne fra om den modellen også.

<!-- ha-marketplace:exclude-start -->
## Installasjon

### Fra Marketplace (anbefalt)

[![Åpne Home Assistant og vis dette kodelageret i Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=fredrik-lindseth&repository=onesti-lock&category=integration)

Knappen åpner Onesti Lock i Home Assistant hos deg. Uten den:

- **Home Assistant 2026.11 eller nyere**: gå til **Innstillinger → Marketplace**, søk etter «Onesti Lock» og velg **Installer**. Første installasjon krever ikke omstart, med mindre Home Assistant ber om det.
- **Home Assistant 2025.6 til 2026.10**: der heter Marketplace HACS og må [installeres først](https://hacs.xyz/docs/use/). Åpne HACS, søk etter «Onesti Lock», last ned og start Home Assistant på nytt.

Onesti Lock ligger i katalogen begge steder, så du trenger ikke legge til noe eget kodelager. Start Home Assistant på nytt etter hver oppdatering.

### Manuelt

1. Kopier `custom_components/onesti_lock` til `config/custom_components/`
2. Start Home Assistant på nytt
<!-- ha-marketplace:exclude-end -->

## Oppsett

Par Connect-modulen med ZHA først. Låsen sover, så paringen går bare hvis du nullstiller modulen og holder radioen våken med en PIN-kode og `#` på tastaturet mens ZHA søker. Stegene står i [Pairing with ZHA after reset](docs/debugging.md#pairing-with-zha-after-reset) og de vanlige problemene i [Module not discovered during pairing](docs/debugging.md#module-not-discovered-during-pairing), begge på engelsk. Skal du flytte en lås fra Zigbee2MQTT, fjerner du den i Z2M, nullstiller modulen og parer med ZHA. PIN-kodene ligger i låsen og blir med videre.

Legg så til integrasjonen:

[![Åpne Home Assistant og start oppsettet av en ny integrasjon.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=onesti_lock)

Eller gå til **Innstillinger → Enheter og tjenester → Legg til integrasjon → Onesti Lock**. Skjemaet spør bare om én ting, **Lås**: velg din fra listen, som viser modell og IEEE-adresse for alle låser som er paret med ZHA. Sensorene kommer av seg selv.

Når den første låsen er på plass, dukker nye låser opp under **Oppdaget** på integrasjonssiden. Brukerveiledningen forteller om [flere låser og bytte av Connect-modul](docs/user-guide.nb.md#flere-låser) og om å [fjerne integrasjonen](docs/user-guide.nb.md#fjerne-integrasjonen). Fjern kodene som skal slutte å virke, før du fjerner integrasjonen. De ligger i låsen og åpner fortsatt døren.

## Hvem som slipper inn

Bytt masterkoden fra fabrikken på tastaturet før du gjør noe annet. Alt nedenfor ligger under **Innstillinger → Enheter og tjenester → Onesti Lock → Konfigurer**:

- **Sett PIN-kode**: skriv inn slot, navn og kode. Du kan bruke alle brukerslots låsen har plass til. Vet Home Assistant om noe i sloten, får du spørsmål først. En kode som er satt på låsen eller i en app og ikke er brukt ennå, blir erstattet uten spørsmål.
- **Fjern PIN-kode**: fjerner koden fra en slot. Navnet blir stående. Listen har slots med en kode Home Assistant kjenner til, og slots med navn der den ikke vet.
- **Navngi bruker**: alle slots fra 0 til 999, også masterslots. Bruk det for brikker, fingeravtrykk, masterkoden og så videre. Tomt navn fjerner navnet.
- **Glem en slot**: fjerner navnet, PIN-statusen og sensoren til en slot fra Home Assistant, også for masterslots. Ingenting sendes til låsen, så en kode i sloten åpner fortsatt døren.
- **Vis brukerslots**: masterslotene og alle brukerslots med navn eller kjent PIN-kode, med det som er kjent om koden.
- **Innstillinger**: hvor mange slots fra 0 og oppover som har masterkoder på denne låsen (1-3, 3 som standard). Brukerslotene starter etter dem, og ingenting i Home Assistant skriver PIN-koder til dem. Code Pro har bare én masterslot, så sett 1 der. Slot 0 skrives aldri, uansett innstilling.

Lukk døren før du setter eller fjerner en kode. En lås som sover, vekkes med en låsekommando, og den kjører ut bolten.

Navnene ligger i Home Assistant, kodene i låsen. Brikker og fingeravtrykk legges inn på låsen og får navn her, så hendelsene viser «Fredrik» og ikke «Slot 3». Hvilke slots bruksanvisningene setter av til dem, står i [docs/slot-numbering.md](docs/slot-numbering.md).

## Varsler

«Kari låste opp med kode» på telefonen, med navnet på låsen som tittel. Det er av til du går til **Innstillinger → Enheter og tjenester → Onesti Lock → Konfigurer → Varsler** og velger:

- **Send til**: telefoner med Home Assistant-appen, grupper og alt annet Home Assistant kan sende varsler gjennom. Du kan velge så mange du vil. En tom liste slår varslene av.
- **Varsle om**: **Opplåsing med kode, brikke eller finger**, **All opplåsing** (standard) eller **All opplåsing og låsing**. Du får aldri varsel om at låsen låste seg selv.
- **Bare for disse brukerne**: dem du vil ha varsel om. Er feltet tomt, gjelder det alle.

Teksten kommer på språket Home Assistant er satt til, og en endring gjelder fra neste gang døren brukes. Har du alt en automasjon som gjør dette, må du slå den av, ellers får du hvert varsel to ganger.

I [brukerveiledningen](docs/user-guide.nb.md#varsler) står det hva hvert valg sender, og hva som skjer når en telefon er borte. [SECURITY.md](SECURITY.md#notifications) (på engelsk) sier hvor teksten går.

## Blueprints

Vil du ha egen tekst eller egne betingelser i varselet, kan du starte med en av de to første. Holder det med den vanlige teksten, trenger du ingen automasjon, bare [Varsler](#varsler).

Marketplace (HACS før Home Assistant 2026.11) installerer integrasjonen, men ikke blueprintene. Bruk importknappene, eller kopier lenken på et navn og lim den inn under **Innstillinger → Automasjoner og scener → Blåkopier → Importer blåkopi**. Selve blueprintene er på engelsk, men de to første sender varselet på språket Home Assistant er satt til.

- [**Varsel ved opplåsing**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/unlock_activity_notify.yaml) sender «Kari låste opp med kode» gjennom en varslingstjeneste du skriver inn selv, også en gruppe telefoner. Den leser aktivitetssensoren, så den trenger integrasjonen.<br>
  [![Importer blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Funlock_activity_notify.yaml)
- [**Varsel på telefon**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/unlock_phone_notify.yaml) sender det samme til én telefon med Home Assistant-appen, som du velger fra en liste. Den trenger også integrasjonen. Laget av [@csholmq](https://github.com/csholmq) ([#9](https://github.com/fredrik-lindseth/onesti-lock/pull/9)).<br>
  [![Importer blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Funlock_phone_notify.yaml)
- [**Varsel om mistet kontakt**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/lock_connectivity_alert.yaml) sier fra når låsen faller ut eller kommer tilbake. Den bruker låsen fra ZHA og virker uten integrasjonen.<br>
  [![Importer blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Flock_connectivity_alert.yaml)
- [**Lås om kvelden**](https://raw.githubusercontent.com/fredrik-lindseth/onesti-lock/main/blueprints/automation/goodnight_lock.yaml) låser døren til et fast klokkeslett. Den bruker også bare låsen fra ZHA.<br>
  [![Importer blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Ffredrik-lindseth%2Fonesti-lock%2Fmain%2Fblueprints%2Fautomation%2Fgoodnight_lock.yaml)

En importert blueprint er en kopi som ingenting oppdaterer. I v1.3.0 og eldre brukte ikke varselet ved opplåsing og varselet om mistet kontakt innstillingene du ga dem, og i v1.5.0 og eldre mister varselet ved opplåsing den andre av to like opplåsinger på rad. Importerte du dem den gangen, må du importere på nytt og overskrive.

## Sikkerhet

En PIN-kode åpner døren din, og flere deler av Home Assistant kan skrive den til disk. Integrasjonen holder kodene unna sine egne tilstander og logglinjer. Låsen har også en standard Zigbee-sensor for siste PIN-kode. Den kommer fra ZHA og er av som standard. Er den på, får du en sak under Reparasjoner som [kan slå den av](docs/user-guide.nb.md#dørkoden-i-klartekst). Integrasjonen kan ikke gjøre noe med diagnostikkfilen fra ZHA, feilsøkingsloggen til zigpy, eller databasen og automasjonssporet når `set_pin` kalles som handling og ikke fra Konfigurer-menyen. Hva du kan gjøre med hver av dem, står i [docs/debugging.md](docs/debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics). Fjern koder fra alt du limer inn i en sak.

I [SECURITY.md](SECURITY.md) står det hva du stoler på når du installerer dette, hvordan du kan kontrollere det selv, hvordan du sjekker en utgivelse (alle fra 1.4.0 har en byggattest), og hvor du melder fra om en sårbarhet.

## Begrensninger

Hele listen, med råd, står i [brukerveiledningen](docs/user-guide.nb.md#begrensninger). Kort sagt:

- **Zigbee2MQTT støttes ikke.** En lås i Z2M må flyttes til ZHA.
- **Låsen sover.** En kommando som ikke får svar, sendes på nytt etter at låsen er vekket, og den vekkes med en låsekommando. Er døren ulåst, blir den låst, og står den åpen, kjøres bolten ut i løse luften. Ha en Zigbee-ruter med strøm fra stikkontakten nær døren.
- **Det som legges inn på låsen, vises ikke her med en gang.** En kode dukker opp første gang den åpner døren, eller når du gir sloten navn. En brikke eller et fingeravtrykk dukker bare opp når du gir sloten navn. Låsen blir ikke spurt om hva den har. Det ville vært opptil tusen slots med én forespørsel hver, og den sover og går på batteri.
- **En kode som slettes på låsen, står fortsatt som i bruk her** til du fjerner koden herfra eller glemmer sloten.
- **RFID-brikker og fingeravtrykk legges inn på tastaturet**, ikke over Zigbee.
- **Hendelsene kan stoppe etter batteribytte** til låsen er konfigurert på nytt i ZHA.
- **ZHA har ikke noe offentlig API for det integrasjonen leser**, så en oppdatering av Home Assistant kan stoppe hendelsene. Da får du en sak om det under Reparasjoner.
- **Ingen fastvareoppdatering over Zigbee**, og det er ikke testet å gå tilbake til en eldre versjon av integrasjonen.

## Skal du kjøpe ny lås?

Dette er de eneste låsene vi fant som melder kode, brikke og fingeravtrykk per bruker til Home Assistant lokalt, på en skandinavisk dør. Fastvaren har feil du bør kjenne til før du kjøper. Hva som taler for og imot, og alle låsene vi har sjekket, står i [docs/buying-a-lock.md](docs/buying-a-lock.md) (på engelsk).

## Feilsøking

[Feilsøkingsguiden](docs/debugging.md) (på engelsk) har de vanlige problemene med symptom, årsak og løsning, og forklarer hvordan du slår på feilsøkingslogg før du oppretter en [sak](https://github.com/fredrik-lindseth/onesti-lock/issues). Loggen kan inneholde PIN-koder, så les [Sikkerhet](#sikkerhet) før du limer den inn.

## Dokumentasjon

README og brukerveiledningen finnes på norsk. Resten er på engelsk.

| Dokument                                  | Innhold                                                                                                    |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| [Brukerveiledning](docs/user-guide.nb.md) | Entiteter, varsler, handlinger, hendelsen, flere låser, eksempler på automasjoner, begrensninger, fjerning |
| [Feilsøkingsguide](docs/debugging.md)     | Paring, LED-lys, feilsøking, feilsøkingslogg                                                               |
| [Slotnumre](docs/slot-numbering.md)       | Master- og brukerslots per modell, Zigbee mot BLE mot skyen                                                |
| [Kjøpe lås](docs/buying-a-lock.md)        | Hva som taler for og imot, og alle alternativene som er sjekket                                            |
| [Tekniske detaljer](docs/technical.md)    | Hvordan integrasjonen virker innvendig                                                                     |

Om låsene: [maskinvaregenerasjoner](docs/hardware-generations.md), [erfaringer fra brukere](docs/community-reports.md) og [bruksanvisninger](docs/manuals/README.md). Om protokollene: [Zigbee-opptak](docs/zigbee-protocol/zigbee-captures.md), [leverandørens Zigbee-spesifikasjon fra 2021](docs/zigbee-protocol/elife-module-spec.md), [sky-API-et](docs/cloud-api-status.md) og et ubrukt og utestet [Bluetooth-bibliotek](docs/nimly-ble-app/ble-library.md). Om prosjektene rundt: [status oppstrøms](docs/upstream-status.md) for ZHA og Z2M, og [sammenligning](docs/feature-parity.md) med leverandørens app og hub.

## Bidra

Pull requests er velkomne. [AGENTS.md](AGENTS.md) beskriver arkitekturen, reglene og fallgruvene, både for folk og agenter. Før du sender en, kjører du `python3 scripts/ci_sim.py`, som kjører ruff og `tests/` slik CI gjør. Vil du legge til et språk, kopierer du `custom_components/onesti_lock/translations/en.json` og oversetter den, også delen `common`. Kode og tekniske dokumenter skrives på engelsk. Den som bidrar, følger [retningslinjene for oppførsel](CODE_OF_CONDUCT.md).

[`quality_scale.yaml`](custom_components/onesti_lock/quality_scale.yaml) går gjennom Home Assistants [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/) regel for regel. Vi oppgir ikke noe nivå: det setter kjerneteamet når en integrasjon tas inn i Home Assistant.

## Lisens

MIT License
