# Beurer BF 500 für Home Assistant

Holt die Messungen der **Beurer BF 500** per Bluetooth direkt auf den Raspberry Pi mit
Home Assistant OS. Die Beurer-App wird dafür nicht mehr gebraucht. Bis zu **8 Personen**, sauber
getrennt: in der Waage, in Home Assistant und in den Dateien, die OpenGymNutri liest.

> **Stand: 0.1.0, noch nicht an einer echten Waage getestet.** Das Protokoll ist der
> Bluetooth-Standard für Waagen (Weight Scale, Body Composition, User Data Service), gegen den
> die Tests laufen. Ob die BF 500 sich in jedem Detail daran hält, zeigt erst der erste echte
> Abruf. Bei Problemen: Debug-Log einschalten (siehe unten) und das Log mitschicken.

## So funktioniert es

1. Du stellst dich auf die Waage. Sie misst, speichert die Messung unter deinem Nutzerplatz und
   meldet sich per Bluetooth.
2. Home Assistant bemerkt das, verbindet sich und meldet sich nacheinander für jede eingerichtete
   Person an: Nutzerplatz + PIN.
3. Die Waage gibt für jeden Platz nur dessen Messungen heraus. Gespeicherte Messungen, die noch
   nicht abgeholt wurden, kommen mit (z. B. wenn HA gerade neu startete).
4. Pro Person aktualisieren sich die Sensoren, und jede Messung wird in die Datei dieser Person
   geschrieben.

## Installation

### Über den Add-on-Store (empfohlen)
Das Repository enthält ein kleines Installer-Add-on, das die Integration nach
`/config/custom_components` kopiert:

1. Einstellungen → Add-ons → Add-on-Store → ⋮ → **Repositories** → dieses Repository eintragen
   (privat: so wie OpenGymNutri).
2. **Beurer BF 500 Installer** installieren und starten, danach Home Assistant neu starten.
3. Bei Updates: Add-on aktualisieren, starten, Home Assistant neu starten.

Details: [`beurer_bf500_installer/DOCS.md`](beurer_bf500_installer/DOCS.md).

### Von Hand
Den Ordner `custom_components/beurer_bf500` nach `/config/custom_components/` kopieren, z. B.
mit dem Samba- oder dem File-Editor-Add-on, und Home Assistant neu starten. HACS kann private
Repositories nicht zuverlässig einbinden.

### Einrichten
1. Stell dich kurz auf die Waage. Home Assistant zeigt sie unter **Einstellungen → Geräte &
   Dienste** als „Entdeckt" an. Alternativ: **Integration hinzufügen → Beurer BF 500**.
2. Danach bei der Integration **„Person hinzufügen"**, für jede Person einzeln:
   - **Platz gibt es schon** (aus der Beurer-App): Name, Nutzerplatz (1–8), 4-stelliger PIN.
     Den PIN zeigt die Beurer-App unter dem Nutzerprofil bzw. hast du ihn dort vergeben.
   - **Neuen Platz anlegen** (experimentell, ganz ohne App): Name, neuer PIN, Geburtsdatum,
     Geschlecht, Größe. Dann stellst du dich auf die Waage, und HA legt den Platz an.

Wichtig ist nur, dass du für jeden Platz den richtigen PIN einträgst. Ein falscher PIN liefert
keine Daten (es gibt dann eine Meldung unter *Reparaturen*), aber niemals die Daten einer
anderen Person.

## Was du in Home Assistant bekommst

Pro Person ein eigenes Gerät (z. B. „Samuel") mit:

| Sensor | Einheit |
|---|---|
| Gewicht | kg |
| Körperfett | % |
| Körperwasser | % |
| Muskelanteil | % |
| Muskelmasse | kg (wenn die Waage sie sendet) |
| BMI | – |
| Grundumsatz | kcal |
| Letzte Messung | Zeitpunkt |
| Impedanz | Ω (Diagnose, standardmäßig aus) |

Dazu das Gerät „Beurer BF 500" mit Batterie und „Letzter Abruf". Dessen Attribut `last_error`
zeigt, was beim letzten Abruf schiefging.

Bei jeder neuen Messung feuert das Ereignis `beurer_bf500_measurement` mit `person`,
`person_key`, `slot`, `weight_kg`, `body_fat` und `measured_at`, z. B. für eine Benachrichtigung.

## Wie die Personen getrennt bleiben

**In der Waage:** Die Waage erkennt dich beim Wiegen und speichert die Messung unter deinem
Nutzerplatz. Home Assistant meldet sich mit Platz + PIN an. Eine Messung wird nur übernommen,
wenn sie zu genau dem Platz gehört, für den die Anmeldung gerade gilt. Messungen von Gästen
(unbekannter Nutzer) oder von anderen Plätzen werden verworfen und nie umgeschrieben.

**In Home Assistant:** Jede Person bekommt einen festen internen Schlüssel. Das ist die ID, die
HA beim Hinzufügen vergibt, nicht die Platznummer. Sensoren und Dateien hängen an diesem
Schlüssel. Bekommt ein Platz später eine andere Person (alte Person löschen, neue hinzufügen),
startet sie mit neuen Sensoren und einer neuen Datei. Ihr Verlauf mischt sich nicht mit dem
der Person davor. Den Platz einer bestehenden Person kann man deshalb auch nicht ändern, nur
Name und PIN.

> **Grenze von Home Assistant:** HA kennt keine Rechte pro Sensor. Jeder HA-Benutzer kann
> grundsätzlich alle Sensoren sehen. Eigene Dashboards pro Person verhindern Verwechslungen,
> sind aber keine Zugriffssperre. Der echte Zugriffsschutz liegt in OpenGymNutri (eigenes
> Login pro Person).

## Ablage für OpenGymNutri

Standardmäßig unter `/share/beurer_bf500/<waage>/`:

```
/share/beurer_bf500/aabbccddeeff/
├── persons.json                  wer ist wer (Schlüssel, Platz, Name) – ohne PIN
├── 01JCX…SAMUEL.jsonl            alle Messungen von Samuel, eine pro Zeile
└── 01JCX…ANNA.jsonl              alle Messungen von Anna
```

`/share` kann OpenGymNutri lesen, wenn das Add-on `share:ro` einbindet. Das komplette Format
steht in [`docs/DATA_FORMAT.md`](docs/DATA_FORMAT.md). Den Ordner kannst du unter
*Konfigurieren* ändern. Die Dateien sind Teil der normalen HA-Backups (Ordner „Share").

## Fehlersuche

In `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.beurer_bf500: debug
```

- **Waage wird nicht gefunden:** Der eingebaute Bluetooth-Chip des Pi reicht oft nur wenige
  Meter. Abhilfe: ein USB-Bluetooth-Stick am Verlängerungskabel oder ein ESP32 mit ESPHome als
  Bluetooth-Proxy in der Nähe der Waage (aktive Verbindungen müssen erlaubt sein).
- **„kein Zugriff auf Platz X":** Platz oder PIN stimmt nicht, oder der Platz ist auf der
  Waage leer.
- **Werte kommen verspätet:** Die Waage meldet sich nur kurz nach dem Wiegen. Was HA verpasst,
  bleibt in der Waage gespeichert und kommt beim nächsten Wiegen mit.

## Entwicklung

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

Nach jeder Änderung an der Integration `python3 scripts/sync_addon.py` ausführen und die
Version in `beurer_bf500_installer/config.yaml` mit `manifest.json` gleichziehen. Das Add-on
bringt eine eigene Kopie mit, weil sein Docker-Build nur den eigenen Ordner sieht. Die Tests
schlagen fehl, solange Kopie oder Version abweichen.

`protocol.py` (Bytes ↔ Werte), `session.py` (Ablauf einer Verbindung) und `store.py` (Dateien)
sind frei von Home Assistant und einzeln getestet. `coordinator.py`, `sensor.py` und
`config_flow.py` sind die HA-Seite.
