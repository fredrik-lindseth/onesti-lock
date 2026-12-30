# Brukerveiledning

[English](user-guide.md)

Installasjon, oppsett og menyen under Konfigurer står i [README](../README.nb.md). Denne siden handler om det du har etterpå.

Automasjoner utløses av [hendelsen `onesti_lock_activity`](#hendelsen-onesti_lock_activity). Lukk døren før du setter eller fjerner en PIN-kode: en lås som sover, vekkes med en låsekommando, og den kjører ut bolten. Resten av det som kan overraske, står under [Begrensninger](#begrensninger).

## Entiteter

Selve låsen hører til ZHA: låsentiteten, batteriet og de sensorene ZHAs quirk legger til, med navn som `sensor.onesti_products_as_*`. Integrasjonen legger til en egen enhet, med navn etter modellen og de fire siste tegnene i adressen. Fra Home Assistant 2026.8 vises den under ZHAs enhet for samme lås.

Hver lås får en aktivitetssensor, tre diagnosesensorer som er av som standard, og en sensor for hver slot med navn eller kjent PIN-kode.

### Slotsensorer

En slot har en sensor så lenge Home Assistant har et navn på den eller kjenner til en PIN-kode i den, uansett nummer, også masterslots. En ny lås har ingen. Sensoren kommer når du gir sloten navn, setter en PIN-kode eller noen låser opp med koden i sloten, og forsvinner når det verken er navn eller kjent PIN-kode. Den viser navnet, eller «Slot 5» for en slot med PIN-kode og uten navn. Attributtene er `slot_id`, `pin_status` og `has_pin`:

| `pin_status` | `has_pin` | Betydning                                                 |
| ------------ | --------- | --------------------------------------------------------- |
| `set`        | `true`    | Koden er satt fra Home Assistant                          |
| `used`       | `true`    | Koden har åpnet døren                                     |
| `cleared`    | `false`   | Koden er fjernet fra Home Assistant                       |
| `unknown`    | `null`    | Home Assistant vet ikke. Sloten kan godt ha en kode       |

`used` er som regel en kode som er satt på låsen eller i en app. En kode satt fra Home Assistant får det også hvis du glemmer sloten eller fjerner koden, og koden åpner døren etterpå.

`has_pin` er bare `false` etter at koden er fjernet herfra. En mal som spør om sloten har en kode, bør derfor se etter `true` eller bruke `pin_status`.

Tømmer du en slot og tar den i bruk igjen senere, har eldre utgaver av Home Assistant glemt navnet, området og entitets-ID-en du ga sensoren.[^registry]

En kode som er lagt inn på låsen eller i en app, får sensor første gang den åpner døren, og det samme gjelder en masterkode. En brikke eller finger får det ikke, for den sier ingenting om en PIN-kode. Gi sloten navn under **Konfigurer → Navngi bruker**. Vet du ikke nummeret, bruker du den én gang og leser `user_slot` på aktivitetssensoren. Integrasjonen leter ikke etter disse slotene selv. Låsen sover og går på batteri, og for å finne dem måtte den spørres om opptil tusen slots over Zigbee, med én forespørsel for hver. En lås som ikke svarer, vekkes med en låsekommando, og den låser en ulåst dør.

Vil du bli kvitt en slotsensor uten å røre låsen, bruker du **Konfigurer → Glem en slot**. Den fjerner navnet og PIN-statusen her, og en kode i sloten åpner fortsatt døren. Brukes koden igjen, kommer sensoren tilbake. For en masterslot med kjent kode er dette eneste vei, for masterkoder fjernes aldri herfra. Har den bare et navn, forsvinner sensoren også når du tømmer navnet.

### Aktivitetssensor

Den viser for eksempel «Kari låste opp med kode», og siste aktivitet overlever en omstart. Attributtene er `user_slot`, `user_name`, `action` og `source`, med samme verdier som i [hendelsen](#hendelsen-onesti_lock_activity), og `timestamp`, som er da hendelsen kom fram (UTC, ISO 8601). Teksten følger språket på serveren, mens `action` og `source` ikke gjør det, så bruk dem i automasjoner. Entitets-ID-en lages av språket på serveren når entiteten opprettes: en lås satt opp på en norsk server får `sensor.*_siste_aktivitet` og beholder det.

Når integrasjonen tolker det slik at låsen låste seg selv, endres ikke sensoren, så «Kari låste opp med kode» blir stående etterpå. Låsing fra et dashbord endrer den til «Låst via Zigbee», unntatt [rett etter en vekking](#begrensninger).

NimlyCodePRO melder Zigbee-kommandoer, automatisk låsing og det innvendige tastaturet med samme kildekode. Der er `source` lik `unattributed`, sensoren viser bare «Låst» eller «Låst opp», og en slik låsing uten bruker regnes som automatisk. På andre modeller er det heller ikke avklart hva `auto` betyr. Vi leser det som at låsen låste seg selv, men det kan også bare bety at det ikke var noen bruker.[^auto]

Sensoren blir utilgjengelig når ZHA ikke kjører, for da kan ingen låsehendelser nå Home Assistant. At låsen sover, endrer ingenting. Slotsensorene viser det Home Assistant har lagret, og er tilgjengelige uansett.

### Diagnosesensorer

PIN-plasser, korteste PIN-kode og lengste PIN-kode er det låsen oppgir om seg selv. De er like for alle låser av samme modell og er bare av interesse når en kode blir avvist, så de er av til du slår dem på under enheten. De viser en verdi når låsen har vært våken og svart. Til og med 1.4.0 var de samme tallene attributter på aktivitetssensoren.

## Oppdatering av data

Integrasjonen spør aldri låsen med jevne mellomrom. Låsen sender en rapport hver gang den låses eller låses opp, og sensoren og hendelsen endres når den kommer. Låsen våkner når den brukes, så hendelsene blir ikke forsinket av at den sover. Kommandoer blir det derimot, for Home Assistant når bare låsen mens radioen er våken.

Antall PIN-plasser og tillatt kodelengde leses én gang, første gang låsen er våken etter oppsettet, og beholdes gjennom omstarter.

## Hvem som slipper inn

Menyen er beskrevet i [README](../README.nb.md#hvem-som-slipper-inn). Hvilke slots som er master på hvilken modell, og hvor bruksanvisningene plasserer fingeravtrykk og brikker, står i [slot-numbering.md](slot-numbering.md).

Tillatt lengde på PIN-koden kommer fra låsen. Før den har oppgitt noe, gjelder 4-8 siffer, og koder under 4 siffer godtas aldri, uansett hva låsen sier. Avviser låsen en kode, fordi en annen slot har den samme eller fordi minnet er fullt, sier Home Assistant fra. Hvilke svar låsen faktisk sender, er ikke sjekket på en ekte lås, så prøv en ny kode på tastaturet selv om sloten står som satt.

Når noen låser opp med masterkoden, eller med fingeren eller brikken på slot 0, bruker sensoren og hendelsen navnet du har gitt slot 0, eller «Master» hvis den ikke har noe.

### Fra handlinger

```yaml
action: onesti_lock.set_pin
data:
  slot: 3
  name: "Kari"
  code: "5478"
```

| Handling                 | Hva den setter eller fjerner         | Slots den godtar          |
| ------------------------ | ------------------------------------ | ------------------------- |
| `onesti_lock.set_pin`    | Setter PIN-kode og navn              | første brukerslot til N-1 |
| `onesti_lock.clear_pin`  | Fjerner PIN-koden og beholder navnet | første brukerslot til 999 |
| `onesti_lock.set_name`   | Setter navnet og rører ingen kode    | 0-999                     |
| `onesti_lock.clear_slot` | Fjerner PIN-koden og navnet          | første brukerslot til 999 |

Bare administratorer kan bruke handlingene. Et skript kjører som den som starter det, så det feiler med «Unauthorized» når noen andre gjør det. En automasjon kjører uten bruker og kan alltid bruke dem. Skal andre ha en knapp, lar du den trykke på en `input_button`-hjelper og lager en automasjon som utløses av den. Alle som får styre entiteter, kan da sette i gang automasjonen, med knappen eller med `automation.trigger`, og får handlingen med den sloten og koden som står i den. Brukere i gruppen med bare lesetilgang kan ikke det.

N er antallet PIN-brukere låsen oppgir. NimlyPRO og NimlyCodePRO oppgir 50[^fifty], så den høyeste sloten `set_pin` tar der, er 49. Til låsen har oppgitt noe, er grensen 999. `clear_pin` og `clear_slot` går til 999, så en slot som ble fylt før grensen var kjent, fortsatt kan tømmes.

En feil i selve kallet (slot utenfor grensene, PIN-kode med feil lengde, en lås som ikke er satt opp) gir en feilmelding der kallet ble gjort, og ingenting i loggen. En lås som ikke svarer eller som avviser koden, gir en feil med årsaken, også i loggen.

Når du kaller `set_pin` som handling, havner koden i databasen til Home Assistant og i sporet til automasjonen eller skriptet som gjorde kallet. Det gjør den ikke fra Konfigurer-menyen, se [PIN-koder i logger, diagnostikk og databasen](debugging.md#pin-codes-appear-in-raw-logs-and-diagnostics) (på engelsk).

### Hvor navnene lagres

Navn og PIN-status ligger i Home Assistant, i oppføringen under `.storage`, aldri på låsen. De overlever oppdateringer og omstarter og er med i sikkerhetskopiene. [Fjerner du integrasjonen](#fjerne-integrasjonen), blir de slettet, mens kodene blir værende i låsen.

### RFID og fingeravtrykk

Brikker og fingeravtrykk legges inn på selve låsen, med masterkoden og tastetrykkene i bruksanvisningen. Gi så sloten navn her, så hendelsene viser «Fredrik» og ikke «Slot 3».

### Dørkoden i klartekst

Låsen har en standard Zigbee-sensor som viser den siste PIN-koden som ble brukt. Den kommer fra ZHA og er av til en administrator slår den på. Så lenge den er på, kan alle som er logget inn i Home Assistant, lese koden, og den lagres i historikken. Da kommer saken «Dørkoden din vises i klartekst» under Innstillinger → System → Reparasjoner, og den forsvinner når sensoren slås av, uten omstart. Integrasjonen ser bare på om sensoren er på, aldri på koden.

En administrator kan åpne saken og velge:

- **Slå av sensoren**. Du trenger den ikke for å se hvem som låste opp, for det viser aktivitetssensoren. Du kan også huke av for **Slett historikken til sensoren**. Det er ikke huket av på forhånd, gjelder bare denne sensoren og kan ikke angres.
- **Ignorer**, hvis du vil ha sensoren. Advarselen holder seg borte etter en omstart, men kommer tilbake hvis sensoren slås av og på igjen.

Sletter du historikken, forsvinner ikke alle kopiene. Den siste koden kan ligge i Home Assistants egne filer i opptil sju dager, og lenger i databasen til ZHA og i sikkerhetskopiene dine.[^copies] Kan noen andre ha sett en kode, bytter du den på låsen.

## Varsler

Varsler slås på under **Konfigurer → Varsler**, se [README](../README.nb.md#varsler). Tittelen er navnet på låsen, og teksten er setningen fra aktivitetssensoren, «Kari låste opp med kode». Varselet kommer også om du har slått av sensoren.[^untried]

**Send til** viser det Home Assistant har når du åpner skjemaet. Fra Home Assistant 2026.5 står en telefon med navnet sitt, før det som `notify.mobile_app_<name>`.[^phone] `notify.persistent_notification` er varsellisten inne i Home Assistant. Noen kanaler tar ikke imot tittel. De får «Ytterdøren: Kari låste opp med kode» som tekst.

| Varsle om                               | Hva som sendes                                                                        |
| --------------------------------------- | ------------------------------------------------------------------------------------- |
| Opplåsing med kode, brikke eller finger | Opplåsing som låsen knytter til en slot, også masterslots                             |
| All opplåsing                           | Det samme, og opplåsing uten slot, for eksempel fra Home Assistant                    |
| All opplåsing og låsing                 | Det samme, og låsing, unntatt når låsen låser seg selv eller integrasjonen vekker den |

En opplåsing som låsen melder som automatisk, sendes på de to siste, selv om aktivitetssensoren ikke viser den. Låser du en NimlyCodePRO fra Home Assistant, sendes det aldri noe, for låsen melder det på samme måte som når den låser seg selv. Vi vet ikke hva låsen melder når noen bruker vrideren på innsiden. Får du et varsel hver gang noen går hjemmefra, velger du den første.

Bare en rapport fra låsen sender noe. Det gjør ikke omstart av Home Assistant, ny innlasting av integrasjonen eller ZHA, eller «Konfigurer på nytt» i ZHA.[^reconfigure] På Home Assistant før 2026.2 kan det i teorien komme et varsel om noe som alt har skjedd.[^read] Låser samme person opp to ganger, får du to varsler, og to varsler tett på hverandre kan komme i feil rekkefølge.

Under **Bare for disse brukerne** kan du velge hvem du vil ha varsel om, for eksempel bare barnet ditt. Er feltet tomt, gjelder det alle. Velger du noen, sendes ingenting om opplåsing uten slot, for da vet vi ikke hvem det var. Valget gjelder slotten: Gir du den til noen andre, får du varsel om dem.

Er en kanal du har valgt, borte, får du saken «En varslingskanal mangler» under Reparasjoner, med navnet på kanalen. De andre kanalene får varslene sine likevel. Saken forsvinner når kanalen er tilbake. En kanal som er borte når du åpner skjemaet, er ikke valgt der, så den forsvinner fra valgene dine når du lagrer. Et varsel som ikke kan sendes, fordi kanalen er borte eller feiler, går tapt. Det kommer én advarsel i loggen for hver kanal, og ingen ny før den har virket igjen.

Mens Home Assistant starter, er ikke alle kanaler klare. Et varsel til en som ikke er det, venter til Home Assistant har startet, og sier da når det skjedde: «Kari låste opp med kode klokken 14:32». Kanalene som er klare, får det med en gang. Dette virker først når integrasjonen lytter på låsen. Det som skjer ved døren før det, blir ikke sendt.

Noen varslingshandlinger skjuler sine egne feil, og da kan vi ikke se dem.[^silent]

## Flere låser

Det er én oppføring per lås. Når den første er satt opp, dukker den neste opp under **Oppdaget** så snart den er paret med ZHA, og **Legg til integrasjon** virker fortsatt for hånd. Begge viser modellen og IEEE-adressen, som ZHA har på enhetssiden til låsen under Zigbee-informasjonen, skrevet som `00:0d:6f:00:11:22:33:44`. En lås du velger Ignorer på, blir ikke foreslått igjen. Gi enhetene navn etter dørene.

En ny Connect-modul er ikke en ny lås. Par den med ZHA, bruk så **Rekonfigurer** på oppføringen du har, og velg den nye modulen: navn, PIN-status og sensorer blir som de var. En åpen Konfigurer-dialog avsluttes da, og en PIN-kommando som fortsatt venter, blir ikke sendt. Var kommandoen alt sendt til den gamle modulen, prøver du koden på tastaturet, for resultatet blir ikke lagret. Ikke godta kortet under Oppdaget som paringen ga, for det blir en oppføring til for samme dør. Fjern den gamle modulen fra ZHA etterpå, ellers dukker den stadig opp som en ny lås.

Handlingene tar en `device_id`, og i grensesnittet velger du låsen fra en liste. Fra Home Assistant 2026.8 velger du enheten fra Onesti Lock, ikke ZHAs enhet for samme lås. Skript kan bruke `ieee` i stedet, med store eller små bokstaver. Har du mer enn én lås og oppgir ingen av delene, feiler kallet med `multiple_locks` og en liste over adressene. En lås som er deaktivert eller ikke kjører, teller også.

Hendelsene har med `ieee`, så automasjonen vet hvilken lås det gjelder. Hendelsesdata må stemme nøyaktig, så skriv adressen slik ZHA viser den, med små bokstaver:

```yaml
triggers:
  - trigger: event
    event_type: onesti_lock_activity
    event_data:
      ieee: "00:0d:6f:00:11:22:33:44"
      action: unlock
```

## Hendelsen `onesti_lock_activity`

Alt låsen melder, utløser `onesti_lock_activity`, også når den låser seg selv og når integrasjonen vekker den, som aktivitetssensoren utelater. Innholdet:

| Nøkkel      | Verdi                                                                                        |
| ----------- | -------------------------------------------------------------------------------------------- |
| `ieee`      | IEEE-adressen til låsen, slik den er lagret i oppføringen                                    |
| `user_slot` | Slotnummeret, `0` for masterkoden, -brikken eller -fingeren, `null` når ingen bruker var med |
| `user_name` | Navnet på sloten, `null` bare når `user_slot` er `null`                                      |
| `action`    | `lock`, `unlock` eller `unknown`                                                             |
| `source`    | `zigbee`, `keypad`, `fingerprint`, `rfid`, `unattributed`, `auto` eller `unknown`            |

En slot uten navn gir «Master» for slot 0 og «Slot N» for andre, på språket til serveren. En mal kan derfor ikke skille en slot uten navn fra en med navn ved å se på `user_name`. Sammenlign `user_slot` med `null` for å vite om det var en bruker. Hvordan slot og kilde leses, står i [technical.md](technical.md#how-user-identification-works) (på engelsk).

## Eksempler på automasjoner

Varsel hver gang noen låser opp, uansett lås. Har du mer enn én lås, legger du til `ieee` i `event_data`, se [Flere låser](#flere-låser).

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

Vil du bare ha «Kari låste opp med kode» på telefonen, trenger du ingen automasjon, se [Varsler](#varsler). To [blueprints](../README.nb.md#blueprints) sender det samme og er et sted å begynne hvis du vil endre på det: Varsel på telefon til én telefon du velger fra en liste, og Varsel ved opplåsing til en hvilken som helst varslingstjeneste, for eksempel en gruppe telefoner.

Gi hvert barn en egen slot med kode eller brikke, og utløs på navnet, så får du beskjed når de kommer hjem på ettermiddagen på hverdager:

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

En kode til rørleggeren: en automasjon kaller `onesti_lock.set_pin` på en ledig slot den morgenen jobben starter, og `onesti_lock.clear_pin` når den er ferdig, og hendelsene viser når rørleggeren kom og gikk. Å sette en kode kan låse en ulåst dør fysisk, og koden havner i databasen og i automasjonssporet.

Historikken til aktivitetssensoren og aktivitetsloggen viser det sensoren har vist, med navn og metode, så du kan se hvem som kom inn på tirsdag.

## Språk

Engelsk, norsk (bokmål), svensk og dansk. Sensortilstander, entitetsnavn, menyen under Konfigurer og feil fra handlingene følger språket på Home Assistant-serveren (Innstillinger → System → Generelt), ikke språket hver bruker har valgt. Last inn integrasjonen på nytt etter en oppdatering eller når du har byttet språk på serveren.

## Begrensninger

1. **Zigbee2MQTT støttes ikke.** Z2M har sin egen konverter for disse låsene, uten navn på brukerne, lesbar aktivitet eller meny for PIN-koder. En sammenligning står i [technical.md](technical.md#comparison-with-zigbee2mqtt) (på engelsk). Vil du bli på Z2M, bruker du konverteren der.

2. **Låsen sover.** Kommandoer kan gå ut på tid ved første forsøk. Da vekker integrasjonen låsen med en **låsekommando** og prøver igjen. Er døren ulåst når du setter eller fjerner en PIN-kode, blir den låst. Står døren åpen, kjøres bolten ut i løse luften. Lukk døren før du endrer PIN-koder, eller vekk låsen selv først ved å vri på vrideren. Sett også en Zigbee-ruter med strøm fra stikkontakten rett ved døren, for metallkassen virker som et Faraday-bur. Tallene står i [Signal issues](debugging.md#signal-issues) (på engelsk).

3. **Hendelsene kan stoppe etter batteribytte.** Prøv «Konfigurer på nytt» i ZHA etter at du har vekket låsen med en kode. Hjelper ikke det, fjerner du låsen og parer den på nytt. Mer i [debugging.md](debugging.md#after-battery-change) (på engelsk).

4. **RFID-brikker og fingeravtrykk** kan bare legges inn på tastaturet eller i BLE-appen, ikke over Zigbee.

5. **Slots kan komme i utakt.** «Vis brukerslots» og slotsensorene viser det Home Assistant vet, ikke det som er i låsen. En kode som settes på tastaturet eller i en annen app, vises når den har åpnet døren. En kode som slettes der, oppdages ikke: sloten står som `set` eller `used` til du fjerner koden eller glemmer sloten her. At en kode byttes der, oppdages heller ikke. **Sett PIN-kode** spør før den erstatter noe Home Assistant vet om, så en kode ingen har brukt ennå, blir erstattet uten spørsmål. En slot kan også bli `used` rett etter at du fjernet koden. Da er koden brukt etterpå og virker fortsatt, eller så kom rapporten om en tidligere opplåsing sent. Prøv koden på tastaturet for å finne det ut, og fjern den på nytt hvis den virker.[^replay]

6. **Ingen fastvareoppdatering over Zigbee.** Modulen kan spørre etter en, men det finnes ingen fastvare til den i den felles zigbee-OTA-indeksen, så ZHA har ingenting å tilby.[^ota]

7. **ZHAs indre.** ZHA har ikke noe offentlig API for det integrasjonen leser, så en oppdatering av Home Assistant kan ødelegge den. Da kommer saken «Låsehendelser kommer ikke fram» under Innstillinger → System → Reparasjoner. PIN-koder kan fortsatt virke, men aktivitetssensoren og hendelsen blir stille. Opprett en sak på GitHub med Home Assistant-versjonen din. En vanlig omstart av ZHA er ikke noe problem, for integrasjonen kobler seg til igjen selv.

8. **Låsing fra dashbordet rett etter en vekking.** Låser du fra et dashbord innen 30 sekunder etter at integrasjonen vekket låsen, ser det ut som selve vekkingen, så aktivitetssensoren viser det ikke. Hendelsen kommer likevel. De 30 sekundene er valgt av oss, ikke målt på en lås.

9. **Å gå tilbake til 1.4.0 eller eldre gir doble entiteter.** 1.5.0 endret hva enheten og entitetene er registrert under, og en eldre versjon registrerer alle på nytt: to enheter, to av hver sensor, og entitets-ID-ene dine på den halvdelen som ikke lenger oppdateres.[^keys] Oppgraderer du igjen, forsvinner de doble, og entitets-ID-ene kommer på plass. Ikke slett oppføringen, for da mister du slotnavnene og PIN-statusen.

10. **Å gå tilbake til en eldre versjon er ellers ikke testet.** Utgavene 1.0.0 til 1.3.0 skal kunne installeres på samme måte som de senere, men ingen har prøvd.[^zip] Står Home Assistant uten integrasjonen etterpå, sletter du `config/custom_components/onesti_lock`, installerer versjonen du vil ha, og starter på nytt. Utgaver før 1.0.0 er den gamle integrasjonen `nimly_pro`, og dem kan du ikke gå tilbake til.

## Fjerne integrasjonen

Fjern oppføringen til hver lås, og deretter selve integrasjonen:

1. Fjern PIN-kodene som skal slutte å virke, med **Fjern PIN-kode** under Konfigurer eller handlingen `onesti_lock.clear_slot`. Kodene ligger i låsen. Fjerner du bare integrasjonen, blir de værende og åpner fortsatt døren.
2. Gå til **Innstillinger → Enheter og tjenester → Onesti Lock**, åpne ⋮-menyen på oppføringen til hver lås og velg **Slett**. Det fjerner Onesti Lock-enheten og sensorene, og sletter slotnavnene og PIN-statusen i Home Assistant.
3. På Home Assistant 2026.11 eller nyere går du til **Innstillinger → Marketplace**, åpner Onesti Lock, velger **Avinstaller** fra ⋮-menyen og starter Home Assistant på nytt når den ber om det. På eldre utgaver åpner du Onesti Lock i HACS, velger å fjerne den fra ⋮-menyen og starter på nytt. Er integrasjonen installert manuelt, sletter du `config/custom_components/onesti_lock` og starter på nytt.

ZHAs enhet og låsentiteten blir ikke rørt, så du kan fortsatt låse og låse opp fra Home Assistant. Importerte blueprints og automasjoner som bruker dem, blir værende til du sletter dem selv.

[^registry]: Home Assistant 2025.6.0 mister dem, 2026.12.4 henter dem tilbake.

[^auto]: I en økt med en NimlyPRO etter ny paring 19. september 2026 kom alle Zigbee-kommandoer tilbake med den kilden, også en opplåsing. Det er seks rapporter fra én lås, og opptak fra mars peker motsatt vei. Begge deler står i [upstream-status.md](upstream-status.md#findings-from-our-own-hardware-that-do-not-go-upstream-yet).

[^copies]: Lest i kildekoden til Home Assistant 2025.6.0 og 2026.12.4, ikke prøvd. `.storage/core.restore_state` beholder siste tilstand for en entitet som er borte, i sju dager. `recorder.purge_entities`, som sletter historikken, rører verken den filen, zigpys `zigbee.db` eller sikkerhetskopier.

[^untried]: Det innebygde varselet er bare testet mot en simulert lås. Det som er prøvd på en ekte, en NimlyPRO 29. desember 2026, er blueprinten Varsel på telefon, og varselet kom fram på en iPhone.

[^phone]: `mobile_app/notify.py` i Home Assistant har ingen varslingsentitet i 2026.4.4 og har en i 2026.5.0. Lest 29. desember 2026.

[^reconfigure]: «Konfigurer på nytt» ble prøvd på en NimlyPRO 29. desember 2026: ingen falsk hendelse, og hendelsene etterpå kom fram. Resten er testet mot en simulert lås.

[^read]: Med den zigpy-versjonen disse utgavene har (testet på 0.80.1), ser svaret på en lesing av attributtet låsen melder hendelser i, ut som en ny hendelse. På 2.5.2 gjør det ikke det. Integrasjonen leser aldri attributtet. Om ZHA gjør det på disse utgavene, vet vi ikke.

[^replay]: På Home Assistant 2025.6 til 2026.1 er det en tredje mulighet: noe annet i Home Assistant har lest den siste hendelsen fra låsen, og svaret ser ut som en ny opplåsing.[^read]

[^silent]: De gamle `notify.mobile_app_*`-handlingene logger de fleste feil selv i stedet for å sende dem videre. Lest i Home Assistant 2025.6.0 og 2026.12.4.

[^fifty]: NimlyPRO-en er utviklerens egen. NimlyCodePRO-en er et enhetsintervju lagt ut i [Z2M#31385](https://github.com/Koenkk/zigbee2mqtt/issues/31385).

[^ota]: Sjekket 19. september 2026. Hva modulen spør etter, står i [debugging.md](debugging.md#tips-for-stable-operation).

[^keys]: 1.5.0 flyttet enheten og entitetene fra Zigbee-adressen til låsen og over på oppføringen, så de overlever en ny Connect-modul. En eldre versjon leter etter den gamle nøkkelen, finner den ikke og registrerer alt på nytt. Hvordan nøklene flyttes, står i [technical.md](technical.md#devices).

[^zip]: Fra 1.4.0 installerer Marketplace (HACS før Home Assistant 2026.11) ZIP-filen som ligger ved utgivelsen, ikke kildekoden på taggen. ZIP-filene på 1.0.0 til 1.3.0 har samme flate oppbygning, så å velge en av dem skal gi de riktige filene.
