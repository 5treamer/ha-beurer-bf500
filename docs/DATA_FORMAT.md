# Datenformat (Version 1)

Für alle Programme, die die Waagendaten lesen, vor allem OpenGymNutri.

## Ordner

```
<data_dir>/<scale_id>/persons.json
<data_dir>/<scale_id>/<person_key>.jsonl
```

- `data_dir`: Standard `/share/beurer_bf500` (unter HAOS für Add-ons mit `map: [share:ro]`
  lesbar).
- `scale_id`: Bluetooth-Adresse der Waage, klein, ohne Doppelpunkte (`aabbccddeeff`).
- `person_key`: fester Schlüssel einer Person (`[A-Za-z0-9_-]`, max. 64 Zeichen). Er wird nie
  geändert und nie an eine andere Person weitergegeben.

Geschrieben wird nur von der Integration. Leser öffnen die Dateien nur lesend.

## persons.json

Wird bei jedem Start der Integration und bei jeder Änderung der Personen atomar neu geschrieben.

```json
{
  "format": 1,
  "scale": "aabbccddeeff",
  "scaleName": "Beurer BF 500",
  "updated": 1762758000000,
  "persons": [
    { "key": "01JCXAMPLESAMUEL", "slot": 1, "name": "Samuel", "file": "01JCXAMPLESAMUEL.jsonl" }
  ]
}
```

Fehlt eine Person hier, die früher da war, wurde sie in HA gelöscht. Ihre Datei bleibt als
Verlauf liegen, bekommt aber nichts mehr dazu. PINs stehen hier **nie** drin.

## <person_key>.jsonl

Eine Zeile = eine Wiegung als JSON-Objekt. Es wird nur angehängt. Eine abgeschnittene letzte
Zeile (Stromausfall) überspringen.

```json
{"v":1,"id":"3f2a9c0d1e4b5a6c7d8e","person":"01JCXAMPLESAMUEL","slot":1,"at":1762755120000,"timeSource":"scale","receivedAt":1762755400000,"weightKg":82.35,"bodyFat":18.2,"waterPct":55.1,"musclePct":41.5,"bmrKcal":1800,"bmi":24.1,"impedanceOhm":512.3}
```

| Feld | Typ | Immer da | Bedeutung |
|---|---|---|---|
| `v` | int | ✓ | Formatversion (1) |
| `id` | string | ✓ | stabil pro Wiegung. Kommt dieselbe Wiegung noch einmal, hat sie dieselbe id und wird nicht erneut geschrieben |
| `person` | string | ✓ | `person_key`, gleich dem Dateinamen. Leser sollten das prüfen |
| `slot` | int | ✓ | Nutzerplatz auf der Waage (1–8), nur zur Info. Zum Zuordnen immer `person` nehmen |
| `at` | int | ✓ | Zeitpunkt der Messung, ms seit 1970 (UTC) |
| `timeSource` | string | ✓ | `scale` = Uhr der Waage, `received` = Waage hatte keine Zeit, Zeitpunkt des Abrufs |
| `receivedAt` | int | ✓ | wann HA die Messung abgeholt hat, ms |
| `weightKg` | number | ✓ | Gewicht in kg |
| `bodyFat` | number | | Körperfett % |
| `waterPct` | number | | Körperwasser % |
| `musclePct` | number | | Muskelanteil % |
| `muscleKg`, `fatFreeKg`, `softLeanKg`, `waterKg` | number | | Massen in kg, wenn die Waage sie sendet |
| `bmrKcal` | number | | Grundumsatz kcal/Tag |
| `bmi` | number | | BMI laut Waage |
| `heightM` | number | | Größe in m laut Waage |
| `impedanceOhm` | number | | Bioimpedanz Ω |

Fehlende Werte fehlen als Feld, sie stehen nicht als `null` drin. Unbekannte Felder ignorieren
(spätere Versionen können welche hinzufügen, ohne `v` zu erhöhen. `v` steigt nur, wenn sich
die Bedeutung eines bestehenden Felds ändert).

`id`, `at`, `weightKg` und `bodyFat` entsprechen dem `Weighing`-Typ in OpenGymNutri
(`opengymnutri/api/devices.js`).

## Empfehlung für OpenGymNutri

- Jedes OpenGymNutri-Profil wird mit genau **einem** `person_key` verbunden. Das macht die
  Person selbst, angemeldet, in den Einstellungen („Ich bin auf der Waage: Samuel, Platz 1").
  Ein `person_key` kann nur mit einem Profil verbunden sein.
- Ein Profil liest ausschließlich die Datei seines `person_key`. Die Server-Schnittstelle gibt
  nur Wiegungen des angemeldeten Profils heraus. Damit kommt niemand an die Daten anderer,
  auch nicht über die App.
- Weil die Waage die Person schon über Platz + PIN eindeutig zuordnet, ist die Rückfrage
  „Warst du das?" für diese Quelle nicht nötig. Sie bleibt für Wiegungen ohne eindeutige Zuordnung.
