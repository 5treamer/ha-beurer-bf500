# Protokoll der Beurer BF 500 (an echter Waage belegt)

Stand 2026-11-12, Waage mit Firmware 1.13 / Hardware 1.1, ausgelesen von einem Mac mit
`bleak`. Alles hier ist beobachtet, nicht angenommen. Offene Punkte stehen am Ende.

## Erreichbarkeit
- Die Waage wirbt als `BF500`, sobald sie aufwacht (Antippen oder Draufstellen), und bewirbt
  den Service Weight Scale `0x181D`. Herstellerdaten: Company `0x0611`, Bytes `0200`.
- Öffentliche Adresse (bei dieser Waage `D8:0B:CB:5C:94:DA`).

## Kopplung (der Grund, warum Version 0.1.0 nichts lesen konnte)
- Ohne gekoppelte, verschlüsselte Verbindung beantwortet die Waage **jeden** Zugriff mit
  `Insufficient Authentication`: Lesen (auch Akku und Hersteller), Schreiben, Abonnieren.
- Direkt nach dem Verbinden schickt die Waage selbst einen Security Request mit
  MITM-Schutz. Gekoppelt wird per LE Secure Connections **Numeric Comparison**: Beide Seiten
  zeigen denselben sechsstelligen Code, beide müssen zustimmen.
- Auf der Waage ist die Zustimmung die **SET-Taste**. Ohne sie antwortet die Waage nicht
  mehr, und die Gegenseite bricht nach 30 s mit SMP-Timeout ab. Drei Versuche ohne SET
  scheiterten genau so, der Versuch mit SET gelang sofort.
- Nach der Kopplung dauert der Verbindungsaufbau unter 1 s bis 10 s (vorher 40 s, das war
  das Pairing-Timeout), und spätere Verbindungen brauchen keine Bestätigung mehr.
- Folge für Linux/BlueZ: Numeric Comparison gibt es nur mit einem Pairing-Agenten, der
  Anzeige und Ja/Nein meldet. `pairing.py` registriert dafür kurzzeitig einen Agenten
  (`KeyboardDisplay`) als Standard-Agent.

## GATT
| Service | Characteristic | Eigenschaften | Bedeutung |
|---|---|---|---|
| `0x180F` Battery | `0x2A19` | read | Akku in % |
| `0x1805` Current Time | `0x2A2B` | read, write, notify | Uhr der Waage (Ortszeit) |
| `0x180A` Device Information | `0x2A29`, `0x2A24`, `0x2A26`, `0x2A27`, `0x2A28` | read | `Beurer`, `BF500`, `1.13`, `1.1`, `1.0` |
| `0x181D` Weight Scale | `0x2A9E` | read | Feature `9f000000` |
| | `0x2A9D` | indicate | Gewichtsmessung |
| `0x181B` Body Composition | `0x2A9B` | read | Feature `cf010000` |
| | `0x2A9C` | indicate | Körperwerte |
| `0x181C` User Data | `0x2A85`, `0x2A8C`, `0x2A8E` | read, write | Geburtsdatum, Geschlecht, Größe des angemeldeten Nutzers |
| | `0x2A99` | read, write, notify | Database Change Increment |
| | `0x2A9A` | read | angemeldeter Platz, `ff` = keiner |
| | `0x2A9F` | write, indicate | User Control Point |
| `0xFFFF` Beurer | `0xFFF1` | write, notify | Nutzerliste |
| | `0xFFF2` | read, write | Aktivitätsgrad 1–5 des angemeldeten Nutzers |
| | `0xFFF4` | write, notify | Messung anfordern / `01` = Messung fertig |
| | `0xFFF0`, `0xFFF3`, `0xFFF5`, `0xFFF7` | | unbekannt |
| `00010203-…-1912` | | | Firmware-Update (Telink OTA). **Nicht anfassen.** |

## User Control Point `0x2A9F`
| Senden | Antwort | Bedeutung |
|---|---|---|
| `01` + PIN (uint16 LE) | `20 01 01 <Platz>` | neuen Platz anlegen; die Waage vergibt die Nummer |
| `02` + Platz + PIN (uint16 LE) | `20 02 01` | Consent angenommen |
| | `20 02 04` | Consent abgelehnt (falscher PIN; laut openScale) |
| `04` (alle Nutzer listen) | keine | wird nicht unterstützt, es kommt gar keine Antwort |

Der PIN eines Platzes, den die Beurer-App angelegt hat, ist nicht auslesbar.

## Nutzerliste `0xFFF1`
`00` schreiben, dann kommt je Nutzer eine Notification und zum Schluss `01`
(`02` = keine Nutzer). Dafür ist kein Consent nötig.

```
00 01 ffffff d107 08 15 bb 00 03
   |  |      |    |  |  |  |  Aktivität 3
   |  |      |    |  |  |  Geschlecht 0 = männlich, 1 = weiblich
   |  |      |    |  |  Größe 187 cm
   |  |      |    Monat 8, Tag 21
   |  |      Jahr 2001 (uint16 LE)
   |  Initialen, ffffff = keine
   Platz 1
```

## Messungen
Gewicht `0x2A9D`, Beispiel `0e 1838 ea070b0c0e2a32 03 cd00 4e07`:

| Bytes | Wert |
|---|---|
| `0e` | Flags: SI-Einheiten, Zeitstempel, Nutzer, BMI + Größe |
| `1838` | 14360 × 0,005 kg = 71,8 kg |
| `ea07 0b 0c 0e 2a 32` | 2026-11-12 14:42:50 (Ortszeit der Waage) |
| `03` | Platz 3 |
| `cd00` | BMI 20,5 |
| `4e07` | Größe 1,870 m |

Körperwerte `0x2A9C`, Beispiel `9803 7200 e61c c201 1c2f dc23 4e11`:

| Bytes | Wert |
|---|---|
| `9803` | Flags `0x0398`: BMR, Muskelanteil, Weichteilmasse, Körperwasser, Impedanz. **Kein Zeitstempel, kein Nutzer.** |
| `7200` | Körperfett 11,4 % |
| `e61c` | BMR 7398 kJ = 1768 kcal |
| `c201` | Muskelanteil 45,0 % |
| `1c2f` | Weichteilmasse 60,3 kg |
| `dc23` | Körperwasser 45,9 kg (63,9 % von 71,8 kg) |
| `4e11` | Impedanz 443,0 Ω |

Das Körperwerte-Paket folgt direkt auf das Gewichts-Paket derselben Wiegung. Weil es weder
Zeit noch Nutzer trägt, wird es dem unmittelbar vorher empfangenen Gewicht zugeordnet.

## Ablauf, wie er funktioniert hat
**Gespeicherte Wiegung abholen** (Wiegung ohne Verbindung, danach verbinden):
verbinden → `0x2A9F`, `0x2A9D`, `0x2A9C` abonnieren → Consent → Gewicht und Körperwerte
kommen innerhalb von 0,3 s, noch **vor** der Antwort `20 02 01`. Die Waage hatte die Wiegung
selbst dem passenden Platz zugeordnet.

**Laufende Wiegung** (verbunden, bevor die Messung fertig ist):
Consent → `0xFFF4` ← `00` → Messung abwarten → Gewicht, Körperwerte, dann `0xFFF4` = `01`.

**Neuen Platz anlegen:**
`0x2A9F` ← `01` PIN → Antwort mit Platznummer → Consent → Geburtsdatum `0x2A85`,
Geschlecht `0x2A8C`, Größe `0x2A8E`, Aktivität `0xFFF2`, Change Increment `0x2A99` ← 1 →
einmal wiegen (Referenzmessung).

Zeigt die Waage nach dem Wiegen „USE APP", konnte sie die Wiegung keinem Platz zuordnen.

## Offen
- Mehrere Personen: Wem ordnet die Waage eine laufende Wiegung zu, wenn der Consent eines
  anderen Platzes aktiv ist? Die Integration übernimmt in dem Fall nichts und fragt unter dem
  richtigen Consent erneut. An der Waage ist das noch nicht geprüft.
- Kopplung unter Home Assistant OS (BlueZ) ist nach dem Mac-Befund gebaut, dort aber noch
  nicht gelaufen.
- Bedeutung von `0xFFF5` (nach jeder Messung `0cffff3c0017`), `0xFFF0`, `0xFFF3`, `0xFFF7`.
- Ob die Waage nach mehreren falschen PINs einen Platz sperrt.
